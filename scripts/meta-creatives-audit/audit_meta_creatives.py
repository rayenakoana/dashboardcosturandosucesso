#!/usr/bin/env python3
"""
audit_meta_creatives.py
=======================
Script de auditoria e recuperação experimental de criativos da Meta Ads API.

Propósito: POC para validar acesso à API, estrutura dos criativos e
           viabilidade de integração com o dashboard Costurando Sucesso.

Execução: Apenas na VPS, com credenciais existentes via variáveis de ambiente.
Autor:    Costurando Sucesso – Supervisão Técnica
Versão:   1.0.0-poc
"""

import os
import sys
import json
import time
import logging
import argparse
import traceback
from datetime import datetime, timezone
from typing import Optional

# ---------------------------------------------------------------------------
# Dependências externas – verificadas antes de qualquer importação
# ---------------------------------------------------------------------------
REQUIRED_PACKAGES = ["requests"]

def check_dependencies() -> bool:
    missing = []
    for pkg in REQUIRED_PACKAGES:
        try:
            __import__(pkg)
        except ImportError:
            missing.append(pkg)
    if missing:
        print(f"[ERRO] Pacotes ausentes: {', '.join(missing)}")
        print("       Execute:  pip install " + " ".join(missing))
        return False
    return True

if not check_dependencies():
    sys.exit(1)

import requests  # noqa: E402  (importado após verificação)

# ---------------------------------------------------------------------------
# Configuração de logging
# ---------------------------------------------------------------------------
LOG_DIR = os.path.join(os.path.dirname(__file__), "logs")
os.makedirs(LOG_DIR, exist_ok=True)

LOG_FILE = os.path.join(
    LOG_DIR,
    f"audit_{datetime.now().strftime('%Y%m%d_%H%M%S')}.log",
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler(LOG_FILE, encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ],
)
log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constantes
# ---------------------------------------------------------------------------
META_API_BASE = "https://graph.facebook.com/v19.0"
TARGET_CREATIVES = 5          # número de criativos alvo desta POC
REQUEST_TIMEOUT = 30          # segundos
RATE_LIMIT_PAUSE = 1.0        # pausa entre chamadas (evitar throttle)

# Campos solicitados para cada criativo
CREATIVE_FIELDS = ",".join([
    "id",
    "name",
    "status",
    "effective_status",
    "object_type",
    "title",
    "body",
    "image_url",
    "thumbnail_url",
    "video_id",
    "call_to_action_type",
    "object_url",
    "instagram_permalink_url",
    "created_time",
    "updated_time",
])

# ---------------------------------------------------------------------------
# Carregamento e validação de credenciais
# ---------------------------------------------------------------------------

def load_credentials() -> dict:
    """
    Lê credenciais exclusivamente de variáveis de ambiente.
    Nunca hardcoded – nunca no repositório.
    """
    token = os.environ.get("META_ACCESS_TOKEN", "").strip()
    account_id = os.environ.get("META_AD_ACCOUNT_ID", "").strip()

    errors = []
    if not token:
        errors.append("META_ACCESS_TOKEN não definida")
    if not account_id:
        errors.append("META_AD_ACCOUNT_ID não definida")

    if errors:
        log.error("Credenciais ausentes:")
        for e in errors:
            log.error("  • %s", e)
        log.error(
            "Exporte as variáveis antes de executar:\n"
            "  export META_ACCESS_TOKEN='<seu_token>'\n"
            "  export META_AD_ACCOUNT_ID='act_<seu_id>'"
        )
        sys.exit(1)

    # Normaliza prefixo act_
    if not account_id.startswith("act_"):
        account_id = f"act_{account_id}"
        log.info("ID da conta normalizado para: %s", account_id)

    log.info("Credenciais carregadas com sucesso (token mascarado: %s***)", token[:6])
    return {"token": token, "account_id": account_id}


# ---------------------------------------------------------------------------
# Cliente Meta API (sem SDK para máxima portabilidade)
# ---------------------------------------------------------------------------

