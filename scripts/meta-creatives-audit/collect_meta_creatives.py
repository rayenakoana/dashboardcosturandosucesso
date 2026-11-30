#!/usr/bin/env python3
"""
collect_meta_creatives.py – Coletor definitivo v3.1.0-poc
CS Dash | Fase 3.1 | Meta Ads Creatives Intelligence

Importa toda a lógica de auditoria de audit_meta_creatives.py (v2.2).
Responsabilidades exclusivas deste módulo:
  - ImageRecoveryPipeline: 3 estratégias em cascata com seleção por melhor resolução
  - StorageClient: upload com deduplicação por SHA-256 no bucket privado meta-ads-covers
  - SupabaseWriter: upsert nas 4 tabelas wpp via REST API com headers corretos
  - Orquestração: busca pool → classifica → baixa imagens → persiste
  - CLI com --dry-run, --discovery-days, --since, --until, --max-ads, --backfill, --resume

CORREÇÕES Fase 3.1:
  #1  ImageRecoveryPipeline compara resoluções; seleciona melhor candidato
  #2  thumbnail_url HD: params apenas no request Graph API; nunca na URL CDN retornada
  #3  Extrai TODOS os hashes: image_hash, asset_feed_spec.images, link_data, child_attachments
  #4  SHA-256 gerado mesmo sem meta_hash
  #5  Network security: DNS pre-validation, IP blocking, bytes limit durante streaming
  #6  _process_ad() chama fetch_ad_insights() explicitamente
  #7  _build_metrics_row() extrai .value numérico; preserva .status separado
  #8  Supabase REST: Content-Profile / Accept-Profile headers (não ?schema=wpp)
  #9  asset_id flow: persiste asset → recebe UUID real → persiste link
  #10 discovery_days passado para fetch_ad_pool(); --since/--until/--backfill/--resume

NÃO executa SQL diretamente. NÃO altera wpp.meta_ads_insights.
NÃO cria tabelas, buckets ou automações.
Aguardar revisão técnica antes de executar na VPS.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import ipaddress
import json
import logging
import os
import re
import socket
import sys
import time
import urllib.parse
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from typing import Any, Dict, List, Optional, Tuple

import requests
from PIL import Image
from safe_media import download as pinned_download, MAX_PIXELS

# ---------------------------------------------------------------------------
# Importa da auditoria v2.2 – não reescreve lógica já validada
# ---------------------------------------------------------------------------
from audit_meta_creatives import (
    MetaAPIClient,
    ThumbnailValidator,
    analyze_creative,
    categorize_metrics,
    classify_creative,
    select_diverse_ads,
    _DEFAULT_API_VERSION as _META_API_VERSION,
    _is_private_host,
    _check_media_url,
)

__version__ = "3.2.0-pilot"

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constantes
# ---------------------------------------------------------------------------
_STORAGE_BUCKET = "meta-ads-covers"
_SUPABASE_SCHEMA = "wpp"
_MAX_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MB
_SUPPORTED_MIME = {"image/jpeg", "image/png", "image/webp", "image/gif"}
_EXT_MAP = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
    "image/gif": "gif",
}
# Largura/altura mínima para considerar uma imagem "melhor" do que outra
_MIN_ACCEPTABLE_DIM = 64
_STREAM_CHUNK_SIZE = 65536  # 64 KB por chunk


# ---------------------------------------------------------------------------
# Utilitários
# ---------------------------------------------------------------------------

def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sanitize_url(url: str) -> str:
    """Remove query params (assinaturas temporárias) de uma URL."""
    parsed = urllib.parse.urlparse(url)
    return urllib.parse.urlunparse(parsed._replace(query="", fragment=""))


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _safe_numeric(value: Any) -> Optional[float]:
    """Converte para float; retorna None se não for possível."""
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------------------
# Network security helpers (SSRF prevention)
# ---------------------------------------------------------------------------

def _validate_resolved_ips(hostname: str) -> bool:
    """
    Resolve o hostname e valida que TODOS os IPs são públicos.
    Retorna True somente se pelo menos um IP foi resolvido e nenhum é privado.
    """
    try:
        results = socket.getaddrinfo(hostname, None)
    except socket.gaierror:
        return False  # fail-safe: DNS falhou → rejeita
    if not results:
        return False
    for _, _, _, _, sockaddr in results:
        ip_str = sockaddr[0]
        try:
            ip = ipaddress.ip_address(ip_str)
        except ValueError:
            return False
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_multicast
            or ip.is_reserved
            or ip.is_unspecified
        ):
            return False
    return True


def _safe_stream_download(session, url, max_bytes=_MAX_UPLOAD_BYTES, timeout=20):
    """Compatibilidade: transporte fixado ao IP; session não é utilizada."""
    data, _ = pinned_download(url, max_bytes=max_bytes, timeout=timeout)
    return data


# ---------------------------------------------------------------------------
# ImageRecoveryPipeline
# ---------------------------------------------------------------------------

@dataclass
class ImageResult:
    data: bytes
    mime_type: str
    width: int
    height: int
    source_field: str
    source_url_sanitized: str
    meta_width: Optional[int] = None
    meta_height: Optional[int] = None
    original_width: Optional[int] = None
    original_height: Optional[int] = None
    meta_hash: Optional[str] = None

    @property
    def pixel_area(self) -> int:
        return self.width * self.height


def _extract_all_hashes(creative: Dict[str, Any]) -> List[str]:
    """
    Extrai TODOS os image_hash de um criativo:
      - creative.image_hash
      - object_story_spec.link_data.image_hash
      - asset_feed_spec.images[].hash / image_hash
      - child_attachments[].image_hash
    Retorna lista deduplicada, mantendo ordem de preferência.
    """
    hashes: List[str] = []
    seen: set = set()

    def _add(h: Optional[str]) -> None:
        if h and h not in seen:
            seen.add(h)
            hashes.append(h)

    _add(creative.get("image_hash"))

    oss = creative.get("object_story_spec") or {}
    link_data = oss.get("link_data") or {}
    _add(link_data.get("image_hash"))

    # child_attachments (carousel)
    for att in link_data.get("child_attachments") or []:
        _add(att.get("image_hash"))

    # asset_feed_spec.images
    afs = creative.get("asset_feed_spec") or {}
    for img in afs.get("images") or []:
        _add(img.get("hash"))
        _add(img.get("image_hash"))

    return hashes


class ImageRecoveryPipeline:
    """
    Tenta recuperar a imagem do criativo em cascata com seleção do melhor candidato:
      A. creative.image_url direta
      B. GET /v25.0/{creative_id}?fields=thumbnail_url&thumbnail_width=1080&thumbnail_height=1080
         ao Graph API → baixa a URL retornada SEM modificar
      C. GET /act_xxx/adimages?hashes=[...] com TODOS os hashes extraídos

    Coleta TODOS os candidatos válidos e seleciona o de maior resolução.
    Rejeita 64×64 como capa quando candidato HD existe.
    """

    def __init__(self, api_client: MetaAPIClient, session: requests.Session):
        self._api = api_client
        self._session = session

    def recover_all(self, creative, ad_account_id, meta_hash=None):
        candidates = []
        if creative.get("image_url"):
            result = self._try_download(creative["image_url"], "image_url")
            if result:
                candidates.append(result)
        hashes = _extract_all_hashes(creative)
        if meta_hash and meta_hash not in hashes:
            hashes.append(meta_hash)
        cid = creative.get("id")
        if cid:
            result = self._try_thumbnail_hd(cid)
            if result:
                candidates.append(result)
        if not any(x.source_field == "thumbnail_url" for x in candidates) and creative.get("thumbnail_url"):
            result = self._try_download(creative["thumbnail_url"], "thumbnail_url")
            if result:
                candidates.append(result)
        if hashes:
            candidates.extend(self._try_adimages(ad_account_id, hashes))
        unique = {}
        for result in candidates:
            key = _sha256(result.data)
            if key not in unique or (result.meta_hash and not unique[key].meta_hash):
                unique[key] = result
        return list(unique.values())

    def recover(self, creative, ad_account_id, meta_hash=None):
        return self._select_best(self.recover_all(creative, ad_account_id, meta_hash))

    def _try_thumbnail_hd(self, creative_id: str) -> Optional[ImageResult]:
        """
        Chama o Graph API para obter thumbnail HD.
        thumbnail_width e thumbnail_height são parâmetros do request à API,
        não devem ser adicionados à URL CDN retornada.
        """
        try:
            resp = self._api._get(
                f"/{creative_id}",
                params={
                    "fields": "thumbnail_url,image_hash,asset_feed_spec",
                    "thumbnail_width": "1080",
                    "thumbnail_height": "1080",
                },
            )
            cdn_url = resp.get("thumbnail_url")
            if cdn_url:
                # Usa a URL CDN como foi retornada pela API — sem modificações
                return self._try_download(cdn_url, "thumbnail_url")
        except Exception as exc:
            logger.debug("Falha thumbnail HD creative_id=%s: %s", creative_id, type(exc).__name__)
        return None

    def _try_adimages(self, ad_account_id, hashes):
        candidates = []
        for start in range(0, len(hashes), 25):
            batch = hashes[start:start+25]
            try:
                resp = self._api._get(f"/{ad_account_id}/adimages", params={
                    "hashes": json.dumps(batch),
                    "fields": "hash,url,width,height,original_width,original_height",
                })
                for item in resp.get("data", []):
                    if item.get("hash") not in batch or not item.get("url"):
                        continue
                    result = self._try_download(item["url"], "adimages")
                    if result:
                        result.meta_hash = item["hash"]
                        result.meta_width = item.get("width")
                        result.meta_height = item.get("height")
                        result.original_width = item.get("original_width")
                        result.original_height = item.get("original_height")
                        candidates.append(result)
            except Exception as exc:
                logger.warning("Falha adimages: %s", type(exc).__name__)
        return candidates

    def _try_download(self, url, source_field):
        try:
            def budget():
                self._api._check_timeout()
                self._api.request_count += 1
            data, mime = pinned_download(url, max_bytes=_MAX_UPLOAD_BYTES, budget=budget)
            return self._parse_image(data, source_field, url, mime)
        except Exception as exc:
            logger.warning("Falha download %s: %s", source_field, type(exc).__name__)
            return None

    @staticmethod
    def _select_best(candidates: List[ImageResult]) -> Optional[ImageResult]:
        """
        Seleciona o candidato de maior pixel_area.
        Descarta 64×64 quando existe alternativa com dimensão > 64 em qualquer eixo.
        """
        if not candidates:
            return None
        if len(candidates) == 1:
            return candidates[0]

        valid = [c for c in candidates if c.width > _MIN_ACCEPTABLE_DIM or c.height > _MIN_ACCEPTABLE_DIM]
        pool = valid if valid else candidates
        return max(pool, key=lambda r: r.pixel_area)

    @staticmethod
    def _parse_image(data, source_field, url, header_mime=None):
        try:
            with Image.open(io.BytesIO(data)) as img:
                w, h = img.size
                mime = Image.MIME.get(img.format or "")
                if w*h > MAX_PIXELS or min(w,h) < 1 or mime not in _SUPPORTED_MIME:
                    return None
                if header_mime is not None and mime != header_mime:
                    return None
                img.verify()
            with Image.open(io.BytesIO(data)) as img:
                img.load()
            return ImageResult(data=data, mime_type=mime, width=w, height=h,
                               source_field=source_field, source_url_sanitized="")
        except Exception as exc:
            logger.debug("Imagem inválida: %s", type(exc).__name__)
            return None


# ---------------------------------------------------------------------------
# StorageClient
# ---------------------------------------------------------------------------

class StorageClient:
    """
    Faz upload para o bucket PRIVADO meta-ads-covers via Supabase Storage REST API.
    - Bucket é privado (public: false); URLs são geradas via signed URL temporário.
    - Deduplicação por content_hash_sha256 do arquivo baixado.
    - Path permanente: {ad_account_num}/{sha256}.{ext}
    - URL de acesso temporária: gerada via /storage/v1/object/sign/
    """

    def __init__(self, supabase_url: str, service_role_key: str):
        self._base = supabase_url.rstrip("/")
        self._headers = {
            "apikey": service_role_key,
            "Authorization": f"Bearer {service_role_key}",
        }

    def _storage_path(self, ad_account_id: str, sha256: str, ext: str) -> str:
        clean_account = ad_account_id.replace("act_", "")
        return f"{clean_account}/{sha256}.{ext}"

    def file_exists(self, path: str) -> bool:
        url = f"{self._base}/storage/v1/object/info/authenticated/{_STORAGE_BUCKET}/{path}"
        try:
            resp = requests.get(url, headers=self._headers, timeout=10)
            return resp.status_code == 200
        except Exception:
            return False

    def upload(
        self,
        ad_account_id: str,
        image: ImageResult,
        overwrite: bool = False,
    ) -> Tuple[str, str]:
        """
        Retorna (storage_path, permanent_path).
        storage_path é o path permanente no bucket (não expira).
        Para URL temporária de acesso, use generate_signed_url().
        Deduplicação por SHA-256 do conteúdo.
        """
        sha256 = _sha256(image.data)
        ext = _EXT_MAP.get(image.mime_type, "jpg")
        path = self._storage_path(ad_account_id, sha256, ext)

        if not overwrite and self.file_exists(path):
            logger.debug("Asset já existe no storage: %s", path)
            return path, path  # path permanente; signed URL gerada sob demanda

        url = f"{self._base}/storage/v1/object/{_STORAGE_BUCKET}/{path}"
        headers = {
            **self._headers,
            "Content-Type": image.mime_type,
            "x-upsert": "true",
        }
        resp = requests.post(url, headers=headers, data=image.data, timeout=30)
        resp.raise_for_status()
        return path, path

    def generate_signed_url(self, path: str, expires_in: int = 3600) -> Optional[str]:
        """
        Gera URL temporária de acesso para arquivo no bucket privado.
        expires_in: segundos de validade (padrão: 1 hora).
        """
        url = f"{self._base}/storage/v1/object/sign/{_STORAGE_BUCKET}/{path}"
        headers = {**self._headers, "Content-Type": "application/json"}
        try:
            resp = requests.post(
                url,
                headers=headers,
                json={"expiresIn": expires_in},
                timeout=10,
            )
            if resp.status_code == 200:
                data = resp.json()
                signed_path = data.get("signedURL") or data.get("signedUrl") or ""
                if signed_path:
                    return f"{self._base}{signed_path}" if signed_path.startswith("/") else signed_path
        except Exception as exc:
            logger.debug("Falha ao gerar signed URL para %s: %s", path, exc)
        return None


# ---------------------------------------------------------------------------
# SupabaseWriter
# ---------------------------------------------------------------------------

class SupabaseWriter:
    """
    Faz upsert nas 4 tabelas wpp via Supabase REST API (PostgREST).

    CORREÇÃO Fase 3.1:
    - Schema selecionado por Content-Profile (write) / Accept-Profile (read), NÃO ?schema=wpp
    - on_conflict explícito por chave única de cada tabela
    - return=representation para recuperar UUID real do asset inserido
    """

    def __init__(self, supabase_url: str, service_role_key: str):
        self._base = supabase_url.rstrip("/")
        self._base_headers = {
            "apikey": service_role_key,
            "Authorization": f"Bearer {service_role_key}",
            "Content-Type": "application/json",
            "Content-Profile": _SUPABASE_SCHEMA,  # schema para escritas
            "Accept-Profile": _SUPABASE_SCHEMA,   # schema para leituras/retorno
        }

    def _url(self, table: str) -> str:
        # Schema selecionado por headers, não por query param
        return f"{self._base}/rest/v1/{table}"

    def _upsert(
        self,
        table: str,
        payload: Dict[str, Any],
        on_conflict: str,
        return_representation: bool = False,
    ) -> Optional[Dict[str, Any]]:
        prefer = f"resolution=merge-duplicates"
        if return_representation:
            prefer += ",return=representation"
        else:
            prefer += ",return=minimal"

        headers = {**self._base_headers, "Prefer": prefer}
        params = {"on_conflict": on_conflict}

        resp = requests.post(
            self._url(table),
            headers=headers,
            params=params,
            json=payload,
            timeout=20,
        )
        if resp.status_code not in (200, 201, 204):
            raise RuntimeError(
                f"Upsert {table} HTTP {resp.status_code}: {resp.text[:200]}"
            )
        if return_representation and resp.status_code in (200, 201):
            data = resp.json()
            if isinstance(data, list) and data:
                return data[0]
            if isinstance(data, dict):
                return data
        return None

    def upsert_creative(self, row: Dict[str, Any]) -> None:
        self._upsert("meta_ads_creatives", row, on_conflict="ad_account_id,ad_id")

    def upsert_asset(self, row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Retorna a row persistida (com UUID real) para montar o link N:M."""
        return self._upsert(
            "meta_ads_creative_assets",
            row,
            on_conflict="ad_account_id,content_hash_sha256",
            return_representation=True,
        )

    def upsert_ad_asset_link(self, row: Dict[str, Any]) -> None:
        self._upsert("meta_ads_ad_assets", row, on_conflict="ad_id,asset_id,role")

    def upsert_metrics(self, row: Dict[str, Any]) -> None:
        self._upsert(
            "meta_ads_creative_metrics",
            row,
            on_conflict="ad_account_id,ad_id,period_since,period_until",
        )

    def upsert_collector_run(self, row: Dict[str, Any]) -> None:
        self._upsert(
            "meta_ads_collector_runs",
            row,
            on_conflict="run_id",
        )


