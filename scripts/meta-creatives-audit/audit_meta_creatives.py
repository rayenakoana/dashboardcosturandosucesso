#!/usr/bin/env python3
"""
audit_meta_creatives.py  –  v2.1.0-poc
=======================================
Meta Ads Creatives Audit – Costurando Sucesso

Versão: 2.1.0-poc
API   : v25.0 (padrão; configurável via META_API_VERSION)
"""

import io
import ipaddress
import json
import logging
import os
import re
import socket
import sys
import tempfile
import time
from datetime import datetime, timezone
from typing import Any, Dict, Optional, Tuple
from urllib.parse import urlparse, urlunparse

# ── Verificação de dependências ───────────────────────────────────────────────

def _check_deps() -> None:
    missing = [p for p in ("requests",) if not _importable(p)]
    if missing:
        print(f"[ERRO] Instale: pip install {' '.join(missing)}")
        sys.exit(1)

def _importable(pkg: str) -> bool:
    import importlib.util
    return importlib.util.find_spec(pkg) is not None

_check_deps()

import requests  # noqa: E402

try:
    from PIL import Image as _PilImage
    _PILLOW = True
except ImportError:
    _PILLOW = False

# ── Constantes ────────────────────────────────────────────────────────────────

_DEFAULT_API_VERSION  = "v25.0"
_API_HOST             = "https://graph.facebook.com"
_REQUEST_TIMEOUT      = 30          # segundos por requisição
_DOWNLOAD_TIMEOUT     = 20          # segundos para download de mídia
_MAX_RETRIES          = 2           # tentativas extra por requisição
_RETRY_BACKOFF        = 2.0         # segundos entre retries
_RATE_PAUSE           = 0.8         # pausa entre chamadas à API
_MAX_PAGES            = 4           # paginações máximas por endpoint
_MAX_ADS_POOL         = 50          # pool total de anúncios
_MIN_HISTORICAL_ADS   = 2           # mínimo de anúncios históricos na seleção
_ADS_LIMIT            = 5           # padrão de anúncios na auditoria
_DOWNLOAD_LIMIT_B     = 20 * 1024 * 1024  # 20 MB por imagem
_MIN_DIMENSION_PX     = 100         # dimensão mínima aceitável em px
_VALID_MIMES          = {"image/jpeg", "image/png", "image/gif", "image/webp"}
_MAX_EXEC_SECONDS     = 300         # 5 minutos de limite total

# Header correto para versão efetiva da API Meta
_FB_API_VERSION_HEADER = "facebook-api-version"

# Domínios autorizados para download de mídia Meta/Instagram
_AUTHORIZED_MEDIA_SUFFIXES = (
    "fbcdn.net",
    "fbsbx.com",
    "cdninstagram.com",
    "facebook.com",
    "fbai.facebook.com",
)

# Campos de criativo – passagem 1 (básica)
_CREATIVE_FIELDS_BASIC = (
    "id,name,object_type,status,title,body,"
    "image_url,thumbnail_url,video_id,"
    "call_to_action_type,object_url,instagram_permalink_url,"
    "object_story_id,effective_object_story_id,image_hash"
)

# Campos de criativo – passagem 2 (podem falhar por tipo)
_CREATIVE_FIELDS_EXTENDED = "object_story_spec,asset_feed_spec"

# Campos de insights – diretos (grupo 1)
_INSIGHTS_DIRECT = [
    "impressions", "reach", "frequency", "spend", "cpm",
    "inline_link_clicks", "inline_link_click_ctr",
    "outbound_clicks", "ctr", "cost_per_inline_link_click",
    "quality_ranking", "engagement_rate_ranking", "conversion_rate_ranking",
]

# Campos de insights – baseados em ações/vídeo (grupo 2)
_INSIGHTS_ACTIONS = [
    "actions", "cost_per_action_type",
    "video_play_actions",
    "video_p25_watched_actions", "video_p50_watched_actions",
    "video_p75_watched_actions", "video_p95_watched_actions",
    "video_p100_watched_actions", "video_avg_time_watched_actions",
    "video_thruplay_watched_actions",
]

# Campo de vídeo de 3 segundos (testado separadamente)
_INSIGHTS_VIDEO_3S = ["video_view_3s_actions"]

# Breakdowns testados
_BREAKDOWNS = [
    ("age_gender",    "age,gender"),
    ("device",        "impression_device"),
    ("placement",     "publisher_platform"),
    ("placement_pos", "publisher_platform,platform_position"),
]

# ── Segurança: filtro de log ──────────────────────────────────────────────────

class _TokenFilter(logging.Filter):
    """Remove token de acesso de qualquer mensagem de log."""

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


def _strip_url_params(url: str) -> str:
    """Remove query params e fragment de uma URL para inclusão no relatório."""
    try:
        p = urlparse(url)
        return urlunparse((p.scheme, p.netloc, p.path, "", "", ""))
    except Exception:
        return "[url-sanitizada]"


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


def _classify_api_error(err_info: dict) -> str:
    """Categoriza erro da API como incompatível, sem permissão ou temporário."""
    code = err_info.get("code", 0) or 0
    if code in (190, 10, 200, 274):
        return "permission_error"
    if code in (1, 2):
        return "temporary_error"
    return "incompatible"


# ── Validação de host de mídia ────────────────────────────────────────────────

