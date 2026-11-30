#!/usr/bin/env python3
"""
audit_meta_creatives.py  –  v2.0.0-poc
=======================================
Meta Ads Creatives Audit – Costurando Sucesso

Propósito : POC para recuperar 5 anúncios reais, validar capas e
            investigar disponibilidade de métricas.
Execução  : VPS, credenciais via variáveis de ambiente.
Segurança : Bearer auth; token nunca em logs, URLs ou exceções.
Versão    : 2.0.0-poc
"""

import io
import json
import logging
import os
import re
import sys
import tempfile
import time
from datetime import datetime, timezone
from typing import Optional
from urllib.parse import urlparse

# ── Verificação de dependências ───────────────────────────────────────────────

def _check_deps() -> None:
    missing = []
    for pkg in ("requests",):
        try:
            __import__(pkg)
        except ImportError:
            missing.append(pkg)
    if missing:
        print(f"[ERRO] Instale: pip install {' '.join(missing)}")
        sys.exit(1)

_check_deps()

import requests  # noqa: E402

try:
    from PIL import Image as _PilImage
    _PILLOW = True
except ImportError:
    _PILLOW = False

# ── Constantes ────────────────────────────────────────────────────────────────

_DEFAULT_API_VERSION = "v25.0"
_API_HOST            = "https://graph.facebook.com"
_REQUEST_TIMEOUT     = 30          # segundos por requisição
_DOWNLOAD_TIMEOUT    = 20          # segundos para download de mídia
_MAX_RETRIES         = 2           # tentativas por requisição (1 original + 1 retry)
_RETRY_BACKOFF       = 2.0         # segundos entre retries
_RATE_PAUSE          = 0.8         # pausa entre chamadas à API
_MAX_PAGES           = 4           # paginações máximas por endpoint
_MAX_ADS_POOL        = 50          # pool de anúncios para seleção diversificada
_DOWNLOAD_LIMIT_B    = 20 * 1024 * 1024   # 20 MB por imagem
_MIN_DIMENSION_PX    = 100         # dimensão mínima aceitável em px
_VALID_MIMES         = {"image/jpeg", "image/png", "image/gif", "image/webp"}

# Campos de criativo requisitados na primeira passagem
_CREATIVE_FIELDS_BASIC = (
    "id,name,object_type,status,title,body,"
    "image_url,thumbnail_url,video_id,"
    "call_to_action_type,object_url,instagram_permalink_url,"
    "object_story_id,effective_object_story_id,image_hash"
)

# Campos de criativo requisitados na segunda passagem (podem falhar por tipo)
_CREATIVE_FIELDS_EXTENDED = (
    "object_story_spec,asset_feed_spec"
)

# Campos de insights – diretos
_INSIGHTS_DIRECT = (
    "impressions,reach,frequency,spend,cpm,"
    "inline_link_clicks,outbound_clicks,ctr,cost_per_inline_link_click,"
    "quality_ranking,engagement_rate_ranking,conversion_rate_ranking"
)

# Campos de insights – baseados em actions
_INSIGHTS_ACTIONS = (
    "actions,cost_per_action_type,"
    "video_p25_watched_actions,video_p50_watched_actions,"
    "video_p75_watched_actions,video_p95_watched_actions,"
    "video_p100_watched_actions,video_avg_time_watched_actions,"
    "video_thruplay_watched_actions"
)

# ── Segurança: filtro de log ──────────────────────────────────────────────────

class _TokenFilter(logging.Filter):
    """Remove o token de acesso de qualquer mensagem de log."""

    def __init__(self, token: str) -> None:
        super().__init__()
        self._token = token

    def filter(self, record: logging.LogRecord) -> bool:  # noqa: A003
        if not self._token:
            return True
        record.msg = self._scrub(str(record.msg))
        if record.args:
            record.args = tuple(
                self._scrub(str(a)) if isinstance(a, str) else a
                for a in (record.args if isinstance(record.args, tuple) else (record.args,))
            )
        return True

    def _scrub(self, text: str) -> str:
        text = text.replace(self._token, "[TOKEN_REDACTED]")
        text = re.sub(r"access_token=[^&\s\"'\\]+", "access_token=[REDACTED]", text)
        return text


def _setup_logging(token: str, log_dir: str) -> logging.Logger:
    os.makedirs(log_dir, exist_ok=True)
    fname = os.path.join(log_dir, f"audit_{datetime.now().strftime('%Y%m%d_%H%M%S')}.log")
    fmt   = "%(asctime)s [%(levelname)s] %(message)s"
    fh    = logging.FileHandler(fname, encoding="utf-8")
    sh    = logging.StreamHandler(sys.stdout)
    for h in (fh, sh):
        h.setFormatter(logging.Formatter(fmt))
        h.addFilter(_TokenFilter(token))
    logger = logging.getLogger("meta_audit")
    logger.setLevel(logging.INFO)
    logger.handlers = []
    logger.addHandler(fh)
    logger.addHandler(sh)
    return logger


