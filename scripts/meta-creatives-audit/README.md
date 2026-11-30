# Meta Ads Creatives Audit – POC v2.1

Script de auditoria de criativos de anúncios da Meta (Facebook/Instagram).  
Versão da API: **v25.0** (padrão; configurável via `META_API_VERSION`).

---

## Arquivos

| Arquivo | Descrição |
|---|---|
| `audit_meta_creatives.py` | Script principal v2.1 |
| `test_audit_static.py` | Testes estáticos (sem credenciais reais) |
| `requirements.txt` | Dependências Python |
| `.env.example` | Template de variáveis de ambiente |
| `.gitignore` | Exclui `.env`, relatórios e logs do git |

---

## Restrições de operação

- Somente operações de **leitura** na Meta (sem criação, edição ou exclusão).
- Não alterar: n8n, Supabase, CAPI, CTWA, frontend, produção, homologação.
- Não criar tabelas, buckets ou políticas RLS.
- Não realizar `git pull` no diretório `csdash-integracao-teste`.
- POC **não** é considerada validada até a execução real na VPS ser confirmada.

---

## Segurança

- Autenticação via `Authorization: Bearer` (token nunca em URL ou parâmetro).
- Token nunca registrado em log nem em relatório, nem parcialmente.
- URLs sanitizadas (sem query params) em logs **e** no relatório JSON.
- Erros e respostas sanitizados antes do log e do relatório.
- Redirecionamentos para domínios externos bloqueados.
- Download de capas via sessão HTTP **separada**, sem credenciais Meta.
- Download de capas: HTTPS obrigatório, host autorizado, sem IPs privados/loopback.
- Validação completa com Pillow (`img.load()`): integridade + dimensões.
- Fallback `thumbnail_url` → `image_url` se a primeira falhar ou resolução insuficiente.
- Arquivos temporários excluídos após cada validação de capa.
- Número máximo de requisições e paginações limitado por constante.
- Tempo máximo de execução: 300 segundos.
- Sem criação de arquivo `.env` com credenciais.
- URLs assinadas de CDN não aparecem no relatório JSON.

---

## Configuração

Defina as variáveis de ambiente **antes** de executar.  
Nunca salve o token em arquivo `.env` nem o envie ao GitHub.

```bash
export META_ACCESS_TOKEN='EAA...'
export META_AD_ACCOUNT_ID='act_388021709289112'
# Opcional – padrão: v25.0
export META_API_VERSION='v25.0'
```

---

## Instalação (VPS – diretório isolado)

### Passo 1 – Baixar exclusivamente a POC usando o commit exato

```bash
mkdir -p /home/ubuntu/csdash-meta-creatives-poc && cd /home/ubuntu/csdash-meta-creatives-poc

git clone \
  --filter=blob:none \
  --no-checkout \
  https://github.com/rayenakoana/dashboardcosturandosucesso.git \
  repo

cd repo
git sparse-checkout init --cone
git sparse-checkout set scripts/meta-creatives-audit
git checkout COMMIT_HASH_AQUI

cd scripts/meta-creatives-audit
```

> Substitua `COMMIT_HASH_AQUI` pelo hash completo informado na entrega.

### Passo 2 – Criar ambiente virtual isolado

```bash
python3 -m venv venv
source venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
```

---

## Execução

### Dry-run (valida token e conta, sem buscar anúncios)

```bash
python3 audit_meta_creatives.py --dry-run
```

### Execução completa (5 anúncios com diversidade de formato)

```bash
python3 audit_meta_creatives.py
```

### Com período explícito de insights

```bash
python3 audit_meta_creatives.py --insights-since 2026-06-01 --insights-until 2026-11-30
```

### Opções disponíveis

```
--dry-run                    Valida credenciais sem buscar anúncios
--limit N                    Número de anúncios (padrão: 5)
--skip-thumbnails            Pula validação de capas
--skip-metrics               Pula coleta de métricas
--output-dir DIR             Diretório para o relatório JSON (padrão: ./reports)
--insights-since YYYY-MM-DD  Início do período de insights
--insights-until YYYY-MM-DD  Fim do período de insights (usar com --insights-since)
```

---

## Saída

Após a execução, dois arquivos são gerados:

- **Relatório JSON**: `reports/meta_audit_v2_<timestamp>.json`
- **Log de execução**: `logs/audit_<timestamp>.log`

O relatório contém:
- Informações da conta (nome, moeda, fuso horário)
- Versão da API solicitada (`api_version_requested`) e efetiva (`api_version_reported` via header `facebook-api-version`)
- Até 5 anúncios com diversidade de formato, incluindo históricos
- Por anúncio: id, nome, campanha, conjunto, criativo, formato com evidência estrutural, fonte do criativo (`creative` ou `adcreatives`)
- Validação de capa: HTTP status, MIME por assinatura real, dimensões completas (Pillow), campo-fonte
- Métricas com status e valor: `impressions`, `reach`, `inline_link_click_ctr`, `video_play_actions`, `video_view_3s`, breakdowns `age_gender`, `device`, `placement`, `placement_pos`
- Status por métrica: `available_with_value`, `available_zero`, `no_data`, `incompatible`, `permission_error`, `temporary_error`, `not_tested`
- Contagem total de requisições à API
- Período de insights utilizado
- Limitações encontradas e recomendações

---

## Testes locais

Execute sem credenciais reais:

```bash
python3 test_audit_static.py
```

Cobertura dos testes (111 testes):
- Sanitização de token em logs
- Sanitização e strip de URLs (incluindo CDN assinadas)
- Classificação de erros API: `permission_error`, `temporary_error`, `incompatible`
- Validação de host de mídia: `_is_authorized_media_host`, `_check_media_url`
- Bloqueio de IPs privados: `_is_private_host` (mocked)
- Classificação de formato: CAROUSEL, VIDEO, IMAGE, FLEXIBLE, MIXED, UNKNOWN
- **SHARE sem evidência estrutural → UNKNOWN** (não VIDEO)
- **SHARE com video_id → VIDEO**, com image_url → IMAGE
- **Formato MIXED** (video_id + imagem)
- Categorização de métricas com `{status, value}` por campo
- Novos campos: `inline_link_click_ctr`, `video_play_actions`, `video_view_3s`
- Novo breakdown `placement_pos`
- Distinção entre `not_tested` (grupo ausente) e `no_data` (campo ausente no grupo)
- Propagação de `permission_error` e `temporary_error` por campo
- Validação de capas (mocked): HTTPS, host autorizado, IP privado bloqueado
- Fallback `thumbnail_url → image_url`
- Limpeza de arquivos temporários
- URL sanitizada no resultado de validação
- Seleção diversificada: `select_diverse_ads` com dict `{active, historical}`
- Garantia mínima de anúncios históricos
- Relatório sem token, sem URLs assinadas
- `MetaAPIClient`: Bearer, `api_version_reported`, `exec_start`, timeout
- Header `facebook-api-version` armazenado (não `x-fb-rev`)
- Extração de criativo: `creative` como primário, `adcreatives` como fallback
- Período de insights: explícito `time_range` ou `lifetime`

---

## Encerrar ambiente virtual

```bash
deactivate
```