def _is_authorized_media_host(hostname: str) -> bool:
    hostname = hostname.lower().lstrip(".")
    return any(
        hostname == s or hostname.endswith("." + s)
        for s in _AUTHORIZED_MEDIA_SUFFIXES
    )


def _is_private_host(hostname: str) -> bool:
    """Retorna True se o hostname resolver para um endereço privado/loopback."""
    try:
        ip = ipaddress.ip_address(hostname)
        return ip.is_private or ip.is_loopback or ip.is_link_local
    except ValueError:
        pass
    try:
        for info in socket.getaddrinfo(hostname, None, socket.AF_UNSPEC,
                                        socket.SOCK_STREAM):
            ip = ipaddress.ip_address(info[4][0])
            if ip.is_private or ip.is_loopback or ip.is_link_local:
                return True
    except Exception:
        pass
    return False


def _check_media_url(url: str) -> Optional[str]:
    """Verifica se a URL é segura para download. Retorna None se OK, mensagem de erro caso contrário."""
    parsed = urlparse(url)
    if parsed.scheme != "https":
        return f"scheme_invalido: {parsed.scheme}"
    hostname = parsed.hostname or ""
    if not hostname:
        return "hostname_vazio"
    if not _is_authorized_media_host(hostname):
        return f"host_nao_autorizado: {hostname}"
    if _is_private_host(hostname):
        return f"host_privado: {hostname}"
    return None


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


def _make_date_params(since: Optional[str], until: Optional[str]) -> dict:
    """Retorna parâmetros de período para insights: explícito ou lifetime."""
    if since and until:
        return {"time_range": json.dumps({"since": since, "until": until})}
    return {"date_preset": "lifetime"}


# ── Cliente Meta API ──────────────────────────────────────────────────────────

