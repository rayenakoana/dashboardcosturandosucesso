#!/usr/bin/env python3
"""
test_audit_static.py – v2.1.0-poc
Testes estáticos (sem credenciais reais) – POC Meta Ads Creatives v2.1
"""

import io
import os
import sys
import unittest
from unittest.mock import MagicMock, patch

# Configurar variáveis de ambiente fictícias para evitar sys.exit no import
os.environ.setdefault("META_ACCESS_TOKEN", "FAKE_TOKEN_FOR_TESTS_ONLY")
os.environ.setdefault("META_AD_ACCOUNT_ID", "act_000000000000000")

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)

import audit_meta_creatives as aud


# ── Utilitários de fixtures ───────────────────────────────────────────────────

def _make_creative(**kwargs):
    base = {
        "id": "cr_001", "name": "Test Ad", "object_type": None,
        "thumbnail_url": None, "image_url": None, "image_hash": None,
        "video_id": None, "object_story_spec": None, "asset_feed_spec": None,
    }
    base.update(kwargs)
    return base


def _make_ad(ad_id="120249739183300250", status="PAUSED",
             effective_status="CAMPAIGN_PAUSED", creative=None):
    cr = creative or {"id": "cr_001"}
    return {
        "id": ad_id, "name": "Test Ad", "status": status,
        "effective_status": effective_status,
        "created_time": "2026-01-01T00:00:00+0000",
        "updated_time":  "2026-11-01T00:00:00+0000",
        "campaign_id": "cam_001", "adset_id": "adset_001",
        "campaign": {"id": "cam_001", "name": "Camp", "objective": "OUTCOME_LEADS"},
        "adset":    {"id": "adset_001", "name": "AdSet"},
        "creative": cr,
    }


def _make_insight_groups(impressions="10000", reach=None,
                          leads=None, video_p50=None, inline_ctr="1.5",
                          video_play=None, video_3s=None):
    direct = {"impressions": impressions}
    if inline_ctr is not None:
        direct["inline_link_click_ctr"] = inline_ctr
    if reach is not None:
        direct["reach"] = reach

    actions_dict = {}
    if leads is not None:
        actions_dict["actions"] = [{"action_type": "lead", "value": leads}]
    if video_p50 is not None:
        actions_dict["video_p50_watched_actions"] = [{"action_type": "video_view", "value": video_p50}]
    if video_play is not None:
        actions_dict["video_play_actions"] = [{"action_type": "video_view", "value": video_play}]

    video_3s_dict = {}
    if video_3s is not None:
        video_3s_dict["video_view_3s_actions"] = [{"action_type": "video_view", "value": video_3s}]

    return {
        "direct":               direct,
        "direct_errors":        {},
        "actions":              actions_dict or None,
        "actions_errors":       {},
        "video_3s":             video_3s_dict or None,
        "video_3s_errors":      {},
        "breakdown_age_gender": {"status": "available_with_value", "records": 4},
        "breakdown_device":     {"status": "available_with_value", "records": 2},
        "breakdown_placement":  {"status": "available_with_value", "records": 3},
        "breakdown_placement_pos": {"status": "available_with_value", "records": 5},
    }


# ── 1. Filtro de token ────────────────────────────────────────────────────────

class TestTokenFilter(unittest.TestCase):

    def _make_logger(self, token):
        import logging
        logger = logging.getLogger(f"test_tf_{id(self)}")
        logger.setLevel(logging.DEBUG)
        logger.handlers = []
        self._records = []

        class _Capture(logging.Handler):
            def emit(s, record):
                self._records.append(s.format(record))

        cap = _Capture()
        cap.addFilter(aud._TokenFilter(token))
        cap.setFormatter(logging.Formatter("%(message)s"))
        logger.addHandler(cap)
        return logger

    def test_scrubs_token_from_message(self):
        tk  = "EAASecret123"
        log = self._make_logger(tk)
        log.info("token=%s outro", tk)
        self.assertNotIn("EAASecret123", self._records[0])
        self.assertIn("[TOKEN_REDACTED]", self._records[0])

    def test_scrubs_token_from_args(self):
        tk  = "EAASecret456"
        log = self._make_logger(tk)
        log.info("token=%s", tk)
        self.assertNotIn("EAASecret456", self._records[0])

    def test_scrubs_access_token_query_param(self):
        tk  = "EAASecret789"
        log = self._make_logger(tk)
        log.info("URL=https://graph.facebook.com/v25.0/me?access_token=EAASecret789&fields=id")
        self.assertNotIn("EAASecret789", self._records[0])
        self.assertIn("[REDACTED]", self._records[0])

    def test_non_token_message_unchanged(self):
        tk  = "EAASecret000"
        log = self._make_logger(tk)
        log.info("mensagem segura sem token")
        self.assertIn("mensagem segura sem token", self._records[0])


# ── 2. Sanitização de URLs ────────────────────────────────────────────────────

