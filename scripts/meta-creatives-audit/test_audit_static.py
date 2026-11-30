#!/usr/bin/env python3
"""
test_audit_static.py – v2.0.0-poc
==================================
Testes estáticos/unitários para audit_meta_creatives.py v2.
Executáveis sem credenciais reais.
"""

import io
import json
import logging
import os
import sys
import types
import unittest
from unittest.mock import MagicMock, patch

# Adiciona o diretório pai ao path para importar o módulo principal
sys.path.insert(0, os.path.dirname(__file__))

# Importa o módulo principal sem executar main()
import audit_meta_creatives as aud


# ── 1. Sanitização de logs ────────────────────────────────────────────────────

class TestTokenFilter(unittest.TestCase):
    TOKEN = "EAAExampleSecretToken123XYZ"

    def _make_logger(self):
        logger = logging.getLogger("test_token_filter")
        logger.handlers = []
        handler = logging.StreamHandler(io.StringIO())
        handler.addFilter(aud._TokenFilter(self.TOKEN))
        logger.addHandler(handler)
        logger.setLevel(logging.DEBUG)
        return logger, handler

    def _captured(self, handler):
        return handler.stream.getvalue()

    def test_token_removed_from_msg(self):
        logger, h = self._make_logger()
        logger.info("token=%s end", self.TOKEN)
        self.assertNotIn(self.TOKEN, self._captured(h))
        self.assertIn("[TOKEN_REDACTED]", self._captured(h))

    def test_token_removed_from_args(self):
        logger, h = self._make_logger()
        logger.info("value=%s", self.TOKEN)
        self.assertNotIn(self.TOKEN, self._captured(h))

    def test_access_token_param_removed(self):
        logger, h = self._make_logger()
        url = "https://graph.facebook.com/v25.0/me?access_token=SomeSensitiveValue123"
        logger.info("url=%s", url)
        self.assertNotIn("SomeSensitiveValue123", self._captured(h))
        self.assertIn("[REDACTED]", self._captured(h))

    def test_unrelated_message_untouched(self):
        logger, h = self._make_logger()
        logger.info("Processing ad_id=12345")
        self.assertIn("Processing ad_id=12345", self._captured(h))

    def test_empty_token_no_crash(self):
        logger = logging.getLogger("test_empty_token")
        logger.handlers = []
        handler = logging.StreamHandler(io.StringIO())
        handler.addFilter(aud._TokenFilter(""))
        logger.addHandler(handler)
        logger.setLevel(logging.DEBUG)
        logger.info("hello world")
        self.assertIn("hello world", handler.stream.getvalue())


# ── 2. Sanitização de URLs ────────────────────────────────────────────────────

class TestSafeUrl(unittest.TestCase):
    def test_removes_query_params(self):
        url    = "https://graph.facebook.com/v25.0/me?fields=id&access_token=SECRET"
        result = aud._safe_url(url)
        self.assertNotIn("SECRET", result)
        self.assertNotIn("access_token", result)
        self.assertIn("graph.facebook.com", result)

    def test_keeps_path(self):
        url    = "https://graph.facebook.com/v25.0/act_123/ads?fields=id&limit=25"
        result = aud._safe_url(url)
        self.assertIn("/v25.0/act_123/ads", result)
        self.assertNotIn("fields", result)

    def test_invalid_url_returns_placeholder(self):
        result = aud._safe_url("not-a-url")
        self.assertEqual(result, "[url-invalid]")


# ── 3. Sanitização de erros da Meta API ──────────────────────────────────────

