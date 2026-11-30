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
    _is_private_host,
    _check_media_url,
)

__version__ = "3.1.0-poc"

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


def _safe_stream_download(
    session: requests.Session,
    url: str,
    max_bytes: int = _MAX_UPLOAD_BYTES,
    timeout: int = 20,
) -> Optional[bytes]:
    """
    Faz download seguro com:
      - Validação de URL antes de conectar
      - allow_redirects=False (valida Location manualmente)
      - Limite de bytes DURANTE streaming (não após)
      - No máximo 3 redirects
    Retorna None se qualquer validação falhar.
    """
    _MAX_HOPS = 3
    current_url = url

    for hop in range(_MAX_HOPS + 1):
        parsed = urllib.parse.urlparse(current_url)
        if parsed.scheme != "https":
            logger.debug("URL não-HTTPS rejeitada: %s", current_url)
            return None

        hostname = parsed.hostname or ""
        if not hostname:
            return None

        # Valida todos os IPs resolvidos antes de conectar
        if not _validate_resolved_ips(hostname):
            logger.debug("Hostname bloqueado (IP privado/inválido): %s", hostname)
            return None

        try:
            resp = session.get(
                current_url,
                timeout=timeout,
                stream=True,
                allow_redirects=False,
            )
        except Exception as exc:
            logger.debug("Erro de conexão %s: %s", current_url, exc)
            return None

        if resp.status_code in (301, 302, 303, 307, 308):
            if hop >= _MAX_HOPS:
                logger.debug("Máximo de redirects atingido para %s", url)
                return None
            location = resp.headers.get("Location", "")
            if not location:
                return None
            # Nunca segue redirects com token (Supabase / Meta autenticado)
            if "access_token" in location or "token=" in location:
                logger.warning("Redirect com token bloqueado: %s", location)
                return None
            current_url = urllib.parse.urljoin(current_url, location)
            resp.close()
            continue

        if resp.status_code != 200:
            resp.close()
            return None

        # Lê bytes com limite durante streaming
        chunks: List[bytes] = []
        total = 0
        try:
            for chunk in resp.iter_content(chunk_size=_STREAM_CHUNK_SIZE):
                if chunk:
                    total += len(chunk)
                    if total > max_bytes:
                        logger.warning("Stream excedeu %d bytes, abortando", max_bytes)
                        resp.close()
                        return None
                    chunks.append(chunk)
        except Exception as exc:
            logger.debug("Erro durante streaming: %s", exc)
            resp.close()
            return None
        finally:
            resp.close()

        return b"".join(chunks)

    return None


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

    def recover(
        self,
        creative: Dict[str, Any],
        ad_account_id: str,
        meta_hash: Optional[str] = None,
    ) -> Optional[ImageResult]:
        candidates: List[ImageResult] = []

        # Estratégia A: image_url direto
        image_url = creative.get("image_url")
        if image_url:
            result = self._try_download(image_url, "image_url")
            if result:
                candidates.append(result)

        # Estratégia B: thumbnail HD via Graph API
        # Os params thumbnail_width/height são do request ao Graph API, NÃO da CDN.
        # A URL CDN retornada pela API não deve ser modificada.
        creative_id = creative.get("id")
        if creative_id:
            result = self._try_thumbnail_hd(creative_id)
            if result:
                candidates.append(result)
        elif creative.get("thumbnail_url"):
            # Fallback: thumbnail_url já disponível (sem chamar a API novamente)
            result = self._try_download(creative["thumbnail_url"], "thumbnail_url")
            if result:
                candidates.append(result)

        # Estratégia C: adimages com TODOS os hashes extraídos
        all_hashes = _extract_all_hashes(creative)
        # Adiciona meta_hash externo se não estiver na lista
        if meta_hash and meta_hash not in all_hashes:
            all_hashes.insert(0, meta_hash)

        if all_hashes:
            result = self._try_adimages(ad_account_id, all_hashes)
            if result:
                candidates.append(result)

        if not candidates:
            return None

        return self._select_best(candidates)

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
            logger.debug("Falha thumbnail HD creative_id=%s: %s", creative_id, exc)
        return None

    def _try_adimages(
        self, ad_account_id: str, hashes: List[str]
    ) -> Optional[ImageResult]:
        """Consulta adimages com todos os hashes; seleciona candidato de maior resolução."""
        try:
            resp = self._api._get(
                f"/{ad_account_id}/adimages",
                params={
                    "hashes": json.dumps(hashes),
                    "fields": "hash,url,width,height,original_width,original_height",
                },
            )
            images = resp.get("data", [])
            if not images:
                return None

            # Coleta todos os candidatos da resposta
            best: Optional[ImageResult] = None
            for img_data in images:
                url = img_data.get("url")
                if not url:
                    continue
                result = self._try_download(url, "adimages")
                if result:
                    result.meta_width = img_data.get("width")
                    result.meta_height = img_data.get("height")
                    result.original_width = img_data.get("original_width")
                    result.original_height = img_data.get("original_height")
                    if best is None or result.pixel_area > best.pixel_area:
                        best = result
            return best
        except Exception as exc:
            logger.debug("Falha adimages hashes=%s: %s", hashes[:2], exc)
            return None

    def _try_download(self, url: str, source_field: str) -> Optional[ImageResult]:
        """Download seguro com validação SSRF."""
        try:
            data = _safe_stream_download(self._session, url)
            if data is None:
                return None
            if len(data) > _MAX_UPLOAD_BYTES:
                logger.warning("Imagem %s > 10 MB, ignorando", source_field)
                return None
            return self._parse_image(data, source_field, url)
        except Exception as exc:
            logger.debug("Falha download %s: %s", source_field, exc)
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
    def _parse_image(
        data: bytes, source_field: str, url: str
    ) -> Optional[ImageResult]:
        try:
            buf = io.BytesIO(data)
            img = Image.open(buf)
            img.verify()          # detecta corrupção antes de decodificar
            buf.seek(0)
            img = Image.open(buf)
            img.load()            # decodifica completamente
            mime = Image.MIME.get(img.format or "", "image/jpeg")
            if mime not in _SUPPORTED_MIME:
                return None
            # Limita pixels antes de processar (evita decompression bomb)
            w, h = img.size
            if w * h > 89_478_485:  # ~89MP – limite Pillow padrão
                return None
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