class TestSafeUrl(unittest.TestCase):

    def test_removes_query_params(self):
        url = "https://graph.facebook.com/v25.0/me?access_token=EAASecret"
        result = aud._safe_url(url)
        self.assertNotIn("EAASecret", result)
        self.assertNotIn("?", result)
        self.assertIn("graph.facebook.com", result)

    def test_keeps_path(self):
        url = "https://graph.facebook.com/v25.0/act_123/ads"
        self.assertEqual(aud._safe_url(url), url)

    def test_invalid_url(self):
        self.assertEqual(aud._safe_url("not-a-url"), "[url-invalid]")

    def test_empty_scheme_returns_invalid(self):
        self.assertEqual(aud._safe_url("//host/path"), "[url-invalid]")

    def test_strip_url_params_removes_query(self):
        url = "https://scontent.fbcdn.net/image.jpg?oh=abc&oe=xyz"
        stripped = aud._strip_url_params(url)
        self.assertNotIn("oh=abc", stripped)
        self.assertNotIn("oe=xyz", stripped)
        self.assertIn("scontent.fbcdn.net", stripped)
        self.assertIn("image.jpg", stripped)

    def test_strip_url_params_no_params(self):
        url = "https://scontent.fbcdn.net/image.jpg"
        self.assertEqual(aud._strip_url_params(url), url)


# ── 3. Sanitização de erros Meta ─────────────────────────────────────────────

class TestSanitizeMetaError(unittest.TestCase):

    def test_extracts_known_fields(self):
        body = {"error": {"code": 100, "type": "OAuthException",
                           "message": "Invalid token", "error_subcode": 458}}
        r = aud._sanitize_meta_error(body)
        self.assertEqual(r["code"], 100)
        self.assertEqual(r["type"], "OAuthException")
        self.assertLessEqual(len(r["message"]), 200)

    def test_no_error_key(self):
        r = aud._sanitize_meta_error({})
        self.assertIsNone(r["code"])

    def test_message_truncated(self):
        body = {"error": {"message": "X" * 300}}
        r = aud._sanitize_meta_error(body)
        self.assertLessEqual(len(r["message"]), 200)


# ── 4. Classificação de erros API ─────────────────────────────────────────────

class TestClassifyApiError(unittest.TestCase):

    def test_permission_error_190(self):
        self.assertEqual(aud._classify_api_error({"code": 190}), "permission_error")

    def test_permission_error_10(self):
        self.assertEqual(aud._classify_api_error({"code": 10}), "permission_error")

    def test_permission_error_200(self):
        self.assertEqual(aud._classify_api_error({"code": 200}), "permission_error")

    def test_permission_error_274(self):
        self.assertEqual(aud._classify_api_error({"code": 274}), "permission_error")

    def test_temporary_error_1(self):
        self.assertEqual(aud._classify_api_error({"code": 1}), "temporary_error")

    def test_temporary_error_2(self):
        self.assertEqual(aud._classify_api_error({"code": 2}), "temporary_error")

    def test_incompatible_other(self):
        self.assertEqual(aud._classify_api_error({"code": 100}), "incompatible")

    def test_incompatible_no_code(self):
        self.assertEqual(aud._classify_api_error({}), "incompatible")


# ── 5. Validação de host de mídia ─────────────────────────────────────────────

class TestMediaHostValidation(unittest.TestCase):

    def test_authorized_fbcdn(self):
        self.assertTrue(aud._is_authorized_media_host("scontent-gru2-1.xx.fbcdn.net"))

    def test_authorized_cdninstagram(self):
        self.assertTrue(aud._is_authorized_media_host("scontent.cdninstagram.com"))

    def test_authorized_fbsbx(self):
        self.assertTrue(aud._is_authorized_media_host("static.fbsbx.com"))

    def test_authorized_facebook(self):
        self.assertTrue(aud._is_authorized_media_host("external.xx.facebook.com"))

    def test_unauthorized_external(self):
        self.assertFalse(aud._is_authorized_media_host("evil.example.com"))

    def test_unauthorized_amazonaws(self):
        self.assertFalse(aud._is_authorized_media_host("s3.amazonaws.com"))

    def test_check_media_url_ok(self):
        self.assertIsNone(aud._check_media_url("https://scontent.fbcdn.net/img.jpg"))

    def test_check_media_url_http_blocked(self):
        err = aud._check_media_url("http://scontent.fbcdn.net/img.jpg")
        self.assertIsNotNone(err)
        self.assertIn("scheme_invalido", err)

    def test_check_media_url_unauthorized_host(self):
        err = aud._check_media_url("https://evil.example.com/img.jpg")
        self.assertIsNotNone(err)
        self.assertIn("host_nao_autorizado", err)

    @patch("audit_meta_creatives._is_private_host", return_value=True)
    def test_check_media_url_private_ip_blocked(self, _mock):
        err = aud._check_media_url("https://scontent.fbcdn.net/img.jpg")
        self.assertIsNotNone(err)
        self.assertIn("host_privado", err)


