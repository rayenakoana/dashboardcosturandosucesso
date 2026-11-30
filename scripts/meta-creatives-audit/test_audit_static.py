#!/usr/bin/env python3
"""
test_audit_static.py – v2.2.0-poc
Testes estáticos (sem credenciais reais) – POC Meta Ads Creatives v2.2
"""

import io
import os
import socket
import struct
import sys
import unittest
import zlib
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
    """
    v2.2: video_3s adicionado a actions[action_type=video_view].
    video_3s_dict / video_3s_errors removidos (campo rejeitado pela API).
    Breakdowns incluem 'data' (lista).
    """
    direct = {"impressions": impressions}
    if inline_ctr is not None:
        direct["inline_link_click_ctr"] = inline_ctr
    if reach is not None:
        direct["reach"] = reach

    actions_list = []
    if leads is not None:
        actions_list.append({"action_type": "lead", "value": leads})
    if video_3s is not None:
        # v2.2: views de 3s = actions[action_type=video_view]
        actions_list.append({"action_type": "video_view", "value": video_3s})

    actions_dict = {}
    if actions_list:
        actions_dict["actions"] = actions_list
    if video_p50 is not None:
        actions_dict["video_p50_watched_actions"] = [{"action_type": "video_view",
                                                       "value": video_p50}]
    if video_play is not None:
        actions_dict["video_play_actions"] = [{"action_type": "video_view",
                                                "value": video_play}]

    return {
        "direct":               direct,
        "direct_errors":        {},
        "actions":              actions_dict or None,
        "actions_errors":       {},
        # v2.2: sem video_3s / video_3s_errors (campo removido)
        "breakdown_age_gender": {"status": "available_with_value", "records": 4, "data": []},
        "breakdown_device":     {"status": "available_with_value", "records": 2, "data": []},
        "breakdown_placement":  {"status": "available_with_value", "records": 3, "data": []},
        "breakdown_placement_pos": {"status": "available_with_value", "records": 5, "data": []},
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

    @patch("audit_meta_creatives._is_private_host", return_value=False)
    def test_check_media_url_ok(self, _mock):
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

    @patch("audit_meta_creatives.socket.getaddrinfo",
           side_effect=socket.gaierror("Name or service not known"))
    def test_dns_failure_returns_true_fail_safe(self, _mock):
        """v2.2: falha DNS → fail safe → retorna True (bloqueia)."""
        result = aud._is_private_host("nxdomain-host-that-does-not-exist.example")
        self.assertTrue(result, "DNS failure should return True (fail safe)")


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

    # ── CORREÇÕES v2.2 ────────────────────────────────────────────────────────
    # video_id + image_url → VIDEO (image pode ser thumbnail; não MIXED sem asset_feed_spec)
    def test_mixed_video_and_image(self):
        fmt = self._fmt(video_id="vid_001", image_url="https://fbcdn.net/img.jpg")
        self.assertEqual(fmt, "VIDEO")  # v2.2: era MIXED, agora VIDEO

    # video_id + image_hash → VIDEO (image_hash pode ser thumbnail)
    def test_mixed_video_and_hash(self):
        fmt = self._fmt(video_id="vid_001", image_hash="abc123")
        self.assertEqual(fmt, "VIDEO")  # v2.2: era MIXED, agora VIDEO

    def test_carousel_by_child_attachments(self):
        cr = _make_creative()
        cr["object_story_spec"] = {
            "link_data": {"child_attachments": [{"id": 1}, {"id": 2}]}
        }
        self.assertEqual(aud.classify_creative(cr)[0], "CAROUSEL")

    # images=[2]+bodies=[1] sem ad_formats multi-tipo → IMAGE (não FLEXIBLE)
    def test_flexible_by_asset_feed_spec(self):
        cr = _make_creative()
        cr["asset_feed_spec"] = {
            "images": [{"hash": "a"}, {"hash": "b"}],
            "bodies": [{"text": "copy1"}]
        }
        self.assertEqual(aud.classify_creative(cr)[0], "IMAGE")  # v2.2: era FLEXIBLE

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

    # ── NOVOS testes v2.2 ─────────────────────────────────────────────────────

    def test_mixed_via_asset_feed_spec_videos_and_images(self):
        """MIXED somente via asset_feed_spec.videos[] + asset_feed_spec.images[]."""
        cr = _make_creative()
        cr["asset_feed_spec"] = {
            "videos": [{"video_id": "vid_001"}],
            "images": [{"hash": "hash_001"}],
        }
        self.assertEqual(aud.classify_creative(cr)[0], "MIXED")

    def test_flexible_via_ad_formats_multiple_types(self):
        """FLEXIBLE somente por ad_formats com múltiplos tipos distintos."""
        cr = _make_creative()
        cr["asset_feed_spec"] = {
            "ad_formats": ["SINGLE_IMAGE", "SINGLE_VIDEO"],
        }
        self.assertEqual(aud.classify_creative(cr)[0], "FLEXIBLE")

    def test_video_with_cover_image_not_mixed(self):
        """video_id + image_url sem asset_feed_spec → VIDEO (imagem = thumbnail)."""
        cr = _make_creative(
            video_id="vid_001",
            image_url="https://scontent.fbcdn.net/thumb.jpg",
        )
        fmt, evidences = aud.classify_creative(cr)
        self.assertEqual(fmt, "VIDEO")
        self.assertTrue(any("thumbnail" in e for e in evidences),
                        f"Evidence should mention thumbnail: {evidences}")

    def test_multiple_texts_not_flexible(self):
        """bodies=3, images=0 sozinhos não comprovam FLEXIBLE."""
        cr = _make_creative()
        cr["asset_feed_spec"] = {
            "bodies": [{"text": "copy1"}, {"text": "copy2"}, {"text": "copy3"}],
        }
        fmt = aud.classify_creative(cr)[0]
        self.assertNotEqual(fmt, "FLEXIBLE",
                            "Multiple text bodies alone should not classify as FLEXIBLE")

    def test_single_ad_format_not_flexible(self):
        """ad_formats com apenas 1 tipo → não FLEXIBLE."""
        cr = _make_creative()
        cr["asset_feed_spec"] = {
            "images": [{"hash": "a"}],
            "ad_formats": ["SINGLE_IMAGE"],
        }
        fmt = aud.classify_creative(cr)[0]
        self.assertNotEqual(fmt, "FLEXIBLE")

    def test_asset_feed_spec_videos_only_is_video(self):
        """asset_feed_spec.videos sem images → VIDEO."""
        cr = _make_creative()
        cr["asset_feed_spec"] = {
            "videos": [{"video_id": "vid_001"}],
        }
        self.assertEqual(aud.classify_creative(cr)[0], "VIDEO")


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
        })
        self.assertEqual(m["impressions"]["status"], "available_zero")
        self.assertEqual(m["impressions"]["value"], "0")

    def test_leads_no_data_when_actions_empty(self):
        m = aud.categorize_metrics({
            "direct": {"impressions": "100"},
            "direct_errors": {}, "actions": {}, "actions_errors": {},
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
        """v2.2: video_view_3s extraído de actions[action_type=video_view]."""
        m = self._m(video_3s="200")
        self.assertEqual(m["video_view_3s"]["status"], "available_with_value")
        self.assertEqual(m["video_view_3s"]["value"], "200")

    def test_video_3s_not_tested(self):
        """v2.2: actions=None → video_view_3s not_tested."""
        m = aud.categorize_metrics({
            "direct": {}, "direct_errors": {},
            "actions": None, "actions_errors": {},
        })
        self.assertEqual(m["video_view_3s"]["status"], "not_tested")

    def test_field_error_in_direct(self):
        m = aud.categorize_metrics({
            "direct": {},
            "direct_errors": {"quality_ranking": "incompatible"},
            "actions": None, "actions_errors": {},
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
        })
        self.assertEqual(m["breakdown_age_gender"]["status"], "not_tested")

    def test_permission_error_propagated(self):
        m = aud.categorize_metrics({
            "direct": {},
            "direct_errors": {"impressions": "permission_error"},
            "actions": None, "actions_errors": {},
        })
        self.assertEqual(m["impressions"]["status"], "permission_error")

    def test_temporary_error_propagated(self):
        m = aud.categorize_metrics({
            "direct": {},
            "direct_errors": {"reach": "temporary_error"},
            "actions": None, "actions_errors": {},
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
        })
        self.assertEqual(m["impressions"]["status"], "no_data")
        self.assertEqual(m["leads"]["status"], "no_data")

    # ── NOVOS testes v2.2 ─────────────────────────────────────────────────────

    def test_ranking_unknown_not_available_with_value(self):
        """v2.2: 'UNKNOWN' ranking → status 'available_unknown' (não 'available_with_value')."""
        m = aud.categorize_metrics({
            "direct": {"quality_ranking": "UNKNOWN",
                       "engagement_rate_ranking": "UNKNOWN"},
            "direct_errors": {},
            "actions": None, "actions_errors": {},
        })
        self.assertEqual(m["quality_ranking"]["status"], "available_unknown",
                         "UNKNOWN string should produce available_unknown, not available_with_value")
        self.assertEqual(m["engagement_rate_ranking"]["status"], "available_unknown")

    def test_ranking_above_average_is_available_with_value(self):
        """Rankings não-UNKNOWN → available_with_value."""
        m = aud.categorize_metrics({
            "direct": {"quality_ranking": "ABOVE_AVERAGE",
                       "conversion_rate_ranking": "AVERAGE"},
            "direct_errors": {},
            "actions": None, "actions_errors": {},
        })
        self.assertEqual(m["quality_ranking"]["status"], "available_with_value")
        self.assertEqual(m["conversion_rate_ranking"]["status"], "available_with_value")

    def test_breakdown_data_field_present(self):
        """v2.2: breakdowns incluem campo 'data' (pode ser lista ou None)."""
        m = self._m()
        bd = m["breakdown_age_gender"]
        self.assertIn("data", bd, "Breakdown deve ter campo 'data'")

    def test_clicks_and_cpc_available(self):
        """v2.2: clicks e cpc adicionados ao grupo direto."""
        m = aud.categorize_metrics({
            "direct": {"clicks": "150", "cpc": "0.45"},
            "direct_errors": {},
            "actions": None, "actions_errors": {},
        })
        self.assertIn("clicks", m)
        self.assertIn("cpc", m)
        self.assertEqual(m["clicks"]["status"], "available_with_value")
        self.assertEqual(m["cpc"]["status"], "available_with_value")

    def test_outbound_clicks_ctr_available(self):
        """v2.2: outbound_clicks_ctr adicionado ao grupo direto."""
        m = aud.categorize_metrics({
            "direct": {"outbound_clicks_ctr": "1.23"},
            "direct_errors": {},
            "actions": None, "actions_errors": {},
        })
        self.assertIn("outbound_clicks_ctr", m)
        self.assertEqual(m["outbound_clicks_ctr"]["status"], "available_with_value")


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
    sig = b"\x89PNG\r\n\x1a\n"
    ihdr_data = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    crc = zlib.crc32(b"IHDR" + ihdr_data) & 0xFFFFFFFF
    ihdr = struct.pack(">I", 13) + b"IHDR" + ihdr_data + struct.pack(">I", crc)
    return sig + ihdr


def _make_real_png_bytes(w=300, h=300):
    """Gera PNG real válido para Pillow (com chunk IDAT)."""
    try:
        from PIL import Image
        buf = io.BytesIO()
        img = Image.new("RGB", (w, h), color=(128, 64, 32))
        img.save(buf, format="PNG")
        return buf.getvalue()
    except ImportError:
        return _make_png_bytes(w, h)


class TestThumbnailValidator(unittest.TestCase):

    def _make_validator(self):
        import logging
        logger = logging.getLogger(f"tv_test_{id(self)}")
        logger.addHandler(logging.NullHandler())
        return aud.ThumbnailValidator(logger)

    def _mock_200(self, data: bytes, content_type: str = "image/jpeg"):
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.headers = {"Content-Type": content_type}

        def _iter_content(chunk_size=None):
            yield data

        mock_resp.iter_content = _iter_content
        return mock_resp

    def test_valid_jpeg_https_authorized_host(self):
        validator = self._make_validator()
        jpeg = _make_jpeg_bytes(400, 300)
        mock_resp = self._mock_200(jpeg)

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
        mock_resp = self._mock_200(tiny_jpeg)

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
        mock_resp = self._mock_200(jpeg)

        with patch("audit_meta_creatives.tempfile.NamedTemporaryFile",
                   side_effect=mock_tempfile), \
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
        mock_resp = self._mock_200(jpeg)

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
        mock_resp = self._mock_200(jpeg)

        with patch.object(validator._session, "get", return_value=mock_resp), \
             patch("audit_meta_creatives._is_private_host", return_value=False), \
             patch.object(aud.ThumbnailValidator, "_get_dimensions_full",
                          staticmethod(lambda data: (400, 300, None))):
            r = validator.validate(
                "https://scontent.fbcdn.net/img.jpg?oh=abc&oe=xyz", "ad_001"
            )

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

    # ── NOVOS testes v2.2 ─────────────────────────────────────────────────────

    def test_redirect_to_unauthorized_domain_blocked(self):
        """v2.2: redirect para domínio não autorizado deve ser bloqueado."""
        validator = self._make_validator()

        redirect_resp = MagicMock()
        redirect_resp.status_code = 301
        redirect_resp.headers = {"Location": "https://evil.example.com/img.jpg",
                                  "Content-Type": ""}
        redirect_resp.close = MagicMock()

        with patch.object(validator._session, "get", return_value=redirect_resp), \
             patch("audit_meta_creatives._is_private_host", return_value=False):
            # URL original é autorizada
            data, status, ct, final_url = validator._download(
                "https://scontent.fbcdn.net/image.jpg"
            )

        # Deve retornar None pois destino do redirect é domínio não autorizado
        self.assertIsNone(data)

    def test_dns_resolution_failure_blocks_download(self):
        """v2.2: host com DNS falho → _is_private_host retorna True → bloqueia."""
        validator = self._make_validator()
        with patch("audit_meta_creatives.socket.getaddrinfo",
                   side_effect=socket.gaierror("NXDOMAIN")):
            # 'scontent.fbcdn.net' passaria na checagem de host autorizado,
            # mas DNS falha → _is_private_host retorna True → bloqueia
            result = aud._is_private_host("scontent.fbcdn.net")
        self.assertTrue(result)

    def test_content_type_mismatch_recorded(self):
        """v2.2: Content-Type jpeg no header mas bytes são PNG → mismatch registrado."""
        validator = self._make_validator()
        png_bytes = _make_png_bytes(300, 300)
        # Header diz jpeg, bytes são PNG
        mock_resp = self._mock_200(png_bytes, content_type="image/jpeg")

        with patch.object(validator._session, "get", return_value=mock_resp), \
             patch("audit_meta_creatives._is_private_host", return_value=False), \
             patch.object(aud.ThumbnailValidator, "_get_dimensions_full",
                          staticmethod(lambda data: (300, 300, None))):
            r = validator.validate("https://scontent.fbcdn.net/img.jpg", "ad_001")

        mismatch_issues = [i for i in r.get("issues", [])
                           if "content_type_mismatch" in i]
        self.assertTrue(len(mismatch_issues) > 0,
                        f"Mismatch não registrado. Issues: {r.get('issues')}")
        # Mismatch é aviso, não falha fatal
        self.assertFalse(r.get("content_type_match"))

    def test_truly_corrupted_image_recorded(self):
        """v2.2: bytes JPEG corrompidos → Pillow falha → imagem_invalida registrado."""
        validator = self._make_validator()
        # Bytes com assinatura JPEG mas truncados/corrompidos
        fake_jpeg = b"\xff\xd8\xff\xe0\x00\x00JUNK_CORRUPTED_DATA"
        mock_resp = self._mock_200(fake_jpeg, content_type="image/jpeg")

        with patch.object(validator._session, "get", return_value=mock_resp), \
             patch("audit_meta_creatives._is_private_host", return_value=False):
            r = validator.validate("https://scontent.fbcdn.net/corrupt.jpg", "ad_001")

        # Se Pillow disponível: imagem_invalida. Se não: outra issue ou dimensoes_nao_lidas
        if aud._PILLOW:
            issues = r.get("issues", [])
            has_invalid = any("imagem_invalida" in i or "dimensoes_nao_lidas" in i
                              for i in issues)
            self.assertTrue(has_invalid or not r["valid"],
                            f"JPEG corrompido deveria falhar. Issues: {issues}")

    def test_fallback_after_403(self):
        """v2.2: thumbnail retorna 403 → tenta image_url."""
        validator = self._make_validator()
        jpeg = _make_jpeg_bytes(400, 300)

        thumb_404_resp = MagicMock()
        thumb_404_resp.status_code = 403
        thumb_404_resp.headers = {"Content-Type": ""}
        thumb_404_resp.close = MagicMock()

        image_ok_resp = self._mock_200(jpeg)

        creative = {
            "thumbnail_url": "https://scontent.fbcdn.net/thumb.jpg",
            "image_url":     "https://scontent.fbcdn.net/img.jpg",
        }

        call_count = [0]

        def _side_effect(url, **kwargs):
            call_count[0] += 1
            if "thumb" in url:
                return thumb_404_resp
            return image_ok_resp

        with patch.object(validator._session, "get", side_effect=_side_effect), \
             patch("audit_meta_creatives._is_private_host", return_value=False), \
             patch.object(aud.ThumbnailValidator, "_get_dimensions_full",
                          staticmethod(lambda data: (400, 300, None))):
            r = validator.validate_with_fallback(creative, "ad_001")

        self.assertEqual(r["source_field"], "image_url",
                         "Após 403 no thumbnail, deveria usar image_url")

    def test_fallback_after_404(self):
        """v2.2: thumbnail retorna 404 → tenta image_url."""
        validator = self._make_validator()
        jpeg = _make_jpeg_bytes(400, 300)

        thumb_404_resp = MagicMock()
        thumb_404_resp.status_code = 404
        thumb_404_resp.headers = {"Content-Type": ""}
        thumb_404_resp.close = MagicMock()

        image_ok_resp = self._mock_200(jpeg)

        creative = {
            "thumbnail_url": "https://scontent.fbcdn.net/thumb.jpg",
            "image_url":     "https://scontent.fbcdn.net/img.jpg",
        }

        def _side_effect(url, **kwargs):
            if "thumb" in url:
                return thumb_404_resp
            return image_ok_resp

        with patch.object(validator._session, "get", side_effect=_side_effect), \
             patch("audit_meta_creatives._is_private_host", return_value=False), \
             patch.object(aud.ThumbnailValidator, "_get_dimensions_full",
                          staticmethod(lambda data: (400, 300, None))):
            r = validator.validate_with_fallback(creative, "ad_001")

        self.assertEqual(r["source_field"], "image_url",
                         "Após 404 no thumbnail, deveria usar image_url")

    def test_valid_png_real_pillow_in_memory(self):
        """v2.2: PNG real (com Pillow) deve passar na validação completa."""
        import importlib
        if not importlib.util.find_spec("PIL"):
            self.skipTest("Pillow não instalado")

        validator = self._make_validator()
        png_bytes = _make_real_png_bytes(300, 300)
        mock_resp = self._mock_200(png_bytes, content_type="image/png")

        with patch.object(validator._session, "get", return_value=mock_resp), \
             patch("audit_meta_creatives._is_private_host", return_value=False):
            r = validator.validate("https://scontent.fbcdn.net/img.png", "ad_001")

        self.assertEqual(r["mime_detected"], "image/png")
        # Verifica que dimensões foram lidas corretamente
        self.assertIsNotNone(r.get("width"))
        self.assertIsNotNone(r.get("height"))
        # Se não há issues fatais, deve ser válido
        fatal = [i for i in r.get("issues", [])
                 if "content_type_mismatch" not in i]
        if not fatal:
            self.assertTrue(r["valid"], f"PNG real deveria ser válido. Issues: {r['issues']}")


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

    def test_delivery_fields_in_entry(self):
        """v2.2: delivery_has_history e delivery_note presentes."""
        creative     = _make_creative(video_id="vid_001")
        cr_ext       = {"object_story_spec": None, "asset_feed_spec": None}
        thumb        = {"valid": True, "issues": [], "source_field": "thumbnail_url"}
        raw_groups   = _make_insight_groups(impressions="1000")
        insights_raw = {"_raw_groups": raw_groups, "_period": {"date_preset": "lifetime"}}
        ad = _make_ad()
        ad["_has_historical_delivery"] = True
        ad["_delivery_note"] = "entrega_historica_confirmada_via_insights"
        entry = aud.build_ad_entry(ad, creative, "creative", cr_ext, thumb, insights_raw)
        self.assertIn("delivery_has_history", entry)
        self.assertIn("delivery_note", entry)
        self.assertTrue(entry["delivery_has_history"])

    def test_format_analysis_in_creative(self):
        """v2.2: creative inclui format_analysis (analyze_creative)."""
        entry = self._entry()
        self.assertIn("format_analysis", entry["creative"])
        fa = entry["creative"]["format_analysis"]
        self.assertIn("media_format", fa)
        self.assertIn("is_dynamic", fa)
        self.assertIn("text_variations", fa)

    def test_version_is_v22(self):
        """v2.2: versão reportada no relatório é 2.2.0-poc."""
        account = {"id": "123", "name": "CS", "account_status": 1,
                   "currency": "BRL", "timezone_name": "America/Sao_Paulo"}
        entry = self._entry()
        report = aud.build_report(account, "v25.0", "v25.0", [entry], 10, [], [])
        self.assertEqual(report["poc_meta_v2"]["version"], "2.2.0-poc")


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

    def test_request_limit_raises(self):
        """v2.2: request_count > _MAX_REQUESTS → RuntimeError."""
        client = self._make_client()
        client.request_count = aud._MAX_REQUESTS + 1
        with self.assertRaises(RuntimeError) as ctx:
            client._check_timeout()
        self.assertIn("requisições", str(ctx.exception).lower())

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

    def test_make_date_params_invalid_format_raises(self):
        """v2.2: data inválida levanta ValueError."""
        with self.assertRaises(ValueError):
            aud._make_date_params("01/01/2026", "2026-11-30")

    def test_make_date_params_invalid_until_raises(self):
        with self.assertRaises(ValueError):
            aud._make_date_params("2026-01-01", "2026/11/30")


# ── 14. Extração de criativo do pool ─────────────────────────────────────────

class TestExtractCreativeFromPoolAd(unittest.TestCase):

    def test_creative_primary_over_adcreatives(self):
        ad = {
            "creative": {"id": "cr_primary", "video_id": "vid_001"},
            "adcreatives": {"data": [{"id": "cr_fallback",
                                       "image_url": "https://x.fbcdn.net/img.jpg"}]},
        }
        cr, source = aud._extract_creative_from_pool_ad(ad)
        self.assertEqual(cr["id"], "cr_primary")
        self.assertEqual(source, "creative")

    def test_adcreatives_fallback_when_no_creative(self):
        ad = {
            "adcreatives": {"data": [{"id": "cr_fallback",
                                       "image_url": "https://x.fbcdn.net/img.jpg"}]},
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


# ── 15. Conta – campo business removido ──────────────────────────────────────

class TestAccountQuery(unittest.TestCase):
    """v2.2: campo 'business' deve estar ausente da query de conta (HTTP 400 code 100)."""

    def test_no_business_field_in_account_query(self):
        """get_account_info não deve enviar 'business' como campo."""
        import logging
        logger = logging.getLogger(f"acc_test_{id(self)}")
        logger.addHandler(logging.NullHandler())
        client = aud.MetaAPIClient(
            "EAAFakeToken", "act_000000000000000", "v25.0", logger
        )

        captured_params = {}

        def _mock_get(url, params=None, timeout=None, **kwargs):
            captured_params.update(params or {})
            mock = MagicMock()
            mock.status_code = 200
            mock.headers     = {}
            mock.json.return_value = {"id": "000000000000000", "name": "CS"}
            return mock

        with patch.object(client._session, "get", side_effect=_mock_get):
            client.get_account_info()

        fields_sent = captured_params.get("fields", "")
        self.assertNotIn("business", fields_sent,
                         f"Campo 'business' não deve ser enviado. Fields: {fields_sent}")
        self.assertIn("account_status", fields_sent)
        self.assertIn("currency", fields_sent)


# ── 16. Histórico via insights ────────────────────────────────────────────────

class TestFetchHistoricalViaInsights(unittest.TestCase):
    """v2.2: histórico buscado via /account/insights level=ad (não effective_status agrupado)."""

    def _make_client(self):
        import logging
        logger = logging.getLogger(f"hist_test_{id(self)}")
        logger.addHandler(logging.NullHandler())
        return aud.MetaAPIClient(
            "EAAFakeToken", "act_000000000000000", "v25.0", logger
        )

    def test_historical_via_insights_pool(self):
        """Mock de insights retornando 2 ad_ids → preenchidos em pool.historical."""
        client = self._make_client()

        insights_response = {
            "data": [
                {"ad_id": "ad_hist_001", "ad_name": "Hist 1", "impressions": "1000", "spend": "5.00"},
                {"ad_id": "ad_hist_002", "ad_name": "Hist 2", "impressions": "500",  "spend": "2.50"},
            ]
        }

        ad_detail_001 = {
            "id": "ad_hist_001", "name": "Hist 1",
            "status": "PAUSED", "effective_status": "PAUSED",
            "creative": {"id": "cr_h1", "image_url": "https://fbcdn.net/img.jpg"},
        }
        ad_detail_002 = {
            "id": "ad_hist_002", "name": "Hist 2",
            "status": "PAUSED", "effective_status": "PAUSED",
            "creative": {"id": "cr_h2", "video_id": "vid_h2"},
        }

        call_count = [0]

        def _mock_get(endpoint, params=None, **kwargs):
            call_count[0] += 1
            if "insights" in str(endpoint):
                return insights_response
            if "ad_hist_001" in str(endpoint):
                return ad_detail_001
            if "ad_hist_002" in str(endpoint):
                return ad_detail_002
            # Anúncios ativos: lista vazia
            return {"data": [], "paging": {}}

        with patch.object(client, "_get", side_effect=_mock_get), \
             patch("audit_meta_creatives.time.sleep"):
            pool = client.fetch_ad_pool(limit=10)

        hist_ids = [ad["id"] for ad in pool["historical"]]
        self.assertIn("ad_hist_001", hist_ids,
                      f"ad_hist_001 não encontrado em pool.historical: {hist_ids}")
        self.assertIn("ad_hist_002", hist_ids,
                      f"ad_hist_002 não encontrado em pool.historical: {hist_ids}")

    def test_insights_endpoint_parameters(self):
        """Verifica que insights usa level=ad e date_preset=last_90d."""
        client = self._make_client()
        captured = {}

        def _mock_get(endpoint, params=None, **kwargs):
            if "insights" in str(endpoint):
                captured.update(params or {})
                return {"data": []}
            return {"data": [], "paging": {}}

        with patch.object(client, "_get", side_effect=_mock_get), \
             patch("audit_meta_creatives.time.sleep"):
            client._fetch_historical_ad_ids_via_insights(limit=20)

        self.assertEqual(captured.get("level"), "ad",
                         f"Insights deve usar level=ad. Params: {captured}")
        self.assertEqual(captured.get("date_preset"), "last_90d",
                         f"Insights deve usar date_preset=last_90d. Params: {captured}")


if __name__ == "__main__":
    loader = unittest.TestLoader()
    suite  = loader.loadTestsFromModule(__import__("__main__"))
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    sys.exit(0 if result.wasSuccessful() else 1)