# ---------------------------------------------------------------------------
# Montagem de payloads
# ---------------------------------------------------------------------------

def _build_creative_row(
    ad: Dict[str, Any],
    creative: Dict[str, Any],
    analysis: Dict[str, Any],
    ad_account_id: str,
    has_history: Optional[bool],
    sync_version: str,
) -> Dict[str, Any]:
    afs = creative.get("asset_feed_spec") or {}
    ad_formats = afs.get("ad_formats") or []
    return {
        "ad_account_id": ad_account_id,
        "ad_id": ad.get("id"),
        "campaign_id": ad.get("campaign_id"),
        "adset_id": ad.get("adset_id"),
        "creative_id": creative.get("id"),
        "ad_name": ad.get("name"),
        "campaign_name": ad.get("campaign", {}).get("name"),
        "campaign_objective": ad.get("campaign", {}).get("objective"),
        "adset_name": ad.get("adset", {}).get("name"),
        "ad_status": ad.get("status"),
        "effective_status": ad.get("effective_status"),
        "delivery_has_history": has_history,
        "delivery_note": "insights retornaram dados" if has_history else None,
        "media_format": analysis.get("media_format"),
        "format_configured": ad_formats[0] if ad_formats else None,
        "format_evidence": analysis.get("format_evidence", []),
        "format_analysis": analysis,
        "is_dynamic": analysis.get("is_dynamic", False),
        "text_variations": analysis.get("text_variations", 0),
        "image_assets_count": analysis.get("image_assets", 0),
        "video_assets_count": analysis.get("video_assets", 0),
        "has_carousel": analysis.get("has_carousel", False),
        "ad_formats": ad_formats,
        "asset_feed_spec": _sanitize_spec(afs) if afs else None,
        "object_story_spec": _sanitize_spec(creative.get("object_story_spec") or {}),
        "creative_name": creative.get("name"),
        "creative_source": "creative" if creative.get("id") else "none",
        "creative_title": (
            (creative.get("object_story_spec") or {})
            .get("link_data", {})
            .get("name")
        ),
        "creative_body": (
            (creative.get("object_story_spec") or {})
            .get("link_data", {})
            .get("message")
        ),
        "call_to_action_type": (
            (creative.get("object_story_spec") or {})
            .get("link_data", {})
            .get("call_to_action", {})
            .get("type")
        ),
        "object_url": None,
        "meta_created_time": creative.get("created_time"),
        "meta_updated_time": creative.get("updated_time"),
        "sync_version": sync_version,
        "synced_at": _now_iso(),
        "sync_status": "ok",
    }