class MetaAPIClient:
    def __init__(self, token: str, account_id: str, api_version: str,
                 logger: logging.Logger,
                 exec_start: Optional[float] = None) -> None:
        self.account_id          = account_id
        self.api_version         = api_version
        self.api_version_reported: Optional[str] = None
        self._base               = f"{_API_HOST}/{api_version}"
        self._log                = logger
        self._exec_start         = exec_start or time.monotonic()
        self.request_count       = 0

        self._session = requests.Session()
        self._session.headers.update({
            "Authorization": f"Bearer {token}",
            "Accept":        "application/json",
        })

    def _check_timeout(self) -> None:
        elapsed = time.monotonic() - self._exec_start
        if elapsed > _MAX_EXEC_SECONDS:
            raise RuntimeError(
                f"Limite de tempo de execução atingido ({_MAX_EXEC_SECONDS}s)"
            )

    def _get(self, endpoint: str, params: Optional[dict] = None,
             timeout: int = _REQUEST_TIMEOUT) -> dict:
        self._check_timeout()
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

                # Registrar versão efetiva retornada (facebook-api-version, não x-fb-rev)
                fb_ver = resp.headers.get(_FB_API_VERSION_HEADER, "")
                if fb_ver and self.api_version_reported is None:
                    self.api_version_reported = fb_ver
                    self._log.info(
                        "Versão solicitada: %s | versão efetiva (%s): %s",
                        self.api_version, _FB_API_VERSION_HEADER, fb_ver
                    )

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
                    sanitized_err["code"], sanitized_err["type"],
                    sanitized_err["message"], safe_url,
                )
                raise

            except requests.exceptions.RequestException as exc:
                self._log.error("Erro de rede: %s | %s", type(exc).__name__, safe_url)
                if attempt <= _MAX_RETRIES:
                    time.sleep(_RETRY_BACKOFF * attempt)
                    continue
                raise

    # ── Token e conta ─────────────────────────────────────────────────────────

    def verify_token(self) -> dict:
        self._log.info("Verificando token...")
        data = self._get("me", {"fields": "id,name"})
        self._log.info("Token válido – usuário id=%s name=%s", data.get("id"), data.get("name"))
        return data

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

    # ── Busca de anúncios ──────────────────────────────────────────────────────

    def _fetch_ads_page(self, statuses: list, after: Optional[str] = None) -> dict:
        """
        Usa 'creative{...}' como expansão primária e mantém 'adcreatives{...}'
        como campo alternativo para validação de estrutura.
        """
        params: dict = {
            "fields": (
                f"id,name,status,effective_status,campaign_id,adset_id,"
                f"created_time,updated_time,"
                f"campaign{{id,name,objective}},"
                f"adset{{id,name}},"
                f"creative{{{_CREATIVE_FIELDS_BASIC}}},"
                f"adcreatives{{{_CREATIVE_FIELDS_BASIC}}}"
            ),
            "effective_status": json.dumps(statuses),
            "limit": 25,
        }
        if after:
            params["after"] = after
        return self._get(f"{self.account_id}/ads", params)

    def _extract_primary_creative(self, ad: dict) -> Tuple[dict, str]:
        """
        Retorna (creative_dict, source) onde source é 'creative' ou 'adcreatives'.
        'creative' (singular) tem prioridade sobre 'adcreatives' (array).
        """
        # Expansão primária: creative (objeto único)
        cr = ad.get("creative")
        if cr and isinstance(cr, dict) and cr.get("id"):
            return cr, "creative"
        # Fallback: adcreatives (array) – pegar o primeiro
        adcr_list = ad.get("adcreatives", {}).get("data", [])
        if adcr_list and isinstance(adcr_list[0], dict):
            return adcr_list[0], "adcreatives"
        return {}, "none"

    def fetch_ad_pool(self, limit: int = _MAX_ADS_POOL) -> dict:
        """
        Busca ativos e históricos separadamente; garante representação histórica.
        Retorna {"active": [...], "historical": [...]}.
        """
        self._log.info("Buscando pool de anúncios (alvo: %d)...", limit)
        buckets: dict = {"active": [], "historical": []}

        status_groups = [
            (["ACTIVE"], "active"),
            (["PAUSED", "ARCHIVED", "DELETED",
              "CAMPAIGN_PAUSED", "ADSET_PAUSED"], "historical"),
        ]

        for statuses, bucket in status_groups:
            after: Optional[str] = None
            bucket_limit = limit // 2
            for page in range(_MAX_PAGES):
                try:
                    data = self._fetch_ads_page(statuses, after)
                except Exception:
                    self._log.warning("Falha ao buscar anúncios (%s) – continuando.", bucket)
                    break
                items = data.get("data", [])
                buckets[bucket].extend(items)
                self._log.info("  Pág %d (%s): +%d (total=%d)",
                               page + 1, bucket, len(items), len(buckets[bucket]))
                paging = data.get("paging", {})
                after  = paging.get("cursors", {}).get("after")
                if not after or not paging.get("next") or len(buckets[bucket]) >= bucket_limit:
                    break
                time.sleep(_RATE_PAUSE)

        total = len(buckets["active"]) + len(buckets["historical"])
        self._log.info("Pool: %d ativos + %d históricos = %d total",
                       len(buckets["active"]), len(buckets["historical"]), total)
        return buckets

    # ── Criativo estendido ─────────────────────────────────────────────────────

    def fetch_creative_extended(self, creative_id: str) -> dict:
        """Busca object_story_spec e asset_feed_spec separadamente."""
        result: dict = {"object_story_spec": None, "asset_feed_spec": None}
        try:
            data = self._get(creative_id, {"fields": _CREATIVE_FIELDS_EXTENDED})
            result["object_story_spec"] = data.get("object_story_spec")
            result["asset_feed_spec"]   = data.get("asset_feed_spec")
            time.sleep(_RATE_PAUSE)
        except Exception as exc:
            self._log.warning("creative_extended %s: %s", creative_id, type(exc).__name__)
        return result

    # ── Insights ───────────────────────────────────────────────────────────────

    def _fetch_insights_fields(self, ad_id: str, fields: str,
                                date_params: dict) -> Optional[dict]:
        """Busca um grupo de campos de insights; retorna o primeiro item ou None."""
        try:
            data = self._get(
                f"{ad_id}/insights",
                {"fields": fields, **date_params, "level": "ad"},
            )
            items = data.get("data", [])
            return items[0] if items else {}
        except requests.exceptions.HTTPError as exc:
            body = {}
            try:
                body = exc.response.json()
            except Exception:
                pass
            raise _InsightsFieldError(_sanitize_meta_error(body)) from exc
        except Exception as exc:
            raise _InsightsFieldError({"type": type(exc).__name__}) from exc

    def _fetch_fields_with_fallback(self, ad_id: str, fields: list,
                                     date_params: dict) -> Tuple[dict, dict]:
        """
        Tenta buscar todos os campos de uma vez. Se falhar, tenta um por um.
        Retorna (valores_obtidos, erros_por_campo).
        """
        # Tentativa agrupada
        try:
            raw = self._fetch_insights_fields(ad_id, ",".join(fields), date_params)
            return raw or {}, {}
        except _InsightsFieldError:
            pass

        # Fallback campo a campo
        values:  dict = {}
        errors:  dict = {}
        for field in fields:
            time.sleep(_RATE_PAUSE * 0.5)
            try:
                raw = self._fetch_insights_fields(ad_id, field, date_params)
                if raw and field in raw:
                    values[field] = raw[field]
            except _InsightsFieldError as exc:
                errors[field] = _classify_api_error(exc.err_info)
            except Exception as exc:
                errors[field] = "temporary_error"
        return values, errors

    def fetch_ad_insights(self, ad_id: str, date_params: Optional[dict] = None) -> dict:
        """Busca insights em grupos, com fallback por campo; retorna grupos brutos."""
        if date_params is None:
            date_params = {"date_preset": "lifetime"}
        results: dict = {"_raw_groups": {}, "_period": date_params}

        # Grupo 1: campos diretos
        time.sleep(_RATE_PAUSE)
        vals, errs = self._fetch_fields_with_fallback(ad_id, _INSIGHTS_DIRECT, date_params)
        results["_raw_groups"]["direct"]       = vals
        results["_raw_groups"]["direct_errors"] = errs

        # Grupo 2: actions e vídeo
        time.sleep(_RATE_PAUSE)
        vals, errs = self._fetch_fields_with_fallback(ad_id, _INSIGHTS_ACTIONS, date_params)
        results["_raw_groups"]["actions"]       = vals
        results["_raw_groups"]["actions_errors"] = errs

        # Grupo 3: views de 3 segundos (campo opcional)
        time.sleep(_RATE_PAUSE)
        vals, errs = self._fetch_fields_with_fallback(ad_id, _INSIGHTS_VIDEO_3S, date_params)
        results["_raw_groups"]["video_3s"]       = vals
        results["_raw_groups"]["video_3s_errors"] = errs

        # Breakdowns
        for bd_key, bd_val in _BREAKDOWNS:
            time.sleep(_RATE_PAUSE)
            try:
                bd_data = self._get(
                    f"{ad_id}/insights",
                    {"fields": "impressions,reach",
                     "breakdowns": bd_val,
                     **date_params, "level": "ad"},
                )
                items = bd_data.get("data", [])
                results["_raw_groups"][f"breakdown_{bd_key}"] = {
                    "status":  "available_with_value" if items else "available_zero",
                    "records": len(items),
                }
            except requests.exceptions.HTTPError as exc:
                body = {}
                try:
                    body = exc.response.json()
                except Exception:
                    pass
                cat = _classify_api_error(_sanitize_meta_error(body))
                results["_raw_groups"][f"breakdown_{bd_key}"] = {"status": cat}
            except Exception:
                results["_raw_groups"][f"breakdown_{bd_key}"] = {"status": "temporary_error"}

        return results