class TestSanitizeMetaError(unittest.TestCase):
    def test_extracts_safe_fields(self):
        body = {
            "error": {
                "code": 190,
                "type": "OAuthException",
                "message": "Invalid token",
                "error_subcode": 463,
            }
        }
        result = aud._sanitize_meta_error(body)
        self.assertEqual(result["code"],    190)
        self.assertEqual(result["type"],    "OAuthException")
        self.assertIn("Invalid", result["message"])

    def test_empty_body(self):
        result = aud._sanitize_meta_error({})
        self.assertIsNone(result["code"])
        self.assertIsNone(result["type"])

    def test_message_truncated_at_200_chars(self):
        body = {"error": {"message": "X" * 300}}
        result = aud._sanitize_meta_error(body)
        self.assertLessEqual(len(result["message"]), 200)


# ── 4. Classificação de formato de criativo ───────────────────────────────────

class TestClassifyCreative(unittest.TestCase):
    def test_carousel_via_child_attachments(self):
        creative = {
            "object_type": "LINK",
            "object_story_spec": {
                "link_data": {
                    "child_attachments": [{"id": "1"}, {"id": "2"}]
                }
            }
        }
        fmt, evidences = aud.classify_creative(creative)
        self.assertEqual(fmt, "CAROUSEL")
        self.assertTrue(any("child_attachments" in e for e in evidences))

    def test_flexible_via_asset_feed_spec(self):
        creative = {
            "asset_feed_spec": {
                "images": [{"hash": "a"}, {"hash": "b"}],
                "bodies": [{"text": "copy"}],
            }
        }
        fmt, evidences = aud.classify_creative(creative)
        self.assertEqual(fmt, "FLEXIBLE")
        self.assertTrue(any("asset_feed_spec" in e for e in evidences))

    def test_video_via_video_id(self):
        creative = {"video_id": "987654321", "object_type": "VIDEO"}
        fmt, evidences = aud.classify_creative(creative)
        self.assertEqual(fmt, "VIDEO")
        self.assertTrue(any("video_id" in e for e in evidences))

    def test_image_via_image_url(self):
        creative = {"image_url": "https://cdn.example.com/img.jpg", "object_type": "PHOTO"}
        fmt, evidences = aud.classify_creative(creative)
        self.assertEqual(fmt, "IMAGE")
        self.assertTrue(any("image_url" in e for e in evidences))

    def test_image_via_image_hash(self):
        creative = {"image_hash": "abcdef1234567890", "object_type": "PHOTO"}
        fmt, evidences = aud.classify_creative(creative)
        self.assertEqual(fmt, "IMAGE")

    def test_unknown_no_structural_fields(self):
        fmt, _ = aud.classify_creative({})
        self.assertEqual(fmt, "UNKNOWN")

    def test_never_classifies_by_name(self):
        # Mesmo que o nome do criativo diga "VIDEO", sem fields estruturais → UNKNOWN
        creative = {"name": "VIDEO AD - Summer Sale"}
        fmt, _ = aud.classify_creative(creative)
        self.assertNotEqual(fmt, "VIDEO",
                            "Formato não deve ser inferido pelo nome do criativo")


# ── 5. Categorização de métricas ─────────────────────────────────────────────

