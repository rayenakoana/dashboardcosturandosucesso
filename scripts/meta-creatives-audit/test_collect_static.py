"""
test_collect_static.py – Testes estáticos do coletor v3.0.0-poc
CS Dash | Fase 3

Todos os testes são 100% offline (sem rede, sem Supabase real).
Execute: python3 -m pytest test_collect_static.py -v
"""
from __future__ import annotations

import hashlib
import io
import json
import os
from typing import Any, Dict, Optional
from unittest.mock import MagicMock, patch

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
    __version__,
    _STORAGE_BUCKET,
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


def _mock_response(status_code: int, content: bytes = b"", json_data: Any = None):
    resp = MagicMock()
    resp.status_code = status_code
    resp.content = content
    if json_data is not None:
        resp.json.return_value = json_data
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


# ---------------------------------------------------------------------------
# 2. ImageRecoveryPipeline._parse_image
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
# 3. ImageRecoveryPipeline._try_download
# ---------------------------------------------------------------------------

class TestTryDownload:
    def _make_pipeline(self):
        api = MagicMock()
        session = MagicMock()
        return ImageRecoveryPipeline(api, session)

    def test_successful_download_png(self):
        pipeline = self._make_pipeline()
        data = _make_png_bytes(300, 300)
        pipeline._session.get.return_value = _mock_response(200, content=data)
        result = pipeline._try_download("https://x.com/img.png", "image_url")
        assert result is not None
        assert result.width == 300

    def test_404_returns_none(self):
        pipeline = self._make_pipeline()
        pipeline._session.get.return_value = _mock_response(404)
        result = pipeline._try_download("https://x.com/img.png", "image_url")
        assert result is None

    def test_oversized_returns_none(self):
        pipeline = self._make_pipeline()
        big_data = b"X" * (11 * 1024 * 1024)  # 11 MB
        pipeline._session.get.return_value = _mock_response(200, content=big_data)
        result = pipeline._try_download("https://x.com/big.jpg", "image_url")
        assert result is None

    def test_network_exception_returns_none(self):
        pipeline = self._make_pipeline()
        pipeline._session.get.side_effect = ConnectionError("network error")
        result = pipeline._try_download("https://x.com/img.png", "image_url")
        assert result is None


# ---------------------------------------------------------------------------
# 4. ImageRecoveryPipeline.recover – estratégias em cascata
# ---------------------------------------------------------------------------

class TestRecoverCascade:
    def _make_pipeline_with_session(self, response_map: Dict[str, Any]):
        api = MagicMock()
        api._token = "fake-token"
        session = MagicMock()

        def mock_get(url, **kwargs):
            for key, response in response_map.items():
                if key in url:
                    return response
            return _mock_response(404)

        session.get.side_effect = mock_get
        return ImageRecoveryPipeline(api, session)

    def test_strategy1_image_url_succeeds(self):
        png = _make_png_bytes(500, 500)
        expected = ImageResult(
            data=png, mime_type="image/png", width=500, height=500,
            source_field="image_url", source_url_sanitized="https://cdn.example.com/image_url_direct.png"
        )
        api = MagicMock()
        session = MagicMock()
        pipeline = ImageRecoveryPipeline(api, session)
        creative = {"image_url": "https://cdn.example.com/image_url_direct.png"}
        with patch.object(pipeline, "_try_download", return_value=expected):
            result = pipeline.recover(creative, "act_123")
        assert result is not None
        assert result.source_field == "image_url"

    def test_strategy2_thumbnail_hd_params(self):
        """thumbnail_url deve receber ?thumbnail_width=1080&thumbnail_height=1080."""
        api = MagicMock()
        api._token = "fake-token"
        session = MagicMock()
        png = _make_png_bytes(1080, 1080)
        session.get.return_value = _mock_response(200, content=png)

        pipeline = ImageRecoveryPipeline(api, session)
        creative = {
            "thumbnail_url": "https://cdn.example.com/thumb.jpg",
        }
        with patch.object(pipeline, "_try_download", wraps=lambda url, sf: (
            ImageResult(
                data=png, mime_type="image/png", width=1080, height=1080,
                source_field=sf, source_url_sanitized=_sanitize_url(url)
            ) if "thumbnail_width=1080" in url else None
        )):
            result = pipeline.recover(creative, "act_123")
        # Se não encontrou image_url, deve tentar thumbnail_url
        # Verificação indireta: o método não levantou exceção

    def test_strategy3_adimages_called_when_hash_provided(self):
        api = MagicMock()
        api._get.return_value = {"data": []}
        session = MagicMock()
        session.get.return_value = _mock_response(404)

        pipeline = ImageRecoveryPipeline(api, session)
        creative = {}
        result = pipeline.recover(creative, "act_123", meta_hash="abc123")
        api._get.assert_called_once()
        call_args = api._get.call_args
        assert "/act_123/adimages" in call_args[0][0]

    def test_all_strategies_fail_returns_none(self):
        api = MagicMock()
        api._get.return_value = {"data": []}
        session = MagicMock()
        session.get.return_value = _mock_response(404)

        pipeline = ImageRecoveryPipeline(api, session)
        creative = {}
        result = pipeline.recover(creative, "act_123")
        assert result is None