class _InsightsFieldError(Exception):
    def __init__(self, err_info: dict) -> None:
        self.err_info = err_info
        super().__init__(str(err_info))


# ── Classificação de formato de criativo ──────────────────────────────────────

def classify_creative(creative: dict) -> Tuple[str, list]:
    """
    Retorna (formato, evidências[]).
    Classificação exclusivamente por campos estruturais – nunca pelo nome.
    Formatos: CAROUSEL, FLEXIBLE, MIXED, VIDEO, IMAGE, UNKNOWN.
    SHARE: investigado, nunca assumido como VIDEO.
    """
    evidences: list = []

    obj_type   = (creative.get("object_type") or "").upper()
    video_id   = creative.get("video_id")
    image_url  = creative.get("image_url")
    image_hash = creative.get("image_hash")
    asset_spec = creative.get("asset_feed_spec")
    story_spec = creative.get("object_story_spec") or {}

    has_video = bool(video_id)
    has_image = bool(image_url or image_hash)

    # MIXED – presença simultânea de vídeo e imagem
    if has_video and has_image:
        evidences.append(f"video_id: presente")
        evidences.append(f"image_url/hash: presente")
        return "MIXED", evidences

    # CAROUSEL – child_attachments com mais de um item
    link_data = story_spec.get("link_data", {})
    child     = link_data.get("child_attachments", [])
    if child and len(child) > 1:
        evidences.append(f"child_attachments: {len(child)} itens")
        return "CAROUSEL", evidences

    # FLEXIBLE – asset_feed_spec com múltiplos itens
    if isinstance(asset_spec, dict):
        images = asset_spec.get("images", [])
        bodies = asset_spec.get("bodies", [])
        if len(images) > 1 or len(bodies) > 1:
            evidences.append(f"asset_feed_spec: images={len(images)} bodies={len(bodies)}")
            return "FLEXIBLE", evidences

    # VIDEO – confirmado por video_id
    if has_video:
        evidences.append("video_id: presente")
        if obj_type:
            evidences.append(f"object_type: {obj_type}")
        return "VIDEO", evidences

    # IMAGE – confirmado por image_url ou image_hash
    if has_image:
        if image_url:
            evidences.append("image_url: presente")
        if image_hash:
            evidences.append(f"image_hash: {image_hash[:8]}...")
        if obj_type:
            evidences.append(f"object_type: {obj_type}")
        return "IMAGE", evidences

    # Fallback por object_type (apenas tipos sem ambiguidade)
    if obj_type == "PHOTO":
        evidences.append(f"object_type: {obj_type}")
        return "IMAGE", evidences

    # VIDEO declarado explicitamente, sem SHARE (que requer investigação)
    if obj_type == "VIDEO":
        evidences.append(f"object_type: {obj_type}")
        return "VIDEO", evidences

    # SHARE e demais: insuficiente para classificar
    if obj_type:
        evidences.append(f"object_type: {obj_type} – evidência estrutural insuficiente")
    else:
        evidences.append("nenhum campo estrutural disponível")

    return "UNKNOWN", evidences


# ── Seleção diversificada ─────────────────────────────────────────────────────

_FORMAT_PRIORITY = ["CAROUSEL", "FLEXIBLE", "MIXED", "VIDEO", "IMAGE", "UNKNOWN"]


def select_diverse_ads(pool: dict, limit: int = _ADS_LIMIT) -> list:
    """
    Seleciona até `limit` anúncios priorizando diversidade de formato e
    garantindo mínimo de anúncios históricos (_MIN_HISTORICAL_ADS).
    """
    active     = pool.get("active", [])
    historical = pool.get("historical", [])

    def classify_ad(ad: dict) -> str:
        cr, _ = _extract_creative_from_pool_ad(ad)
        fmt, _ = classify_creative(cr)
        return fmt

    # Garante mínimo de históricos
    min_hist = min(_MIN_HISTORICAL_ADS, len(historical))
    slots_active = max(0, limit - min_hist)

    # Classificação e seleção com diversidade de formato
    selected: list = []
    seen_formats: set = set()

    for target_fmt in _FORMAT_PRIORITY:
        if len(selected) >= limit:
            break
        # Ativos primeiro para esse formato
        for ad in active:
            if len(selected) >= slots_active:
                break
            fmt = classify_ad(ad)
            if fmt == target_fmt and fmt not in seen_formats:
                selected.append(ad)
                seen_formats.add(fmt)
                break

    # Preencher com históricos garantindo mínimo
    hist_added = 0
    for target_fmt in _FORMAT_PRIORITY:
        if hist_added >= min_hist and len(selected) >= limit:
            break
        for ad in historical:
            if ad in selected:
                continue
            fmt = classify_ad(ad)
            if fmt == target_fmt or hist_added < min_hist:
                selected.append(ad)
                hist_added += 1
                seen_formats.add(fmt)
                break

    # Preencher restante com qualquer anúncio
    all_ads = active + historical
    for ad in all_ads:
        if len(selected) >= limit:
            break
        if ad not in selected:
            selected.append(ad)

    return selected[:limit]