def _sanitize_spec(spec):
    """Remove URLs e segredos recursivamente; não persiste assinaturas de CDN."""
    if isinstance(spec, dict):
        return {k: _sanitize_spec(v) for k, v in spec.items()
                if k.lower() not in {"image_url", "thumbnail_url", "picture", "url", "access_token", "token", "authorization"}}
    if isinstance(spec, list):
        return [_sanitize_spec(v) for v in spec]
    if isinstance(spec, str) and ("https://" in spec or "http://" in spec):
        return "[URL omitida]"
    return spec


def _build_asset_row(
    ad_account_id: str,
    creative_id: Optional[str],
    meta_hash: Optional[str],
    image: ImageResult,
    storage_path: str,
    asset_type: str,
) -> Dict[str, Any]:
    return {
        "ad_account_id": ad_account_id,
        "creative_id": creative_id,
        "meta_hash": meta_hash,
        "content_hash_sha256": _sha256(image.data),
        "source_field": image.source_field,
        "source_url_sanitized": image.source_url_sanitized,
        "meta_width": image.meta_width,
        "meta_height": image.meta_height,
        "original_width": image.original_width,
        "original_height": image.original_height,
        "downloaded_width": image.width,
        "downloaded_height": image.height,
        "mime_type": image.mime_type,
        "file_size_bytes": len(image.data),
        "storage_bucket": _STORAGE_BUCKET,
        "storage_path": storage_path,
        # URL temporária gerada sob demanda; não armazenada aqui
        "storage_public_url": None,
        "asset_type": asset_type,
        "validation_status": "valid",
        "download_attempts": 1,
        "last_download_at": _now_iso(),
    }


