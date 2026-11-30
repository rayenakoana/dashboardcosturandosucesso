# Estratégia de Backfill – CS Dash | Fase 3

**Versão:** 1.1 (Fase 3.1) | **Data:** 2026-11-30 | **Status:** Aguardando revisão técnica

---

## Objetivo

Popular as 4 tabelas da Fase 3 com dados históricos sem:
- Interromper operações existentes (n8n, CAPI, CTWA, CS Dash produção)
- Exceder limites da Meta Marketing API v25.0
- Comprometer integridade de `wpp.meta_ads_insights`

---

## Fases do Backfill

### Fase A — Dry-run (Validação sem persistência)

```bash
python3 collect_meta_creatives.py \
  --dry-run \
  --max-ads 10 \
  --log-level DEBUG
```

**Critério de aprovação:**
- Zero erros no log
- Formato classificado corretamente para os 10 anúncios
- Imagens recuperadas via pelo menos 1 das 3 estratégias
- Sem chamadas à API do Supabase (dry-run)

---

### Fase B — Piloto (25 anúncios, dados reais)

```bash
python3 collect_meta_creatives.py \
  --max-ads 25 \
  --discovery-days 30 \
  --log-level INFO
```

**Validações pós-execução:**
1. `SELECT COUNT(*) FROM wpp.meta_ads_creatives` → deve ser ≥ 1
2. `SELECT COUNT(*) FROM wpp.meta_ads_creative_assets WHERE validation_status = 'valid'` → deve ser > 0
3. Verificar URL de imagem em `storage_public_url` — deve ser acessível com service role
4. `SELECT media_format, COUNT(*) FROM wpp.meta_ads_creatives GROUP BY 1` — distribuição esperada
5. Checar `sync_status = 'error'` — investigar se houver

---

### Fase C — Pool completo (90 dias)

```bash
python3 collect_meta_creatives.py \
  --discovery-days 90 \
  --log-level INFO
```

**Estimativa de tempo:**
- Pool típico: 50 anúncios
- Tempo por anúncio: ~2–5s (API Meta + download + upload)
- Total estimado: ~5–15 minutos

**Monitoramento:**
- Checar `_MAX_REQUESTS=300` não atingido prematuramente
- Se atingir limite, aguardar reset e reexecutar com `--resume <ultimo_ad_id>`

---

### Fase D — Backfill por período específico

```bash
python3 collect_meta_creatives.py \
  --discovery-days 180 \
  --since 2026-01-01 \
  --until 2026-06-30 \
  --log-level INFO
```

Executar somente após Fase C validada. `--since`/`--until` filtram por `updated_time` do anúncio.

---

### Fase E — Backfill de IDs do meta_ads_insights

Prioriza anúncios do `wpp.meta_ads_insights` ainda sem criativo coletado:

```bash
python3 collect_meta_creatives.py \
  --backfill \
  --discovery-days 90 \
  --log-level INFO
```

---

## Checkpoint e Retomada (Fase 3.1)

O coletor suporta retomada a partir de um `ad_id` específico:

```bash
# Falhou após ad_id=123456789012345 — retomar do próximo
python3 collect_meta_creatives.py \
  --discovery-days 90 \
  --resume 123456789012345 \
  --log-level INFO
```

**Como registrar checkpoint:** ao perceber falha parcial, copiar o `ad_id` do último log
`"Iniciando coleta"` ou `"Erro processando ad_id="` e passar via `--resume`.

---

## Integração Docker (n8n — Fase 3.1)

**Problema:** n8n roda em container Docker. `Execute Command` acessa o filesystem
do container, não da VPS host. O path `/home/ubuntu/scripts/...` não existe no container.

**Solução recomendada:** expor o coletor via endpoint HTTP local na VPS:

```bash
# /etc/systemd/system/meta-creatives-collector.service
[Unit]
Description=Meta Ads Creatives Collector HTTP Service
After=network.target

[Service]
Type=simple
User=ubuntu
WorkingDirectory=/home/ubuntu/scripts/meta-creatives-audit
Environment=META_ACCESS_TOKEN=...
Environment=META_AD_ACCOUNT_ID=...
Environment=SUPABASE_URL=...
Environment=SUPABASE_SERVICE_ROLE_KEY=...
ExecStart=/usr/bin/python3 collector_http_service.py --port 8765
Restart=on-failure

[Install]
WantedBy=multi-user.target
```

O n8n (container) chama `http://host.docker.internal:8765/collect` via HTTP Request node.
`COLLECTOR_INTERNAL_TOKEN` protege o endpoint (configurado como variável de ambiente no n8n).

**Alternativa simples:** usar SSH node no n8n com credencial SSH configurada.

---

## Reexecução Segura

O coletor é **idempotente por design**:
- Supabase: `Prefer: resolution=merge-duplicates` em todos os upserts
- Storage: `file_exists()` antes de qualquer upload
- Sem risco de duplicação em reexecuções

Reexecutar em caso de:
- Erro de rede (parcial)
- Limite de API atingido
- Novo anúncio criado desde a última execução

---

## Limites da Meta API

| Recurso                    | Limite estimado         | Mitigação                              |
|----------------------------|-------------------------|----------------------------------------|
| Requests por execução      | `_MAX_REQUESTS=300`     | Configurado em audit_meta_creatives.py |
| Rate limit (200 req/hora)  | ~3 req/min sustentável  | Backoff automático em MetaAPIClient    |
| Janela de insights máxima  | 37 meses                | `--discovery-days` limita a consulta   |

---

## Rollback

Se necessário reverter as tabelas:

```sql
-- Executar migration_v3_down.sql no Supabase SQL Editor
-- NÃO afeta wpp.meta_ads_insights nem tabelas pré-existentes
```

Para o bucket `meta-ads-covers`: esvaziar manualmente no Supabase Storage UI se necessário.

---

## Checklist Pré-Execução

- [ ] `migration_v3_up.sql` executado e tabelas criadas
- [ ] `storage_policies.sql` executado e bucket criado
- [ ] `SUPABASE_URL` configurado na VPS
- [ ] `SUPABASE_SERVICE_ROLE_KEY` configurado na VPS (nunca commitado)
- [ ] `META_ACCESS_TOKEN` válido (checar expiração)
- [ ] `META_AD_ACCOUNT_ID` correto (formato `act_xxx`)
- [ ] Fase A (dry-run) aprovada
- [ ] Fase B (piloto 25 ads) aprovada
- [ ] n8n workflow importado como **inativo**

---

*Revisão técnica obrigatória antes de qualquer execução.*
