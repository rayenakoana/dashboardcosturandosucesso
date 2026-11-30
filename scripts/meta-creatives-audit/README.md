# Meta Ads Creatives Audit – POC v2

Script de auditoria de criativos de anúncios da Meta (Facebook/Instagram).  
Versão da API: **v25.0** (padrão; configurável via `META_API_VERSION`).

---

## Arquivos

| Arquivo | Descrição |
|---|---|
| `audit_meta_creatives.py` | Script principal v2 |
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
- Token nunca registrado em log, nem parcialmente.
- URLs são sanitizadas (sem query params) antes do log.
- Exceções e respostas de erro são sanitizadas antes do log.
- Redirecionamentos para domínios externos são bloqueados.
- Download de capas via sessão HTTP **separada**, sem credenciais Meta.
- Arquivos temporários excluídos após cada validação de capa.
- Número máximo de requisições e paginações limitado por constante.
- Sem criação de arquivo `.env` com credenciais.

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

### Passo 1 – Baixar exclusivamente a POC

```bash
mkdir -p ~/meta-audit-poc && cd ~/meta-audit-poc

git clone \
  --filter=blob:none \
  --no-checkout \
  --depth=1 \
  --branch feature/meta-ads-creatives-poc-v1 \
  https://github.com/rayenakoana/dashboardcosturandosucesso.git \
  repo

cd repo
git sparse-checkout init --cone
git sparse-checkout set scripts/meta-creatives-audit
git checkout feature/meta-ads-creatives-poc-v1

cd scripts/meta-creatives-audit
```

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

### Opções disponíveis

```
--dry-run              Valida credenciais sem buscar anúncios
--limit N              Número de anúncios (padrão: 5)
--skip-thumbnails      Pula validação de capas
--skip-metrics         Pula coleta de métricas
--output-dir DIR       Diretório para o relatório JSON (padrão: ./reports)
```

### Exemplos

```bash
# Apenas métricas, sem download de capas
python3 audit_meta_creatives.py --skip-thumbnails

# Buscar 3 anúncios, salvar em diretório customizado
python3 audit_meta_creatives.py --limit 3 --output-dir /tmp/relatorios
```

---

## Saída

Após a execução, dois arquivos são gerados:

- **Relatório JSON**: `reports/meta_audit_v2_<timestamp>.json`
- **Log de execução**: `logs/audit_<timestamp>.log`

O relatório contém:
- Informações da conta (nome, moeda, fuso horário)
- Versão da API solicitada e reportada
- 5 anúncios com diversidade de formato (CAROUSEL, VIDEO, IMAGE, FLEXIBLE)
- Por anúncio: id, nome, campanha, conjunto, criativo, formato com evidência estrutural
- Validação de capa (status HTTP, MIME, dimensões, tamanho)
- Métricas categorizadas: `available_with_value`, `available_zero`, `no_data`, `incompatible`, `not_tested`
- Contagem total de requisições à API
- Limitações encontradas e recomendações

---

## Testes locais

Execute sem credenciais reais:

```bash
python3 test_audit_static.py
```

Cobertura dos testes:
- Sanitização de token em logs
- Sanitização de URLs
- Classificação de formato (CAROUSEL, VIDEO, IMAGE, FLEXIBLE, UNKNOWN)
- Categorização de métricas (todos os 5 status)
- Validação de capas (mocked): MIME, dimensões, limpeza de temporários
- Estrutura do relatório JSON
- Ausência de credenciais no relatório
- Inicialização segura do MetaAPIClient (Bearer, sem token em URL)
- Seleção diversificada de anúncios

---

## Encerrar ambiente virtual

```bash
deactivate
```