def _extract_creative_from_pool_ad(ad: dict) -> Tuple[dict, str]:
    """Extrai creative de um ad do pool usando 'creative' como primário."""
    cr = ad.get("creative")
    if cr and isinstance(cr, dict) and cr.get("id"):
        return cr, "creative"
    adcr_list = ad.get("adcreatives", {}).get("data", [])
    if adcr_list and isinstance(adcr_list[0], dict):
        return adcr_list[0], "adcreatives"
    return {}, "none"


# ── Validação de capas ────────────────────────────────────────────────────────

class ThumbnailValidator:
    """
    Baixa e valida capas via HTTPS, sem credenciais Meta.
    Verifica: HTTPS obrigatório, host autorizado, sem IPs privados,
    MIME por assinatura real, Pillow completo, dimensões, limpeza de temporários.
    """

    def __init__(self, logger: logging.Logger) -> None:
        self._log     = logger
        self._session = requests.Session()
        # SEM Authorization – capas são URLs públicas de CDN
        self._session.headers.update({"User-Agent": "Mozilla/5.0 (compatible; audit-poc/2.1)"})

    def validate_with_fallback(self, creative: dict, ad_id: str) -> dict:
        """
        Tenta thumbnail_url primeiro; se falhar ou resolução baixa, tenta image_url.
        """
        # Monta lista de candidatos: thumbnail_url → image_url
        candidates = []
        for field in ("thumbnail_url", "image_url"):
            val = creative.get(field)
            if val and str(val).startswith("http"):
                candidates.append((val, field))

        if not candidates:
            return {"valid": False, "issues": ["url_nao_disponivel"], "source_field": None}

        result = None
        for url, field in candidates:
            r = self.validate(url, ad_id)
            r["source_field"] = field
            if r.get("valid"):
                return r
            # Tentar próximo se resolução insuficiente ou MIME inválido
            if result is None:
                result = r
            failed_issues = set(r.get("issues", []))
            if any("resolucao" in i or "mime" in i for i in failed_issues):
                continue
            break

        return result or {"valid": False, "issues": ["sem_url_valida"]}

    def validate(self, url: str, ad_id: str) -> dict:
        result: dict = {
            "ad_id":               ad_id,
            "source_domain":       _extract_domain(url),
            "url_sanitized":       _strip_url_params(url),  # para o relatório
            "source_field":        None,
            "http_status":         None,
            "content_type_header": None,
            "mime_detected":       None,
            "mime_valid":          None,
            "size_bytes":          None,
            "width":               None,
            "height":              None,
            "resolution_ok":       None,
            "valid":               False,
            "issues":              [],
        }

        # 1. Validações de segurança antes do download
        url_error = _check_media_url(url)
        if url_error:
            result["issues"].append(url_error)
            return result

        tmp_path: Optional[str] = None
        try:
            data, status, ct, final_url = self._download(url)
            result["http_status"]          = status
            result["content_type_header"]  = ct

            if data is None:
                return result

            result["size_bytes"] = len(data)

            # Validar URL final após redirecionamentos
            if final_url and final_url != url:
                url_err_final = _check_media_url(final_url)
                if url_err_final:
                    result["issues"].append(f"redirect_inseguro: {url_err_final}")
                    return result

            # Salvar em arquivo temporário
            with tempfile.NamedTemporaryFile(delete=False, suffix=".img",
                                             prefix="csdash_poc_") as tmp:
                tmp_path = tmp.name
                tmp.write(data)

            # Detectar MIME por assinatura real (magic bytes)
            mime = self._detect_mime(data)
            result["mime_detected"] = mime
            if mime in _VALID_MIMES:
                result["mime_valid"] = True
            else:
                result["mime_valid"] = False
                result["issues"].append(f"mime_invalido: {mime}")

            # Validação completa com Pillow (dimensões + integridade)
            w, h, pil_error = self._get_dimensions_full(data)
            result["width"]  = w
            result["height"] = h

            if pil_error:
                result["issues"].append(f"imagem_invalida: {pil_error}")
            elif w and h:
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
            # Excluir arquivo temporário em qualquer caso
            if tmp_path:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass

        return result

    def _download(self, url: str) -> Tuple:
        """Retorna (bytes|None, http_status, content_type, final_url)."""
        try:
            resp = self._session.get(
                url, timeout=_DOWNLOAD_TIMEOUT, stream=True, allow_redirects=True,
            )
            final_url = resp.url
            status    = resp.status_code
            ct        = resp.headers.get("Content-Type", "")

            if status != 200:
                self._log.warning("Thumbnail HTTP %s: %s", status, _safe_url(url))
                return None, status, ct, final_url

            chunks, total = [], 0
            for chunk in resp.iter_content(chunk_size=65536):
                total += len(chunk)
                if total > _DOWNLOAD_LIMIT_B:
                    self._log.warning("Download interrompido: arquivo excede limite (%s)",
                                      _safe_url(url))
                    return None, status, ct, final_url
                chunks.append(chunk)

            return b"".join(chunks), status, ct, final_url

        except requests.exceptions.RequestException as exc:
            self._log.warning("Erro de download: %s | %s",
                              type(exc).__name__, _safe_url(url))
            return None, None, None, None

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
    def _get_dimensions_full(data: bytes) -> Tuple:
        """
        Retorna (width, height, error_msg|None).
        Usa Pillow com load() completo para validação de integridade.
        """
        if _PILLOW:
            try:
                img = _PilImage.open(io.BytesIO(data))
                img.load()  # Descompressão completa – detecta corrupção
                return img.width, img.height, None
            except Exception as exc:
                return None, None, type(exc).__name__

        # Fallback manual para PNG e GIF (formatos com headers fixos)
        try:
            if data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) >= 24:
                w = int.from_bytes(data[16:20], "big")
                h = int.from_bytes(data[20:24], "big")
                return w, h, None
            if data[:6] in (b"GIF87a", b"GIF89a") and len(data) >= 10:
                w = int.from_bytes(data[6:8],  "little")
                h = int.from_bytes(data[8:10], "little")
                return w, h, None
        except Exception:
            pass
        return None, None, "pillow_indisponivel"