# ── Utilitários de sanitização ────────────────────────────────────────────────

def _safe_url(url: str) -> str:
    """Retorna apenas scheme+host+path; remove query params."""
    try:
        p = urlparse(url)
        if not p.scheme or not p.netloc:
            return "[url-invalid]"
        return f"{p.scheme}://{p.netloc}{p.path}"
    except Exception:
        return "[url-invalid]"


def _extract_domain(url: str) -> str:
    try:
        return urlparse(url).netloc
    except Exception:
        return "[unknown-domain]"


def _sanitize_meta_error(body: dict) -> dict:
    """Extrai apenas campos seguros de um erro da Meta API."""
    err = body.get("error", {})
    return {
        "code":          err.get("code"),
        "type":          err.get("type"),
        "message":       err.get("message", "")[:200],
        "error_subcode": err.get("error_subcode"),
    }


# ── Carregamento de credenciais ───────────────────────────────────────────────

def load_credentials() -> dict:
    token      = os.environ.get("META_ACCESS_TOKEN", "").strip()
    account_id = os.environ.get("META_AD_ACCOUNT_ID", "").strip()
    api_ver    = os.environ.get("META_API_VERSION", _DEFAULT_API_VERSION).strip()

    errors = []
    if not token:
        errors.append("META_ACCESS_TOKEN não definida")
    if not account_id:
        errors.append("META_AD_ACCOUNT_ID não definida")

    if errors:
        for e in errors:
            print(f"[ERRO] {e}")
        print("  export META_ACCESS_TOKEN='<token>'\n  export META_AD_ACCOUNT_ID='act_<id>'")
        sys.exit(1)

    if not account_id.startswith("act_"):
        account_id = f"act_{account_id}"

    if not re.match(r"^v\d+\.\d+$", api_ver):
        print(f"[AVISO] META_API_VERSION inválida '{api_ver}', usando {_DEFAULT_API_VERSION}")
        api_ver = _DEFAULT_API_VERSION

    return {"token": token, "account_id": account_id, "api_version": api_ver}


# ── Cliente Meta API ──────────────────────────────────────────────────────────