class MetaAPIClient:
    def __init__(self, token: str, account_id: str):
        self.token = token
        self.account_id = account_id
        self.session = requests.Session()
        self.session.params = {"access_token": token}  # type: ignore[assignment]

    def _get(self, endpoint: str, params: Optional[dict] = None) -> dict:
        url = f"{META_API_BASE}/{endpoint}"
        try:
            resp = self.session.get(url, params=params, timeout=REQUEST_TIMEOUT)
            resp.raise_for_status()
            return resp.json()
        except requests.exceptions.Timeout:
            log.error("Timeout ao acessar %s", url)
            raise
        except requests.exceptions.ConnectionError as exc:
            log.error("Erro de conexão: %s", exc)
            raise
        except requests.exceptions.HTTPError as exc:
            body = {}
            try:
                body = exc.response.json()
            except Exception:
                pass
            log.error(
                "HTTP %s em %s: %s",
                exc.response.status_code,
                url,
                body.get("error", {}).get("message", str(exc)),
            )
            raise

    def verify_token(self) -> bool:
        """Valida o token consultando /me antes de qualquer operação."""
        log.info("Verificando token de acesso...")
        try:
            data = self._get("me", {"fields": "id,name"})
            log.info("Token válido – usuário: %s (id=%s)", data.get("name"), data.get("id"))
            return True
        except Exception:
            log.error("Token inválido ou sem permissão.")
            return False

    def get_account_info(self) -> dict:
        log.info("Buscando informações da conta: %s", self.account_id)
        data = self._get(
            self.account_id,
            {"fields": "id,name,account_status,currency,timezone_name"},
        )
        log.info(
            "Conta: %s | Status: %s | Moeda: %s | Timezone: %s",
            data.get("name"),
            data.get("account_status"),
            data.get("currency"),
            data.get("timezone_name"),
        )
        return data

    def fetch_creatives(self, limit: int = TARGET_CREATIVES) -> list:
        """
        Recupera até `limit` criativos da conta.
        Percorre paginação se necessário até atingir o alvo.
        """
        log.info("Iniciando recuperação de %d criativo(s)...", limit)
        endpoint = f"{self.account_id}/adcreatives"
        params = {
            "fields": CREATIVE_FIELDS,
            "limit": min(limit, 25),  # max razoável por página
        }

        all_creatives: list = []
        page = 1

        while len(all_creatives) < limit:
            log.info("  Requisição página %d (coletados até agora: %d)", page, len(all_creatives))
            data = self._get(endpoint, params)
            items = data.get("data", [])
            all_creatives.extend(items)
            log.info("  Página %d retornou %d criativo(s)", page, len(items))

            if len(all_creatives) >= limit:
                break

            # Paginação via cursor
            paging = data.get("paging", {})
            next_cursor = paging.get("cursors", {}).get("after")
            if not next_cursor or not paging.get("next"):
                log.info("  Sem mais páginas disponíveis.")
                break

            params["after"] = next_cursor
            page += 1
            time.sleep(RATE_LIMIT_PAUSE)

        result = all_creatives[:limit]
        log.info("Total de criativos recuperados: %d", len(result))
        return result


# ---------------------------------------------------------------------------
# Geração de relatório
# ---------------------------------------------------------------------------

def build_report(account_info: dict, creatives: list) -> dict:
    report = {
        "poc_meta": {
            "versao": "1.0.0-poc",
            "gerado_em": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "conta": {
                "id": account_info.get("id"),
                "nome": account_info.get("name"),
                "status": account_info.get("account_status"),
                "moeda": account_info.get("currency"),
                "timezone": account_info.get("timezone_name"),
            },
            "cobertura": {
                "alvo": TARGET_CREATIVES,
                "recuperados": len(creatives),
                "cobertura_pct": round(len(creatives) / TARGET_CREATIVES * 100, 1) if TARGET_CREATIVES else 0,
            },
            "auditoria_criativos": [],
        }
    }

    type_counts: dict = {}
    status_counts: dict = {}

    for idx, cr in enumerate(creatives, start=1):
        obj_type = cr.get("object_type", "UNKNOWN")
        eff_status = cr.get("effective_status", "UNKNOWN")
        type_counts[obj_type] = type_counts.get(obj_type, 0) + 1
        status_counts[eff_status] = status_counts.get(eff_status, 0) + 1

        has_image = bool(cr.get("image_url") or cr.get("thumbnail_url"))
        has_video = bool(cr.get("video_id"))
        has_body = bool(cr.get("body") or cr.get("title"))

        completude_flags = {
            "tem_imagem_ou_thumb": has_image,
            "tem_video": has_video,
            "tem_texto": has_body,
            "tem_cta": bool(cr.get("call_to_action_type")),
            "tem_url_destino": bool(cr.get("object_url") or cr.get("instagram_permalink_url")),
        }
        completude_score = sum(completude_flags.values())

        report["poc_meta"]["auditoria_criativos"].append({
            "seq": idx,
            "id": cr.get("id"),
            "nome": cr.get("name"),
            "tipo": obj_type,
            "status_efetivo": eff_status,
            "titulo": cr.get("title"),
            "cta": cr.get("call_to_action_type"),
            "criado_em": cr.get("created_time"),
            "atualizado_em": cr.get("updated_time"),
            "completude": {
                "score": f"{completude_score}/5",
                "flags": completude_flags,
            },
        })

    report["poc_meta"]["distribuicao_tipos"] = type_counts
    report["poc_meta"]["distribuicao_status"] = status_counts

    total_complete = sum(
        1 for c in report["poc_meta"]["auditoria_criativos"]
        if c["completude"]["score"] == "5/5"
    )
    report["poc_meta"]["qualidade_geral"] = {
        "criativos_completos": total_complete,
        "pct_completos": round(total_complete / len(creatives) * 100, 1) if creatives else 0,
    }

    return report


