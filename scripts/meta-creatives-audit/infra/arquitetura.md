# Arquitetura – CS Dash | Fase 3 | Meta Ads Creatives Intelligence

**Versão:** 3.1.0-poc | **Data:** 2026-11-30 | **Status:** Aguardando revisão técnica (Fase 3.1 — 10 correções aplicadas)

---

## 1. Visão Geral

A Fase 3 implementa a infraestrutura definitiva de Inteligência de Criativos do CS Dash.
O sistema coleta metadados e imagens de criativos do Meta Ads, persiste em 4 tabelas
no schema `wpp` do Supabase, e armazena imagens permanentes no bucket `meta-ads-covers`.

```
VPS (coletor)
  │
  ├── audit_meta_creatives.py (v2.2) ← validado: 139 testes
  │     fetch_ad_pool / classify_creative / analyze_creative / categorize_metrics
  │
  └── collect_meta_creatives.py (v3.1) ← este módulo
        ImageRecoveryPipeline (seleção por melhor resolução)
        StorageClient (bucket PRIVADO; signed URL temporária)
        SupabaseWriter (Content-Profile headers; asset UUID real)
        CreativesCollector (fetch_ad_insights() explícito)
              │
              ├─→ Supabase Storage ──→ bucket meta-ads-covers (PRIVADO)
              │                         acesso via signed URL gerada pelo backend
              └─→ Supabase DB (REST) ─→ wpp.meta_ads_creatives
                                        wpp.meta_ads_creative_assets (dedup por SHA-256)
                                        wpp.meta_ads_ad_assets (asset_id UUID real)
                                        wpp.meta_ads_creative_metrics (períodos NOT NULL)
                                        wpp.meta_ads_collector_runs (registro de execuções)
```

---

## 2. Fluxo de Coleta

### 2.1 Descoberta do Pool de Anúncios

`fetch_ad_pool()` (de v2.2) executa 3 estratégias em paralelo:

1. **Ativos:** `GET /act_xxx/ads?effective_status=ACTIVE` — máximo 25 candidatos
2. **Históricos:** `GET /act_xxx/insights?level=ad&date_preset=last_90d` — máximo 25 IDs distintos
3. **Fallback:** `GET /act_xxx/ads` sem filtro se ativo retornar vazio

Configurável via `--discovery-days N` (padrão: 90 dias).

### 2.2 Classificação de Formato

`classify_creative()` → `analyze_creative()` determinam o `media_format`:

| Formato   | Critério determinante                                                |
|-----------|----------------------------------------------------------------------|
| VIDEO     | `video_id` presente, mesmo com `image_url` (imagem = thumbnail)     |
| IMAGE     | `image_hash` ou `image_url` sem `video_id`                          |
| CAROUSEL  | `child_attachments` com 2+ itens                                     |
| FLEXIBLE  | `asset_feed_spec.ad_formats` com ≥2 tipos **distintos**             |
| MIXED     | `asset_feed_spec.videos[]` **E** `images[]` como ativos independentes |
| UNKNOWN   | Nenhuma estrutura reconhecida                                        |

> ⚠️ Múltiplos textos sozinhos ≠ FLEXIBLE. `video_id + image_url` = VIDEO (imagem é thumbnail).

### 2.3 Recuperação de Imagens (Cascata — Fase 3.1)

`ImageRecoveryPipeline.recover()` tenta 3 estratégias e seleciona o melhor candidato:

```
A. creative.image_url            → GET direto (download seguro)
B. Graph API thumbnail HD:
     GET /v25.0/{creative_id}
       ?fields=thumbnail_url&thumbnail_width=1080&thumbnail_height=1080
   → baixa a CDN URL retornada SEM modificá-la
   (os params HD são do request à API, não adicionados à CDN URL)
C. adimages com TODOS os hashes:
     GET /act_xxx/adimages
       ?hashes=["hash1","hash2","hash3",...]
       &fields=hash,url,width,height,original_width,original_height
   hashes extraídos de: image_hash, link_data.image_hash,
   asset_feed_spec.images[].hash, child_attachments[].image_hash
```

**Seleção do melhor candidato:** coleta todos os candidatos válidos e escolhe o de maior
pixel_area. Descarta 64×64 quando existe alternativa com dimensão > 64.

**Segurança (SSRF):** DNS pre-validation, bloqueio de IPs privados/loopback/multicast,
bytes limitados DURANTE streaming (não após), `allow_redirects=False`, bloqueia redirects com token.

**Pillow:** `img.verify()` → `img.load()`. SHA-256 calculado mesmo sem `meta_hash`.

### 2.4 Upload ao Storage (Fase 3.1)

`StorageClient.upload()` — bucket PRIVADO, deduplicação por SHA-256:

```
Path: {ad_account_num}/{sha256_do_conteudo}.{ext}
Ex:   123456789/e3b0c44298fc1c149afb.jpg
```

- `storage_public_url` = NULL; acesso via `generate_signed_url()` (expiresIn configurável)
- Verificação de existência antes do upload por SHA-256
- Nunca expõe `service_role_key` ao frontend

### 2.5 Persistência (Supabase REST — Fase 3.1)

`SupabaseWriter` usa `POST /rest/v1/{table}` com headers:
```
Content-Profile: wpp          ← schema (escrita)
Accept-Profile:  wpp          ← schema (leitura/retorno)
Prefer: resolution=merge-duplicates,return=minimal
```

**CORREÇÃO Fase 3.1:** Schema via `Content-Profile`/`Accept-Profile`, não `?schema=wpp` query param.