class MetaAPIClient:
    def __init__(self, token: str, account_id: str, api_version: str,
                 logger: logging.Logger) -> None:
        self.account_id  = account_id
        self.api_version = api_version
        self._base       = f"{_API_HOST}/{api_version}"
        self._log        = logger
        self.request_count = 0

        self._session = requests.Session()
        # Bearer auth – token nunca em URL
        self._session.headers.update({
            "Authorization": f"Bearer {token}",
            "Accept":        "application/json",
        })

    def _get(self, endpoint: str, params: Optional[dict] = None,
             timeout: int = _REQUEST_TIMEOUT) -> dict:
        url      = f"{self._base}/{endpoint.lstrip('/')}"
        safe_url = _safe_url(url)

        for attempt in range(1, _MAX_RETRIES + 2):
            try:
                self._log.info("GET %s (tentativa %d)", safe_url, attempt)
                self.request_count += 1

                resp = self._session.get(
                    url, params=params, timeout=timeout,
                    allow_redirects=False,
                )

                # Bloqueia redirecionamentos para domínios externos
                if resp.status_code in (301, 302, 307, 308):
                    loc = resp.headers.get("Location", "")
                    loc_domain = _extract_domain(loc)
                    base_domain = _extract_domain(self._base)
                    if loc_domain and loc_domain != base_domain:
                        raise requests.exceptions.RequestException(
                            f"Redirect para domínio externo bloqueado: {loc_domain}"
                        )
                    resp = self._session.get(loc, timeout=timeout, allow_redirects=False)

                resp.raise_for_status()

                # Registrar versão reportada pela Meta (se presente)
                fb_rev = resp.headers.get("x-fb-rev", "")
                if attempt == 1 and fb_rev:
                    self._log.info("x-fb-rev: %s", fb_rev)

                return resp.json()

            except requests.exceptions.Timeout:
                if attempt <= _MAX_RETRIES:
                    time.sleep(_RETRY_BACKOFF * attempt)
                    continue
                self._log.error("Timeout após %d tentativas: %s", attempt, safe_url)
                raise

            except requests.exceptions.HTTPError as exc:
                body = {}
                try:
                    body = exc.response.json()
                except Exception:
                    pass
                sanitized_err = _sanitize_meta_error(body)
                self._log.error(
                    "HTTP %s | code=%s type=%s | %s | %s",
                    exc.response.status_code,
                    sanitized_err["code"],
                    sanitized_err["type"],
                    sanitized_err["message"],
                    safe_url,
                )
                raise

            except requests.exceptions.RequestException as exc:
                self._log.error("Erro de rede: %s | %s", type(exc).__name__, safe_url)
                if attempt <= _MAX_RETRIES:
                    time.sleep(_RETRY_BACKOFF * attempt)
                    continue
                raise

    # ── Verificação de token ──────────────────────────────────────────────────

    def verify_token(self) -> dict:
        self._log.info("Verificando token...")
        data = self._get("me", {"fields": "id,name"})
        self._log.info("Token válido – usuário id=%s name=%s", data.get("id"), data.get("name"))
        return data

    # ── Informações da conta ──────────────────────────────────────────────────

    def get_account_info(self) -> dict:
        self._log.info("Buscando informações da conta: %s", self.account_id)
        data = self._get(
            self.account_id,
            {"fields": "id,name,account_status,currency,timezone_name,business"},
        )
        self._log.info(
            "Conta: %s | status=%s | moeda=%s | tz=%s",
            data.get("name"), data.get("account_status"),
            data.get("currency"), data.get("timezone_name"),
        )
        return data

    # ── Busca de anúncios ─────────────────────────────────────────────────────

    def _fetch_ads_page(self, statuses: list, after: Optional[str] = None) -> dict:
        params: dict = {
            "fields": (
                f"id,name,status,effective_status,campaign_id,adset_id,"
                f"created_time,updated_time,"
                f"campaign{{id,name,objective}},"
                f"adset{{id,name}},"
                f"adcreatives{{{_CREATIVE_FIELDS_BASIC}}}"
            ),
            "effective_status": json.dumps(statuses),
            "limit": 25,
        }
        if after:
            params["after"] = after
        return self._get(f"{self.account_id}/ads", params)

    def fetch_ad_pool(self, limit: int = _MAX_ADS_POOL) -> list:
        """Busca pool de anúncios (ativos + inativos) para seleção diversificada."""
        self._log.info("Buscando pool de anúncios (alvo: %d)...", limit)
        all_ads: list = []

        for statuses, label in [
            (["ACTIVE"], "ativos"),
            (["PAUSED", "ARCHIVED", "DELETED", "CAMPAIGN_PAUSED", "ADSET_PAUSED"], "inativos"),
        ]:
            if len(all_ads) >= limit:
                break

            after: Optional[str] = None
            for page in range(_MAX_PAGES):
                try:
                    data = self._fetch_ads_page(statuses, after)
                except Exception:
                    self._log.warning("Falha ao buscar anúncios %s – continuando.", label)
                    break

                items = data.get("data", [])
                all_ads.extend(items)
                self._log.info("  Página %d (%s): +%d anúncios (total=%d)",
                               page + 1, label, len(items), len(all_ads))

                paging = data.get("paging", {})
                after  = paging.get("cursors", {}).get("after")
                if not after or not paging.get("next") or len(all_ads) >= limit:
                    break
                time.sleep(_RATE_PAUSE)

        self._log.info("Pool total: %d anúncios", len(all_ads))
        return all_ads[:limit]

    # ── Campos estendidos do criativo ─────────────────────────────────────────

    def fetch_creative_extended(self, creative_id: str) -> dict:
        """Busca object_story_spec e asset_feed_spec separadamente (podem falhar)."""
        result: dict = {}
        try:
            data = self._get(creative_id, {"fields": _CREATIVE_FIELDS_EXTENDED})
            result["object_story_spec"] = data.get("object_story_spec")
            result["asset_feed_spec"]   = data.get("asset_feed_spec")
            time.sleep(_RATE_PAUSE)
        except Exception as exc:
            self._log.warning("creative_extended %s: %s", creative_id, type(exc).__name__)
            result["object_story_spec"] = None
            result["asset_feed_spec"]   = None
        return result

    # ── Insights ──────────────────────────────────────────────────────────────

    def _fetch_insights_fields(self, ad_id: str, fields: str) -> Optional[dict]:
        try:
            data = self._get(
                f"{ad_id}/insights",
                {"fields": fields, "date_preset": "lifetime", "level": "ad"},
            )
            items = data.get("data", [])
            return items[0] if items else {}
        except Exception as exc:
            self._log.warning("insights %s campos=%s: %s",
                              ad_id, fields[:60], type(exc).__name__)
            return None

    def fetch_ad_insights(self, ad_id: str) -> dict:
        """Busca insights em grupos; retorna métricas categorizadas."""
        results: dict = {"_raw_groups": {}}

        # Grupo 1: campos diretos
        time.sleep(_RATE_PAUSE)
        raw_direct = self._fetch_insights_fields(ad_id, _INSIGHTS_DIRECT)
        results["_raw_groups"]["direct"] = raw_direct

        # Grupo 2: actions e vídeo
        time.sleep(_RATE_PAUSE)
        raw_actions = self._fetch_insights_fields(ad_id, _INSIGHTS_ACTIONS)
        results["_raw_groups"]["actions"] = raw_actions

        # Grupo 3: breakdowns (opcionais)
        for bd_key, bd_val in [
            ("age_gender",    "age,gender"),
            ("device",        "impression_device"),
            ("placement",     "publisher_platform"),
        ]:
            time.sleep(_RATE_PAUSE)
            try:
                bd_data = self._get(
                    f"{ad_id}/insights",
                    {"fields": "impressions,reach",
                     "breakdowns": bd_val,
                     "date_preset": "lifetime",
                     "level": "ad"},
                )
                items = bd_data.get("data", [])
                results["_raw_groups"][f"breakdown_{bd_key}"] = {
                    "status": "available_with_value" if items else "available_zero",
                    "records": len(items),
                }
            except Exception:
                results["_raw_groups"][f"breakdown_{bd_key}"] = {"status": "incompatible"}

        return results


