#!/usr/bin/env python3
"""
collect_meta_creatives.py – Coletor definitivo v3.0.0-poc
CS Dash | Fase 3 | Meta Ads Creatives Intelligence

Importa toda a lógica de auditoria de audit_meta_creatives.py (v2.2).
Responsabilidades exclusivas deste módulo:
  - ImageRecoveryPipeline: 3 estratégias em cascata (image_url → thumbnail_url HD → adimages)
  - StorageClient: upload com deduplicação por meta_hash no bucket meta-ads-covers
  - SupabaseWriter: upsert nas 4 tabelas wpp via REST API
  - Orquestração: busca pool → classifica → baixa imagens → persiste
  - CLI com --dry-run, --discovery-days, --max-ads

NÃO executa SQL diretamente. NÃO altera wpp.meta_ads_insights.
NÃO cria tabelas, buckets ou automações.
Aguardar revisão técnica antes de executar na VPS.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import logging
import os
import re
import sys
import time
import urllib.parse
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import requests
from PIL import Image

# ---------------------------------------------------------------------------
# Importa da auditoria v2.2 – não reescreve lógica já validada
# ---------------------------------------------------------------------------
from audit_meta_creatives import (
    MetaAPIClient,
    ThumbnailValidator,
    analyze_creative,
    categorize_metrics,
    classify_creative,
    _DEFAULT_API_VERSION as _META_API_VERSION,
)

__version__ = "3.0.0-poc"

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
_THUMBNAIL_HD_PARAMS = "thumbnail_width=1080&thumbnail_height=1080"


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


class ImageRecoveryPipeline:
    """
    Tenta recuperar a imagem do criativo em cascata:
      1. image_url   – direta do criativo
      2. thumbnail_url?thumbnail_width=1080&thumbnail_height=1080 – HD via thumbnail
      3. GET /act_xxx/adimages?hashes=[meta_hash]  – lookup por hash
    """

    def __init__(self, api_client: MetaAPIClient, session: requests.Session):
        self._api = api_client
        self._session = session

    def recover(
        self,
        creative: Dict[str, Any],
        ad_account_id: str,
        meta_hash: Optional[str] = None,
    ) -> Optional[ImageResult]:
        # Estratégia 1: image_url direto
        image_url = creative.get("image_url") or (
            (creative.get("object_story_spec") or {})
            .get("link_data", {})
            .get("image_hash") and None  # não é URL
        )
        # Pega a URL correta
        image_url = creative.get("image_url")
        if image_url:
            result = self._try_download(image_url, "image_url")
            if result:
                return result

        # Estratégia 2: thumbnail_url HD
        thumb_url = creative.get("thumbnail_url")
        if thumb_url:
            # Adiciona parâmetros HD (substitui ou adiciona)
            parsed = urllib.parse.urlparse(thumb_url)
            qs = dict(urllib.parse.parse_qsl(parsed.query))
            qs["thumbnail_width"] = "1080"
            qs["thumbnail_height"] = "1080"
            hd_url = urllib.parse.urlunparse(
                parsed._replace(query=urllib.parse.urlencode(qs))
            )
            result = self._try_download(hd_url, "thumbnail_url")
            if result:
                return result

        # Estratégia 3: adimages por hash
        if meta_hash:
            result = self._try_adimages(ad_account_id, meta_hash)
            if result:
                return result

        return None

    def _try_download(self, url: str, source_field: str) -> Optional[ImageResult]:
        try:
            resp = self._session.get(url, timeout=15, stream=True)
            if resp.status_code != 200:
                return None
            data = resp.content
            if len(data) > _MAX_UPLOAD_BYTES:
                logger.warning("Imagem %s > 10MB, ignorando", source_field)
                return None
            return self._parse_image(data, source_field, url)
        except Exception as exc:
            logger.debug("Falha download %s: %s", source_field, exc)
            return None

    def _try_adimages(
        self, ad_account_id: str, meta_hash: str
    ) -> Optional[ImageResult]:
        try:
            resp = self._api._get(
                f"/{ad_account_id}/adimages",
                params={"hashes": json.dumps([meta_hash]),
                        "fields": "hash,url,width,height,original_width,original_height"},
            )
            images = resp.get("data", [])
            if not images:
                return None
            img_data = images[0]
            url = img_data.get("url")
            if not url:
                return None
            result = self._try_download(url, "adimages")
            if result:
                result.meta_width = img_data.get("width")
                result.meta_height = img_data.get("height")
                result.original_width = img_data.get("original_width")
                result.original_height = img_data.get("original_height")
            return result
        except Exception as exc:
            logger.debug("Falha adimages hash=%s: %s", meta_hash, exc)
            return None

    @staticmethod
    def _parse_image(
        data: bytes, source_field: str, url: str
    ) -> Optional[ImageResult]:
        try:
            buf = io.BytesIO(data)
            img = Image.open(buf)
            img.load()
            mime = Image.MIME.get(img.format or "", "image/jpeg")
            if mime not in _SUPPORTED_MIME:
                return None
            w, h = img.size
            return ImageResult(
                data=data,
                mime_type=mime,
                width=w,
                height=h,
                source_field=source_field,
                source_url_sanitized=_sanitize_url(url),
            )
        except Exception as exc:
            logger.debug("Pillow falhou (%s): %s", source_field, exc)
            return None


# ---------------------------------------------------------------------------
# StorageClient
# ---------------------------------------------------------------------------

class StorageClient:
    """
    Faz upload para o bucket meta-ads-covers via Supabase Storage REST API.
    Deduplicação: verifica existência pelo path antes de fazer upload.
    Path pattern: {ad_account_id}/{meta_hash}.{ext}
    """

    def __init__(self, supabase_url: str, service_role_key: str):
        self._base = supabase_url.rstrip("/")
        self._headers = {
            "apikey": service_role_key,
            "Authorization": f"Bearer {service_role_key}",
        }

    def _storage_path(self, ad_account_id: str, meta_hash: str, ext: str) -> str:
        clean_account = ad_account_id.replace("act_", "")
        return f"{clean_account}/{meta_hash}.{ext}"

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
        meta_hash: str,
        image: ImageResult,
        overwrite: bool = False,
    ) -> Tuple[str, str]:
        """
        Retorna (storage_path, public_url).
        Se já existe e não overwrite, retorna path/url sem fazer upload.
        """
        ext = _EXT_MAP.get(image.mime_type, "jpg")
        path = self._storage_path(ad_account_id, meta_hash, ext)

        if not overwrite and self.file_exists(path):
            logger.debug("Asset já existe no storage: %s", path)
            return path, self._public_url(path)

        url = f"{self._base}/storage/v1/object/{_STORAGE_BUCKET}/{path}"
        headers = {
            **self._headers,
            "Content-Type": image.mime_type,
            "x-upsert": "true",
        }
        resp = requests.post(url, headers=headers, data=image.data, timeout=30)
        resp.raise_for_status()
        return path, self._public_url(path)

    def _public_url(self, path: str) -> str:
        return f"{self._base}/storage/v1/object/authenticated/{_STORAGE_BUCKET}/{path}"


# ---------------------------------------------------------------------------
# SupabaseWriter
# ---------------------------------------------------------------------------

class SupabaseWriter:
    """
    Faz upsert nas 4 tabelas wpp via Supabase REST API (PostgREST).
    Usa Prefer: resolution=merge-duplicates para idempotência.
    """

    def __init__(self, supabase_url: str, service_role_key: str):
        self._base = supabase_url.rstrip("/")
        self._headers = {
            "apikey": service_role_key,
            "Authorization": f"Bearer {service_role_key}",
            "Content-Type": "application/json",
            "Prefer": "resolution=merge-duplicates,return=minimal",
        }

    def _url(self, table: str) -> str:
        return f"{self._base}/rest/v1/{table}?schema={_SUPABASE_SCHEMA}"

    def _upsert(self, table: str, payload: Dict[str, Any]) -> None:
        resp = requests.post(
            self._url(table),
            headers=self._headers,
            json=payload,
            timeout=20,
        )
        if resp.status_code not in (200, 201, 204):
            raise RuntimeError(
                f"Upsert {table} HTTP {resp.status_code}: {resp.text[:200]}"
            )

    def upsert_creative(self, row: Dict[str, Any]) -> None:
        self._upsert("meta_ads_creatives", row)

    def upsert_asset(self, row: Dict[str, Any]) -> None:
        self._upsert("meta_ads_creative_assets", row)

    def upsert_ad_asset_link(self, row: Dict[str, Any]) -> None:
        self._upsert("meta_ads_ad_assets", row)

    def upsert_metrics(self, row: Dict[str, Any]) -> None:
        self._upsert("meta_ads_creative_metrics", row)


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
        "media_format": analysis.get("format"),
        "format_configured": ad_formats[0] if ad_formats else None,
        "format_evidence": json.dumps(analysis.get("evidence", [])),
        "format_analysis": json.dumps(analysis),
        "is_dynamic": analysis.get("is_dynamic", False),
        "text_variations": analysis.get("text_variations", 0),
        "image_assets_count": analysis.get("image_assets_count", 0),
        "video_assets_count": analysis.get("video_assets_count", 0),
        "has_carousel": analysis.get("has_carousel", False),
        "ad_formats": json.dumps(ad_formats) if ad_formats else None,
        "asset_feed_spec": json.dumps(_sanitize_spec(afs)) if afs else None,
        "object_story_spec": json.dumps(
            _sanitize_spec(creative.get("object_story_spec") or {})
        ),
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
        "object_url": creative.get("object_url"),
        "meta_created_time": creative.get("created_time"),
        "meta_updated_time": creative.get("updated_time"),
        "sync_version": sync_version,
        "synced_at": _now_iso(),
        "sync_status": "ok",
    }


def _sanitize_spec(spec: Dict[str, Any]) -> Dict[str, Any]:
    """Remove campos com URLs assinadas que expiram."""
    _DROP_URL_KEYS = {"image_url", "thumbnail_url", "picture", "url"}
    return {k: v for k, v in spec.items() if k not in _DROP_URL_KEYS}


def _build_asset_row(
    ad_account_id: str,
    creative_id: Optional[str],
    meta_hash: str,
    image: ImageResult,
    storage_path: str,
    storage_url: str,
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
        "storage_public_url": storage_url,
        "asset_type": asset_type,
        "validation_status": "valid",
        "download_attempts": 1,
        "last_download_at": _now_iso(),
    }


def _build_metrics_row(
    ad_account_id: str,
    ad_id: str,
    raw_groups: Dict[str, Any],
    sync_version: str,
) -> Dict[str, Any]:
    metrics = categorize_metrics(raw_groups)
    return {
        "ad_account_id": ad_account_id,
        "ad_id": ad_id,
        "period_since": raw_groups.get("date_start"),
        "period_until": raw_groups.get("date_stop"),
        "date_preset": raw_groups.get("date_preset", "last_90d"),
        "quality_ranking": metrics.get("quality_ranking"),
        "quality_ranking_status": metrics.get("quality_ranking_status"),
        "engagement_rate_ranking": metrics.get("engagement_rate_ranking"),
        "engagement_rate_ranking_status": metrics.get("engagement_rate_ranking_status"),
        "conversion_rate_ranking": metrics.get("conversion_rate_ranking"),
        "conversion_rate_ranking_status": metrics.get("conversion_rate_ranking_status"),
        "clicks": metrics.get("clicks"),
        "cpc": metrics.get("cpc"),
        "inline_link_clicks": metrics.get("inline_link_clicks"),
        "inline_link_click_ctr": metrics.get("inline_link_click_ctr"),
        "outbound_clicks": metrics.get("outbound_clicks"),
        "outbound_clicks_ctr": metrics.get("outbound_clicks_ctr"),
        "ctr": metrics.get("ctr"),
        "cost_per_inline_link_click": metrics.get("cost_per_inline_link_click"),
        "video_play_actions": metrics.get("video_play_actions"),
        "video_view_3s": metrics.get("video_view_3s"),
        "video_p25": metrics.get("video_p25_watched_actions"),
        "video_p50": metrics.get("video_p50_watched_actions"),
        "video_p75": metrics.get("video_p75_watched_actions"),
        "video_p95": metrics.get("video_p95_watched_actions"),
        "video_p100": metrics.get("video_p100_watched_actions"),
        "video_avg_time": metrics.get("video_avg_time_watched_actions"),
        "thruplay": metrics.get("video_thruplay_watched_actions"),
        "breakdown_age_gender": json.dumps(raw_groups.get("age_gender", [])),
        "breakdown_device": json.dumps(raw_groups.get("device_platform", [])),
        "breakdown_placement": json.dumps(raw_groups.get("publisher_platform", [])),
        "breakdown_placement_pos": json.dumps(raw_groups.get("placement_position", [])),
        "raw_groups": json.dumps(raw_groups),
        "synced_at": _now_iso(),
    }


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

    def run(
        self,
        ad_account_id: str,
        discovery_days: int = 90,
        max_ads: Optional[int] = None,
    ) -> Dict[str, int]:
        logger.info(
            "Iniciando coleta v%s | conta=%s days=%d dry_run=%s",
            __version__, ad_account_id, discovery_days, self._dry_run,
        )

        pool = self._api.fetch_ad_pool()
        ads = pool.get("active", []) + pool.get("historical", [])
        if max_ads:
            ads = ads[:max_ads]
        logger.info("Pool: %d anúncios (ativos=%d históricos=%d)",
                    len(ads), len(pool.get("active", [])), len(pool.get("historical", [])))

        for ad in ads:
            try:
                self._process_ad(ad, ad_account_id)
                self._stats["ads_processed"] += 1
            except Exception as exc:
                logger.error("Erro processando ad_id=%s: %s", ad.get("id"), exc)
                self._stats["ads_error"] += 1

        logger.info("Coleta concluída: %s", self._stats)
        return self._stats

    def _process_ad(self, ad: Dict[str, Any], ad_account_id: str) -> None:
        ad_id = ad.get("id")
        creative = ad.get("creative") or {}
        analysis = analyze_creative(creative)
        raw_groups = ad.get("_raw_groups") or {}
        has_history = bool(raw_groups.get("impressions"))

        creative_row = _build_creative_row(
            ad, creative, analysis, ad_account_id, has_history, __version__
        )

        # Tenta recuperar imagem
        meta_hash = (
            creative.get("image_hash")
            or (creative.get("object_story_spec") or {})
            .get("link_data", {})
            .get("image_hash")
        )
        image_result = self._pipeline.recover(creative, ad_account_id, meta_hash)

        if image_result and meta_hash:
            self._stats["images_downloaded"] += 1
            storage_path, storage_url = "", ""

            if not self._dry_run and self._storage:
                try:
                    storage_path, storage_url = self._storage.upload(
                        ad_account_id, meta_hash, image_result
                    )
                    self._stats["images_uploaded"] += 1
                except Exception as exc:
                    logger.warning("Upload falhou ad_id=%s: %s", ad_id, exc)
                    creative_row["sync_status"] = "error"
                    creative_row["sync_error"] = str(exc)
            else:
                self._stats["images_skipped"] += 1

            asset_row = _build_asset_row(
                ad_account_id,
                creative.get("id"),
                meta_hash,
                image_result,
                storage_path,
                storage_url,
                asset_type=_infer_asset_type(analysis),
            )

            if not self._dry_run and self._writer:
                self._writer.upsert_asset(asset_row)
                # Busca o UUID do asset inserido para montar o link N:M
                # (simplificado: usa meta_hash como referência temporária)
                self._writer.upsert_ad_asset_link({
                    "ad_id": ad_id,
                    "ad_account_id": ad_account_id,
                    "role": _infer_asset_type(analysis),
                    "position": 0,
                    # asset_id resolvido via FK trigger ou post-process
                })
            else:
                logger.debug("[dry-run] asset: %s", asset_row.get("meta_hash"))

        # Persiste criativo
        if not self._dry_run and self._writer:
            self._writer.upsert_creative(creative_row)
            self._stats["creatives_written"] += 1
        else:
            logger.debug("[dry-run] creative: %s", creative_row.get("ad_id"))

        # Persiste métricas
        if raw_groups:
            metrics_row = _build_metrics_row(
                ad_account_id, ad_id, raw_groups, __version__
            )
            if not self._dry_run and self._writer:
                self._writer.upsert_metrics(metrics_row)
                self._stats["metrics_written"] += 1
            else:
                logger.debug("[dry-run] metrics: %s", ad_id)


def _infer_asset_type(analysis: Dict[str, Any]) -> str:
    fmt = analysis.get("format", "UNKNOWN")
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
        "--max-ads",
        type=int,
        default=None,
        metavar="N",
        help="Limita o pool de anúncios processados (útil para testes).",
    )
    p.add_argument(
        "--log-level",
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
    )
    return p


def main() -> None:
    args = _build_parser().parse_args()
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

    collector = CreativesCollector(
        api_client=api_client,
        storage=storage,
        writer=writer,
        dry_run=args.dry_run,
    )

    stats = collector.run(
        ad_account_id=account_id,
        discovery_days=args.discovery_days,
        max_ads=args.max_ads,
    )
    print(json.dumps(stats, indent=2))


if __name__ == "__main__":
    main()