# ── 6. _is_private_host ──────────────────────────────────────────────────────

class TestIsPrivateHost(unittest.TestCase):

    @patch("audit_meta_creatives.socket.getaddrinfo")
    def test_loopback_ip(self, mock_gai):
        mock_gai.return_value = [(None, None, None, None, ("127.0.0.1", 0))]
        self.assertTrue(aud._is_private_host("localhost"))

    @patch("audit_meta_creatives.socket.getaddrinfo")
    def test_private_ip(self, mock_gai):
        mock_gai.return_value = [(None, None, None, None, ("192.168.1.1", 0))]
        self.assertTrue(aud._is_private_host("internal.corp"))

    @patch("audit_meta_creatives.socket.getaddrinfo")
    def test_public_ip(self, mock_gai):
        mock_gai.return_value = [(None, None, None, None, ("1.1.1.1", 0))]
        self.assertFalse(aud._is_private_host("cloudflare.com"))

    def test_literal_loopback(self):
        self.assertTrue(aud._is_private_host("127.0.0.1"))

    def test_literal_private(self):
        self.assertTrue(aud._is_private_host("10.0.0.1"))


# ── 7. Classificação de formato de criativo ───────────────────────────────────

class TestClassifyCreative(unittest.TestCase):

    def _fmt(self, **kwargs):
        return aud.classify_creative(_make_creative(**kwargs))[0]

    def test_video_by_video_id(self):
        self.assertEqual(self._fmt(video_id="vid_001"), "VIDEO")

    def test_image_by_image_url(self):
        self.assertEqual(self._fmt(image_url="https://fbcdn.net/img.jpg"), "IMAGE")

    def test_image_by_image_hash(self):
        self.assertEqual(self._fmt(image_hash="abc123"), "IMAGE")

    def test_mixed_video_and_image(self):
        fmt = self._fmt(video_id="vid_001", image_url="https://fbcdn.net/img.jpg")
        self.assertEqual(fmt, "MIXED")

    def test_mixed_video_and_hash(self):
        fmt = self._fmt(video_id="vid_001", image_hash="abc123")
        self.assertEqual(fmt, "MIXED")

    def test_carousel_by_child_attachments(self):
        cr = _make_creative()
        cr["object_story_spec"] = {
            "link_data": {"child_attachments": [{"id": 1}, {"id": 2}]}
        }
        self.assertEqual(aud.classify_creative(cr)[0], "CAROUSEL")

    def test_flexible_by_asset_feed_spec(self):
        cr = _make_creative()
        cr["asset_feed_spec"] = {
            "images": [{"hash": "a"}, {"hash": "b"}],
            "bodies": [{"text": "copy1"}]
        }
        self.assertEqual(aud.classify_creative(cr)[0], "FLEXIBLE")

    def test_photo_object_type(self):
        self.assertEqual(self._fmt(object_type="PHOTO"), "IMAGE")

    def test_video_object_type(self):
        self.assertEqual(self._fmt(object_type="VIDEO"), "VIDEO")

    def test_share_without_evidence_is_unknown(self):
        fmt = self._fmt(object_type="SHARE")
        self.assertEqual(fmt, "UNKNOWN")

    def test_share_with_video_id_is_video(self):
        fmt = self._fmt(object_type="SHARE", video_id="vid_123")
        self.assertEqual(fmt, "VIDEO")

    def test_share_with_image_url_is_image(self):
        fmt = self._fmt(object_type="SHARE", image_url="https://fbcdn.net/img.jpg")
        self.assertEqual(fmt, "IMAGE")

    def test_no_fields_unknown(self):
        self.assertEqual(self._fmt(), "UNKNOWN")

    def test_evidence_non_empty(self):
        _, evidences = aud.classify_creative(_make_creative(video_id="vid_001"))
        self.assertTrue(len(evidences) > 0)


# ── 8. Categorização de métricas ─────────────────────────────────────────────