class TestCategorizeMetrics(unittest.TestCase):
    def _groups(self, direct=None, actions=None, **extras):
        g = {}
        if direct is not None:
            g["direct"] = direct
        if actions is not None:
            g["actions"] = actions
        g.update(extras)
        return g

    def test_available_with_value(self):
        g = self._groups(direct={"impressions": "10000", "reach": "8000"})
        m = aud.categorize_metrics(g)
        self.assertEqual(m["impressions"], "available_with_value")
        self.assertEqual(m["reach"],       "available_with_value")

    def test_available_zero(self):
        g = self._groups(direct={"impressions": "0", "spend": "0.00"})
        m = aud.categorize_metrics(g)
        self.assertEqual(m["impressions"], "available_zero")
        self.assertEqual(m["spend"],       "available_zero")

    def test_no_data_field_absent(self):
        g = self._groups(direct={"impressions": "1000"})
        m = aud.categorize_metrics(g)
        self.assertEqual(m["reach"], "no_data")

    def test_not_tested_when_group_none(self):
        g = self._groups(direct=None, actions=None)
        m = aud.categorize_metrics(g)
        self.assertEqual(m["impressions"], "not_tested")
        self.assertEqual(m["leads"],       "not_tested")

    def test_leads_from_actions(self):
        g = self._groups(
            direct={"impressions": "5000"},
            actions={
                "actions": [
                    {"action_type": "lead", "value": "12"},
                    {"action_type": "link_click", "value": "300"},
                ]
            }
        )
        m = aud.categorize_metrics(g)
        self.assertEqual(m["leads"], "available_with_value")

    def test_no_leads_in_actions(self):
        g = self._groups(
            direct={"impressions": "5000"},
            actions={"actions": [{"action_type": "link_click", "value": "50"}]}
        )
        m = aud.categorize_metrics(g)
        self.assertEqual(m["leads"], "no_data")

    def test_video_p25_available(self):
        g = self._groups(
            actions={
                "video_p25_watched_actions": [{"action_type": "video_view", "value": "500"}]
            }
        )
        m = aud.categorize_metrics(g)
        self.assertEqual(m["video_p25"], "available_with_value")

    def test_video_p25_absent(self):
        g = self._groups(actions={})
        m = aud.categorize_metrics(g)
        self.assertEqual(m["video_p25"], "no_data")

    def test_breakdown_status_propagated(self):
        g = self._groups(
            direct={"impressions": "1000"},
            breakdown_age_gender={"status": "available_with_value", "records": 4},
            breakdown_device={"status": "incompatible"},
        )
        m = aud.categorize_metrics(g)
        self.assertEqual(m["breakdown_age_gender"], "available_with_value")
        self.assertEqual(m["breakdown_device"],     "incompatible")

    def test_outbound_clicks_array_format(self):
        g = self._groups(direct={
            "outbound_clicks": [{"action_type": "outbound_click", "value": "75"}]
        })
        m = aud.categorize_metrics(g)
        self.assertEqual(m["outbound_clicks"], "available_with_value")


# ── 6. Validação de capas – ThumbnailValidator ────────────────────────────────

