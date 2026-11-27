#!/usr/bin/env python3
"""
test_audit_static.py
====================
Testes estáticos/unitários do script de auditoria de criativos Meta Ads.
Não requerem credenciais reais nem acesso à internet.

Executar com:  python -m pytest test_audit_static.py -v
           ou:  python test_audit_static.py
"""

import sys
import os
import unittest
from unittest.mock import patch, MagicMock
from datetime import datetime

# Ajusta path para importar o módulo principal
sys.path.insert(0, os.path.dirname(__file__))

import audit_meta_creatives as audit


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

MOCK_ACCOUNT = {
    "id": "123456789",
    "name": "Conta Teste Costurando Sucesso",
    "account_status": 1,
    "currency": "BRL",
    "timezone_name": "America/Sao_Paulo",
}

MOCK_CREATIVES = [
    {
        "id": "111",
        "name": "Criativo Imagem Completo",
        "object_type": "IMAGE",
        "effective_status": "ACTIVE",
        "title": "Título do anúncio",
        "body": "Texto do anúncio",
        "image_url": "https://example.com/img.jpg",
        "thumbnail_url": None,
        "video_id": None,
        "call_to_action_type": "SHOP_NOW",
        "object_url": "https://costurandosucesso.com",
        "instagram_permalink_url": None,
        "created_time": "2026-10-01T10:00:00+0000",
        "updated_time": "2026-10-15T12:00:00+0000",
    },
    {
        "id": "222",
        "name": "Criativo Vídeo Sem CTA",
        "object_type": "VIDEO",
        "effective_status": "PAUSED",
        "title": None,
        "body": "Descrição do vídeo",
        "image_url": None,
        "thumbnail_url": "https://example.com/thumb.jpg",
        "video_id": "vid_abc123",
        "call_to_action_type": None,  # CTA ausente
        "object_url": "https://costurandosucesso.com/video",
        "instagram_permalink_url": None,
        "created_time": "2026-09-20T08:00:00+0000",
        "updated_time": "2026-10-01T09:00:00+0000",
    },
    {
        "id": "333",
        "name": "Criativo Mínimo",
        "object_type": "IMAGE",
        "effective_status": "ACTIVE",
        "title": None,
        "body": None,
        "image_url": None,
        "thumbnail_url": None,
        "video_id": None,
        "call_to_action_type": None,
        "object_url": None,
        "instagram_permalink_url": None,
        "created_time": "2026-08-01T00:00:00+0000",
        "updated_time": "2026-08-02T00:00:00+0000",
    },
]


# ---------------------------------------------------------------------------
# Testes
# ---------------------------------------------------------------------------

class TestBuildReport(unittest.TestCase):

    def setUp(self):
        self.report = audit.build_report(MOCK_ACCOUNT, MOCK_CREATIVES)
        self.meta = self.report["poc_meta"]

    def test_report_has_required_keys(self):
        for key in ["versao", "gerado_em", "conta", "cobertura",
                    "auditoria_criativos", "distribuicao_tipos",
                    "distribuicao_status", "qualidade_geral"]:
            self.assertIn(key, self.meta, f"Chave ausente: {key}")

    def test_cobertura_counts(self):
        cob = self.meta["cobertura"]
        self.assertEqual(cob["alvo"], audit.TARGET_CREATIVES)
        self.assertEqual(cob["recuperados"], len(MOCK_CREATIVES))

    def test_account_info_mapped(self):
        conta = self.meta["conta"]
        self.assertEqual(conta["id"], MOCK_ACCOUNT["id"])
        self.assertEqual(conta["nome"], MOCK_ACCOUNT["name"])
        self.assertEqual(conta["moeda"], "BRL")

    def test_creative_count_matches_input(self):
        self.assertEqual(len(self.meta["auditoria_criativos"]), len(MOCK_CREATIVES))

    def test_completude_full_creative(self):
        """Criativo 111 tem image, body, cta e url – score 5/5"""
        cr = self.meta["auditoria_criativos"][0]
        self.assertEqual(cr["id"], "111")
        flags = cr["completude"]["flags"]
        self.assertTrue(flags["tem_imagem_ou_thumb"])
        self.assertFalse(flags["tem_video"])
        self.assertTrue(flags["tem_texto"])
        self.assertTrue(flags["tem_cta"])
        self.assertTrue(flags["tem_url_destino"])
        self.assertEqual(cr["completude"]["score"], "4/5")  # sem video = 4/5

    def test_completude_minimal_creative(self):
        """Criativo 333 não tem nenhum campo – score 0/5"""
        cr = self.meta["auditoria_criativos"][2]
        self.assertEqual(cr["id"], "333")
        self.assertEqual(cr["completude"]["score"], "0/5")

    def test_tipo_distribution(self):
        tipos = self.meta["distribuicao_tipos"]
        self.assertEqual(tipos.get("IMAGE", 0), 2)
        self.assertEqual(tipos.get("VIDEO", 0), 1)

    def test_status_distribution(self):
        status = self.meta["distribuicao_status"]
        self.assertEqual(status.get("ACTIVE", 0), 2)
        self.assertEqual(status.get("PAUSED", 0), 1)

    def test_qualidade_geral_zero_complete(self):
        """Com os mocks, nenhum criativo tem score 5/5"""
        qual = self.meta["qualidade_geral"]
        # 111 tem 4/5, 222 tem 4/5, 333 tem 0/5 → 0 completos 5/5
        self.assertEqual(qual["criativos_completos"], 0)

    def test_gerado_em_format(self):
        ts = self.meta["gerado_em"]
        self.assertTrue(ts.endswith("Z"), "Timestamp deve terminar em Z (UTC)")
        # Deve ser parseável como ISO 8601
        datetime.fromisoformat(ts.replace("Z", "+00:00"))