class TestCategorizeMetrics(unittest.TestCase):

    def _m(self, **kwargs):
        return aud.categorize_metrics(_make_insight_groups(**kwargs))

    def test_impressions_available_with_value(self):
        m = self._m(impressions="10000")
        self.assertEqual(m["impressions"]["status"], "available_with_value")
        self.assertEqual(m["impressions"]["value"], "10000")

    def test_reach_no_data(self):
        m = self._m()
        self.assertEqual(m["reach"]["status"], "no_data")

    def test_reach_available_with_value(self):
        m = self._m(reach="5000")
        self.assertEqual(m["reach"]["status"], "available_with_value")
        self.assertEqual(m["reach"]["value"], "5000")

    def test_impressions_zero(self):
        m = aud.categorize_metrics({
            "direct": {"impressions": "0"},
            "direct_errors": {}, "actions": None, "actions_errors": {},
            "video_3s": None, "video_3s_errors": {},
        })
        self.assertEqual(m["impressions"]["status"], "available_zero")
        self.assertEqual(m["impressions"]["value"], "0")

    def test_leads_no_data_when_actions_empty(self):
        m = aud.categorize_metrics({
            "direct": {"impressions": "100"},
            "direct_errors": {}, "actions": {}, "actions_errors": {},
            "video_3s": None, "video_3s_errors": {},
        })
        self.assertEqual(m["leads"]["status"], "no_data")

    def test_leads_available(self):
        m = self._m(leads="3")
        self.assertEqual(m["leads"]["status"], "available_with_value")
        self.assertEqual(m["leads"]["value"], "3")

    def test_not_tested_when_direct_none(self):
        m = aud.categorize_metrics({
            "direct": None,
            "direct_errors": {}, "actions": None, "actions_errors": {},
            "video_3s": None, "video_3s_errors": {},
        })
        self.assertEqual(m["impressions"]["status"], "not_tested")

    def test_inline_link_click_ctr_available(self):
        m = self._m(inline_ctr="2.5")
        self.assertEqual(m["inline_link_click_ctr"]["status"], "available_with_value")
        self.assertEqual(m["inline_link_click_ctr"]["value"], "2.5")

    def test_video_play_actions_available(self):
        m = self._m(video_play="500")
        self.assertEqual(m["video_play_actions"]["status"], "available_with_value")
        self.assertEqual(m["video_play_actions"]["value"], "500")

    def test_video_3s_available(self):
        m = self._m(video_3s="200")
        self.assertEqual(m["video_view_3s"]["status"], "available_with_value")
        self.assertEqual(m["video_view_3s"]["value"], "200")

    def test_video_3s_not_tested(self):
        m = aud.categorize_metrics({
            "direct": {}, "direct_errors": {},
            "actions": None, "actions_errors": {},
            "video_3s": None, "video_3s_errors": {},
        })
        self.assertEqual(m["video_view_3s"]["status"], "not_tested")

    def test_field_error_in_direct(self):
        m = aud.categorize_metrics({
            "direct": {},
            "direct_errors": {"quality_ranking": "incompatible"},
            "actions": None, "actions_errors": {},
            "video_3s": None, "video_3s_errors": {},
        })
        self.assertEqual(m["quality_ranking"]["status"], "incompatible")

    def test_breakdown_age_gender_available(self):
        m = self._m()
        self.assertEqual(m["breakdown_age_gender"]["status"], "available_with_value")
        self.assertEqual(m["breakdown_age_gender"]["records"], 4)

    def test_breakdown_placement_pos_available(self):
        m = self._m()
        self.assertEqual(m["breakdown_placement_pos"]["status"], "available_with_value")
        self.assertEqual(m["breakdown_placement_pos"]["records"], 5)

    def test_breakdown_missing_is_not_tested(self):
        m = aud.categorize_metrics({
            "direct": {}, "direct_errors": {},
            "actions": None, "actions_errors": {},
            "video_3s": None, "video_3s_errors": {},
        })
        self.assertEqual(m["breakdown_age_gender"]["status"], "not_tested")

    def test_permission_error_propagated(self):
        m = aud.categorize_metrics({
            "direct": {},
            "direct_errors": {"impressions": "permission_error"},
            "actions": None, "actions_errors": {},
            "video_3s": None, "video_3s_errors": {},
        })
        self.assertEqual(m["impressions"]["status"], "permission_error")

    def test_temporary_error_propagated(self):
        m = aud.categorize_metrics({
            "direct": {},
            "direct_errors": {"reach": "temporary_error"},
            "actions": None, "actions_errors": {},
            "video_3s": None, "video_3s_errors": {},
        })
        self.assertEqual(m["reach"]["status"], "temporary_error")

    def test_all_metrics_have_status_key(self):
        m = self._m(impressions="1000", leads="2", video_p50="300",
                    video_play="500", video_3s="100")
        for key, val in m.items():
            self.assertIn("status", val, f"Chave '{key}' sem status")

    def test_no_data_vs_not_tested_distinction(self):
        m = aud.categorize_metrics({
            "direct": {},
            "direct_errors": {}, "actions": {}, "actions_errors": {},
            "video_3s": {}, "video_3s_errors": {},
        })
        self.assertEqual(m["impressions"]["status"], "no_data")
        self.assertEqual(m["leads"]["status"], "no_data")


# ── 9. Validação de capas (mocked) ────────────────────────────────────────────

def _make_jpeg_bytes(w=300, h=300):
    h_b = h.to_bytes(2, "big")
    w_b = w.to_bytes(2, "big")
    return (
        b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
        b"\xff\xc0\x00\x11\x08" + h_b + w_b +
        b"\x03\x01\x11\x00\x02\x11\x01\x03\x11\x01"
    )