def _build_metrics_row(ad_account_id, ad_id, insights, sync_version):
    raw = insights.get("_raw_groups", {})
    direct = raw.get("direct") or {}
    actions = raw.get("actions") or {}
    since = direct.get("date_start") or actions.get("date_start")
    until = direct.get("date_stop") or actions.get("date_stop")
    metrics = categorize_metrics(raw)
    row = {"ad_account_id": ad_account_id, "ad_id": ad_id,
           "period_since": since, "period_until": until,
           "date_preset": None, "attribution_window": None,
           "raw_groups": _sanitize_spec({"groups": raw, "status": metrics,
                                          "requested_period": insights.get("_period"),
                                          "attribution": insights.get("_attribution")}),
           "synced_at": _now_iso()}
    for key in ("quality_ranking", "engagement_rate_ranking", "conversion_rate_ranking"):
        item = metrics.get(key, {})
        row[key] = item.get("value")
        row[key+"_status"] = item.get("status")
    for key in ("clicks", "cpc", "inline_link_clicks", "inline_link_click_ctr",
                "outbound_clicks", "outbound_clicks_ctr", "ctr", "cost_per_inline_link_click",
                "video_play_actions", "video_view_3s", "video_p25", "video_p50",
                "video_p75", "video_p95", "video_p100", "video_avg_time", "thruplay"):
        item = metrics.get(key, {})
        row[key] = _safe_numeric(item.get("value")) if item.get("status") in (
            "available_with_value", "available_zero") else None
    for key in ("breakdown_age_gender", "breakdown_device",
                "breakdown_placement", "breakdown_placement_pos"):
        row[key] = _sanitize_spec(metrics.get(key, {}))
    return row