Chaves de upsert por tabela (on_conflict explícito):
- `meta_ads_creatives`:        `(ad_account_id, ad_id)`
- `meta_ads_creative_assets`:  `(ad_account_id, content_hash_sha256)` ← SHA-256, não meta_hash
- `meta_ads_ad_assets`:        `(ad_id, asset_id, role)`
- `meta_ads_creative_metrics`: `(ad_account_id, ad_id, period_since, period_until)` ← períodos NOT NULL
- `meta_ads_collector_runs`:   `(run_id)`

**asset_id flow (Fase 3.1):**
```
1. upsert_asset(row, return_representation=True) → retorna {"id": "uuid-real", ...}
2. asset_uuid = persisted["id"]
3. upsert_ad_asset_link({"asset_id": asset_uuid, ...})
```
Não insere o link antes de ter o UUID real do asset.

---

## 3. Modelagem de Dados

### 3.1 Diagrama de Entidades

```
wpp.meta_ads_insights        (pré-existente, NÃO MODIFICADO)
         │
         │ ad_id (referência lógica, sem FK explícita)
         ▼
wpp.meta_ads_creatives       1 linha por (ad_account_id, ad_id)
         │                   media_format, format_evidence, sync_status
         │
         │ creative_id
         ▼
wpp.meta_ads_creative_assets 1 linha por (ad_account_id, meta_hash)
         │                   deduplicação real de ativos reutilizados
         │
         │ N:M via meta_ads_ad_assets
         ▼
wpp.meta_ads_ad_assets       vínculo anúncio ↔ ativo + role + position

wpp.meta_ads_creative_metrics 1 linha por (ad_account_id, ad_id, period)
                              rankings, vídeo, breakdowns
```

### 3.2 Deduplicação de Ativos

O mesmo arquivo de imagem pode ser reutilizado por múltiplos anúncios.
A deduplicação opera em dois níveis:

- **Nível Conteúdo:** `content_hash_sha256` (SHA-256 dos bytes baixados) — chave primária de dedup (Fase 3.1). Funciona mesmo sem `meta_hash`.
- **Nível Meta (opcional):** `meta_hash` (image_hash reportado pela API) — pode ser NULL; detecta
  reutilização quando Meta reporta o mesmo hash para criativos diferentes

### 3.3 Separação de Responsabilidades

| Tabela                       | O que contém                              | O que NÃO contém                    |
|------------------------------|-------------------------------------------|--------------------------------------|
| `meta_ads_creatives`         | Metadados, formato, status de sync        | Métricas de entrega (já em insights) |
| `meta_ads_creative_assets`   | Ativos deduplificados, URL permanente      | Dados por anúncio                    |
| `meta_ads_ad_assets`         | Vínculo N:M ad ↔ asset                    | Dados de asset ou ad                 |
| `meta_ads_creative_metrics`  | Rankings, vídeo, breakdowns               | Impressões/gastos (já em insights)   |

---

## 4. Segurança e Credenciais

| Variável                    | Uso                              | Onde configurar |
|-----------------------------|----------------------------------|-----------------|
| `META_ACCESS_TOKEN`         | Bearer header da API Meta        | VPS env (já configurado) |
| `META_AD_ACCOUNT_ID`        | `act_xxx` da conta               | VPS env (já configurado) |
| `SUPABASE_URL`              | Base URL do projeto Supabase     | VPS env |
| `SUPABASE_SERVICE_ROLE_KEY` | Acesso ao Storage e REST API     | VPS env |

**Regras:**
- Token Meta nunca em query params (sempre `Authorization: Bearer`)
- Service role key nunca commitada no git
- URLs assinadas Meta nunca persistidas (sanitização obrigatória antes do upsert)

---

## 5. n8n Workflow

O workflow `n8n_cs_meta_creatives.json` é **inativo por padrão** (`"active": false`).
Deve ser importado manualmente no n8n da VPS e ativado apenas após revisão técnica.

Topologia:
```
[Cron: diário 03:00]
       │
       ▼
[Execute Command: python3 collect_meta_creatives.py --discovery-days 90]
       │
       ├─ sucesso → [Set: status=ok] → [Supabase: log na tabela de execuções]
       └─ erro    → [Set: status=error] → [Send Email: alerta técnico]
```

---

## 6. Estratégia de Backfill

Ver `backfill_strategy.md` para o plano completo.

Resumo:
1. **Fase A** (dry-run): `--dry-run --max-ads 10` → validar logs sem persistir
2. **Fase B** (piloto): `--max-ads 25` → validar 25 anúncios no Supabase
3. **Fase C** (completo): sem `--max-ads` → pool completo
4. **Fase D** (histórico): aumentar `--discovery-days 180` para backfill profundo

---

## 7. Dependências

| Pacote        | Versão mínima | Uso                                     |
|---------------|---------------|-----------------------------------------|
| `requests`    | 2.31          | HTTP (Meta API, Supabase REST, Storage) |
| `Pillow`      | 10.0          | Validação real de imagem (`img.load()`) |
| `python`      | 3.10          | f-strings, `match`, type hints          |

Todas já instaladas na VPS para a v2.2.

---

## 8. Restrições e Preservação

**NÃO ALTERAR:**
- `wpp.meta_ads_insights` (tabela pré-existente)
- Workflows Meta Ads existentes no n8n
- Workflows Instagram, CAPI, CTWA
- CS Dash em produção e homologação
- ERP Club

**FLUXO DE DEPLOY:**
1. Revisão técnica deste documento e dos arquivos SQL
2. Executar `migration_v3_up.sql` no Supabase (uma vez)
3. Executar `storage_policies.sql` no Supabase (uma vez)
4. Deploy do `collect_meta_creatives.py` na VPS
5. Importar `n8n_cs_meta_creatives.json` no n8n (inativo)
6. Executar dry-run na VPS e validar logs
7. Ativar workflow n8n após validação

---

*Documento gerado automaticamente. Revisão técnica obrigatória antes de qualquer implantação.*