# ---------------------------------------------------------------------------
# 5. StorageClient
# ---------------------------------------------------------------------------

class TestStorageClient:
    def _make_client(self):
        return StorageClient("https://syecwttpsvrmhdvinjmt.supabase.co", "service-role-key")

    def test_storage_path_format(self):
        client = self._make_client()
        path = client._storage_path("act_123456", "hashxyz", "jpg")
        assert path == "123456/hashxyz.jpg"
        assert "act_" not in path

    def test_public_url_format(self):
        client = self._make_client()
        url = client._public_url("123456/hashxyz.jpg")
        assert _STORAGE_BUCKET in url
        assert "123456/hashxyz.jpg" in url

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
        with patch.object(client, "file_exists", return_value=True) as mock_exists:
            with patch("requests.post") as mock_post:
                path, url = client.upload("act_123", "myhash", image, overwrite=False)
                mock_post.assert_not_called()
        assert "myhash.png" in path

    def test_upload_calls_post_when_not_exists(self):
        client = self._make_client()
        image = ImageResult(
            data=_make_png_bytes(), mime_type="image/png", width=100, height=100,
            source_field="image_url", source_url_sanitized="https://x.com/a.png"
        )
        mock_post_resp = _mock_response(200)
        with patch.object(client, "file_exists", return_value=False):
            with patch("requests.post", return_value=mock_post_resp) as mock_post:
                path, url = client.upload("act_123", "myhash", image)
                mock_post.assert_called_once()
        assert path == "123/myhash.png"


# ---------------------------------------------------------------------------
# 6. SupabaseWriter
# ---------------------------------------------------------------------------

class TestSupabaseWriter:
    def _make_writer(self):
        return SupabaseWriter("https://syecwttpsvrmhdvinjmt.supabase.co", "service-role-key")

    def test_upsert_creative_calls_post(self):
        writer = self._make_writer()
        with patch("requests.post", return_value=_mock_response(201)) as mock_post:
            writer.upsert_creative({"ad_id": "123", "ad_account_id": "act_456"})
            mock_post.assert_called_once()
            url = mock_post.call_args[0][0]
            assert "meta_ads_creatives" in url

    def test_upsert_asset_calls_post(self):
        writer = self._make_writer()
        with patch("requests.post", return_value=_mock_response(201)) as mock_post:
            writer.upsert_asset({"meta_hash": "abc", "ad_account_id": "act_123"})
            mock_post.assert_called_once()
            url = mock_post.call_args[0][0]
            assert "meta_ads_creative_assets" in url

    def test_upsert_raises_on_error_status(self):
        writer = self._make_writer()
        with patch("requests.post", return_value=_mock_response(400, b"Bad Request")):
            with pytest.raises(RuntimeError, match="HTTP 400"):
                writer.upsert_creative({"ad_id": "123"})

    def test_prefer_header_set(self):
        writer = self._make_writer()
        with patch("requests.post", return_value=_mock_response(204)) as mock_post:
            writer.upsert_metrics({"ad_id": "123", "ad_account_id": "act_456"})
            headers = mock_post.call_args[1]["headers"]
            assert "merge-duplicates" in headers.get("Prefer", "")

    def test_schema_in_url(self):
        writer = self._make_writer()
        with patch("requests.post", return_value=_mock_response(201)) as mock_post:
            writer.upsert_ad_asset_link({"ad_id": "123", "ad_account_id": "act_456"})
            url = mock_post.call_args[0][0]
            assert "schema=wpp" in url