# ── Categorização de métricas ─────────────────────────────────────────────────

def _cat(value: Any, field_error: Optional[str] = None) -> dict:
    """Retorna {"status": str, "value": Any} para uma métrica."""
    if field_error:
        return {"status": field_error, "value": None}
    if value is None:
        return {"status": "no_data", "value": None}
    try:
        fv = float(value)
        status = "available_with_value" if fv != 0 else "available_zero"
        return {"status": status, "value": str(value)}
    except (TypeError, ValueError):
        sv = str(value).strip()
        if not sv:
            return {"status": "available_zero", "value": ""}
        return {"status": "available_with_value", "value": sv}


def _extract_action(actions: list, action_type: str) -> Optional[str]:
    for a in (actions or []):
        if a.get("action_type") == action_type:
            return a.get("value")
    return None


def _extract_video_action_val(arr: list) -> Optional[str]:
    for item in (arr or []):
        if item.get("action_type") in ("video_view", "video_p100_watched"):
            return item.get("value")
    return arr[0].get("value") if arr else None


def categorize_metrics(raw_groups: dict) -> dict:
    """
    Retorna dict de metric_name -> {"status": str, "value": Optional[str]}.
    Preserva None em direct/actions para distinguir 'not_tested' de 'no_data'.
    """
    direct         = raw_groups.get("direct")       # None → chave ausente
    actions        = raw_groups.get("actions")
    video_3s_group = raw_groups.get("video_3s")
    direct_errs    = raw_groups.get("direct_errors", {}) or {}
    actions_errs   = raw_groups.get("actions_errors", {}) or {}

    def _d(key: str) -> dict:
        if direct is None:
            return {"status": "not_tested", "value": None}
        err = direct_errs.get(key)
        if err:
            return {"status": err, "value": None}
        val = direct.get(key)
        return _cat(val if key in direct else None)

    def _act(action_type: str) -> dict:
        if actions is None:
            return {"status": "not_tested", "value": None}
        err = actions_errs.get("actions")
        if err:
            return {"status": err, "value": None}
        acts = actions.get("actions")
        if acts is None:
            return {"status": "no_data", "value": None}
        val = _extract_action(acts, action_type)
        return _cat(val)

    def _cpa(action_type: str) -> dict:
        if actions is None:
            return {"status": "not_tested", "value": None}
        cpa = actions.get("cost_per_action_type")
        if cpa is None:
            return {"status": "no_data", "value": None}
        val = _extract_action(cpa, action_type)
        return _cat(val)

    def _vid(key: str) -> dict:
        if actions is None:
            return {"status": "not_tested", "value": None}
        err = actions_errs.get(key)
        if err:
            return {"status": err, "value": None}
        arr = actions.get(key)
        if arr is None:
            return {"status": "no_data", "value": None}
        val = _extract_video_action_val(arr)
        return _cat(val)

    def _vid_play() -> dict:
        if actions is None:
            return {"status": "not_tested", "value": None}
        err = actions_errs.get("video_play_actions")
        if err:
            return {"status": err, "value": None}
        arr = actions.get("video_play_actions")
        if arr is None:
            return {"status": "no_data", "value": None}
        val = _extract_video_action_val(arr)
        return _cat(val)

    def _vid_3s() -> dict:
        if video_3s_group is None:
            return {"status": "not_tested", "value": None}
        arr = video_3s_group.get("video_view_3s_actions")
        if arr is None:
            return {"status": "no_data", "value": None}
        val = _extract_video_action_val(arr)
        return _cat(val)

    # outbound_clicks pode ser array em v25.0
    def _outbound() -> dict:
        if direct is None:
            return {"status": "not_tested", "value": None}
        err = direct_errs.get("outbound_clicks")
        if err:
            return {"status": err, "value": None}
        oc = direct.get("outbound_clicks")
        if oc is None:
            return {"status": "no_data", "value": None}
        if isinstance(oc, list):
            total = sum(float(x.get("value", 0)) for x in oc)
            return _cat(total)
        return _cat(oc)

    def _bd(key: str) -> dict:
        bd = raw_groups.get(f"breakdown_{key}", {})
        return {"status": bd.get("status", "not_tested"),
                "records": bd.get("records")}

    return {
        "impressions":               _d("impressions"),
        "reach":                     _d("reach"),
        "frequency":                 _d("frequency"),
        "spend":                     _d("spend"),
        "cpm":                       _d("cpm"),
        "inline_link_clicks":        _d("inline_link_clicks"),
        "inline_link_click_ctr":     _d("inline_link_click_ctr"),
        "outbound_clicks":           _outbound(),
        "ctr":                       _d("ctr"),
        "cost_per_inline_link_click": _d("cost_per_inline_link_click"),
        "quality_ranking":           _d("quality_ranking"),
        "engagement_rate_ranking":   _d("engagement_rate_ranking"),
        "conversion_rate_ranking":   _d("conversion_rate_ranking"),
        "leads":                     _act("lead"),
        "cpl":                       _cpa("lead"),
        "conversas_iniciadas":       _act("onsite_conversion.messaging_conversation_started_7d"),
        "video_play_actions":        _vid_play(),
        "video_p25":                 _vid("video_p25_watched_actions"),
        "video_p50":                 _vid("video_p50_watched_actions"),
        "video_p75":                 _vid("video_p75_watched_actions"),
        "video_p95":                 _vid("video_p95_watched_actions"),
        "video_p100":                _vid("video_p100_watched_actions"),
        "video_avg_time":            _vid("video_avg_time_watched_actions"),
        "thruplay":                  _vid("video_thruplay_watched_actions"),
        "video_view_3s":             _vid_3s(),
        "breakdown_age_gender":      _bd("age_gender"),
        "breakdown_device":          _bd("device"),
        "breakdown_placement":       _bd("placement"),
        "breakdown_placement_pos":   _bd("placement_pos"),
    }