# ── Classificação de formato ──────────────────────────────────────────────────

def classify_creative(creative: dict) -> tuple[str, list]:
    """
    Retorna (formato, evidências[]).
    Nunca classifica pelo nome – apenas por campos estruturais.
    """
    evidences: list = []

    obj_type   = (creative.get("object_type") or "").upper()
    video_id   = creative.get("video_id")
    image_url  = creative.get("image_url")
    image_hash = creative.get("image_hash")
    asset_spec = creative.get("asset_feed_spec")
    story_spec = creative.get("object_story_spec") or {}

    # CAROUSEL – detectado por link_data.child_attachments ou asset_feed_spec multi-item
    if obj_type in ("LINK",):
        child = story_spec.get("link_data", {}).get("child_attachments", [])
        if child and len(child) > 1:
            evidences.append(f"child_attachments: {len(child)} itens")
            return "CAROUSEL", evidences

    if isinstance(asset_spec, dict):
        bodies = asset_spec.get("bodies", [])
        images = asset_spec.get("images", [])
        if len(images) > 1 or len(bodies) > 1:
            evidences.append(f"asset_feed_spec: images={len(images)} bodies={len(bodies)}")
            return "FLEXIBLE", evidences

    # VIDEO
    if video_id:
        evidences.append(f"video_id: presente")
        if obj_type:
            evidences.append(f"object_type: {obj_type}")
        return "VIDEO", evidences

    # IMAGE
    if image_url or image_hash:
        if image_url:
            evidences.append("image_url: presente")
        if image_hash:
            evidences.append(f"image_hash: {image_hash[:8]}...")
        if obj_type:
            evidences.append(f"object_type: {obj_type}")
        return "IMAGE", evidences

    # Fallback por object_type
    if obj_type in ("PHOTO",):
        evidences.append(f"object_type: {obj_type}")
        return "IMAGE", evidences
    if obj_type in ("VIDEO", "SHARE"):
        evidences.append(f"object_type: {obj_type}")
        return "VIDEO", evidences

    if obj_type:
        evidences.append(f"object_type: {obj_type} (não mapeado)")
    else:
        evidences.append("nenhum campo estrutural disponível")

    return "UNKNOWN", evidences


# ── Seleção diversificada de anúncios ─────────────────────────────────────────

_FORMAT_PRIORITY = ["CAROUSEL", "VIDEO", "IMAGE", "FLEXIBLE", "MIXED", "UNKNOWN"]
_STATUS_DIVERSITY = ["ACTIVE", "PAUSED", "ARCHIVED", "DELETED",
                     "CAMPAIGN_PAUSED", "ADSET_PAUSED"]


def select_diverse_ads(pool: list, limit: int = 5) -> list:
    """
    Seleciona até `limit` anúncios priorizando:
      - diversidade de formato (CAROUSEL, VIDEO, IMAGE, ...)
      - diversidade de status (ativo, histórico)
    """
    classified = []
    for ad in pool:
        creatives = ad.get("adcreatives", {}).get("data", [])
        cr        = creatives[0] if creatives else {}
        fmt, _    = classify_creative(cr)
        classified.append((ad, fmt))

    selected:      list = []
    seen_formats:  set  = set()
    seen_statuses: set  = set()

    # Passa 1: um de cada formato, priorizando ativos
    for target_fmt in _FORMAT_PRIORITY:
        if len(selected) >= limit:
            break
        candidates = [(ad, f) for ad, f in classified if f == target_fmt and f not in seen_formats]
        if not candidates:
            continue
        active = [(ad, f) for ad, f in candidates if ad.get("effective_status") == "ACTIVE"]
        chosen_ad, chosen_fmt = (active or candidates)[0]
        selected.append(chosen_ad)
        seen_formats.add(chosen_fmt)
        seen_statuses.add(chosen_ad.get("effective_status", "UNKNOWN"))

    # Passa 2: preencher com diversidade de status
    for ad, fmt in classified:
        if len(selected) >= limit:
            break
        if ad in selected:
            continue
        status = ad.get("effective_status", "UNKNOWN")
        if status not in seen_statuses:
            selected.append(ad)
            seen_statuses.add(status)

    # Passa 3: completar com qualquer anúncio restante
    for ad, _ in classified:
        if len(selected) >= limit:
            break
        if ad not in selected:
            selected.append(ad)

    return selected[:limit]