def save_report(report: dict, output_dir: str) -> str:
    os.makedirs(output_dir, exist_ok=True)
    fname = f"meta_creatives_audit_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    fpath = os.path.join(output_dir, fname)
    with open(fpath, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    log.info("Relatório salvo em: %s", fpath)
    return fpath


def print_summary(report: dict):
    cob = report["poc_meta"]["cobertura"]
    qual = report["poc_meta"]["qualidade_geral"]
    print("\n" + "=" * 60)
    print("  RESUMO DA AUDITORIA DE CRIATIVOS META ADS")
    print("=" * 60)
    print(f"  Conta       : {report['poc_meta']['conta']['nome']}")
    print(f"  Status      : {report['poc_meta']['conta']['status']}")
    print(f"  Moeda       : {report['poc_meta']['conta']['moeda']}")
    print(f"  Criativos   : {cob['recuperados']}/{cob['alvo']} ({cob['cobertura_pct']}%)")
    print(f"  Completos   : {qual['criativos_completos']} ({qual['pct_completos']}%)")
    print(f"  Tipos       : {report['poc_meta']['distribuicao_tipos']}")
    print(f"  Status dist.: {report['poc_meta']['distribuicao_status']}")
    print("=" * 60)
    for c in report["poc_meta"]["auditoria_criativos"]:
        flag = "✓" if c["completude"]["score"] == "5/5" else "~"
        print(f"  [{flag}] #{c['seq']} id={c['id']} tipo={c['tipo']} score={c['completude']['score']}")
    print("=" * 60 + "\n")


# ---------------------------------------------------------------------------
# Entrypoint
# ---------------------------------------------------------------------------

def parse_args():
    parser = argparse.ArgumentParser(
        description="Auditoria de criativos Meta Ads – POC v1"
    )
    parser.add_argument(
        "--output-dir",
        default=os.path.join(os.path.dirname(__file__), "reports"),
        help="Diretório para salvar o relatório JSON (padrão: ./reports/)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Valida credenciais e conta sem baixar criativos",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=TARGET_CREATIVES,
        help=f"Número de criativos a recuperar (padrão: {TARGET_CREATIVES})",
    )
    return parser.parse_args()


def main():
    args = parse_args()
    log.info("=" * 60)
    log.info("  Meta Ads Creatives Audit – POC v1.0.0")
    log.info("  Iniciado em: %s", datetime.now().isoformat())
    log.info("=" * 60)

    # 1. Credenciais
    creds = load_credentials()
    client = MetaAPIClient(creds["token"], creds["account_id"])

    # 2. Validação do token
    if not client.verify_token():
        log.error("Abortando: token inválido.")
        sys.exit(2)

    # 3. Informações da conta
    try:
        account_info = client.get_account_info()
    except Exception:
        log.error("Falha ao buscar informações da conta. Abortando.")
        sys.exit(3)

    if args.dry_run:
        log.info("Modo --dry-run: encerrado após validação de credenciais.")
        print("\n[DRY-RUN] Credenciais e conta validadas com sucesso.\n")
        return

    # 4. Recuperação de criativos
    try:
        creatives = client.fetch_creatives(limit=args.limit)
    except Exception:
        log.error("Falha ao recuperar criativos:\n%s", traceback.format_exc())
        sys.exit(4)

    if not creatives:
        log.warning("Nenhum criativo retornado. Conta pode estar vazia ou sem permissão.")
        sys.exit(5)

    # 5. Relatório
    report = build_report(account_info, creatives)
    report_path = save_report(report, args.output_dir)
    print_summary(report)

    log.info("Auditoria concluída com sucesso. Relatório: %s", report_path)
    log.info("Log completo: %s", LOG_FILE)


if __name__ == "__main__":
    main()