def _make_png_bytes(w=300, h=300):
    import struct, zlib
    sig = b"\x89PNG\r\n\x1a\n"
    ihdr_data = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    crc = zlib.crc32(b"IHDR" + ihdr_data) & 0xFFFFFFFF
    ihdr = struct.pack(">I", 13) + b"IHDR" + ihdr_data + struct.pack(">I", crc)
    return sig + ihdr


class TestThumbnailValidator(unittest.TestCase):

    def _make_validator(self):
        import logging
        logger = logging.getLogger(f"tv_test_{id(self)}")
        logger.addHandler(logging.NullHandler())
        return aud.ThumbnailValidator(logger)

    def test_valid_jpeg_https_authorized_host(self):
        validator = self._make_validator()
        jpeg = _make_jpeg_bytes(400, 300)

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.url = "https://scontent.fbcdn.net/image.jpg"
        mock_resp.headers = {"Content-Type": "image/jpeg"}

        def _iter_content(chunk_size=None):
            yield jpeg

        mock_resp.iter_content = _iter_content

        with patch.object(validator._session, "get", return_value=mock_resp), \
             patch("audit_meta_creatives._is_private_host", return_value=False), \
             patch.object(aud.ThumbnailValidator, "_get_dimensions_full",
                          staticmethod(lambda data: (400, 300, None))):
            r = validator.validate("https://scontent.fbcdn.net/image.jpg", "ad_001")

        self.assertTrue(r["valid"], r["issues"])
        self.assertEqual(r["mime_detected"], "image/jpeg")
        self.assertIsNotNone(r["width"])

    def test_http_url_blocked(self):
        validator = self._make_validator()
        r = validator.validate("http://scontent.fbcdn.net/image.jpg", "ad_001")
        self.assertFalse(r["valid"])
        self.assertTrue(any("scheme_invalido" in i for i in r["issues"]))

    def test_unauthorized_host_blocked(self):
        validator = self._make_validator()
        r = validator.validate("https://evil.example.com/image.jpg", "ad_001")
        self.assertFalse(r["valid"])
        self.assertTrue(any("host_nao_autorizado" in i for i in r["issues"]))

    @patch("audit_meta_creatives._is_private_host", return_value=True)
    def test_private_host_blocked(self, _mock):
        validator = self._make_validator()
        r = validator.validate("https://scontent.fbcdn.net/image.jpg", "ad_001")
        self.assertFalse(r["valid"])
        self.assertTrue(any("host_privado" in i for i in r["issues"]))

    def test_resolution_too_small(self):
        validator = self._make_validator()
        tiny_jpeg = _make_jpeg_bytes(50, 50)

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.url = "https://scontent.fbcdn.net/tiny.jpg"
        mock_resp.headers = {"Content-Type": "image/jpeg"}

        def _iter(chunk_size=None):
            yield tiny_jpeg

        mock_resp.iter_content = _iter

        with patch.object(validator._session, "get", return_value=mock_resp), \
             patch("audit_meta_creatives._is_private_host", return_value=False), \
             patch.object(aud.ThumbnailValidator, "_get_dimensions_full",
                          staticmethod(lambda data: (50, 50, None))):
            r = validator.validate("https://scontent.fbcdn.net/tiny.jpg", "ad_001")

        self.assertFalse(r["valid"])
        self.assertTrue(any("resolucao_insuficiente" in i for i in r["issues"]))

    def test_temp_file_deleted_on_success(self):
        validator = self._make_validator()
        created_files = []

        original_tempfile = __import__("tempfile").NamedTemporaryFile

        def mock_tempfile(**kwargs):
            f = original_tempfile(**kwargs)
            created_files.append(f.name)
            return f

        jpeg = _make_jpeg_bytes(400, 300)
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.url = "https://scontent.fbcdn.net/img.jpg"
        mock_resp.headers = {"Content-Type": "image/jpeg"}

        def _iter(chunk_size=None):
            yield jpeg

        mock_resp.iter_content = _iter

        with patch("audit_meta_creatives.tempfile.NamedTemporaryFile", side_effect=mock_tempfile), \
             patch.object(validator._session, "get", return_value=mock_resp), \
             patch("audit_meta_creatives._is_private_host", return_value=False), \
             patch.object(aud.ThumbnailValidator, "_get_dimensions_full",
                          staticmethod(lambda data: (400, 300, None))):
            validator.validate("https://scontent.fbcdn.net/img.jpg", "ad_001")

        for path in created_files:
            self.assertFalse(os.path.exists(path), f"Temp file não foi excluído: {path}")

    def test_validate_with_fallback_uses_image_url(self):
        validator = self._make_validator()
        jpeg = _make_jpeg_bytes(400, 300)

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.url = "https://scontent.fbcdn.net/img.jpg"
        mock_resp.headers = {"Content-Type": "image/jpeg"}

        def _iter(chunk_size=None):
            yield jpeg

        mock_resp.iter_content = _iter

        creative = {
            "thumbnail_url": None,
            "image_url": "https://scontent.fbcdn.net/img.jpg",
        }

        with patch.object(validator._session, "get", return_value=mock_resp), \
             patch("audit_meta_creatives._is_private_host", return_value=False), \
             patch.object(aud.ThumbnailValidator, "_get_dimensions_full",
                          staticmethod(lambda data: (400, 300, None))):
            r = validator.validate_with_fallback(creative, "ad_001")

        self.assertEqual(r["source_field"], "image_url")
        self.assertTrue(r["valid"], r.get("issues"))

    def test_no_url_returns_invalid(self):
        validator = self._make_validator()
        r = validator.validate_with_fallback({"thumbnail_url": None, "image_url": None}, "ad_001")
        self.assertFalse(r["valid"])
        self.assertIn("url_nao_disponivel", r["issues"])

    def test_report_contains_sanitized_url(self):
        validator = self._make_validator()
        jpeg = _make_jpeg_bytes(400, 300)

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.url = "https://scontent.fbcdn.net/img.jpg?oh=abc"
        mock_resp.headers = {"Content-Type": "image/jpeg"}

        def _iter(chunk_size=None):
            yield jpeg

        mock_resp.iter_content = _iter

        with patch.object(validator._session, "get", return_value=mock_resp), \
             patch("audit_meta_creatives._is_private_host", return_value=False), \
             patch.object(aud.ThumbnailValidator, "_get_dimensions_full",
                          staticmethod(lambda data: (400, 300, None))):
            r = validator.validate("https://scontent.fbcdn.net/img.jpg?oh=abc&oe=xyz", "ad_001")

        self.assertNotIn("oh=abc", r.get("url_sanitized", ""))
        self.assertNotIn("oe=xyz", r.get("url_sanitized", ""))

    def test_mime_detection_png(self):
        self.assertEqual(
            aud.ThumbnailValidator._detect_mime(_make_png_bytes()),
            "image/png"
        )

    def test_mime_detection_jpeg(self):
        self.assertEqual(
            aud.ThumbnailValidator._detect_mime(_make_jpeg_bytes()),
            "image/jpeg"
        )

    def test_mime_detection_unknown(self):
        self.assertEqual(
            aud.ThumbnailValidator._detect_mime(b"\x00\x01\x02\x03"),
            "application/octet-stream"
        )