# ── Validação de capas ────────────────────────────────────────────────────────

class ThumbnailValidator:
    """
    Baixa e valida capas de anúncios.
    Download via HTTPS sem credenciais Meta.
    Arquivos temporários excluídos ao finalizar.
    """

    def __init__(self, logger: logging.Logger) -> None:
        self._log     = logger
        self._session = requests.Session()
        # SEM Authorization – capas são URLs públicas de CDN
        self._session.headers.update({"User-Agent": "Mozilla/5.0 (compatible; audit-poc/2.0)"})

    def validate(self, url: str, ad_id: str) -> dict:
        result: dict = {
            "ad_id":              ad_id,
            "source_domain":      _extract_domain(url),
            "source_field":       None,
            "http_status":        None,
            "content_type_header": None,
            "mime_detected":      None,
            "mime_valid":         None,
            "size_bytes":         None,
            "width":              None,
            "height":             None,
            "resolution_ok":      None,
            "valid":              False,
            "issues":             [],
        }

        tmp_path: Optional[str] = None
        try:
            data, status, ct = self._download(url)
            result["http_status"]          = status
            result["content_type_header"]  = ct

            if data is None:
                return result

            result["size_bytes"] = len(data)

            # Salvar em arquivo temporário
            with tempfile.NamedTemporaryFile(delete=False, suffix=".img",
                                             prefix="csdash_poc_") as tmp:
                tmp_path = tmp.name
                tmp.write(data)

            # Detectar MIME por assinatura real
            mime = self._detect_mime(data)
            result["mime_detected"] = mime
            if mime in _VALID_MIMES:
                result["mime_valid"] = True
            else:
                result["mime_valid"] = False
                result["issues"].append(f"mime_invalido: {mime}")

            # Dimensões via Pillow (preferencial) ou parsing manual
            w, h = self._get_dimensions(data, mime)
            result["width"]  = w
            result["height"] = h
            if w and h:
                if min(w, h) < _MIN_DIMENSION_PX:
                    result["issues"].append(f"resolucao_insuficiente: {w}x{h}")
                    result["resolution_ok"] = False
                else:
                    result["resolution_ok"] = True
            else:
                result["issues"].append("dimensoes_nao_lidas")

            result["valid"] = len(result["issues"]) == 0

        except Exception as exc:
            self._log.warning("Falha na validação de capa ad_id=%s: %s",
                              ad_id, type(exc).__name__)
            result["issues"].append(f"erro: {type(exc).__name__}")
        finally:
            # Excluir arquivo temporário
            if tmp_path:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass

        return result

    def _download(self, url: str) -> tuple:
        """Retorna (bytes|None, http_status, content_type)."""
        try:
            resp = self._session.get(
                url, timeout=_DOWNLOAD_TIMEOUT, stream=True, allow_redirects=True,
            )
            status = resp.status_code
            ct     = resp.headers.get("Content-Type", "")

            if status != 200:
                self._log.warning("Thumbnail HTTP %s: %s", status, _safe_url(url))
                return None, status, ct

            chunks, total = [], 0
            for chunk in resp.iter_content(chunk_size=65536):
                total += len(chunk)
                if total > _DOWNLOAD_LIMIT_B:
                    self._log.warning("Download interrompido: arquivo excede limite (%s)",
                                      _safe_url(url))
                    return None, status, ct
                chunks.append(chunk)

            return b"".join(chunks), status, ct

        except requests.exceptions.RequestException as exc:
            self._log.warning("Erro de download: %s | %s",
                              type(exc).__name__, _safe_url(url))
            return None, None, None

    @staticmethod
    def _detect_mime(data: bytes) -> str:
        if data[:2] == b"\xff\xd8":
            return "image/jpeg"
        if data[:8] == b"\x89PNG\r\n\x1a\n":
            return "image/png"
        if data[:6] in (b"GIF87a", b"GIF89a"):
            return "image/gif"
        if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
            return "image/webp"
        return "application/octet-stream"

    @staticmethod
    def _get_dimensions(data: bytes, mime: str) -> tuple:
        """Retorna (width, height) ou (None, None)."""
        # Pillow (preferencial)
        if _PILLOW:
            try:
                img = _PilImage.open(io.BytesIO(data))
                return img.size  # (w, h)
            except Exception:
                pass

        # Parsing manual como fallback
        try:
            if mime == "image/png" and len(data) >= 24:
                w = int.from_bytes(data[16:20], "big")
                h = int.from_bytes(data[20:24], "big")
                return w, h
            if mime == "image/gif" and len(data) >= 10:
                w = int.from_bytes(data[6:8],  "little")
                h = int.from_bytes(data[8:10], "little")
                return w, h
            if mime == "image/jpeg":
                i = 2
                while i < len(data) - 9:
                    if data[i] == 0xFF and data[i + 1] in (0xC0, 0xC1, 0xC2):
                        h = int.from_bytes(data[i + 5: i + 7], "big")
                        w = int.from_bytes(data[i + 7: i + 9], "big")
                        return w, h
                    i += 1
        except Exception:
            pass
        return None, None


