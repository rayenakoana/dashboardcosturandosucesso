# Meta Ads Creatives Audit – POC v1

Script de auditoria e recuperação experimental de criativos reais da Meta Ads API,
desenvolvido como prova de conceito para o dashboard **Costurando Sucesso**.

---

## Objetivo

Validar na prática:
1. Acesso autenticado à Meta Marketing API v19.0
2. Recuperação de até 5 criativos reais de uma conta de anúncios
3. Extração de campos relevantes (tipo, status, completude, CTA, URLs)
4. Geração de relatório JSON estruturado para análise posterior

---

## Pré-requisitos (na VPS)

| Requisito | Versão mínima |
|-----------|--------------|
| Python    | 3.8+         |
| pip       | qualquer     |
| Acesso à internet | graph.facebook.com:443 |

**Permissões necessárias no token Meta:**
- `ads_read`
- `business_management` (opcional, para info de conta)

---

## Instalação e Execução na VPS

### 1. Baixar os arquivos em diretório isolado

```bash
mkdir -p /home/ubuntu/csdash-meta-creatives-poc
cd /home/ubuntu/csdash-meta-creatives-poc

# Baixar apenas a pasta do script (sem git pull no diretório principal)
git clone \
  --no-checkout \
  --depth=1 \
  --filter=blob:none \
  https://github.com/rayenakoana/dashboardcosturandosucesso.git \
  repo-tmp

cd repo-tmp
git sparse-checkout init --cone
git sparse-checkout set scripts/meta-creatives-audit
git checkout feature/meta-ads-creatives-poc-v1
cp -r scripts/meta-creatives-audit /home/ubuntu/csdash-meta-creatives-poc/
cd /home/ubuntu/csdash-meta-creatives-poc
rm -rf repo-tmp
```

### 2. Instalar dependências

```bash
cd /home/ubuntu/csdash-meta-creatives-poc/meta-creatives-audit
pip install -r requirements.txt
```

### 3. Configurar credenciais (NUNCA commitar)

```bash
export META_ACCESS_TOKEN="seu_token_aqui"
export META_AD_ACCOUNT_ID="act_seu_id_aqui"
```

### 4. Validação inicial (dry-run, sem baixar criativos)

```bash
python audit_meta_creatives.py --dry-run
```

### 5. Execução completa

```bash
python audit_meta_creatives.py --limit 5 --output-dir ./reports
```

---

## Saídas

| Arquivo | Localização | Conteúdo |
|---------|-------------|----------|
| Relatório JSON | `./reports/meta_creatives_audit_YYYYMMDD_HHMMSS.json` | Dados estruturados dos criativos + métricas de cobertura |
| Log de execução | `./logs/audit_YYYYMMDD_HHMMSS.log` | Trace completo de cada etapa |

---

## Estrutura do Relatório JSON

```json
{
  "poc_meta": {
    "versao": "1.0.0-poc",
    "gerado_em": "...",
    "conta": { "id", "nome", "status", "moeda", "timezone" },
    "cobertura": {
      "alvo": 5,
      "recuperados": 5,
      "cobertura_pct": 100.0
    },
    "auditoria_criativos": [
      {
        "seq": 1,
        "id": "...",
        "nome": "...",
        "tipo": "IMAGE | VIDEO | ...",
        "status_efetivo": "ACTIVE | PAUSED | ...",
        "completude": {
          "score": "5/5",
          "flags": {
            "tem_imagem_ou_thumb": true,
            "tem_video": false,
            "tem_texto": true,
            "tem_cta": true,
            "tem_url_destino": true
          }
        }
      }
    ],
    "distribuicao_tipos": { "IMAGE": 3, "VIDEO": 2 },
    "distribuicao_status": { "ACTIVE": 4, "PAUSED": 1 },
    "qualidade_geral": {
      "criativos_completos": 4,
      "pct_completos": 80.0
    }
  }
}
```

---

## Argumentos disponíveis

```
--dry-run          Valida credenciais sem baixar criativos
--limit N          Número de criativos (padrão: 5)
--output-dir PATH  Diretório de saída (padrão: ./reports/)
```

---

## Restrições desta POC

- Apenas **leitura** – nenhum dado é criado ou modificado na conta Meta
- Nenhuma credencial é armazenada ou logada (apenas prefixo mascarado)
- O resultado desta POC não valida o pipeline de integração completo
- A confirmação da POC como bem-sucedida depende da execução real na VPS

---

## Limitações identificadas

1. Token de curta duração (< 1h) exige refresh manual para uso em produção
2. Conta sem criativos retorna lista vazia (exit code 5)
3. Rate limits da API podem atrasar coletas de volumes maiores
4. Campos de mídia (image_url, video_id) requerem permissões adicionais em alguns casos
5. Script não persiste dados em banco – apenas arquivo JSON local

---

## Segurança

- **Nunca** commitar o arquivo `.env` com tokens reais
- Revogar tokens após o teste se forem de curta duração
- Manter o diretório `/home/ubuntu/csdash-meta-creatives-poc/` fora do git

---

*POC – Aguardar resultado da execução na VPS antes de considerar validada.*