# ── 10. Seleção diversificada de anúncios ─────────────────────────────────────

class TestSelectDiverseAds(unittest.TestCase):

    def _pool(self, active_fmts, hist_fmts):
        def _ad(fmt, idx, bucket):
            if fmt == "VIDEO":
                creative = {"id": f"cr_{bucket}_{idx}", "video_id": f"vid_{idx}"}
            elif fmt == "IMAGE":
                creative = {"id": f"cr_{bucket}_{idx}", "image_url": "https://fbcdn.net/img.jpg"}
            elif fmt == "CAROUSEL":
                creative = {
                    "id": f"cr_{bucket}_{idx}",
                    "object_story_spec": {
                        "link_data": {"child_attachments": [{"id": 1}, {"id": 2}]}
                    }
                }
            else:
                creative = {"id": f"cr_{bucket}_{idx}"}
            return _make_ad(ad_id=f"ad_{bucket}_{idx}", creative=creative)

        return {
            "active":    [_ad(f, i, "a") for i, f in enumerate(active_fmts)],
            "historical": [_ad(f, i, "h") for i, f in enumerate(hist_fmts)],
        }

    def test_respects_limit(self):
        pool = self._pool(["VIDEO", "IMAGE", "CAROUSEL"], ["VIDEO", "IMAGE"])
        result = aud.select_diverse_ads(pool, limit=3)
        self.assertLessEqual(len(result), 3)

    def test_guarantees_min_historical(self):
        pool = self._pool(
            ["VIDEO", "IMAGE", "CAROUSEL", "VIDEO", "IMAGE"],
            ["IMAGE", "VIDEO"],
        )
        result = aud.select_diverse_ads(pool, limit=5)
        hist_ids = {ad["id"] for ad in pool["historical"]}
        hist_in_result = sum(1 for ad in result if ad["id"] in hist_ids)
        self.assertGreaterEqual(hist_in_result, aud._MIN_HISTORICAL_ADS)

    def test_no_active_uses_historical(self):
        pool = self._pool([], ["VIDEO", "IMAGE"])
        result = aud.select_diverse_ads(pool, limit=5)
        self.assertEqual(len(result), 2)

    def test_no_historical_uses_active(self):
        pool = self._pool(["VIDEO", "IMAGE"], [])
        result = aud.select_diverse_ads(pool, limit=5)
        self.assertGreater(len(result), 0)

    def test_pool_dict_accepted(self):
        pool = self._pool(["VIDEO", "IMAGE"], ["CAROUSEL"])
        result = aud.select_diverse_ads(pool, limit=3)
        self.assertIsInstance(result, list)

    def test_active_does_not_fill_entire_pool(self):
        pool = self._pool(["VIDEO"] * 10, ["IMAGE", "CAROUSEL"])
        result = aud.select_diverse_ads(pool, limit=5)
        hist_ids = {ad["id"] for ad in pool["historical"]}
        hist_in_result = sum(1 for ad in result if ad["id"] in hist_ids)
        self.assertGreaterEqual(hist_in_result, aud._MIN_HISTORICAL_ADS)