# ── Categorização de métricas ─────────────────────────────────────────────────

def _cat_value(val) -> str:
    if val is None:
        return "no_data"
    try:
        if float(val) == 0:
            return "available_zero"
        return "available_with_value"
    except (TypeError, ValueError):
        if str(val).strip() in ("", "0"):
            return "available_zero"
        return "available_with_value"


def _extract_action(actions: list, action_type: str) -> Optional[str]:
    for a in (actions or []):
        if a.get("action_type") == action_type:
            return a.get("value")
    return None


def _extract_video_action(arr: list) -> Optional[str]:
    """Extrai value de arrays de vídeo (action_type = video_view)."""
    for item in (arr or []):
        if item.get("action_type") in ("video_view", "video_p100_watched"):
            return item.get("value")
    if arr:
        return arr[0].get("value")
    return None


def categorize_metrics(raw_groups: dict) -> dict:
    # Preservar None para distinguir "grupo não buscado" (not_tested) de
    # "grupo buscado mas campo ausente" (no_data).
    direct  = raw_groups.get("direct")    # None se chave ausente
    actions = raw_groups.get("actions")   # None se chave ausente

    # Se ambos grupos são None, toda métrica é not_tested
    if direct is None and actions is None:
        not_tested = "not_tested"
        return {k: not_tested for k in [
            "impressions", "reach", "frequency", "spend", "cpm",
            "inline_link_clicks", "outbound_clicks", "ctr",
            "cost_per_inline_link_click", "quality_ranking",
            "engagement_rate_ranking", "conversion_rate_ranking",
            "leads", "cpl", "conversas_iniciadas",
            "video_p25", "video_p50", "video_p75", "video_p95", "video_p100",
            "video_avg_time", "thruplay",
        ]}

    def _d(key: str) -> str:
        if direct is None:
            return "not_tested"
        val = direct.get(key)
        return _cat_value(val) if key in direct else "no_data"

    def _act(action_type: str, label: str) -> str:
        if actions is None:
            return "not_tested"
        acts = actions.get("actions") or []
        val  = _extract_action(acts, action_type)
        return _cat_value(val) if acts is not None else "no_data"

    def _vid(key: str) -> str:
        if actions is None:
            return "not_tested"
        arr = actions.get(key)
        if arr is None:
            return "no_data"
        val = _extract_video_action(arr)
        return _cat_value(val)

    def _cpa(action_type: str) -> str:
        if actions is None:
            return "not_tested"
        cpa = actions.get("cost_per_action_type") or []
        val = _extract_action(cpa, action_type)
        return _cat_value(val) if cpa is not None else "no_data"

    # Outbound clicks é um array em v25.0
    outbound_val = None
    if direct is not None:
        oc = direct.get("outbound_clicks")
        if isinstance(oc, list):
            outbound_val = sum(float(x.get("value", 0)) for x in oc) if oc else 0
        elif oc is not None:
            outbound_val = oc
    outbound_cat = _cat_value(outbound_val) if outbound_val is not None else \
                   ("no_data" if direct is not None else "not_tested")

    return {
        "impressions":               _d("impressions"),
        "reach":                     _d("reach"),
        "frequency":                 _d("frequency"),
        "spend":                     _d("spend"),
        "cpm":                       _d("cpm"),
        "inline_link_clicks":        _d("inline_link_clicks"),
        "outbound_clicks":           outbound_cat,
        "ctr":                       _d("ctr"),
        "cost_per_inline_link_click": _d("cost_per_inline_link_click"),
        "quality_ranking":           _d("quality_ranking"),
        "engagement_rate_ranking":   _d("engagement_rate_ranking"),
        "conversion_rate_ranking":   _d("conversion_rate_ranking"),
        "leads":                     _act("lead", "leads"),
        "cpl":                       _cpa("lead"),
        "conversas_iniciadas":       _act("onsite_conversion.messaging_conversation_started_7d",
                                         "conversas"),
        "video_p25":                 _vid("video_p25_watched_actions"),
        "video_p50":                 _vid("video_p50_watched_actions"),
        "video_p75":                 _vid("video_p75_watched_actions"),
        "video_p95":                 _vid("video_p95_watched_actions"),
        "video_p100":                _vid("video_p100_watched_actions"),
        "video_avg_time":            _vid("video_avg_time_watched_actions"),
        "thruplay":                  _vid("video_thruplay_watched_actions"),
        "breakdown_age_gender":      raw_groups.get("breakdown_age_gender", {}).get("status", "not_tested"),
        "breakdown_device":          raw_groups.get("breakdown_device", {}).get("status", "not_tested"),
        "breakdown_placement":       raw_groups.get("breakdown_placement", {}).get("status", "not_tested"),
    }