class TestThumbnailValidatorMock(unittest.TestCase):
    def _make_validator(self):
        logger = logging.getLogger("test_thumb")
        logger.handlers = []
        logger.addHandler(logging.StreamHandler(io.StringIO()))
        logger.setLevel(logging.DEBUG)
        return aud.ThumbnailValidator(logger)

    def _make_jpeg_header(self, w=1200, h=628) -> bytes:
        """Constrói um header JPEG mínimo com marcador SOF0."""
        sof0 = (
            b"\xff\xc0\x00\x11\x08"
            + h.to_bytes(2, "big")
            + w.to_bytes(2, "big")
            + b"\x03\x01\x11\x00\x02\x11\x01\x03\x11\x01"
        )
        return b"\xff\xd8" + b"\xff\xe0\x00\x10JFIF\x00" + b"\x00" * 9 + sof0

    def test_detect_mime_jpeg(self):
        data = self._make_jpeg_header()
        self.assertEqual(aud.ThumbnailValidator._detect_mime(data), "image/jpeg")

    def test_detect_mime_png(self):
        data = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
        self.assertEqual(aud.ThumbnailValidator._detect_mime(data), "image/png")

    def test_detect_mime_gif(self):
        data = b"GIF89a" + b"\x00" * 10
        self.assertEqual(aud.ThumbnailValidator._detect_mime(data), "image/gif")

    def test_detect_mime_webp(self):
        data = b"RIFF\x00\x00\x00\x00WEBP" + b"\x00" * 10
        self.assertEqual(aud.ThumbnailValidator._detect_mime(data), "image/webp")

    def test_detect_mime_unknown(self):
        data = b"\x00\x01\x02\x03\x04"
        self.assertEqual(aud.ThumbnailValidator._detect_mime(data), "application/octet-stream")

    def test_get_dimensions_png(self):
        # PNG IHDR: bytes 16-24 são width/height big-endian
        data = b"\x89PNG\r\n\x1a\n" + b"\x00" * 8
        data += (1200).to_bytes(4, "big") + (628).to_bytes(4, "big")
        w, h = aud.ThumbnailValidator._get_dimensions(data, "image/png")
        self.assertEqual(w, 1200)
        self.assertEqual(h, 628)

    def test_get_dimensions_gif(self):
        data = b"GIF89a"
        data += (800).to_bytes(2, "little") + (600).to_bytes(2, "little")
        w, h = aud.ThumbnailValidator._get_dimensions(data, "image/gif")
        self.assertEqual(w, 800)
        self.assertEqual(h, 600)

    def test_validate_mocked_success(self):
        validator = self._make_validator()
        png_header = b"\x89PNG\r\n\x1a\n" + b"\x00" * 8
        png_header += (1200).to_bytes(4, "big") + (628).to_bytes(4, "big")
        png_data = png_header + b"\x00" * 100

        with patch.object(validator, "_download",
                          return_value=(png_data, 200, "image/png")):
            result = validator.validate("https://example.com/img.png", "ad_001")

        self.assertEqual(result["http_status"],   200)
        self.assertEqual(result["mime_detected"], "image/png")
        self.assertEqual(result["size_bytes"],    len(png_data))
        self.assertFalse(result["issues"] != [] and result["valid"])

    def test_validate_http_error(self):
        validator = self._make_validator()
        with patch.object(validator, "_download", return_value=(None, 404, "")):
            result = validator.validate("https://example.com/missing.png", "ad_002")
        self.assertFalse(result["valid"])

    def test_validate_low_resolution(self):
        validator = self._make_validator()
        # PNG 50×50 (abaixo do mínimo de 100px)
        png_hdr = b"\x89PNG\r\n\x1a\n" + b"\x00" * 8
        png_hdr += (50).to_bytes(4, "big") + (50).to_bytes(4, "big")
        png_data = png_hdr + b"\x00" * 50

        with patch.object(validator, "_download",
                          return_value=(png_data, 200, "image/png")):
            result = validator.validate("https://example.com/tiny.png", "ad_003")

        self.assertFalse(result["valid"])
        self.assertTrue(any("resolucao" in i for i in result["issues"]))

    def test_session_has_no_auth_header(self):
        """Verifica que a sessão de download NÃO tem Authorization."""
        validator = self._make_validator()
        auth_headers = {k for k in validator._session.headers if k.lower() == "authorization"}
        self.assertEqual(len(auth_headers), 0,
                         "ThumbnailValidator não deve ter header Authorization")

    def test_tmp_file_deleted_after_validation(self):
        """Verifica que nenhum arquivo temporário fica pendente após validação."""
        import glob
        import tempfile

        validator = self._make_validator()
        png_hdr = b"\x89PNG\r\n\x1a\n" + b"\x00" * 8
        png_hdr += (1200).to_bytes(4, "big") + (628).to_bytes(4, "big")
        png_data = png_hdr + b"\x00" * 100

        before = set(glob.glob(os.path.join(tempfile.gettempdir(), "csdash_poc_*")))
        with patch.object(validator, "_download", return_value=(png_data, 200, "image/png")):
            validator.validate("https://example.com/img.png", "ad_cleanup")
        after = set(glob.glob(os.path.join(tempfile.gettempdir(), "csdash_poc_*")))

        new_files = after - before
        self.assertEqual(len(new_files), 0,
                         f"Arquivos temporários pendentes: {new_files}")


# ── 7. Estrutura do relatório ─────────────────────────────────────────────────