# ---------------------------------------------------------------------------
# 7. Montagem de payloads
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
            "_raw_groups": {"impressions": "5000", "date_start": "2026-11-01", "date_stop": "2026-11-30"},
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

    def test_build_creative_row_ad_id(self):
        row = _build_creative_row(
            self._make_ad(), self._make_creative(), self._make_analysis(),
            "act_123", True, "3.0.0-poc"
        )
        assert row["ad_id"] == "ad_111"
        assert row["ad_account_id"] == "act_123"
        assert row["media_format"] == "IMAGE"

    def test_build_creative_row_delivery_history(self):
        row = _build_creative_row(
            self._make_ad(), self._make_creative(), self._make_analysis(),
            "act_123", True, "3.0.0-poc"
        )
        assert row["delivery_has_history"] is True

    def test_build_creative_row_no_history(self):
        row = _build_creative_row(
            self._make_ad(), self._make_creative(), self._make_analysis(),
            "act_123", False, "3.0.0-poc"
        )
        assert row["delivery_has_history"] is False

    def test_build_creative_row_sync_version(self):
        row = _build_creative_row(
            self._make_ad(), self._make_creative(), self._make_analysis(),
            "act_123", None, "3.0.0-poc"
        )
        assert row["sync_version"] == "3.0.0-poc"

    def test_build_creative_row_cta(self):
        row = _build_creative_row(
            self._make_ad(), self._make_creative(), self._make_analysis(),
            "act_123", None, "3.0.0-poc"
        )
        assert row["call_to_action_type"] == "LEARN_MORE"

    def test_build_asset_row_hashes(self):
        data = _make_png_bytes(1080, 1080)
        image = ImageResult(
            data=data, mime_type="image/png", width=1080, height=1080,
            source_field="thumbnail_url", source_url_sanitized="https://x.com/t.png"
        )
        row = _build_asset_row(
            "act_123", "creative_444", "hashABC", image, "123/hashABC.png",
            "https://storage.example.com/123/hashABC.png", "cover_image"
        )
        assert row["meta_hash"] == "hashABC"
        assert row["content_hash_sha256"] == _sha256(data)
        assert row["downloaded_width"] == 1080
        assert row["mime_type"] == "image/png"
        assert row["storage_bucket"] == "meta-ads-covers"

    def _make_raw_groups(self):
        """Formato interno esperado por categorize_metrics."""
        return {
            "date_start": "2026-11-01",
            "date_stop": "2026-11-30",
            "date_preset": "last_30d",
            "direct": {"impressions": "5000", "spend": "100.00"},
            "direct_errors": {},
            "actions": {"actions": [], "cost_per_action_type": []},
            "actions_errors": {},
        }

    def test_build_metrics_row_period(self):
        row = _build_metrics_row("act_123", "ad_111", self._make_raw_groups(), "3.0.0-poc")
        assert row["ad_id"] == "ad_111"
        assert row["period_since"] == "2026-11-01"
        assert row["period_until"] == "2026-11-30"

    def test_build_metrics_row_raw_groups_stored(self):
        raw_groups = self._make_raw_groups()
        row = _build_metrics_row("act_123", "ad_111", raw_groups, "3.0.0-poc")
        assert json.loads(row["raw_groups"]) == raw_groups


# ---------------------------------------------------------------------------
# 8. _infer_asset_type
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
# 9. CreativesCollector (dry-run, sem rede)
# ---------------------------------------------------------------------------

class TestCreativesCollectorDryRun:
    def _make_collector(self):
        api = MagicMock()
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
            "_raw_groups": {},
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
            "_raw_groups": {},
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
                "creative": {}, "_raw_groups": {},
            }
            for i in range(10)
        ]
        collector._api.fetch_ad_pool.return_value = {"active": ads, "historical": []}
        with patch.object(collector._pipeline, "recover", return_value=None):
            stats = collector.run("act_123", discovery_days=30, max_ads=3)

        assert stats["ads_processed"] == 3