# ── Seleção de URL de capa ─────────────────────────────────────────────────────

def _pick_thumbnail_url(creative: dict) -> tuple:
    """Retorna (url, source_field) escolhendo a melhor origem de capa disponível."""
    for field in ("thumbnail_url", "image_url"):
        val = creative.get(field)
        if val and str(val).startswith("http"):
            return val, field
    return None, None


# ── Montagem do relatório ─────────────────────────────────────────────────────

def _field_status(creative: dict, key: str) -> dict:
    val = creative.get(key)
    if val is None:
        return {"status": "ausente", "value": None}
    return {"status": "disponivel", "value": val if not isinstance(val, dict) else "[objeto]"}


def build_ad_entry(ad: dict, creative: dict, creative_ext: dict,
                   thumbnail: dict, insights_raw: dict,
                   api_version_reported: str) -> dict:
    fmt, evidences = classify_creative({**creative, **creative_ext})
    metrics_cat    = categorize_metrics(insights_raw.get("_raw_groups", {}))

    campaign = ad.get("campaign") or {}
    adset    = ad.get("adset") or {}

    creative_fields = {
        k: _field_status(creative, k)
        for k in ("title", "body", "image_url", "thumbnail_url", "video_id",
                  "call_to_action_type", "object_url", "instagram_permalink_url",
                  "object_story_id", "effective_object_story_id", "image_hash")
    }
    creative_fields["object_story_spec"]  = _field_status(creative_ext, "object_story_spec")
    creative_fields["asset_feed_spec"]    = _field_status(creative_ext, "asset_feed_spec")

    return {
        "ad_id":          ad.get("id"),
        "ad_name":        ad.get("name"),
        "status":         ad.get("status"),
        "effective_status": ad.get("effective_status"),
        "created_time":   ad.get("created_time"),
        "updated_time":   ad.get("updated_time"),
        "campaign": {
            "id":        campaign.get("id") or ad.get("campaign_id"),
            "name":      campaign.get("name"),
            "objective": campaign.get("objective"),
        },
        "adset": {
            "id":   adset.get("id") or ad.get("adset_id"),
            "name": adset.get("name"),
        },
        "creative": {
            "creative_id":    creative.get("id"),
            "creative_name":  creative.get("name"),
            "format":         fmt,
            "format_evidence": evidences,
            "fields":         creative_fields,
        },
        "thumbnail_validation": thumbnail,
        "metrics": metrics_cat,
    }


def build_report(account_info: dict, api_version: str, api_version_reported: str,
                 ad_entries: list, request_count: int,
                 limitations: list, recommendations: list) -> dict:
    return {
        "poc_meta_v2": {
            "version":              "2.0.0-poc",
            "api_version_requested": api_version,
            "api_version_reported":  api_version_reported,
            "generated_at":         datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "total_requests":       request_count,
            "account": {
                "id":       account_info.get("id"),
                "name":     account_info.get("name"),
                "status":   account_info.get("account_status"),
                "currency": account_info.get("currency"),
                "timezone": account_info.get("timezone_name"),
            },
            "ads_audited":     len(ad_entries),
            "ads":             ad_entries,
            "limitations":     limitations,
            "recommendations": recommendations,
        }
    }


def save_report(report: dict, output_dir: str) -> str:
    os.makedirs(output_dir, exist_ok=True)
    fname = f"meta_audit_v2_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    path  = os.path.join(output_dir, fname)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    return path


def print_summary(report: dict, log_path: str) -> None:
    data = report["poc_meta_v2"]
    print("\n" + "=" * 65)
    print("  META ADS CREATIVES AUDIT – POC v2")
    print("=" * 65)
    print(f"  Conta       : {data['account']['name']}")
    print(f"  API Version : {data['api_version_requested']} (reportada: {data['api_version_reported']})")
    print(f"  Requisições : {data['total_requests']}")
    print(f"  Anúncios    : {data['ads_audited']}")
    print("-" * 65)
    for ad in data["ads"]:
        fmt    = ad["creative"]["format"]
        status = ad.get("effective_status", "?")
        thumb  = "✓" if ad["thumbnail_validation"].get("valid") else "✗"
        metrics_ok = sum(
            1 for v in ad["metrics"].values()
            if v == "available_with_value"
        )
        print(f"  [{thumb}] {ad['ad_id']} | {fmt:<10} | {status:<20} | métricas_ok={metrics_ok}")
    print("=" * 65)
    print(f"  Log: {log_path}\n")


# ── CLI e main ────────────────────────────────────────────────────────────────