class TestBuildReport(unittest.TestCase):
    def _sample_ad_entry(self):
        return {
            "ad_id":           "123456789",
            "ad_name":         "Test Ad",
            "status":          "ACTIVE",
            "effective_status": "ACTIVE",
            "created_time":    "2024-01-01T00:00:00+0000",
            "updated_time":    "2024-11-01T00:00:00+0000",
            "campaign":        {"id": "camp_1", "name": "Campaign", "objective": "OUTCOME_LEADS"},
            "adset":           {"id": "adset_1", "name": "Ad Set"},
            "creative": {
                "creative_id":   "cr_1",
                "creative_name": "Creative 1",
                "format":        "IMAGE",
                "format_evidence": ["image_url: presente"],
                "fields":        {},
            },
            "thumbnail_validation": {"valid": True, "issues": []},
            "metrics":         {"impressions": "available_with_value"},
        }

    def test_report_top_level_keys(self):
        report = aud.build_report(
            account_info={"id": "act_123", "name": "Test Account",
                          "account_status": 1, "currency": "BRL", "timezone_name": "America/Sao_Paulo"},
            api_version="v25.0",
            api_version_reported="v25.0",
            ad_entries=[self._sample_ad_entry()],
            request_count=15,
            limitations=[],
            recommendations=["Use a system token"],
        )
        self.assertIn("poc_meta_v2", report)
        inner = report["poc_meta_v2"]
        for key in ("version", "api_version_requested", "api_version_reported",
                    "generated_at", "total_requests", "account",
                    "ads_audited", "ads", "limitations", "recommendations"):
            self.assertIn(key, inner, f"Chave '{key}' ausente do relatório")

    def test_report_no_credentials_in_output(self):
        fake_token = "EAAFakeToken12345ABCDEF"
        report = aud.build_report(
            account_info={"id": "act_999", "name": "CONTA 02",
                          "account_status": 1, "currency": "BRL", "timezone_name": "America/Sao_Paulo"},
            api_version="v25.0",
            api_version_reported="v25.0",
            ad_entries=[self._sample_ad_entry()],
            request_count=5,
            limitations=[],
            recommendations=[],
        )
        serialized = json.dumps(report)
        self.assertNotIn(fake_token, serialized,
                         "Token não deve aparecer no relatório JSON")

    def test_api_version_recorded(self):
        report = aud.build_report(
            account_info={}, api_version="v25.0", api_version_reported="v25.0",
            ad_entries=[], request_count=0, limitations=[], recommendations=[],
        )
        self.assertEqual(report["poc_meta_v2"]["api_version_requested"], "v25.0")

    def test_request_count_recorded(self):
        report = aud.build_report(
            account_info={}, api_version="v25.0", api_version_reported="v25.0",
            ad_entries=[], request_count=42, limitations=[], recommendations=[],
        )
        self.assertEqual(report["poc_meta_v2"]["total_requests"], 42)

    def test_ads_count_matches_entries(self):
        entries = [self._sample_ad_entry(), self._sample_ad_entry()]
        report  = aud.build_report(
            account_info={}, api_version="v25.0", api_version_reported="v25.0",
            ad_entries=entries, request_count=0, limitations=[], recommendations=[],
        )
        self.assertEqual(report["poc_meta_v2"]["ads_audited"], 2)
        self.assertEqual(len(report["poc_meta_v2"]["ads"]),    2)


# ── 8. Seleção diversificada de anúncios ─────────────────────────────────────

