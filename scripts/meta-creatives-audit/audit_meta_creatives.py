#!/usr/bin/env python3
"""
audit_meta_creatives.py  –  v2.2.0-poc
=======================================
Meta Ads Creatives Audit – Costurando Sucesso

Versão: 2.2.0-poc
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
from typing import Any, Dict, List, Optional, Tuple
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
_REQUEST_TIMEOUT      = 30
_DOWNLOAD_TIMEOUT     = 20
_MAX_RETRIES          = 2
_RETRY_BACKOFF        = 2.0
_RATE_PAUSE           = 0.8
_MAX_PAGES            = 4
_MAX_ADS_POOL         = 50
_MIN_HISTORICAL_ADS   = 2
_ADS_LIMIT            = 5
_DOWNLOAD_LIMIT_B     = 20 * 1024 * 1024
_MIN_DIMENSION_PX     = 100
_VALID_MIMES          = {"image/jpeg", "image/png", "image/gif", "image/webp"}
_MAX_EXEC_SECONDS     = 300
_MAX_REQUESTS         = 300   # limite global de requisições
_MAX_REDIRECT_HOPS    = 3     # máximo de redirecionamentos por download

_FB_API_VERSION_HEADER = "facebook-api-version"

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

# Campos de criativo – passagem 2
_CREATIVE_FIELDS_EXTENDED = "object_story_spec,asset_feed_spec"

# Campos de insights – diretos (grupo 1)
_INSIGHTS_DIRECT = [
    "impressions", "reach", "frequency", "spend", "cpm",
    "clicks", "cpc",
    "inline_link_clicks", "inline_link_click_ctr",
    "outbound_clicks", "outbound_clicks_ctr",
    "ctr", "cost_per_inline_link_click",
    "quality_ranking", "engagement_rate_ranking", "conversion_rate_ranking",
]

# Campos de insights – baseados em ações/vídeo (grupo 2)
# video_view_3s_actions removido (campo rejeitado pela API); extraído de actions[action_type=video_view]
_INSIGHTS_ACTIONS = [
    "actions", "cost_per_action_type",
    "video_play_actions",
    "video_p25_watched_actions", "video_p50_watched_actions",
    "video_p75_watched_actions", "video_p95_watched_actions",
    "video_p100_watched_actions", "video_avg_time_watched_actions",
    "video_thruplay_watched_actions",
]

# Breakdowns testados
_BREAKDOWNS = [
    ("age_gender",    "age,gender"),
    ("device",        "impression_device"),
    ("placement",     "publisher_platform"),
    ("placement_pos", "publisher_platform,platform_position"),
]

# Campos de breakdown expandidos (tenta spend/cliques; fallback para básico)
_BREAKDOWN_FIELDS_EXPANDED = "impressions,reach,spend,inline_link_clicks"
_BREAKDOWN_FIELDS_BASIC    = "impressions,reach"

# ── Segurança: filtro de log ──────────────────────────────────────────────────

class _TokenFilter(logging.Filter):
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
    # Restringe permissões do arquivo de log
    try:
        os.chmod(fname, 0o600)
    except OSError:
        pass
    return logger


# ── Utilitários de sanitização ────────────────────────────────────────────────

def _safe_url(url: str) -> str:
    try:
        p = urlparse(url)
        if not p.scheme or not p.netloc:
            return "[url-invalid]"
        return f"{p.scheme}://{p.netloc}{p.path}"
    except Exception:
        return "[url-invalid]"


def _strip_url_params(url: str) -> str:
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
    err = body.get("error", {})
    return {
        "code":          err.get("code"),
        "type":          err.get("type"),
        "message":       err.get("message", "")[:200],
        "error_subcode": err.get("error_subcode"),
    }


def _classify_api_error(err_info: dict) -> str:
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
    """
    Retorna True se o hostname resolver para endereço privado/loopback/link_local.
    Falha segura: DNS resolution error → retorna True (bloqueia requisição).
    """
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
        return False
    except socket.gaierror:
        # Falha na resolução DNS → falha segura (bloquear)
        return True
    except Exception:
        return True


def _check_media_url(url: str) -> Optional[str]:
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


# ── Validação de data ─────────────────────────────────────────────────────────

def _validate_date_str(d: str) -> None:
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", d):
        raise ValueError(f"Data inválida: '{d}'. Formato esperado: YYYY-MM-DD")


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
    if since and until:
        _validate_date_str(since)
        _validate_date_str(until)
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
        self._session.trust_env = False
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
        if self.request_count >= _MAX_REQUESTS:
            raise RuntimeError(
                f"Limite de requisições atingido ({_MAX_REQUESTS})"
            )

    def _get(self, endpoint: str, params: Optional[dict] = None,
             timeout: int = _REQUEST_TIMEOUT) -> dict:
        self._check_timeout()
        url      = f"{self._base}/{endpoint.lstrip('/')}"
        safe_url = _safe_url(url)

        for attempt in range(1, _MAX_RETRIES + 2):
            self._check_timeout()
            try:
                self._log.info("GET %s (tentativa %d)", safe_url, attempt)
                self.request_count += 1

                resp = self._session.get(
                    url, params=params, timeout=timeout,
                    allow_redirects=False,
                )

                if resp.status_code in (301, 302, 303, 307, 308):
                    resp.close()
                    raise RuntimeError("Redirecionamento Graph API bloqueado")

                resp.raise_for_status()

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
                    "mensagem omitida por segurança", safe_url,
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
        """Campo 'business' removido: exige business_management (HTTP 400 code 100)."""
        self._log.info("Buscando informações da conta: %s", self.account_id)
        data = self._get(
            self.account_id,
            {"fields": "id,name,account_status,currency,timezone_name"},
        )
        self._log.info(
            "Conta: %s | status=%s | moeda=%s | tz=%s",
            data.get("name"), data.get("account_status"),
            data.get("currency"), data.get("timezone_name"),
        )
        return data

    # ── Busca de anúncios ──────────────────────────────────────────────────────

    def _fetch_ads_page(self, statuses: list, after: Optional[str] = None) -> dict:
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
        cr = ad.get("creative")
        if cr and isinstance(cr, dict) and cr.get("id"):
            return cr, "creative"
        adcr_list = ad.get("adcreatives", {}).get("data", [])
        if adcr_list and isinstance(adcr_list[0], dict):
            return adcr_list[0], "adcreatives"
        return {}, "none"

    def _fetch_historical_ad_ids_via_insights(self, limit: int = 50,
                                                date_params: Optional[dict] = None) -> List[str]:
        """
        Busca anúncios com entrega histórica via endpoint de insights da conta.
        Mais confiável que filtro por effective_status (HTTP 400 no v25.0).
        """
        date_params = date_params or {"date_preset": "last_90d"}
        self._log.info("Buscando anúncios históricos via insights")
        ids = []
        after = None
        for _ in range(_MAX_PAGES):
            try:
                self._check_timeout()
                time.sleep(_RATE_PAUSE)
                params = {"fields": "ad_id,ad_name,impressions,spend",
                          "level": "ad", "limit": min(limit, 100), **date_params}
                if after:
                    params["after"] = after
                data = self._get(f"{self.account_id}/insights", params)
                for item in data.get("data", []):
                    aid = item.get("ad_id")
                    try:
                        delivered = float(item.get("impressions", 0)) > 0 or float(item.get("spend", 0)) > 0
                    except (TypeError, ValueError):
                        delivered = False
                    if aid and delivered and aid not in ids:
                        ids.append(aid)
                    if len(ids) >= limit:
                        return ids
                paging = data.get("paging", {})
                next_after = (paging.get("cursors") or {}).get("after")
                if not paging.get("next") or not next_after or next_after == after:
                    break
                after = next_after
            except Exception as exc:
                self._log.warning("Falha ao buscar histórico via insights: %s", type(exc).__name__)
                break
        return ids

    def _fetch_ad_by_id(self, ad_id: str) -> Optional[dict]:
        """Busca um anúncio individualmente com todos os campos de criativo."""
        try:
            time.sleep(_RATE_PAUSE)
            fields = (
                f"id,name,status,effective_status,campaign_id,adset_id,"
                f"created_time,updated_time,"
                f"campaign{{id,name,objective}},"
                f"adset{{id,name}},"
                f"creative{{{_CREATIVE_FIELDS_BASIC}}},"
                f"adcreatives{{{_CREATIVE_FIELDS_BASIC}}}"
            )
            data = self._get(ad_id, {"fields": fields})
            return data
        except Exception as exc:
            self._log.warning("Falha ao buscar ad_id=%s: %s", ad_id, type(exc).__name__)
            return None

    def fetch_ad_pool(self, limit: int = _MAX_ADS_POOL,
                      date_params: Optional[dict] = None) -> dict:
        """
        Estratégia v2.2:
        1. Ativos: effective_status=["ACTIVE"] (funciona).
        2. Históricos: account/insights level=ad (confirmado na VPS).
        3. Fallback: effective_status=["PAUSED"] (single status – menos propenso a HTTP 400).
        Retorna {"active": [...], "historical": [...]}.
        """
        self._log.info("Buscando pool de anúncios (alvo: %d)...", limit)
        buckets: dict = {"active": [], "historical": []}

        # ── 1. Ativos ──────────────────────────────────────────────────────────
        after: Optional[str] = None
        for page in range(_MAX_PAGES):
            try:
                data = self._fetch_ads_page(["ACTIVE"], after)
            except Exception:
                self._log.warning("Falha ao buscar anúncios ativos – continuando.")
                break
            items = data.get("data", [])
            for item in items:
                item["_has_historical_delivery"] = None  # status ativo não comprova entrega
                item["_delivery_note"]           = "ativo"
            buckets["active"].extend(items)
            self._log.info("  Pág %d (active): +%d (total=%d)",
                           page + 1, len(items), len(buckets["active"]))
            paging = data.get("paging", {})
            after  = paging.get("cursors", {}).get("after")
            if not after or not paging.get("next") or len(buckets["active"]) >= limit // 2:
                break
            time.sleep(_RATE_PAUSE)

        active_ids = {ad["id"] for ad in buckets["active"]}

        # ── 2. Históricos via insights ─────────────────────────────────────────
        historical_ids = self._fetch_historical_ad_ids_via_insights(limit=limit // 2, date_params=date_params)
        for ad_id in historical_ids:
            if ad_id in active_ids:
                continue
            if len(buckets["historical"]) >= limit // 2:
                break
            ad = self._fetch_ad_by_id(ad_id)
            if ad:
                ad["_has_historical_delivery"] = True
                ad["_delivery_note"]           = "entrega_historica_confirmada_via_insights"
                buckets["historical"].append(ad)
                active_ids.add(ad_id)

        # ── 3. Fallback: pausados (single status) ─────────────────────────────
        if len(buckets["historical"]) < _MIN_HISTORICAL_ADS:
            self._log.info("Histórico insuficiente, tentando anúncios pausados...")
            for single_status in (["PAUSED"], ["CAMPAIGN_PAUSED"], ["ADSET_PAUSED"]):
                if len(buckets["historical"]) >= _MIN_HISTORICAL_ADS:
                    break
                try:
                    time.sleep(_RATE_PAUSE)
                    paused_data = self._fetch_ads_page(single_status)
                    for item in paused_data.get("data", []):
                        if item["id"] not in active_ids:
                            item["_has_historical_delivery"] = None
                            item["_delivery_note"]           = "pausado_entrega_nao_confirmada"
                            buckets["historical"].append(item)
                            active_ids.add(item["id"])
                        if len(buckets["historical"]) >= _MIN_HISTORICAL_ADS:
                            break
                except Exception as exc:
                    self._log.warning("Falha ao buscar %s: %s", single_status, type(exc).__name__)

        total = len(buckets["active"]) + len(buckets["historical"])
        self._log.info("Pool: %d ativos + %d históricos = %d total",
                       len(buckets["active"]), len(buckets["historical"]), total)
        return buckets

    # ── Criativo estendido ─────────────────────────────────────────────────────

    def fetch_creative_extended(self, creative_id: str) -> dict:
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
        Tenta grupo → em falha, tenta cada campo individualmente.
        Não repete campo que já falhou individualmente.
        """
        try:
            raw = self._fetch_insights_fields(ad_id, ",".join(fields), date_params)
            return raw or {}, {}
        except _InsightsFieldError:
            pass

        values:  dict = {}
        errors:  dict = {}
        for field in fields:
            time.sleep(_RATE_PAUSE * 0.5)
            try:
                raw = self._fetch_insights_fields(ad_id, field, date_params)
                if raw and field in raw:
                    values[field] = raw[field]
                for key in ("date_start", "date_stop"):
                    if raw and raw.get(key):
                        values[key] = raw[key]
            except _InsightsFieldError as exc:
                errors[field] = _classify_api_error(exc.err_info)
            except Exception:
                errors[field] = "temporary_error"
        return values, errors

    def _fetch_breakdown(self, ad_id: str, bd_val: str,
                         date_params: dict) -> dict:
        """Tenta campos expandidos; em falha usa campos básicos."""
        for fields in (_BREAKDOWN_FIELDS_EXPANDED, _BREAKDOWN_FIELDS_BASIC):
            try:
                bd_data = self._get(
                    f"{ad_id}/insights",
                    {"fields": fields, "breakdowns": bd_val,
                     **date_params, "level": "ad"},
                )
                items = bd_data.get("data", [])
                return {
                    "status":  "available_with_value" if items else "no_data",
                    "records": len(items),
                    "fields":  fields,
                    "data":    items[:50],  # limitar a 50 linhas por breakdown
                }
            except requests.exceptions.HTTPError as exc:
                body = {}
                try:
                    body = exc.response.json()
                except Exception:
                    pass
                cat = _classify_api_error(_sanitize_meta_error(body))
                if cat == "incompatible" and fields == _BREAKDOWN_FIELDS_EXPANDED:
                    continue  # tenta versão básica
                return {"status": cat, "records": 0, "data": []}
            except Exception:
                if fields == _BREAKDOWN_FIELDS_EXPANDED:
                    continue
                return {"status": "temporary_error", "records": 0, "data": []}
        return {"status": "incompatible", "records": 0, "data": []}

    def fetch_ad_insights(self, ad_id: str, date_params: Optional[dict] = None) -> dict:
        """Busca insights em grupos; sem video_view_3s_actions (rejeitado pela API v25.0)."""
        if date_params is None:
            date_params = {"date_preset": "lifetime"}
        results: dict = {
            "_raw_groups":  {},
            "_period":      date_params,
            "_attribution": {
                "status": "unknown",
                "note": "Configuração de atribuição não confirmada; não presumir janela.",
            },
        }

        # Grupo 1: campos diretos
        time.sleep(_RATE_PAUSE)
        vals, errs = self._fetch_fields_with_fallback(ad_id, _INSIGHTS_DIRECT, date_params)
        results["_raw_groups"]["direct"]        = vals
        results["_raw_groups"]["direct_errors"] = errs

        # Grupo 2: actions e vídeo
        time.sleep(_RATE_PAUSE)
        vals, errs = self._fetch_fields_with_fallback(ad_id, _INSIGHTS_ACTIONS, date_params)
        results["_raw_groups"]["actions"]        = vals
        results["_raw_groups"]["actions_errors"] = errs

        # Preservar tipos de ação originais para auditoria
        if vals and "actions" in vals:
            results["_raw_actions"] = vals["actions"]

        # Breakdowns com dados completos
        for bd_key, bd_val in _BREAKDOWNS:
            time.sleep(_RATE_PAUSE)
            results["_raw_groups"][f"breakdown_{bd_key}"] = self._fetch_breakdown(
                ad_id, bd_val, date_params
            )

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

    FLEXIBLE: somente quando ad_formats contém múltiplos tipos distintos.
    MIXED: somente quando asset_feed_spec.videos E asset_feed_spec.images presentes.
           video_id + image_url/hash = VIDEO (image pode ser thumbnail do vídeo).
    SHARE: investigado estruturalmente; nunca assumido como VIDEO.
    Múltiplas variações de texto (bodies) sozinhas não comprovam FLEXIBLE.
    """
    evidences: list = []

    obj_type   = (creative.get("object_type") or "").upper()
    video_id   = creative.get("video_id")
    image_url  = creative.get("image_url")
    image_hash = creative.get("image_hash")
    asset_spec = creative.get("asset_feed_spec")
    story_spec = creative.get("object_story_spec") or {}

    # Investigar object_story_spec
    video_data = None
    link_data  = {}
    if isinstance(story_spec, dict):
        video_data = story_spec.get("video_data")
        link_data  = story_spec.get("link_data") or {}

    child_attachments = link_data.get("child_attachments", []) if isinstance(link_data, dict) else []

    # CAROUSEL – child_attachments com mais de um item
    if len(child_attachments) > 1:
        evidences.append(f"child_attachments: {len(child_attachments)} itens")
        return "CAROUSEL", evidences

    # Investigar asset_feed_spec
    has_af_video   = False
    has_af_image   = False
    is_flexible    = False
    af_bodies_len  = 0
    af_images_len  = 0
    af_videos_len  = 0

    if isinstance(asset_spec, dict):
        af_videos  = asset_spec.get("videos",  []) or []
        af_images  = asset_spec.get("images",  []) or []
        af_bodies  = asset_spec.get("bodies",  []) or []
        af_formats = asset_spec.get("ad_formats", []) or []
        af_rules   = asset_spec.get("asset_customization_rules") or []

        has_af_video  = len(af_videos) > 0
        has_af_image  = len(af_images) > 0
        af_bodies_len = len(af_bodies)
        af_images_len = len(af_images)
        af_videos_len = len(af_videos)

        if af_bodies_len > 0:
            evidences.append(f"asset_feed_spec.bodies: {af_bodies_len} variações de texto (não comprova formato)")

        if has_af_video:
            evidences.append(f"asset_feed_spec.videos: {af_videos_len} itens")
        if has_af_image:
            evidences.append(f"asset_feed_spec.images: {af_images_len} itens")
        if af_rules:
            evidences.append("asset_feed_spec.asset_customization_rules: presente")

        # FLEXIBLE somente por ad_formats com múltiplos tipos distintos
        if isinstance(af_formats, list) and len(af_formats) >= 1:
            unique_formats = {str(f).upper() for f in af_formats}
            evidences.append(f"asset_feed_spec.ad_formats: {sorted(unique_formats)}")
            if len(unique_formats) > 1:
                is_flexible = True

    if is_flexible:
        return "FLEXIBLE", evidences

    # MIXED via asset_feed_spec: vídeos E imagens como ativos independentes
    if has_af_video and has_af_image:
        return "MIXED", evidences

    # Presença de vídeo (video_id OU video_data OU asset_feed_spec.videos)
    has_video = bool(video_id) or bool(video_data) or has_af_video

    if has_video:
        if video_id:
            evidences.append("video_id: presente")
        if video_data:
            evidences.append("object_story_spec.video_data: presente")
        if obj_type:
            evidences.append(f"object_type: {obj_type}")
        # Nota: image_url/image_hash com video_id = thumbnail, não ativo independente
        if (image_url or image_hash) and not has_af_image:
            evidences.append("image_url/hash presente (tratado como thumbnail do vídeo, não MIXED)")
        return "VIDEO", evidences

    # IMAGE – confirmado por image_url, image_hash ou asset_feed_spec.images
    has_image = bool(image_url or image_hash) or has_af_image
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

    if obj_type == "VIDEO":
        evidences.append(f"object_type: {obj_type}")
        return "VIDEO", evidences

    # SHARE e demais: insuficiente para classificar
    if obj_type:
        evidences.append(f"object_type: {obj_type} – evidência estrutural insuficiente")
    else:
        evidences.append("nenhum campo estrutural disponível")

    return "UNKNOWN", evidences


def analyze_creative(creative: dict) -> dict:
    """
    Retorna metadados ricos de formato, separando:
    - Formato principal de mídia
    - Configuração flexível/dinâmica
    - Variações de texto
    - Contagem de ativos de mídia
    """
    fmt, evidences = classify_creative(creative)
    asset_spec = creative.get("asset_feed_spec") or {}
    story_spec = creative.get("object_story_spec") or {}

    af_bodies   = (asset_spec.get("bodies",   []) or []) if isinstance(asset_spec, dict) else []
    af_images   = (asset_spec.get("images",   []) or []) if isinstance(asset_spec, dict) else []
    af_videos   = (asset_spec.get("videos",   []) or []) if isinstance(asset_spec, dict) else []
    af_formats  = (asset_spec.get("ad_formats", []) or []) if isinstance(asset_spec, dict) else []
    af_rules    = (asset_spec.get("asset_customization_rules") or []) if isinstance(asset_spec, dict) else []

    link_data   = story_spec.get("link_data", {}) if isinstance(story_spec, dict) else {}
    child_att   = link_data.get("child_attachments", []) if isinstance(link_data, dict) else []

    is_dynamic = bool(
        len(af_formats) > 1 or
        bool(af_rules) or
        len(af_images) > 1 or
        len(af_videos) > 1 or
        len(af_bodies) > 1
    )

    return {
        "media_format":    fmt,
        "is_dynamic":      is_dynamic,
        "text_variations": len(af_bodies),
        "image_assets":    len(af_images),
        "video_assets":    len(af_videos),
        "has_carousel":    len(child_att) > 1,
        "ad_formats":      [str(f) for f in af_formats],
        "format_evidence": evidences,
    }


# ── Seleção diversificada ─────────────────────────────────────────────────────

_FORMAT_PRIORITY = ["CAROUSEL", "FLEXIBLE", "MIXED", "VIDEO", "IMAGE", "UNKNOWN"]


def select_diverse_ads(pool: dict, limit: int = _ADS_LIMIT) -> list:
    active     = pool.get("active", [])
    historical = pool.get("historical", [])

    def classify_ad(ad: dict) -> str:
        cr, _ = _extract_creative_from_pool_ad(ad)
        fmt, _ = classify_creative(cr)
        return fmt

    min_hist     = min(_MIN_HISTORICAL_ADS, len(historical))
    slots_active = max(0, limit - min_hist)

    selected: list   = []
    seen_formats: set = set()

    for target_fmt in _FORMAT_PRIORITY:
        if len(selected) >= limit:
            break
        for ad in active:
            if len(selected) >= slots_active:
                break
            fmt = classify_ad(ad)
            if fmt == target_fmt and fmt not in seen_formats:
                selected.append(ad)
                seen_formats.add(fmt)
                break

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

    all_ads = active + historical
    for ad in all_ads:
        if len(selected) >= limit:
            break
        if ad not in selected:
            selected.append(ad)

    return selected[:limit]


def _extract_creative_from_pool_ad(ad: dict) -> Tuple[dict, str]:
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
    v2.2: redirecionamentos validados antes de seguir, sem allow_redirects=True.
    """

    def __init__(self, logger: logging.Logger) -> None:
        self._log     = logger
        self._session = requests.Session()
        self._session.headers.update({"User-Agent": "Mozilla/5.0 (compatible; audit-poc/2.2)"})

    def validate_with_fallback(self, creative: dict, ad_id: str) -> dict:
        """
        Tenta thumbnail_url primeiro; em 403/404/corrompida/baixa-resolução → tenta image_url.
        Registra tentativas e motivos de falha.
        """
        candidates = []
        for field in ("thumbnail_url", "image_url"):
            val = creative.get(field)
            if val and str(val).startswith("http"):
                candidates.append((val, field))

        if not candidates:
            return {"valid": False, "issues": ["url_nao_disponivel"], "source_field": None}

        result = None
        for url, field in candidates:
            self._log.info("Tentando capa campo=%s ad_id=%s", field, ad_id)
            r = self.validate(url, ad_id)
            r["source_field"] = field
            if r.get("valid"):
                return r
            self._log.info("Capa campo=%s falhou: %s", field, r.get("issues"))
            if result is None:
                result = r
            # Continuar para próximo candidato em casos recuperáveis
            issues_set = set(r.get("issues", []))
            http_status = r.get("http_status")
            recoverable = (
                http_status in (403, 404) or
                any("resolucao" in i or "mime" in i or "imagem_invalida" in i
                    for i in issues_set)
            )
            if recoverable:
                continue
            break

        return result or {"valid": False, "issues": ["sem_url_valida"]}

    def validate(self, url: str, ad_id: str) -> dict:
        result: dict = {
            "ad_id":               ad_id,
            "source_domain":       _extract_domain(url),
            "url_sanitized":       _strip_url_params(url),
            "source_field":        None,
            "http_status":         None,
            "content_type_header": None,
            "mime_detected":       None,
            "mime_valid":          None,
            "content_type_match":  None,
            "size_bytes":          None,
            "width":               None,
            "height":              None,
            "resolution_ok":       None,
            "valid":               False,
            "issues":              [],
        }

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

            if final_url and final_url != url:
                url_err_final = _check_media_url(final_url)
                if url_err_final:
                    result["issues"].append(f"redirect_inseguro: {url_err_final}")
                    return result

            with tempfile.NamedTemporaryFile(delete=False, suffix=".img",
                                             prefix="csdash_poc_") as tmp:
                tmp_path = tmp.name
                tmp.write(data)

            mime = self._detect_mime(data)
            result["mime_detected"] = mime

            # Validar correspondência Content-Type vs assinatura real
            if ct:
                ct_base = ct.split(";")[0].strip().lower()
                if ct_base and ct_base != "application/octet-stream":
                    result["content_type_match"] = (ct_base == mime)
                    if ct_base != mime:
                        result["issues"].append(
                            f"content_type_mismatch: header={ct_base} detected={mime}"
                        )

            if mime in _VALID_MIMES:
                result["mime_valid"] = True
            else:
                result["mime_valid"] = False
                result["issues"].append(f"mime_invalido: {mime}")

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

            # Válido se não houver issues fatais (content_type_mismatch é aviso)
            fatal_issues = [i for i in result["issues"]
                            if not i.startswith("content_type_mismatch")]
            result["valid"] = len(fatal_issues) == 0

        except Exception as exc:
            self._log.warning("Falha na validação de capa ad_id=%s: %s",
                              ad_id, type(exc).__name__)
            result["issues"].append(f"erro: {type(exc).__name__}")
        finally:
            if tmp_path:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass

        return result

    def _download(self, url: str) -> Tuple:
        """
        Download seguro sem allow_redirects=True.
        Valida cada URL antes de seguir redirecionamentos.
        Fecha todas as respostas HTTP.
        """
        current_url = url
        last_status = None
        last_ct     = None

        for hop in range(_MAX_REDIRECT_HOPS + 1):
            # Validar URL antes de cada requisição
            url_error = _check_media_url(current_url)
            if url_error:
                self._log.warning("URL insegura (hop %d): %s | %s",
                                  hop, url_error, _safe_url(current_url))
                return None, last_status, last_ct, current_url

            resp = None
            try:
                resp = self._session.get(
                    current_url, timeout=_DOWNLOAD_TIMEOUT,
                    stream=True, allow_redirects=False,
                )
                last_status = resp.status_code
                last_ct     = resp.headers.get("Content-Type", "")

                if resp.status_code in (301, 302, 303, 307, 308):
                    location = resp.headers.get("Location", "")
                    resp.close()
                    resp = None
                    if not location:
                        self._log.warning("Redirect sem Location: %s", _safe_url(url))
                        return None, last_status, last_ct, current_url
                    if hop >= _MAX_REDIRECT_HOPS:
                        self._log.warning("Muitos redirecionamentos: %s", _safe_url(url))
                        return None, last_status, last_ct, current_url
                    current_url = location
                    continue

                if resp.status_code != 200:
                    self._log.warning("Thumbnail HTTP %s: %s",
                                      resp.status_code, _safe_url(url))
                    resp.close()
                    return None, last_status, last_ct, current_url

                chunks, total = [], 0
                for chunk in resp.iter_content(chunk_size=65536):
                    total += len(chunk)
                    if total > _DOWNLOAD_LIMIT_B:
                        self._log.warning("Download interrompido: arquivo excede limite (%s)",
                                          _safe_url(url))
                        resp.close()
                        return None, last_status, last_ct, current_url
                    chunks.append(chunk)

                resp.close()
                return b"".join(chunks), last_status, last_ct, current_url

            except requests.exceptions.RequestException as exc:
                self._log.warning("Erro de download (hop %d): %s | %s",
                                  hop, type(exc).__name__, _safe_url(current_url))
                if resp is not None:
                    try:
                        resp.close()
                    except Exception:
                        pass
                return None, last_status, last_ct, current_url

        return None, last_status, last_ct, current_url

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
        Validação completa com Pillow (img.load() = descompressão total).
        Sem fallback por cabeçalho quando Pillow disponível.
        """
        if _PILLOW:
            try:
                img = _PilImage.open(io.BytesIO(data))
                img.load()
                return img.width, img.height, None
            except Exception as exc:
                return None, None, type(exc).__name__

        # Fallback apenas para PNG/GIF quando Pillow não instalado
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

_INDETERMINATE_VALUES = {"UNKNOWN", "N/A", "NONE", ""}


def _cat(value: Any, field_error: Optional[str] = None) -> dict:
    """Retorna {"status": str, "value": Any}. UNKNOWN → available_unknown."""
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
        if sv.upper() in _INDETERMINATE_VALUES:
            return {"status": "available_unknown", "value": sv}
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
    - UNKNOWN rankings → status "available_unknown" (não "available_with_value").
    - Erros temporários preservados, não convertidos em ausência de dados.
    - video_view_3s extraído de actions[action_type=video_view].
    - Breakdowns incluem dados completos (campo "data").
    """
    direct       = raw_groups.get("direct")
    actions      = raw_groups.get("actions")
    direct_errs  = raw_groups.get("direct_errors", {}) or {}
    actions_errs = raw_groups.get("actions_errors", {}) or {}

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

    def _vid_3s_from_actions() -> dict:
        """Views de 3s = actions[action_type=video_view]. Diferente de video_play_actions."""
        if actions is None:
            return {"status": "not_tested", "value": None}
        err = actions_errs.get("actions")
        if err:
            return {"status": err, "value": None}
        acts = actions.get("actions")
        if acts is None:
            return {"status": "no_data", "value": None}
        val = _extract_action(acts, "video_view")
        return _cat(val)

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

    def _outbound_ctr() -> dict:
        if direct is None:
            return {"status": "not_tested", "value": None}
        err = direct_errs.get("outbound_clicks_ctr")
        if err:
            return {"status": err, "value": None}
        value = direct.get("outbound_clicks_ctr")
        if isinstance(value, list):
            matches = [x.get("value") for x in value if isinstance(x, dict)
                       and x.get("action_type") == "outbound_click"]
            if len(matches) > 1:
                return {"status": "available_unknown", "value": None}
            value = matches[0] if matches else None
        if value is not None:
            try:
                import math
                if not math.isfinite(float(value)):
                    raise ValueError()
            except (TypeError, ValueError):
                return {"status": "available_unknown", "value": None}
        return _cat(value)

    def _bd(key: str) -> dict:
        bd = raw_groups.get(f"breakdown_{key}", {})
        return {
            "status":  bd.get("status", "not_tested"),
            "records": bd.get("records"),
            "data":    bd.get("data"),
        }

    return {
        # ── Alcance e entrega ──────────────────────────────────────────────────
        "impressions":               _d("impressions"),
        "reach":                     _d("reach"),
        "frequency":                 _d("frequency"),
        "spend":                     _d("spend"),
        "cpm":                       _d("cpm"),
        # ── Cliques ───────────────────────────────────────────────────────────
        "clicks":                    _d("clicks"),
        "cpc":                       _d("cpc"),
        "inline_link_clicks":        _d("inline_link_clicks"),
        "inline_link_click_ctr":     _d("inline_link_click_ctr"),
        "outbound_clicks":           _outbound(),
        "outbound_clicks_ctr":       _outbound_ctr(),
        "ctr":                       _d("ctr"),
        "cost_per_inline_link_click": _d("cost_per_inline_link_click"),
        # ── Rankings ──────────────────────────────────────────────────────────
        # UNKNOWN = sem dados suficientes → status available_unknown (não available_with_value)
        "quality_ranking":           _d("quality_ranking"),
        "engagement_rate_ranking":   _d("engagement_rate_ranking"),
        "conversion_rate_ranking":   _d("conversion_rate_ranking"),
        # ── Leads / conversas ─────────────────────────────────────────────────
        "leads":                     _act("lead"),
        "cpl":                       _cpa("lead"),
        "conversas_iniciadas":       _act("onsite_conversion.messaging_conversation_started_7d"),
        # ── Ações de conversão ────────────────────────────────────────────────
        "purchases":                 _act("omni_purchase"),
        "cost_per_purchase":         _cpa("omni_purchase"),
        # ── Vídeo ─────────────────────────────────────────────────────────────
        "video_play_actions":        _vid_play(),
        "video_view_3s":             _vid_3s_from_actions(),   # de actions[video_view]
        "video_p25":                 _vid("video_p25_watched_actions"),
        "video_p50":                 _vid("video_p50_watched_actions"),
        "video_p75":                 _vid("video_p75_watched_actions"),
        "video_p95":                 _vid("video_p95_watched_actions"),
        "video_p100":                _vid("video_p100_watched_actions"),
        "video_avg_time":            _vid("video_avg_time_watched_actions"),
        "thruplay":                  _vid("video_thruplay_watched_actions"),
        # ── Segmentações ──────────────────────────────────────────────────────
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
    if isinstance(val, str) and val.startswith("http"):
        return {"status": "disponivel", "value": _strip_url_params(val)}
    return {"status": "disponivel", "value": val if not isinstance(val, dict) else "[objeto]"}


def build_ad_entry(ad: dict, creative: dict, creative_source: str,
                   creative_ext: dict, thumbnail: dict,
                   insights_raw: dict) -> dict:
    merged_creative = {**creative, **creative_ext}
    fmt, evidences  = classify_creative(merged_creative)
    fmt_analysis    = analyze_creative(merged_creative)
    metrics_cat     = categorize_metrics(insights_raw.get("_raw_groups", {}))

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
        "ad_id":                   ad.get("id"),
        "ad_name":                 ad.get("name"),
        "status":                  ad.get("status"),
        "effective_status":        ad.get("effective_status"),
        "delivery_has_history":    ad.get("_has_historical_delivery"),
        "delivery_note":           ad.get("_delivery_note"),
        "created_time":            ad.get("created_time"),
        "updated_time":            ad.get("updated_time"),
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
            "format_analysis": fmt_analysis,
            "fields":          creative_fields,
        },
        "thumbnail_validation": thumbnail,
        "metrics":              metrics_cat,
        "insights_period":      insights_raw.get("_period", {}),
        "insights_attribution": insights_raw.get("_attribution", {}),
        "actions_raw":          insights_raw.get("_raw_actions"),
    }