# ── 11. Estrutura do relatório ────────────────────────────────────────────────

class TestBuildReport(unittest.TestCase):

    def _entry(self):
        creative    = _make_creative(video_id="vid_001")
        cr_ext      = {"object_story_spec": None, "asset_feed_spec": None}
        thumb       = {"valid": True, "issues": [], "source_field": "thumbnail_url",
                       "url_sanitized": "https://scontent.fbcdn.net/img.jpg"}
        raw_groups  = _make_insight_groups(impressions="5000", leads="2")
        insights_raw = {"_raw_groups": raw_groups, "_period": {"date_preset": "lifetime"}}
        return aud.build_ad_entry(
            _make_ad(), creative, "creative", cr_ext, thumb, insights_raw
        )

    def test_report_top_level_keys(self):
        account = {"id": "123", "name": "CS", "account_status": 1,
                   "currency": "BRL", "timezone_name": "America/Sao_Paulo"}
        entry = self._entry()
        report = aud.build_report(account, "v25.0", "v25.0",
                                  [entry], 50, [], [])
        self.assertIn("poc_meta_v2", report)
        self.assertEqual(report["poc_meta_v2"]["api_version_requested"], "v25.0")
        self.assertEqual(report["poc_meta_v2"]["api_version_reported"],  "v25.0")

    def test_no_token_in_report(self):
        import json
        account = {"id": "123", "name": "CS", "account_status": 1,
                   "currency": "BRL", "timezone_name": "America/Sao_Paulo"}
        entry = self._entry()
        report = aud.build_report(account, "v25.0", "v25.0",
                                  [entry], 50, [], [])
        report_str = json.dumps(report)
        self.assertNotIn("FAKE_TOKEN_FOR_TESTS_ONLY", report_str)
        self.assertNotIn("EAA", report_str)

    def test_ad_entry_format(self):
        entry = self._entry()
        self.assertIn("ad_id", entry)
        self.assertIn("creative", entry)
        self.assertIn("metrics", entry)
        self.assertEqual(entry["creative"]["format"], "VIDEO")

    def test_metrics_have_status_value_format(self):
        entry = self._entry()
        for key, val in entry["metrics"].items():
            self.assertIsInstance(val, dict, f"Métrica '{key}' deve ser dict")
            self.assertIn("status", val, f"Métrica '{key}' sem status")

    def test_creative_source_recorded(self):
        entry = self._entry()
        self.assertEqual(entry["creative"]["creative_source"], "creative")

    def test_no_signed_cdn_urls_in_report(self):
        import json
        creative = _make_creative(
            image_url="https://scontent.fbcdn.net/img.jpg?oh=SIGNED&oe=TOKEN"
        )
        cr_ext = {"object_story_spec": None, "asset_feed_spec": None}
        thumb  = {"valid": True, "issues": [], "source_field": "image_url",
                  "url_sanitized": "https://scontent.fbcdn.net/img.jpg"}
        raw_groups  = _make_insight_groups(impressions="1000")
        insights_raw = {"_raw_groups": raw_groups, "_period": {"date_preset": "lifetime"}}
        entry = aud.build_ad_entry(
            _make_ad(), creative, "creative", cr_ext, thumb, insights_raw
        )
        entry_str = json.dumps(entry)
        self.assertNotIn("SIGNED", entry_str)
        self.assertNotIn("oh=", entry_str)

    def test_insights_period_in_entry(self):
        entry = self._entry()
        self.assertIn("insights_period", entry)

    def test_thumbnail_validation_in_entry(self):
        entry = self._entry()
        self.assertIn("thumbnail_validation", entry)
        self.assertTrue(entry["thumbnail_validation"]["valid"])


# ── 12. MetaAPIClient – inicialização segura ──────────────────────────────────