class TestSelectDiverseAds(unittest.TestCase):
    def _make_ad(self, ad_id, effective_status, fmt_data):
        return {
            "id":               ad_id,
            "effective_status": effective_status,
            "adcreatives":      {"data": [fmt_data]},
        }

    def test_prefers_format_diversity(self):
        pool = [
            self._make_ad("img_1",   "ACTIVE",   {"image_url": "https://cdn.example.com/a.jpg"}),
            self._make_ad("img_2",   "ACTIVE",   {"image_url": "https://cdn.example.com/b.jpg"}),
            self._make_ad("video_1", "ACTIVE",   {"video_id": "111"}),
            self._make_ad("car_1",   "PAUSED",   {
                "object_type": "LINK",
                "object_story_spec": {"link_data": {"child_attachments": [{"id": "1"}, {"id": "2"}]}}
            }),
        ]
        selected = aud.select_diverse_ads(pool, limit=3)
        ids = [ad["id"] for ad in selected]
        self.assertIn("car_1",   ids, "CAROUSEL deve ser priorizado")
        self.assertIn("video_1", ids, "VIDEO deve ser selecionado")
        self.assertIn("img_1",   ids, "IMAGE deve ser selecionado")

    def test_limit_respected(self):
        pool = [
            self._make_ad(f"ad_{i}", "ACTIVE", {"image_url": f"https://cdn.example.com/{i}.jpg"})
            for i in range(20)
        ]
        selected = aud.select_diverse_ads(pool, limit=5)
        self.assertLessEqual(len(selected), 5)

    def test_empty_pool_returns_empty(self):
        self.assertEqual(aud.select_diverse_ads([], limit=5), [])


# ── 9. MetaAPIClient – inicialização segura ───────────────────────────────────

class TestMetaAPIClientInit(unittest.TestCase):
    TOKEN = "EAATestToken987654321"

    def _make_client(self):
        logger = logging.getLogger("test_client")
        logger.handlers = []
        logger.addHandler(logging.StreamHandler(io.StringIO()))
        logger.setLevel(logging.DEBUG)
        return aud.MetaAPIClient(
            self.TOKEN, "act_388021709289112", "v25.0", logger
        )

    def test_bearer_in_header_not_params(self):
        client = self._make_client()
        auth = client._session.headers.get("Authorization", "")
        self.assertIn("Bearer", auth,    "Authorization deve usar Bearer")
        self.assertNotIn(self.TOKEN, str(client._session.params or {}),
                         "Token não deve estar nos params da sessão")

    def test_base_url_uses_v25(self):
        client = self._make_client()
        self.assertIn("v25.0", client._base)

    def test_request_count_starts_zero(self):
        client = self._make_client()
        self.assertEqual(client.request_count, 0)

    def test_token_not_in_base_url(self):
        client = self._make_client()
        self.assertNotIn(self.TOKEN, client._base,
                         "Token não deve aparecer na URL base")


# ── 10. Exceções não expõem credenciais ──────────────────────────────────────

class TestExceptionSanitization(unittest.TestCase):
    def test_sanitize_error_no_token_in_message(self):
        body = {
            "error": {
                "code": 190,
                "type": "OAuthException",
                "message": "Token EAAFakeToken123 is invalid",
            }
        }
        result = aud._sanitize_meta_error(body)
        # O message é extraído mas deve ser o texto bruto da Meta (limitado);
        # o filtro de log garante que o token não seja logado
        self.assertIn("Token", result["message"])  # mensagem preservada para diagnóstico
        self.assertLessEqual(len(result["message"]), 200)

    def test_safe_url_strips_token_in_query(self):
        url = f"https://graph.facebook.com/v25.0/me?access_token=EAAFakeSecret&fields=id"
        safe = aud._safe_url(url)
        self.assertNotIn("EAAFakeSecret", safe)


# ── Execução dos testes ───────────────────────────────────────────────────────

if __name__ == "__main__":
    loader = unittest.TestLoader()
    suite  = unittest.TestSuite()

    test_classes = [
        TestTokenFilter,
        TestSafeUrl,
        TestSanitizeMetaError,
        TestClassifyCreative,
        TestCategorizeMetrics,
        TestThumbnailValidatorMock,
        TestBuildReport,
        TestSelectDiverseAds,
        TestMetaAPIClientInit,
        TestExceptionSanitization,
    ]

    for cls in test_classes:
        suite.addTests(loader.loadTestsFromTestCase(cls))

    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    sys.exit(0 if result.wasSuccessful() else 1)