def build_report(account_info: dict, api_version: str, api_version_reported: str,
                 ad_entries: list, request_count: int,
                 limitations: list, recommendations: list) -> dict:
    return {
        "poc_meta_v2": {
            "version":               "2.2.0-poc",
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
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return path


def print_summary(report: dict, log_path: str) -> None:
    data = report["poc_meta_v2"]
    print("\n" + "=" * 70)
    print("  META ADS CREATIVES AUDIT – POC v2.2")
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
        hist   = "H" if ad.get("delivery_has_history") else "P"
        metrics_ok = sum(
            1 for v in ad["metrics"].values()
            if isinstance(v, dict) and v.get("status") == "available_with_value"
        )
        print(f"  [{thumb}][{hist}] {ad['ad_id']} | {fmt:<10} | {status:<20} | métricas_ok={metrics_ok}")
    print("=" * 70)
    print(f"  Log: {log_path}\n")


# ── CLI e main ────────────────────────────────────────────────────────────────

def parse_args():
    import argparse
    p = argparse.ArgumentParser(description="Meta Ads Creatives Audit – POC v2.2")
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
    logger.info("  Meta Ads Creatives Audit – POC v2.2.0")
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
    ad_entries: list  = []
    limitations: list = []

    for ad in selected:
        creative, cr_source = _extract_creative_from_pool_ad(ad)
        cr_id = creative.get("id", "")

        creative_ext: dict = {}
        if cr_id:
            time.sleep(_RATE_PAUSE)
            creative_ext = client.fetch_creative_extended(cr_id)

        thumb_result: dict = {"valid": None, "issues": ["skipped"]}
        if not args.skip_thumbnails:
            merged_cr = {**creative, **creative_ext}
            thumb_result = thumb_validator.validate_with_fallback(merged_cr, ad.get("id", ""))
            if not thumb_result.get("valid"):
                issues = thumb_result.get("issues", [])
                limitations.append(f"ad_id={ad.get('id')}: capa inválida – {'; '.join(issues)}")

        insights_raw: dict = {"_raw_groups": {}, "_period": date_params}
        if not args.skip_metrics and ad.get("id"):
            time.sleep(_RATE_PAUSE)
            insights_raw = client.fetch_ad_insights(ad["id"], date_params)

        entry = build_ad_entry(ad, creative, cr_source, creative_ext,
                               thumb_result, insights_raw)
        ad_entries.append(entry)
        logger.info("Processado: ad_id=%s formato=%s capa=%s cr_source=%s hist=%s",
                    ad.get("id"), entry["creative"]["format"],
                    thumb_result.get("valid"), cr_source,
                    ad.get("_has_historical_delivery"))

    recommendations = [
        "Token de sistema de longa duração para produção.",
        "creative{} confirmado como campo primário mais confiável.",
        "Para SHARE sem video_id/image_url, ampliar investigação de object_story_spec.",
        "Métricas de ranking disponíveis apenas para campanhas recentes e ativas.",
        "Breakdowns de age,gender exigem volume mínimo de impressões.",
        "Período lifetime pode omitir dados de janelas curtas (ThruPlay 7d).",
        "video_view_3s extraído de actions[action_type=video_view] (campo direto rejeitado pela API).",
        "Histórico via insights limitado a 90 dias; ajustar date_preset para períodos maiores.",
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