class TestMetaAPIClientInit(unittest.TestCase):

    def _make_client(self):
        import logging
        logger = logging.getLogger(f"cli_test_{id(self)}")
        logger.addHandler(logging.NullHandler())
        return aud.MetaAPIClient(
            "EAAFakeToken", "act_000000000000000", "v25.0", logger
        )

    def test_no_token_in_url(self):
        client = self._make_client()
        self.assertNotIn("EAAFakeToken", client._base)

    def test_bearer_in_session_headers(self):
        client = self._make_client()
        auth = client._session.headers.get("Authorization", "")
        self.assertTrue(auth.startswith("Bearer "), f"Header: {auth}")

    def test_api_version_reported_starts_none(self):
        client = self._make_client()
        self.assertIsNone(client.api_version_reported)

    def test_exec_start_initialized(self):
        client = self._make_client()
        self.assertIsNotNone(client._exec_start)
        self.assertGreater(client._exec_start, 0)

    def test_base_url_uses_requested_version(self):
        client = self._make_client()
        self.assertIn("v25.0", client._base)

    def test_timeout_raises_on_exceeded(self):
        import time
        import logging
        logger = logging.getLogger(f"timeout_test_{id(self)}")
        logger.addHandler(logging.NullHandler())
        client = aud.MetaAPIClient(
            "EAAFakeToken", "act_000000000000000", "v25.0", logger,
            exec_start=time.monotonic() - (aud._MAX_EXEC_SECONDS + 10),
        )
        with self.assertRaises(RuntimeError):
            client._check_timeout()

    def test_facebook_api_version_header_stored(self):
        import logging
        logger = logging.getLogger(f"hdr_test_{id(self)}")
        logger.addHandler(logging.NullHandler())
        client = aud.MetaAPIClient(
            "EAAFakeToken", "act_000000000000000", "v25.0", logger
        )

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.headers = {"facebook-api-version": "v25.0"}
        mock_resp.json.return_value = {"id": "user_123", "name": "Test"}

        with patch.object(client._session, "get", return_value=mock_resp):
            client._get("me", {"fields": "id"})

        self.assertEqual(client.api_version_reported, "v25.0")

    def test_xfbrev_header_not_stored(self):
        """Deve ler facebook-api-version, não x-fb-rev."""
        import logging
        logger = logging.getLogger(f"xfbrev_test_{id(self)}")
        logger.addHandler(logging.NullHandler())
        client = aud.MetaAPIClient(
            "EAAFakeToken", "act_000000000000000", "v25.0", logger
        )

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.headers = {"x-fb-rev": "1234567"}
        mock_resp.json.return_value = {"id": "user_123"}

        with patch.object(client._session, "get", return_value=mock_resp):
            client._get("me", {"fields": "id"})

        # x-fb-rev não deve ser armazenado como api_version_reported
        self.assertIsNone(client.api_version_reported)


# ── 13. Sanitização e datas ───────────────────────────────────────────────────

class TestExceptionSanitization(unittest.TestCase):

    def test_safe_url_strips_token_from_query(self):
        url = "https://graph.facebook.com/v25.0/me?access_token=EAASecret&fields=id"
        safe = aud._safe_url(url)
        self.assertNotIn("EAASecret", safe)

    def test_make_date_params_explicit(self):
        p = aud._make_date_params("2026-01-01", "2026-11-30")
        import json
        self.assertIn("time_range", p)
        tr = json.loads(p["time_range"])
        self.assertEqual(tr["since"], "2026-01-01")
        self.assertEqual(tr["until"], "2026-11-30")

    def test_make_date_params_lifetime(self):
        p = aud._make_date_params(None, None)
        self.assertIn("date_preset", p)
        self.assertEqual(p["date_preset"], "lifetime")

    def test_make_date_params_partial_falls_back(self):
        p = aud._make_date_params("2026-01-01", None)
        self.assertIn("date_preset", p)


# ── 14. Extração de criativo do pool ─────────────────────────────────────────

class TestExtractCreativeFromPoolAd(unittest.TestCase):

    def test_creative_primary_over_adcreatives(self):
        ad = {
            "creative": {"id": "cr_primary", "video_id": "vid_001"},
            "adcreatives": {"data": [{"id": "cr_fallback", "image_url": "https://x.fbcdn.net/img.jpg"}]},
        }
        cr, source = aud._extract_creative_from_pool_ad(ad)
        self.assertEqual(cr["id"], "cr_primary")
        self.assertEqual(source, "creative")

    def test_adcreatives_fallback_when_no_creative(self):
        ad = {
            "adcreatives": {"data": [{"id": "cr_fallback", "image_url": "https://x.fbcdn.net/img.jpg"}]},
        }
        cr, source = aud._extract_creative_from_pool_ad(ad)
        self.assertEqual(cr["id"], "cr_fallback")
        self.assertEqual(source, "adcreatives")

    def test_empty_creative_uses_fallback(self):
        ad = {
            "creative": {},
            "adcreatives": {"data": [{"id": "cr_fb", "video_id": "v1"}]},
        }
        cr, source = aud._extract_creative_from_pool_ad(ad)
        self.assertEqual(source, "adcreatives")

    def test_no_creative_at_all(self):
        cr, source = aud._extract_creative_from_pool_ad({"id": "ad_001"})
        self.assertEqual(source, "none")
        self.assertEqual(cr, {})


if __name__ == "__main__":
    loader = unittest.TestLoader()
    suite  = loader.loadTestsFromModule(__import__("__main__"))
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    sys.exit(0 if result.wasSuccessful() else 1)