class TestCredentialValidation(unittest.TestCase):

    def test_missing_token_exits(self):
        with patch.dict(os.environ, {"META_ACCESS_TOKEN": "", "META_AD_ACCOUNT_ID": "act_123"}):
            with self.assertRaises(SystemExit) as cm:
                audit.load_credentials()
            self.assertEqual(cm.exception.code, 1)

    def test_missing_account_exits(self):
        with patch.dict(os.environ, {"META_ACCESS_TOKEN": "tok_abc", "META_AD_ACCOUNT_ID": ""}):
            with self.assertRaises(SystemExit) as cm:
                audit.load_credentials()
            self.assertEqual(cm.exception.code, 1)

    def test_account_id_normalized(self):
        with patch.dict(os.environ, {
            "META_ACCESS_TOKEN": "tok_abc",
            "META_AD_ACCOUNT_ID": "9876543",
        }):
            creds = audit.load_credentials()
            self.assertTrue(creds["account_id"].startswith("act_"))
            self.assertIn("9876543", creds["account_id"])

    def test_account_id_already_prefixed(self):
        with patch.dict(os.environ, {
            "META_ACCESS_TOKEN": "tok_abc",
            "META_AD_ACCOUNT_ID": "act_9876543",
        }):
            creds = audit.load_credentials()
            # Não deve duplicar o prefixo
            self.assertFalse(creds["account_id"].startswith("act_act_"))


class TestMetaAPIClientInit(unittest.TestCase):

    def test_client_stores_credentials(self):
        client = audit.MetaAPIClient("my_token", "act_123")
        self.assertEqual(client.token, "my_token")
        self.assertEqual(client.account_id, "act_123")

    def test_session_has_access_token_param(self):
        client = audit.MetaAPIClient("my_token", "act_123")
        self.assertIn("access_token", client.session.params)
        self.assertEqual(client.session.params["access_token"], "my_token")


class TestSaveReport(unittest.TestCase):

    def test_report_saved_to_file(self):
        import tempfile
        report = audit.build_report(MOCK_ACCOUNT, MOCK_CREATIVES[:1])
        with tempfile.TemporaryDirectory() as tmpdir:
            path = audit.save_report(report, tmpdir)
            self.assertTrue(os.path.exists(path))
            import json
            with open(path) as f:
                loaded = json.load(f)
            self.assertIn("poc_meta", loaded)


# ---------------------------------------------------------------------------
# Runner standalone
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    loader = unittest.TestLoader()
    suite = loader.loadTestsFromModule(sys.modules[__name__])
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)

    total = result.testsRun
    failures = len(result.failures) + len(result.errors)
    print(f"\n{'='*50}")
    print(f"COBERTURA DE TESTES: {total - failures}/{total} passaram")
    print(f"{'='*50}")

    sys.exit(0 if result.wasSuccessful() else 1)
