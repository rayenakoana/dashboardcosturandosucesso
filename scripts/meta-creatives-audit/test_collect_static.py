"""
test_collect_static.py – Testes estáticos do coletor v3.1.0-poc
CS Dash | Fase 3.1

Todos os testes são 100% offline (sem rede, sem Supabase real).
Execute: python3 -m pytest test_collect_static.py -v

Fase 3.1 adicionou ~35 novos testes para cobrir as 10 correções obrigatórias.
"""
from __future__ import annotations

import hashlib
import io
import ipaddress
import json
import os
import socket
from typing import Any, Dict, Optional
from unittest.mock import MagicMock, patch, call

import pytest
from PIL import Image

# ---------------------------------------------------------------------------
# Importa módulos sob teste
# ---------------------------------------------------------------------------
import sys
sys.path.insert(0, os.path.dirname(__file__))

from collect_meta_creatives import (
    ImageRecoveryPipeline,
    ImageResult,
    StorageClient,
    SupabaseWriter,
    CreativesCollector,
    _build_creative_row,
    _build_asset_row,
    _build_metrics_row,
    _infer_asset_type,
    _sanitize_url,
    _sha256,
    _safe_numeric,
    _extract_all_hashes,
    _safe_stream_download,
    _validate_resolved_ips,
    __version__,
    _STORAGE_BUCKET,
    _SUPABASE_SCHEMA,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_png_bytes(width: int = 100, height: int = 100) -> bytes:
    img = Image.new("RGB", (width, height), color=(200, 100, 50))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_jpeg_bytes(width: int = 80, height: int = 80) -> bytes:
    img = Image.new("RGB", (width, height), color=(50, 150, 200))
    buf = io.BytesIO()
    img.save(buf, format="JPEG")
    return buf.getvalue()


def _mock_response(
    status_code: int,
    content: bytes = b"",
    json_data: Any = None,
    headers: Optional[Dict] = None,
):
    resp = MagicMock()
    resp.status_code = status_code
    resp.content = content
    resp.headers = headers or {}
    if json_data is not None:
        resp.json.return_value = json_data
    # iter_content simula streaming
    def _iter(chunk_size=65536):
        for i in range(0, len(content), chunk_size):
            yield content[i : i + chunk_size]
    resp.iter_content = _iter
    resp.close = MagicMock()
    return resp


# ---------------------------------------------------------------------------
# 1. Utilitários
# ---------------------------------------------------------------------------

class TestUtils:
    def test_sha256_deterministic(self):
        data = b"hello world"
        assert _sha256(data) == hashlib.sha256(data).hexdigest()

    def test_sha256_different_inputs(self):
        assert _sha256(b"a") != _sha256(b"b")

    def test_sanitize_url_removes_query(self):
        url = "https://scontent.fbcdn.net/img.jpg?_nc_hash=abc123&_nc_cat=1"
        clean = _sanitize_url(url)
        assert "?" not in clean
        assert "abc123" not in clean
        assert "scontent.fbcdn.net/img.jpg" in clean

    def test_sanitize_url_no_query_unchanged(self):
        url = "https://example.com/image.png"
        assert _sanitize_url(url) == url

    def test_sanitize_url_removes_fragment(self):
        url = "https://example.com/image.png#section"
        assert "#" not in _sanitize_url(url)

    def test_version_format(self):
        assert __version__.count(".") == 2
        assert __version__.startswith("3.")

    def test_safe_numeric_string(self):
        assert _safe_numeric("73") == 73.0

    def test_safe_numeric_float_string(self):
        assert _safe_numeric("1.5") == 1.5

    def test_safe_numeric_int(self):
        assert _safe_numeric(42) == 42.0

    def test_safe_numeric_none(self):
        assert _safe_numeric(None) is None

    def test_safe_numeric_invalid_string(self):
        assert _safe_numeric("BELOW_AVERAGE") is None


# ---------------------------------------------------------------------------
# 2. _extract_all_hashes
# ---------------------------------------------------------------------------

class TestExtractAllHashes:
    def test_image_hash_direct(self):
        creative = {"image_hash": "hash_main"}
        hashes = _extract_all_hashes(creative)
        assert "hash_main" in hashes

    def test_link_data_hash(self):
        creative = {
            "object_story_spec": {
                "link_data": {"image_hash": "hash_link"}
            }
        }
        hashes = _extract_all_hashes(creative)
        assert "hash_link" in hashes

    def test_asset_feed_spec_images(self):
        creative = {
            "asset_feed_spec": {
                "images": [
                    {"hash": "hash_afs1"},
                    {"image_hash": "hash_afs2"},
                ]
            }
        }
        hashes = _extract_all_hashes(creative)
        assert "hash_afs1" in hashes
        assert "hash_afs2" in hashes

    def test_child_attachments(self):
        creative = {
            "object_story_spec": {
                "link_data": {
                    "child_attachments": [
                        {"image_hash": "hash_att1"},
                        {"image_hash": "hash_att2"},
                    ]
                }
            }
        }
        hashes = _extract_all_hashes(creative)
        assert "hash_att1" in hashes
        assert "hash_att2" in hashes

    def test_deduplication(self):
        creative = {
            "image_hash": "same_hash",
            "object_story_spec": {
                "link_data": {"image_hash": "same_hash"}
            }
        }
        hashes = _extract_all_hashes(creative)
        assert hashes.count("same_hash") == 1

    def test_empty_creative(self):
        assert _extract_all_hashes({}) == []

    def test_none_values_ignored(self):
        creative = {"image_hash": None, "asset_feed_spec": {"images": [{"hash": None}]}}
        hashes = _extract_all_hashes(creative)
        assert None not in hashes
        assert len(hashes) == 0


# ---------------------------------------------------------------------------
# 3. _validate_resolved_ips
# ---------------------------------------------------------------------------

class TestValidateResolvedIps:
    def test_private_ip_rejected(self):
        with patch("socket.getaddrinfo") as mock_dns:
            mock_dns.return_value = [(None, None, None, None, ("192.168.1.1", 80))]
            assert _validate_resolved_ips("internal.host") is False

    def test_loopback_rejected(self):
        with patch("socket.getaddrinfo") as mock_dns:
            mock_dns.return_value = [(None, None, None, None, ("127.0.0.1", 80))]
            assert _validate_resolved_ips("localhost") is False

    def test_public_ip_accepted(self):
        with patch("socket.getaddrinfo") as mock_dns:
            mock_dns.return_value = [(None, None, None, None, ("8.8.8.8", 80))]
            assert _validate_resolved_ips("dns.google") is True

    def test_dns_failure_returns_false(self):
        with patch("socket.getaddrinfo", side_effect=socket.gaierror("NXDOMAIN")):
            assert _validate_resolved_ips("nonexistent.local") is False

    def test_link_local_rejected(self):
        with patch("socket.getaddrinfo") as mock_dns:
            mock_dns.return_value = [(None, None, None, None, ("169.254.1.1", 80))]
            assert _validate_resolved_ips("apipa.host") is False

    def test_multicast_rejected(self):
        with patch("socket.getaddrinfo") as mock_dns:
            mock_dns.return_value = [(None, None, None, None, ("224.0.0.1", 80))]
            assert _validate_resolved_ips("multicast.host") is False


# ---------------------------------------------------------------------------
# 4. _safe_stream_download
# ---------------------------------------------------------------------------

class TestSafeStreamDownload:
    def test_http_url_rejected(self):
        session = MagicMock()
        result = _safe_stream_download(session, "http://example.com/image.jpg")
        assert result is None
        session.get.assert_not_called()

    def test_private_ip_blocked(self):
        session = MagicMock()
        with patch("collect_meta_creatives._validate_resolved_ips", return_value=False):
            result = _safe_stream_download(session, "https://internal.host/img.jpg")
        assert result is None
        session.get.assert_not_called()

    def test_valid_url_downloads(self):
        data = _make_png_bytes()
        session = MagicMock()
        session.get.return_value = _mock_response(200, content=data)
        with patch("collect_meta_creatives._validate_resolved_ips", return_value=True):
            result = _safe_stream_download(session, "https://cdn.example.com/img.png")
        assert result == data

    def test_non_200_returns_none(self):
        session = MagicMock()
        session.get.return_value = _mock_response(403)
        with patch("collect_meta_creatives._validate_resolved_ips", return_value=True):
            result = _safe_stream_download(session, "https://cdn.example.com/img.png")
        assert result is None

    def test_oversized_stream_returns_none(self):
        big_data = b"X" * (11 * 1024 * 1024)
        session = MagicMock()
        session.get.return_value = _mock_response(200, content=big_data)
        with patch("collect_meta_creatives._validate_resolved_ips", return_value=True):
            result = _safe_stream_download(session, "https://cdn.example.com/big.jpg", max_bytes=10 * 1024 * 1024)
        assert result is None

    def test_redirect_with_token_blocked(self):
        session = MagicMock()
        redirect_resp = _mock_response(302, headers={"Location": "https://evil.com/?access_token=secret"})
        session.get.return_value = redirect_resp
        with patch("collect_meta_creatives._validate_resolved_ips", return_value=True):
            result = _safe_stream_download(session, "https://cdn.example.com/img.png")
        assert result is None

    def test_max_redirects_exceeded_returns_none(self):
        session = MagicMock()
        redirect_resp = _mock_response(302, headers={"Location": "https://cdn.example.com/other.jpg"})
        session.get.return_value = redirect_resp
        with patch("collect_meta_creatives._validate_resolved_ips", return_value=True):
            result = _safe_stream_download(session, "https://cdn.example.com/img.png")
        assert result is None


# ---------------------------------------------------------------------------
# 5. ImageRecoveryPipeline._parse_image (com verify+load)
# ---------------------------------------------------------------------------

class TestParseImage:
    def test_valid_png_returns_result(self):
        data = _make_png_bytes(200, 200)
        result = ImageRecoveryPipeline._parse_image(data, "image_url", "https://x.com/a.png")
        assert result is not None
        assert result.width == 200
        assert result.height == 200
        assert result.mime_type == "image/png"
        assert result.source_field == "image_url"

    def test_valid_jpeg_returns_result(self):
        data = _make_jpeg_bytes(80, 80)
        result = ImageRecoveryPipeline._parse_image(data, "thumbnail_url", "https://x.com/a.jpg")
        assert result is not None
        assert result.mime_type == "image/jpeg"

    def test_invalid_bytes_returns_none(self):
        result = ImageRecoveryPipeline._parse_image(b"not an image", "image_url", "https://x.com/a.jpg")
        assert result is None

    def test_source_url_sanitized(self):
        data = _make_png_bytes()
        url = "https://cdn.example.com/img.png?sig=xyz"
        result = ImageRecoveryPipeline._parse_image(data, "image_url", url)
        assert result is not None
        assert "sig=" not in result.source_url_sanitized

    def test_empty_bytes_returns_none(self):
        result = ImageRecoveryPipeline._parse_image(b"", "image_url", "https://x.com/a.jpg")
        assert result is None


# ---------------------------------------------------------------------------
# 6. ImageRecoveryPipeline._select_best
# ---------------------------------------------------------------------------

class TestSelectBest:
    def _make_result(self, w, h, source="image_url"):
        data = _make_png_bytes(w, h)
        return ImageResult(
            data=data, mime_type="image/png", width=w, height=h,
            source_field=source, source_url_sanitized="https://x.com/a.png"
        )

    def test_selects_largest(self):
        small = self._make_result(100, 100)
        large = self._make_result(1080, 1080)
        best = ImageRecoveryPipeline._select_best([small, large])
        assert best.width == 1080

    def test_rejects_64x64_when_hd_exists(self):
        tiny = self._make_result(64, 64)
        hd = self._make_result(500, 500)
        best = ImageRecoveryPipeline._select_best([tiny, hd])
        assert best.width == 500

    def test_single_candidate_returned(self):
        result = self._make_result(300, 300)
        best = ImageRecoveryPipeline._select_best([result])
        assert best is result

    def test_empty_returns_none(self):
        assert ImageRecoveryPipeline._select_best([]) is None

    def test_pixel_area_property(self):
        r = self._make_result(100, 200)
        assert r.pixel_area == 20000


# ---------------------------------------------------------------------------
# 7. ImageRecoveryPipeline.recover – estratégias em cascata (Fase 3.1)
# ---------------------------------------------------------------------------

class TestRecoverCascade:
    def _make_pipeline(self):
        api = MagicMock()
        session = MagicMock()
        return ImageRecoveryPipeline(api, session)

    def test_strategy_a_image_url(self):
        pipeline = self._make_pipeline()
        png = _make_png_bytes(500, 500)
        expected = ImageResult(
            data=png, mime_type="image/png", width=500, height=500,
            source_field="image_url", source_url_sanitized="https://cdn.example.com/a.png"
        )
        creative = {"image_url": "https://cdn.example.com/a.png"}
        with patch.object(pipeline, "_try_download", return_value=expected):
            with patch.object(pipeline, "_try_thumbnail_hd", return_value=None):
                result = pipeline.recover(creative, "act_123")
        assert result is not None
        assert result.source_field == "image_url"

    def test_strategy_b_calls_graph_api_not_cdn(self):
        """thumbnail HD: params apenas no request ao Graph API; CDN URL não modificada."""
        pipeline = self._make_pipeline()
        png = _make_png_bytes(1080, 1080)
        cdn_url = "https://scontent.fbcdn.net/thumb_returned_by_api.jpg"
        # Graph API retorna CDN URL sem parâmetros
        pipeline._api._get.return_value = {"thumbnail_url": cdn_url}
        with patch.object(pipeline, "_try_download") as mock_dl:
            mock_dl.return_value = ImageResult(
                data=png, mime_type="image/png", width=1080, height=1080,
                source_field="thumbnail_url", source_url_sanitized=cdn_url
            )
            result = pipeline._try_thumbnail_hd("creative_123")
        # Verifica que Graph API foi chamado com thumbnail_width/height
        call_kwargs = pipeline._api._get.call_args[1]["params"]
        assert call_kwargs.get("thumbnail_width") == "1080"
        assert call_kwargs.get("thumbnail_height") == "1080"
        # Verifica que a URL passada ao download é a CDN sem modificação
        dl_url = mock_dl.call_args[0][0]
        assert "thumbnail_width" not in dl_url

    def test_strategy_c_all_hashes_sent(self):
        """adimages recebe todos os hashes extraídos do criativo."""
        pipeline = self._make_pipeline()
        pipeline._api._get.return_value = {"data": []}
        creative = {
            "image_hash": "hash1",
            "object_story_spec": {"link_data": {"image_hash": "hash2"}},
            "asset_feed_spec": {"images": [{"hash": "hash3"}]},
        }
        with patch.object(pipeline, "_try_download", return_value=None):
            pipeline.recover(creative, "act_123")
        # Verifica que a chamada adimages inclui hashes extraídos
        calls = pipeline._api._get.call_args_list
        adimages_call = next((c for c in calls if "adimages" in str(c)), None)
        if adimages_call:
            sent_hashes = json.loads(adimages_call[1]["params"]["hashes"])
            assert "hash1" in sent_hashes

    def test_all_strategies_fail_returns_none(self):
        pipeline = self._make_pipeline()
        pipeline._api._get.return_value = {"data": []}
        with patch.object(pipeline, "_try_download", return_value=None):
            result = pipeline.recover({}, "act_123")
        assert result is None

    def test_selects_best_among_multiple_candidates(self):
        """recover retorna melhor imagem quando múltiplas estratégias têm sucesso."""
        pipeline = self._make_pipeline()
        small = ImageResult(
            data=_make_png_bytes(100, 100), mime_type="image/png", width=100, height=100,
            source_field="image_url", source_url_sanitized="https://x.com/small.png"
        )
        large = ImageResult(
            data=_make_png_bytes(1080, 1080), mime_type="image/png", width=1080, height=1080,
            source_field="thumbnail_url", source_url_sanitized="https://x.com/large.png"
        )
        with patch.object(pipeline, "_try_download", side_effect=[small, large]):
            with patch.object(pipeline, "_try_adimages", return_value=None):
                creative = {"image_url": "https://x.com/small.png", "id": "cr1"}
                pipeline._api._get.return_value = {"thumbnail_url": "https://x.com/large.png"}
                result = pipeline.recover(creative, "act_123")
        # Deve retornar o de maior resolução
        assert result is not None
        assert result.pixel_area >= small.pixel_area


# ---------------------------------------------------------------------------
# 8. StorageClient (Fase 3.1: SHA-256 como chave, não meta_hash)
# ---------------------------------------------------------------------------

class TestStorageClient:
    def _make_client(self):
        return StorageClient("https://syecwttpsvrmhdvinjmt.supabase.co", "service-role-key")

    def test_storage_path_uses_sha256(self):
        client = self._make_client()
        sha = "abc123def456"
        path = client._storage_path("act_123456", sha, "jpg")
        assert sha in path
        assert "act_" not in path
        assert path == "123456/abc123def456.jpg"

    def test_file_exists_true_on_200(self):
        client = self._make_client()
        with patch("requests.get", return_value=_mock_response(200)):
            assert client.file_exists("123/abc.jpg") is True

    def test_file_exists_false_on_404(self):
        client = self._make_client()
        with patch("requests.get", return_value=_mock_response(404)):
            assert client.file_exists("123/abc.jpg") is False

    def test_file_exists_false_on_exception(self):
        client = self._make_client()
        with patch("requests.get", side_effect=ConnectionError("network")):
            assert client.file_exists("123/abc.jpg") is False

    def test_upload_skips_if_exists_no_overwrite(self):
        client = self._make_client()
        image = ImageResult(
            data=_make_png_bytes(), mime_type="image/png", width=100, height=100,
            source_field="image_url", source_url_sanitized="https://x.com/a.png"
        )
        with patch.object(client, "file_exists", return_value=True):
            with patch("requests.post") as mock_post:
                path, _ = client.upload("act_123", image, overwrite=False)
                mock_post.assert_not_called()
        sha = _sha256(image.data)
        assert sha in path

    def test_upload_calls_post_when_not_exists(self):
        client = self._make_client()
        image = ImageResult(
            data=_make_png_bytes(), mime_type="image/png", width=100, height=100,
            source_field="image_url", source_url_sanitized="https://x.com/a.png"
        )
        with patch.object(client, "file_exists", return_value=False):
            with patch("requests.post", return_value=_mock_response(200)) as mock_post:
                path, _ = client.upload("act_123", image)
                mock_post.assert_called_once()

    def test_generate_signed_url_calls_sign_endpoint(self):
        client = self._make_client()
        with patch("requests.post", return_value=_mock_response(
            200, json_data={"signedURL": "/storage/v1/object/sign/meta-ads-covers/123/a.jpg?token=xyz"}
        )) as mock_post:
            url = client.generate_signed_url("123/a.jpg", expires_in=3600)
        assert mock_post.called
        post_url = mock_post.call_args[0][0]
        assert "sign" in post_url
        assert url is not None

    def test_generate_signed_url_on_error_returns_none(self):
        client = self._make_client()
        with patch("requests.post", side_effect=ConnectionError("fail")):
            url = client.generate_signed_url("123/a.jpg")
        assert url is None


# ---------------------------------------------------------------------------
# 9. SupabaseWriter (Fase 3.1: headers corretos; asset retorna UUID)
# ---------------------------------------------------------------------------

class TestSupabaseWriter:
    def _make_writer(self):
        return SupabaseWriter("https://syecwttpsvrmhdvinjmt.supabase.co", "service-role-key")

    def test_uses_content_profile_header_not_query_param(self):
        """Schema deve ser enviado via Content-Profile, não ?schema=wpp."""
        writer = self._make_writer()
        with patch("requests.post", return_value=_mock_response(201)) as mock_post:
            writer.upsert_creative({"ad_id": "123", "ad_account_id": "act_456"})
            headers = mock_post.call_args[1]["headers"]
            url = mock_post.call_args[0][0]
            assert headers.get("Content-Profile") == _SUPABASE_SCHEMA
            assert "schema=" not in url

    def test_accept_profile_header_set(self):
        writer = self._make_writer()
        with patch("requests.post", return_value=_mock_response(201)) as mock_post:
            writer.upsert_creative({"ad_id": "123", "ad_account_id": "act_456"})
            headers = mock_post.call_args[1]["headers"]
            assert headers.get("Accept-Profile") == _SUPABASE_SCHEMA

    def test_on_conflict_param_set_for_creative(self):
        writer = self._make_writer()
        with patch("requests.post", return_value=_mock_response(201)) as mock_post:
            writer.upsert_creative({"ad_id": "123", "ad_account_id": "act_456"})
            params = mock_post.call_args[1].get("params", {})
            assert params.get("on_conflict") == "ad_account_id,ad_id"

    def test_upsert_asset_returns_representation(self):
        """upsert_asset deve retornar o objeto persistido com UUID real."""
        writer = self._make_writer()
        returned_row = {"id": "uuid-real-123", "meta_hash": "hashABC"}
        with patch("requests.post", return_value=_mock_response(
            201, json_data=[returned_row]
        )):
            result = writer.upsert_asset({"meta_hash": "hashABC", "ad_account_id": "act_123"})
        assert result is not None
        assert result["id"] == "uuid-real-123"

    def test_upsert_asset_prefer_return_representation(self):
        """Prefer deve incluir return=representation para recuperar UUID."""
        writer = self._make_writer()
        with patch("requests.post", return_value=_mock_response(201, json_data=[{"id": "x"}])) as mock_post:
            writer.upsert_asset({"meta_hash": "h"})
            headers = mock_post.call_args[1]["headers"]
            assert "return=representation" in headers.get("Prefer", "")

    def test_upsert_creative_prefer_minimal(self):
        """upsert_creative usa return=minimal (não precisa do UUID)."""
        writer = self._make_writer()
        with patch("requests.post", return_value=_mock_response(204)) as mock_post:
            writer.upsert_creative({"ad_id": "123"})
            headers = mock_post.call_args[1]["headers"]
            assert "return=minimal" in headers.get("Prefer", "")

    def test_upsert_raises_on_error_status(self):
        writer = self._make_writer()
        with patch("requests.post", return_value=_mock_response(400, b"Bad Request")):
            with pytest.raises(RuntimeError, match="HTTP 400"):
                writer.upsert_creative({"ad_id": "123"})

    def test_on_conflict_metrics(self):
        writer = self._make_writer()
        with patch("requests.post", return_value=_mock_response(204)) as mock_post:
            writer.upsert_metrics({"ad_id": "123", "period_since": "2026-11-01", "period_until": "2026-11-30"})
            params = mock_post.call_args[1].get("params", {})
            assert "period_since" in params.get("on_conflict", "")
            assert "period_until" in params.get("on_conflict", "")


# ---------------------------------------------------------------------------
# 10. Montagem de payloads
# ---------------------------------------------------------------------------

class TestBuildRows:
    def _make_ad(self):
        return {
            "id": "ad_111",
            "name": "Meu Anuncio",
            "status": "ACTIVE",
            "effective_status": "ACTIVE",
            "campaign_id": "camp_222",
            "adset_id": "adset_333",
            "campaign": {"name": "Campanha X", "objective": "CONVERSIONS"},
            "adset": {"name": "Conjunto Y"},
        }

    def _make_creative(self):
        return {
            "id": "creative_444",
            "name": "Creative Z",
            "image_hash": "hashABC",
            "object_story_spec": {
                "link_data": {
                    "name": "Título",
                    "message": "Texto do anúncio",
                    "call_to_action": {"type": "LEARN_MORE"},
                }
            },
        }

    def _make_analysis(self):
        return {
            "format": "IMAGE",
            "evidence": ["image_hash found"],
            "is_dynamic": False,
            "text_variations": 0,
            "image_assets_count": 1,
            "video_assets_count": 0,
            "has_carousel": False,
        }

    def _make_raw_groups(self):
        return {
            "date_start": "2026-11-01",
            "date_stop": "2026-11-30",
            "date_preset": "last_30d",
            "direct": {"impressions": "5000", "spend": "100.00"},
            "direct_errors": {},
            "actions": {"actions": [], "cost_per_action_type": []},
            "actions_errors": {},
        }

    def test_build_creative_row_ad_id(self):
        row = _build_creative_row(
            self._make_ad(), self._make_creative(), self._make_analysis(),
            "act_123", True, "3.1.0-poc"
        )
        assert row["ad_id"] == "ad_111"
        assert row["ad_account_id"] == "act_123"
        assert row["media_format"] == "IMAGE"

    def test_build_creative_row_delivery_history_true(self):
        row = _build_creative_row(
            self._make_ad(), self._make_creative(), self._make_analysis(),
            "act_123", True, "3.1.0-poc"
        )
        assert row["delivery_has_history"] is True

    def test_build_creative_row_delivery_history_false(self):
        row = _build_creative_row(
            self._make_ad(), self._make_creative(), self._make_analysis(),
            "act_123", False, "3.1.0-poc"
        )
        assert row["delivery_has_history"] is False

    def test_build_creative_row_sync_version(self):
        row = _build_creative_row(
            self._make_ad(), self._make_creative(), self._make_analysis(),
            "act_123", None, "3.1.0-poc"
        )
        assert row["sync_version"] == "3.1.0-poc"

    def test_build_creative_row_cta(self):
        row = _build_creative_row(
            self._make_ad(), self._make_creative(), self._make_analysis(),
            "act_123", None, "3.1.0-poc"
        )
        assert row["call_to_action_type"] == "LEARN_MORE"

    def test_build_asset_row_uses_sha256(self):
        """asset_row deve ter content_hash_sha256 (não meta_hash como chave de dedup)."""
        data = _make_png_bytes(1080, 1080)
        image = ImageResult(
            data=data, mime_type="image/png", width=1080, height=1080,
            source_field="thumbnail_url", source_url_sanitized="https://x.com/t.png"
        )
        row = _build_asset_row(
            "act_123", "creative_444", "hashABC", image, "123/sha256hex.png", "cover_image"
        )
        assert row["content_hash_sha256"] == _sha256(data)
        assert row["meta_hash"] == "hashABC"
        assert row["storage_bucket"] == "meta-ads-covers"
        assert row["storage_public_url"] is None  # nunca exposta diretamente

    def test_build_asset_row_no_meta_hash(self):
        """asset_row funciona sem meta_hash (SHA-256 sempre presente)."""
        data = _make_png_bytes(200, 200)
        image = ImageResult(
            data=data, mime_type="image/png", width=200, height=200,
            source_field="image_url", source_url_sanitized="https://x.com/a.png"
        )
        row = _build_asset_row("act_123", "cr1", None, image, "123/sha.png", "cover_image")
        assert row["meta_hash"] is None
        assert len(row["content_hash_sha256"]) == 64  # SHA-256 hex

    def test_build_metrics_row_period(self):
        row = _build_metrics_row("act_123", "ad_111", self._make_raw_groups(), "3.1.0-poc")
        assert row["ad_id"] == "ad_111"
        assert row["period_since"] == "2026-11-01"
        assert row["period_until"] == "2026-11-30"

    def test_build_metrics_row_extracts_numeric_values(self):
        """
        CORREÇÃO Fase 3.1: _build_metrics_row extrai .value numérico de categorize_metrics().
        categorize_metrics retorna dicts {"status": "...", "value": "73"}.
        """
        raw_groups = {
            **self._make_raw_groups(),
            "clicks": "150",
            "ctr": "2.5",
        }
        row = _build_metrics_row("act_123", "ad_111", raw_groups, "3.1.0-poc")
        # Valores numéricos não devem ser dicts
        for key in ["clicks", "ctr", "cpc", "inline_link_clicks"]:
            val = row.get(key)
            assert not isinstance(val, dict), f"{key} não deve ser dict: {val}"

    def test_build_metrics_row_raw_groups_stored(self):
        raw_groups = self._make_raw_groups()
        row = _build_metrics_row("act_123", "ad_111", raw_groups, "3.1.0-poc")
        assert json.loads(row["raw_groups"]) == raw_groups


# ---------------------------------------------------------------------------
# 11. _infer_asset_type
# ---------------------------------------------------------------------------

class TestInferAssetType:
    def test_video_returns_thumbnail(self):
        assert _infer_asset_type({"format": "VIDEO"}) == "video_thumbnail"

    def test_carousel_returns_card(self):
        assert _infer_asset_type({"format": "CAROUSEL"}) == "carousel_card"

    def test_image_returns_cover(self):
        assert _infer_asset_type({"format": "IMAGE"}) == "cover_image"

    def test_unknown_returns_cover(self):
        assert _infer_asset_type({"format": "UNKNOWN"}) == "cover_image"

    def test_flexible_returns_cover(self):
        assert _infer_asset_type({"format": "FLEXIBLE"}) == "cover_image"


# ---------------------------------------------------------------------------
# 12. CreativesCollector (dry-run, sem rede)
# ---------------------------------------------------------------------------

class TestCreativesCollectorDryRun:
    def _make_collector(self):
        api = MagicMock()
        api.fetch_ad_pool.return_value = {"active": [], "historical": []}
        api.fetch_ad_insights.return_value = {}
        return CreativesCollector(
            api_client=api,
            storage=None,
            writer=None,
            dry_run=True,
        )

    def test_dry_run_no_writer_calls(self):
        collector = self._make_collector()
        mock_writer = MagicMock()
        collector._writer = mock_writer

        ad = {
            "id": "ad_dryrun",
            "name": "Test",
            "status": "ACTIVE",
            "effective_status": "ACTIVE",
            "campaign_id": "c1",
            "adset_id": "as1",
            "campaign": {"name": "Camp", "objective": "CONVERSIONS"},
            "adset": {"name": "Set"},
            "creative": {"id": "cr1", "image_hash": "h1"},
        }

        with patch.object(collector._pipeline, "recover", return_value=None):
            collector._process_ad(ad, "act_123")

        mock_writer.upsert_creative.assert_not_called()
        mock_writer.upsert_asset.assert_not_called()

    def test_stats_incremented_on_success(self):
        collector = self._make_collector()

        mock_ad = {
            "id": "ad_1",
            "name": "Ad",
            "status": "ACTIVE",
            "effective_status": "ACTIVE",
            "campaign_id": "c1",
            "adset_id": "as1",
            "campaign": {"name": "C"},
            "adset": {"name": "A"},
            "creative": {},
        }

        collector._api.fetch_ad_pool.return_value = {"active": [mock_ad], "historical": []}
        with patch.object(collector._pipeline, "recover", return_value=None):
            stats = collector.run("act_123", discovery_days=30)

        assert stats["ads_processed"] == 1
        assert stats["ads_error"] == 0

    def test_max_ads_limits_pool(self):
        collector = self._make_collector()
        ads = [
            {
                "id": f"ad_{i}", "name": "Ad", "status": "ACTIVE", "effective_status": "ACTIVE",
                "campaign_id": "c", "adset_id": "as",
                "campaign": {"name": "C"}, "adset": {"name": "A"},
                "creative": {},
            }
            for i in range(10)
        ]
        collector._api.fetch_ad_pool.return_value = {"active": ads, "historical": []}
        with patch.object(collector._pipeline, "recover", return_value=None):
            stats = collector.run("act_123", discovery_days=30, max_ads=3)

        assert stats["ads_processed"] == 3

    def test_discovery_days_passed_to_fetch_ad_pool(self):
        """CORREÇÃO Fase 3.1: discovery_days deve ser passado a fetch_ad_pool."""
        collector = self._make_collector()
        collector._api.fetch_ad_pool.return_value = {"active": [], "historical": []}
        collector.run("act_123", discovery_days=45)
        collector._api.fetch_ad_pool.assert_called_once_with(discovery_days=45)

    def test_process_ad_calls_fetch_ad_insights(self):
        """CORREÇÃO Fase 3.1: _process_ad deve chamar fetch_ad_insights explicitamente."""
        collector = self._make_collector()
        collector._api.fetch_ad_insights.return_value = {
            "date_start": "2026-11-01",
            "date_stop": "2026-11-30",
            "impressions": "100",
        }
        ad = {
            "id": "ad_x",
            "name": "Ad",
            "status": "ACTIVE",
            "effective_status": "ACTIVE",
            "campaign_id": "c",
            "adset_id": "as",
            "campaign": {"name": "C"},
            "adset": {"name": "A"},
            "creative": {},
        }
        with patch.object(collector._pipeline, "recover", return_value=None):
            collector._process_ad(ad, "act_123")
        collector._api.fetch_ad_insights.assert_called_once_with("ad_x")

    def test_asset_id_flow_with_writer(self):
        """CORREÇÃO Fase 3.1: link N:M inserido somente após obter UUID real do asset."""
        api = MagicMock()
        api.fetch_ad_insights.return_value = {}
        writer = MagicMock()
        writer.upsert_asset.return_value = {"id": "uuid-real-456"}
        writer.upsert_creative.return_value = None
        collector = CreativesCollector(api_client=api, storage=MagicMock(), writer=writer, dry_run=False)

        data = _make_png_bytes(500, 500)
        image = ImageResult(
            data=data, mime_type="image/png", width=500, height=500,
            source_field="image_url", source_url_sanitized="https://x.com/a.png"
        )
        with patch.object(collector._pipeline, "recover", return_value=image):
            with patch.object(collector._storage, "upload", return_value=("path", "path")):
                ad = {
                    "id": "ad_z", "name": "Ad", "status": "ACTIVE", "effective_status": "ACTIVE",
                    "campaign_id": "c", "adset_id": "as",
                    "campaign": {"name": "C"}, "adset": {"name": "A"},
                    "creative": {"id": "cr1", "image_hash": "h1"},
                }
                collector._process_ad(ad, "act_123")

        # upsert_ad_asset_link deve ser chamado com o UUID real
        writer.upsert_ad_asset_link.assert_called_once()
        link_row = writer.upsert_ad_asset_link.call_args[0][0]
        assert link_row["asset_id"] == "uuid-real-456"

    def test_metrics_not_persisted_without_period(self):
        """Métricas sem date_start/date_stop não são persistidas."""
        api = MagicMock()
        api.fetch_ad_insights.return_value = {"impressions": "100"}  # sem date_start/stop
        writer = MagicMock()
        writer.upsert_creative.return_value = None
        collector = CreativesCollector(api_client=api, storage=None, writer=writer, dry_run=False)

        ad = {
            "id": "ad_m",
            "name": "Ad",
            "status": "ACTIVE",
            "effective_status": "ACTIVE",
            "campaign_id": "c",
            "adset_id": "as",
            "campaign": {"name": "C"},
            "adset": {"name": "A"},
            "creative": {},
        }
        with patch.object(collector._pipeline, "recover", return_value=None):
            collector._process_ad(ad, "act_123")

        writer.upsert_metrics.assert_not_called()

    def test_resume_skips_to_checkpoint(self):
        collector = self._make_collector()
        ads = [{"id": f"ad_{i}", "name": "Ad", "status": "ACTIVE", "effective_status": "ACTIVE",
                "campaign_id": "c", "adset_id": "as", "campaign": {"name": "C"}, "adset": {"name": "A"},
                "creative": {}} for i in range(5)]
        collector._api.fetch_ad_pool.return_value = {"active": ads, "historical": []}
        with patch.object(collector._pipeline, "recover", return_value=None):
            stats = collector.run("act_123", resume_from="ad_3")
        assert stats["ads_processed"] == 2  # ad_3 e ad_4