def parse_args():
    import argparse
    p = argparse.ArgumentParser(description="Meta Ads Creatives Audit – POC v2")
    p.add_argument("--output-dir", default=os.path.join(os.path.dirname(__file__), "reports"))
    p.add_argument("--dry-run", action="store_true",
                   help="Valida token e conta sem recuperar anúncios")
    p.add_argument("--limit", type=int, default=5,
                   help="Número de anúncios alvo (padrão: 5)")
    p.add_argument("--skip-thumbnails", action="store_true",
                   help="Pula validação de capas")
    p.add_argument("--skip-metrics", action="store_true",
                   help="Pula busca de métricas")
    return p.parse_args()


def main() -> None:
    args  = parse_args()
    creds = load_credentials()

    log_dir  = os.path.join(os.path.dirname(__file__), "logs")
    logger   = _setup_logging(creds["token"], log_dir)
    log_path = logger.handlers[0].baseFilename if hasattr(logger.handlers[0], "baseFilename") \
               else os.path.join(log_dir, "audit.log")

    logger.info("=" * 65)
    logger.info("  Meta Ads Creatives Audit – POC v2.0.0")
    logger.info("  API: %s | Conta: %s", creds["api_version"], creds["account_id"])
    logger.info("=" * 65)

    client = MetaAPIClient(creds["token"], creds["account_id"],
                           creds["api_version"], logger)

    # 1. Verificar token
    try:
        client.verify_token()
    except Exception:
        logger.error("Token inválido – abortando.")
        sys.exit(2)

    # 2. Info da conta
    try:
        account_info = client.get_account_info()
    except Exception:
        logger.error("Falha ao obter informações da conta – abortando.")
        sys.exit(3)

    # API version reportada (heurística: mesma se não houver divergência)
    api_version_reported = creds["api_version"]

    if args.dry_run:
        logger.info("dry-run: encerrado após validação de credenciais.")
        print(f"\n[DRY-RUN OK] Conta: {account_info.get('name')} | "
              f"API: {creds['api_version']}\n")
        return

    # 3. Buscar pool de anúncios
    try:
        pool = client.fetch_ad_pool(limit=_MAX_ADS_POOL)
    except Exception:
        logger.error("Falha ao buscar anúncios – abortando.")
        sys.exit(4)

    if not pool:
        logger.warning("Nenhum anúncio encontrado na conta.")
        sys.exit(5)

    # 4. Selecionar 5 diversos
    selected = select_diverse_ads(pool, limit=args.limit)
    logger.info("Anúncios selecionados: %d", len(selected))

    thumb_validator = ThumbnailValidator(logger)
    ad_entries: list = []
    limitations: list = []

    for ad in selected:
        creatives = ad.get("adcreatives", {}).get("data", [])
        creative  = creatives[0] if creatives else {}
        cr_id     = creative.get("id", "")

        # 5. Campos estendidos do criativo
        creative_ext: dict = {}
        if cr_id:
            time.sleep(_RATE_PAUSE)
            creative_ext = client.fetch_creative_extended(cr_id)

        # 6. Validação da capa
        thumb_result: dict = {"valid": None, "issues": ["skipped"]}
        if not args.skip_thumbnails:
            thumb_url, thumb_field = _pick_thumbnail_url(creative)
            if thumb_url:
                thumb_result = thumb_validator.validate(thumb_url, ad.get("id", ""))
                thumb_result["source_field"] = thumb_field
            else:
                thumb_result = {"valid": False, "issues": ["url_nao_disponivel"]}
                limitations.append(f"ad_id={ad.get('id')}: thumbnail/image_url ausente")

        # 7. Métricas
        insights_raw: dict = {"_raw_groups": {}}
        if not args.skip_metrics and ad.get("id"):
            time.sleep(_RATE_PAUSE)
            insights_raw = client.fetch_ad_insights(ad["id"])

        entry = build_ad_entry(ad, creative, creative_ext,
                               thumb_result, insights_raw, api_version_reported)
        ad_entries.append(entry)
        logger.info("Processado: ad_id=%s formato=%s capa_válida=%s",
                    ad.get("id"), entry["creative"]["format"],
                    thumb_result.get("valid"))

    # 8. Recomendações
    recommendations = [
        "Usar token de sistema de longa duração para produção.",
        "Implementar cache de creative_id → formato para evitar re-classificações.",
        "Armazenar thumbnail_url no Supabase com TTL para evitar downloads repetidos.",
        "Testar breakdowns de age_gender somente em anúncios com ≥1000 impressões.",
        "Validar permissão 'ads_read' e 'read_insights' no token antes de cada run.",
    ]

    # 9. Relatório
    report    = build_report(account_info, creds["api_version"], api_version_reported,
                              ad_entries, client.request_count, limitations, recommendations)
    rpt_path  = save_report(report, args.output_dir)
    print_summary(report, log_path)
    logger.info("Relatório salvo: %s", rpt_path)
    logger.info("Requisições totais: %d", client.request_count)


if __name__ == "__main__":
    main()