# ---------------------------------------------------------------------------
# Orquestrador principal
# ---------------------------------------------------------------------------

class CreativesCollector:
    def __init__(
        self,
        api_client: MetaAPIClient,
        storage: Optional[StorageClient],
        writer: Optional[SupabaseWriter],
        dry_run: bool = False,
    ):
        self._api = api_client
        self._storage = storage
        self._writer = writer
        self._dry_run = dry_run
        self._http = requests.Session()
        self._http.headers.update({
            "User-Agent": f"cs-dash-collector/{__version__}",
        })
        self._pipeline = ImageRecoveryPipeline(api_client, self._http)
        self._stats: Dict[str, int] = {
            "ads_processed": 0,
            "ads_error": 0,
            "images_downloaded": 0,
            "images_uploaded": 0,
            "images_skipped": 0,
            "creatives_written": 0,
            "metrics_written": 0,
        }

    def run(self, ad_account_id, discovery_days=90, since=None, until=None,
            max_ads=None, backfill=False, resume_from=None):
        if not self._dry_run or backfill or resume_from:
            raise RuntimeError("Fase 3.2 piloto: somente leitura; backfill e gravação bloqueados")
        if bool(since) != bool(until):
            raise ValueError("Informe since e until juntos")
        if not 1 <= discovery_days <= 730:
            raise ValueError("discovery_days fora do limite")
        if not since:
            end = datetime.now(ZoneInfo("America/Sao_Paulo")).date() - timedelta(days=1)
            until, since = end.isoformat(), (end-timedelta(days=discovery_days-1)).isoformat()
        if date.fromisoformat(since) > date.fromisoformat(until):
            raise ValueError("Período invertido")
        limit = 5 if max_ads is None else max_ads
        if not 1 <= limit <= 5:
            raise ValueError("Piloto limitado a cinco anúncios")
        self._date_params = {"time_range": json.dumps({"since": since, "until": until})}
        pool = self._api.fetch_ad_pool(date_params=self._date_params)
        ads = select_diverse_ads(pool, limit=limit)
        self._stats["selected"] = len(ads)
        self._stats["period"] = {"since": since, "until": until}
        self._stats["ads"] = []
        for ad in ads:
            try:
                self._api._check_timeout()
                result = self._process_ad(ad, ad_account_id)
                self._stats["ads"].append(result)
                self._stats["ads_processed"] += 1
                if not result["metrics_period_confirmed"] or not result["cover_hd"]:
                    self._stats["ads_error"] += 1
            except Exception as exc:
                logger.error("Falha no anúncio %s: %s", ad.get("id"), type(exc).__name__)
                self._stats["ads_error"] += 1
        self._stats["status"] = ("complete" if len(ads) == limit and not self._stats["ads_error"] else "partial")
        self._stats["requests"] = self._api.request_count
        return self._stats

    def _process_ad(self, ad, ad_account_id):
        if not self._dry_run:
            raise RuntimeError("Escrita desabilitada nesta revisão")
        ad_id = ad.get("id")
        creative, source = self._api._extract_primary_creative(ad)
        if not ad_id or not creative.get("id"):
            raise ValueError("Anúncio ou criativo ausente")
        extended = self._api.fetch_creative_extended(creative["id"])
        creative = {**creative, **{k:v for k,v in extended.items() if v is not None}}
        analysis = analyze_creative(creative)
        insights = self._api.fetch_ad_insights(ad_id, date_params=self._date_params)
        raw = insights.get("_raw_groups") or {}
        impressions = _safe_numeric((raw.get("direct") or {}).get("impressions"))
        has_history = None if impressions is None else impressions > 0
        creative_row = _build_creative_row(ad, creative, analysis, ad_account_id, has_history, __version__)
        creative_row["creative_source"] = source
        metrics_row = _build_metrics_row(ad_account_id, ad_id, insights, __version__)
        assets = self._pipeline.recover_all(creative, ad_account_id)
        cover = self._pipeline._select_best(assets)
        self._stats["images_downloaded"] += len(assets)
        self._stats["images_skipped"] += len(assets)
        expected = json.loads(self._date_params["time_range"])
        period_confirmed = (metrics_row["period_since"] == expected["since"]
                            and metrics_row["period_until"] == expected["until"])
        return {
            "ad_id": ad_id, "creative_id": creative["id"],
            "effective_status": ad.get("effective_status"),
            "format": creative_row["media_format"], "format_evidence": creative_row["format_evidence"],
            "delivery_has_history": has_history,
            "metrics_period_confirmed": period_confirmed,
            "period_returned": [metrics_row["period_since"], metrics_row["period_until"]],
            "metrics": {k:v for k,v in categorize_metrics(raw).items() if not k.startswith("breakdown_")},
            "breakdown_records": {k:v.get("records") for k,v in categorize_metrics(raw).items() if k.startswith("breakdown_")},
            "assets": [{"source": a.source_field, "meta_hash": a.meta_hash, "sha256": _sha256(a.data),
                        "width": a.width, "height": a.height, "mime": a.mime_type,
                        "size": len(a.data)} for a in assets],
            "cover_hd": bool(cover and min(cover.width,cover.height) >= 300),
            "cover_sha256": _sha256(cover.data) if cover else None,
        }