# ── Montagem do relatório ─────────────────────────────────────────────────────

def _field_entry(creative: dict, key: str) -> dict:
    val = creative.get(key)
    if val is None:
        return {"status": "ausente", "value": None}
    # Sanitizar URLs de assinatura antes de incluir no relatório
    if isinstance(val, str) and val.startswith("http"):
        return {"status": "disponivel", "value": _strip_url_params(val)}
    return {"status": "disponivel", "value": val if not isinstance(val, dict) else "[objeto]"}


def build_ad_entry(ad: dict, creative: dict, creative_source: str,
                   creative_ext: dict, thumbnail: dict,
                   insights_raw: dict) -> dict:
    fmt, evidences = classify_creative({**creative, **creative_ext})
    metrics_cat    = categorize_metrics(insights_raw.get("_raw_groups", {}))

    campaign = ad.get("campaign") or {}
    adset    = ad.get("adset") or {}

    creative_fields = {
        k: _field_entry(creative, k)
        for k in ("title", "body", "image_url", "thumbnail_url", "video_id",
                  "call_to_action_type", "object_url", "instagram_permalink_url",
                  "object_story_id", "effective_object_story_id", "image_hash")
    }
    creative_fields["object_story_spec"] = _field_entry(creative_ext, "object_story_spec")
    creative_fields["asset_feed_spec"]   = _field_entry(creative_ext, "asset_feed_spec")

    return {
        "ad_id":           ad.get("id"),
        "ad_name":         ad.get("name"),
        "status":          ad.get("status"),
        "effective_status": ad.get("effective_status"),
        "created_time":    ad.get("created_time"),
        "updated_time":    ad.get("updated_time"),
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
            "creative_id":     creative.get("id"),
            "creative_name":   creative.get("name"),
            "creative_source": creative_source,
            "format":          fmt,
            "format_evidence": evidences,
            "fields":          creative_fields,
        },
        "thumbnail_validation": thumbnail,
        "metrics":              metrics_cat,
        "insights_period":      insights_raw.get("_period", {}),
    }