def _build_metrics_row(
    ad_account_id: str,
    ad_id: str,
    raw_groups: Dict[str, Any],
    sync_version: str,
) -> Dict[str, Any]:
    """
    CORREÇÃO Fase 3.1:
    categorize_metrics() retorna dicts {"status": "...", "value": "73"}.
    Extrai o valor numérico (.value) para as colunas métricas.
    Preserva o .status em colunas _status separadas.
    """
    metrics = categorize_metrics(raw_groups)

    def _val(key: str) -> Optional[float]:
        """Extrai valor numérico de um resultado de categorize_metrics."""
        item = metrics.get(key)
        if item is None:
            return None
        if isinstance(item, dict):
            return _safe_numeric(item.get("value"))
        return _safe_numeric(item)

    def _status(key: str) -> Optional[str]:
        """Extrai status de um resultado de categorize_metrics."""
        item = metrics.get(key)
        if isinstance(item, dict):
            return item.get("status")
        return None

    # period_since e period_until devem ser explícitos (não nullable no UNIQUE)
    period_since = raw_groups.get("date_start")
    period_until = raw_groups.get("date_stop")

    return {
        "ad_account_id": ad_account_id,
        "ad_id": ad_id,
        "period_since": period_since,
        "period_until": period_until,
        "date_preset": raw_groups.get("date_preset", "last_90d"),
        "quality_ranking": _val("quality_ranking"),
        "quality_ranking_status": _status("quality_ranking") or metrics.get("quality_ranking_status"),
        "engagement_rate_ranking": _val("engagement_rate_ranking"),
        "engagement_rate_ranking_status": _status("engagement_rate_ranking") or metrics.get("engagement_rate_ranking_status"),
        "conversion_rate_ranking": _val("conversion_rate_ranking"),
        "conversion_rate_ranking_status": _status("conversion_rate_ranking") or metrics.get("conversion_rate_ranking_status"),
        "clicks": _val("clicks"),
        "cpc": _val("cpc"),
        "inline_link_clicks": _val("inline_link_clicks"),
        "inline_link_click_ctr": _val("inline_link_click_ctr"),
        "outbound_clicks": _val("outbound_clicks"),
        "outbound_clicks_ctr": _val("outbound_clicks_ctr"),
        "ctr": _val("ctr"),
        "cost_per_inline_link_click": _val("cost_per_inline_link_click"),
        "video_play_actions": _val("video_play_actions"),
        "video_view_3s": _val("video_view_3s"),
        "video_p25": _val("video_p25_watched_actions"),
        "video_p50": _val("video_p50_watched_actions"),
        "video_p75": _val("video_p75_watched_actions"),
        "video_p95": _val("video_p95_watched_actions"),
        "video_p100": _val("video_p100_watched_actions"),
        "video_avg_time": _val("video_avg_time_watched_actions"),
        "thruplay": _val("video_thruplay_watched_actions"),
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
        since: Optional[str] = None,
        until: Optional[str] = None,
        max_ads: Optional[int] = None,
        backfill: bool = False,
        resume_from: Optional[str] = None,
    ) -> Dict[str, int]:
        logger.info(
            "Iniciando coleta v%s | conta=%s days=%d dry_run=%s backfill=%s",
            __version__, ad_account_id, discovery_days, self._dry_run, backfill,
        )

        # CORREÇÃO Fase 3.1: discovery_days passado explicitamente para fetch_ad_pool
        pool = self._api.fetch_ad_pool(discovery_days=discovery_days)
        ads = pool.get("active", []) + pool.get("historical", [])

        # Filtro por data se fornecido
        if since or until:
            ads = self._filter_by_date(ads, since, until)

        # Backfill: prioriza IDs de wpp.meta_ads_insights não coletados
        if backfill:
            ads = self._prioritize_backfill(ads, ad_account_id)

        # Checkpoint/resume
        if resume_from:
            ads = self._skip_until(ads, resume_from)

        if max_ads:
            ads = ads[:max_ads]

        logger.info(
            "Pool: %d anúncios (ativos=%d históricos=%d)",
            len(ads), len(pool.get("active", [])), len(pool.get("historical", [])),
        )

        for ad in ads:
            try:
                self._process_ad(ad, ad_account_id)
                self._stats["ads_processed"] += 1
            except Exception as exc:
                logger.error("Erro processando ad_id=%s: %s", ad.get("id"), exc)
                self._stats["ads_error"] += 1

        logger.info("Coleta concluída: %s", self._stats)
        return self._stats

    def _filter_by_date(
        self,
        ads: List[Dict[str, Any]],
        since: Optional[str],
        until: Optional[str],
    ) -> List[Dict[str, Any]]:
        result = []
        for ad in ads:
            updated = ad.get("updated_time") or ""
            if since and updated < since:
                continue
            if until and updated > until:
                continue
            result.append(ad)
        return result

    def _prioritize_backfill(
        self,
        ads: List[Dict[str, Any]],
        ad_account_id: str,
    ) -> List[Dict[str, Any]]:
        """
        No modo backfill, adiciona IDs presentes em wpp.meta_ads_insights
        mas ausentes em wpp.meta_ads_creatives ao início da fila.
        Requer writer configurado (modo não dry-run).
        """
        if self._dry_run or not self._writer:
            logger.info("[backfill] Modo dry-run; skip priorização de IDs.")
            return ads

        try:
            known_ids = {ad.get("id") for ad in ads}
            # Consulta IDs do insights não ainda coletados
            resp = requests.get(
                self._writer._url("meta_ads_insights"),
                headers={**self._writer._base_headers, "Accept-Profile": _SUPABASE_SCHEMA},
                params={
                    "select": "ad_id",
                    "ad_account_id": f"eq.{self._writer._base.split('//')[1].split('.')[0]}",
                    "limit": "1000",
                },
                timeout=20,
            )
            if resp.status_code == 200:
                insight_ids = {row["ad_id"] for row in resp.json() if row.get("ad_id")}
                missing = insight_ids - known_ids
                if missing:
                    logger.info("[backfill] %d IDs do insights não coletados", len(missing))
                    # Cria stubs mínimos para os IDs ausentes
                    stubs = [{"id": aid, "creative": {}} for aid in missing]
                    return stubs + ads
        except Exception as exc:
            logger.warning("[backfill] Falha ao consultar insights: %s", exc)
        return ads

    def _skip_until(
        self, ads: List[Dict[str, Any]], resume_from: str
    ) -> List[Dict[str, Any]]:
        """Pula anúncios até encontrar resume_from (checkpoint)."""
        for i, ad in enumerate(ads):
            if ad.get("id") == resume_from:
                logger.info("[resume] Retomando a partir de ad_id=%s (posição %d)", resume_from, i)
                return ads[i:]
        logger.warning("[resume] ad_id=%s não encontrado; iniciando do começo", resume_from)
        return ads

    def _process_ad(self, ad: Dict[str, Any], ad_account_id: str) -> None:
        ad_id = ad.get("id")
        creative = ad.get("creative") or {}
        analysis = analyze_creative(creative)

        # CORREÇÃO Fase 3.1: busca insights explicitamente (não lê de _raw_groups do pool)
        raw_groups: Dict[str, Any] = {}
        try:
            if ad_id:
                insights = self._api.fetch_ad_insights(ad_id)
                if insights:
                    raw_groups = insights
        except Exception as exc:
            logger.debug("fetch_ad_insights ad_id=%s: %s", ad_id, exc)

        has_history = bool(raw_groups.get("impressions") or raw_groups.get("direct", {}).get("impressions"))

        creative_row = _build_creative_row(
            ad, creative, analysis, ad_account_id, has_history, __version__
        )

        # Extrai meta_hash principal (primeiro hash disponível)
        all_hashes = _extract_all_hashes(creative)
        meta_hash = all_hashes[0] if all_hashes else None

        # CORREÇÃO Fase 3.1: SHA-256 gerado mesmo sem meta_hash
        image_result = self._pipeline.recover(creative, ad_account_id, meta_hash)

        if image_result:
            self._stats["images_downloaded"] += 1
            storage_path = ""

            if not self._dry_run and self._storage:
                try:
                    storage_path, _ = self._storage.upload(
                        ad_account_id, image_result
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
                asset_type=_infer_asset_type(analysis),
            )

            # CORREÇÃO Fase 3.1: persiste asset → recebe UUID real → persiste link N:M
            if not self._dry_run and self._writer:
                persisted = self._writer.upsert_asset(asset_row)
                asset_uuid = (persisted or {}).get("id") if persisted else None
                if asset_uuid:
                    self._writer.upsert_ad_asset_link({
                        "ad_id": ad_id,
                        "asset_id": asset_uuid,
                        "ad_account_id": ad_account_id,
                        "role": _infer_asset_type(analysis),
                        "position": 0,
                    })
                else:
                    logger.warning("asset_id não retornado para ad_id=%s; link N:M não inserido", ad_id)
            else:
                logger.debug("[dry-run] asset: sha256=%s", _sha256(image_result.data)[:16])

        # Persiste criativo
        if not self._dry_run and self._writer:
            self._writer.upsert_creative(creative_row)
            self._stats["creatives_written"] += 1
        else:
            logger.debug("[dry-run] creative: %s", creative_row.get("ad_id"))

        # Persiste métricas (somente com período explícito)
        if raw_groups and raw_groups.get("date_start") and raw_groups.get("date_stop"):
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
        since=args.since,
        until=args.until,
        max_ads=args.max_ads,
        backfill=args.backfill,
        resume_from=args.resume,
    )
    print(json.dumps(stats, indent=2))


if __name__ == "__main__":
    main()