def _infer_asset_type(analysis: Dict[str, Any]) -> str:
    fmt = analysis.get("media_format", "UNKNOWN")
    if fmt == "VIDEO":
        return "video_thumbnail"
    if fmt == "CAROUSEL":
        return "carousel_card"
    return "cover_image"


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description=f"CS Dash – Meta Ads Creatives Collector v{__version__}"
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="Não persiste dados nem faz upload. Apenas audita e loga.",
    )
    p.add_argument(
        "--discovery-days",
        type=int,
        default=90,
        metavar="N",
        help="Janela de busca de anúncios históricos via insights (padrão: 90).",
    )
    p.add_argument(
        "--since",
        default=None,
        metavar="YYYY-MM-DD",
        help="Filtra anúncios atualizados desde esta data.",
    )
    p.add_argument(
        "--until",
        default=None,
        metavar="YYYY-MM-DD",
        help="Filtra anúncios atualizados até esta data.",
    )
    p.add_argument(
        "--max-ads",
        type=int,
        default=None,
        metavar="N",
        help="Limita o pool de anúncios processados (útil para testes).",
    )
    p.add_argument(
        "--backfill",
        action="store_true",
        help="Prioriza IDs de wpp.meta_ads_insights ainda não coletados.",
    )
    p.add_argument(
        "--resume",
        default=None,
        metavar="AD_ID",
        help="Retoma processamento a partir do ad_id informado (checkpoint).",
    )
    p.add_argument(
        "--log-level",
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
    )
    return p