def build_report(account_info: dict, api_version: str, api_version_reported: str,
                 ad_entries: list, request_count: int,
                 limitations: list, recommendations: list) -> dict:
    return {
        "poc_meta_v2": {
            "version":               "2.1.0-poc",
            "api_version_requested": api_version,
            "api_version_reported":  api_version_reported or "nao_detectado",
            "generated_at":          datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "total_requests":        request_count,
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
    print("\n" + "=" * 70)
    print("  META ADS CREATIVES AUDIT – POC v2.1")
    print("=" * 70)
    print(f"  Conta       : {data['account']['name']}")
    print(f"  API solicit.: {data['api_version_requested']}")
    print(f"  API efetiva : {data['api_version_reported']}")
    print(f"  Requisições : {data['total_requests']}")
    print(f"  Anúncios    : {data['ads_audited']}")
    print("-" * 70)
    for ad in data["ads"]:
        fmt    = ad["creative"]["format"]
        status = ad.get("effective_status", "?")
        thumb  = "✓" if ad["thumbnail_validation"].get("valid") else "✗"
        metrics_ok = sum(
            1 for v in ad["metrics"].values()
            if isinstance(v, dict) and v.get("status") == "available_with_value"
        )
        print(f"  [{thumb}] {ad['ad_id']} | {fmt:<10} | {status:<20} | métricas_ok={metrics_ok}")
    print("=" * 70)
    print(f"  Log: {log_path}\n")


# ── CLI e main ────────────────────────────────────────────────────────────────

def parse_args():
    import argparse
    p = argparse.ArgumentParser(description="Meta Ads Creatives Audit – POC v2.1")
    p.add_argument("--output-dir", default=os.path.join(os.path.dirname(__file__), "reports"))
    p.add_argument("--dry-run", action="store_true",
                   help="Valida token e conta sem recuperar anúncios")
    p.add_argument("--limit", type=int, default=_ADS_LIMIT,
                   help=f"Número de anúncios alvo (padrão: {_ADS_LIMIT})")
    p.add_argument("--skip-thumbnails", action="store_true",
                   help="Pula validação de capas")
    p.add_argument("--skip-metrics", action="store_true",
                   help="Pula busca de métricas")
    p.add_argument("--insights-since", default=None,
                   help="Início do período de insights (YYYY-MM-DD)")
    p.add_argument("--insights-until", default=None,
                   help="Fim do período de insights (YYYY-MM-DD)")
    return p.parse_args()


def main() -> None:
    args       = parse_args()
    creds      = load_credentials()
    exec_start = time.monotonic()

    log_dir  = os.path.join(os.path.dirname(__file__), "logs")
    logger   = _setup_logging(creds["token"], log_dir)
    log_path = logger.handlers[0].baseFilename if hasattr(logger.handlers[0], "baseFilename") \
               else os.path.join(log_dir, "audit.log")

    logger.info("=" * 70)
    logger.info("  Meta Ads Creatives Audit – POC v2.1.0")
    logger.info("  API: %s | Conta: %s", creds["api_version"], creds["account_id"])
    logger.info("=" * 70)

    date_params = _make_date_params(args.insights_since, args.insights_until)
    if args.insights_since:
        logger.info("Período insights: %s → %s", args.insights_since, args.insights_until)
    else:
        logger.info("Período insights: lifetime (sem filtro de data)")

    client = MetaAPIClient(
        creds["token"], creds["account_id"], creds["api_version"],
        logger, exec_start=exec_start,
    )

    try:
        client.verify_token()
    except Exception:
        logger.error("Token inválido – abortando.")
        sys.exit(2)

    try:
        account_info = client.get_account_info()
    except Exception:
        logger.error("Falha ao obter informações da conta – abortando.")
        sys.exit(3)

    if args.dry_run:
        logger.info("dry-run: encerrado após validação de credenciais.")
        print(f"\n[DRY-RUN OK] Conta: {account_info.get('name')} | "
              f"API solicit.: {creds['api_version']} | "
              f"API efetiva: {client.api_version_reported or 'nao_detectado'}\n")
        return

    try:
        pool = client.fetch_ad_pool(limit=_MAX_ADS_POOL)
    except Exception:
        logger.error("Falha ao buscar anúncios – abortando.")
        sys.exit(4)

    total_pool = len(pool.get("active", [])) + len(pool.get("historical", []))
    if total_pool == 0:
        logger.warning("Nenhum anúncio encontrado na conta.")
        sys.exit(5)

    selected = select_diverse_ads(pool, limit=args.limit)
    logger.info("Anúncios selecionados: %d (ativos+históricos)", len(selected))

    thumb_validator = ThumbnailValidator(logger)
    ad_entries: list = []
    limitations: list = []

    for ad in selected:
        creative, cr_source = _extract_creative_from_pool_ad(ad)
        cr_id = creative.get("id", "")

        creative_ext: dict = {}
        if cr_id:
            time.sleep(_RATE_PAUSE)
            creative_ext = client.fetch_creative_extended(cr_id)

        # Validação de capa com fallback thumbnail_url → image_url
        thumb_result: dict = {"valid": None, "issues": ["skipped"]}
        if not args.skip_thumbnails:
            merged_cr = {**creative, **creative_ext}
            thumb_result = thumb_validator.validate_with_fallback(merged_cr, ad.get("id", ""))
            if not thumb_result.get("valid"):
                issues = thumb_result.get("issues", [])
                limitations.append(f"ad_id={ad.get('id')}: capa inválida – {'; '.join(issues)}")

        # Métricas
        insights_raw: dict = {"_raw_groups": {}, "_period": date_params}
        if not args.skip_metrics and ad.get("id"):
            time.sleep(_RATE_PAUSE)
            insights_raw = client.fetch_ad_insights(ad["id"], date_params)

        entry = build_ad_entry(ad, creative, cr_source, creative_ext,
                               thumb_result, insights_raw)
        ad_entries.append(entry)
        logger.info("Processado: ad_id=%s formato=%s capa=%s cr_source=%s",
                    ad.get("id"), entry["creative"]["format"],
                    thumb_result.get("valid"), cr_source)

    recommendations = [
        "Token de sistema de longa duração para produção.",
        "Usar creative{} como campo primário – confirmado como mais confiável.",
        "Para SHARE sem video_id/image_url, ampliar investigação de object_story_spec.",
        "Métricas de ranking disponíveis apenas para campanhas recentes e ativas.",
        "Breakdowns de age,gender exigem volume mínimo de impressões.",
        "Período lifetime pode omitir dados de janelas curtas (ThruPlay 7d).",
    ]

    report   = build_report(account_info, creds["api_version"],
                             client.api_version_reported,
                             ad_entries, client.request_count,
                             limitations, recommendations)
    rpt_path = save_report(report, args.output_dir)
    print_summary(report, log_path)
    logger.info("Relatório salvo: %s", rpt_path)
    logger.info("Requisições totais: %d | Tempo: %.1fs",
                client.request_count, time.monotonic() - exec_start)


if __name__ == "__main__":
    main()