def main() -> None:
    args = _build_parser().parse_args()
    if not args.dry_run or args.backfill or args.resume:
        raise SystemExit("Fase 3.2 piloto: use --dry-run; gravação e backfill bloqueados")
    logging.basicConfig(
        level=getattr(logging, args.log_level),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    token = os.environ.get("META_ACCESS_TOKEN")
    account_id = os.environ.get("META_AD_ACCOUNT_ID")
    supabase_url = os.environ.get("SUPABASE_URL")
    service_key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY")

    missing = [
        k for k, v in {
            "META_ACCESS_TOKEN": token,
            "META_AD_ACCOUNT_ID": account_id,
        }.items() if not v
    ]
    if missing:
        logger.error("Variáveis ausentes: %s", missing)
        sys.exit(1)

    if not args.dry_run and (not supabase_url or not service_key):
        logger.error(
            "SUPABASE_URL e SUPABASE_SERVICE_ROLE_KEY são obrigatórias no modo normal."
        )
        sys.exit(1)

    api_version = os.environ.get("META_API_VERSION", _META_API_VERSION)
    api_client = MetaAPIClient(
        token=token,
        account_id=account_id,
        api_version=api_version,
        logger=logging.getLogger("meta_api"),
    )

    storage = None
    writer = None
    if not args.dry_run:
        storage = StorageClient(supabase_url, service_key)
        writer = SupabaseWriter(supabase_url, service_key)

    api_client.verify_token()
    api_client.get_account_info()
    collector = CreativesCollector(
        api_client=api_client,
        storage=storage,
        writer=writer,
        dry_run=args.dry_run,
    )

    stats = collector.run(
        ad_account_id=account_id,
        discovery_days=args.discovery_days,
        since=args.since,
        until=args.until,
        max_ads=args.max_ads,
        backfill=args.backfill,
        resume_from=args.resume,
    )
    print(json.dumps(stats, indent=2, ensure_ascii=False))
    if stats.get("status") != "complete":
        sys.exit(2)


if __name__ == "__main__":
    main()
