-- =============================================================================
-- precheck_v3.sql  –  Verificações pré-implantação (somente leitura)
-- Projeto: syecwttpsvrmhdvinjmt  |  Schema: wpp
-- Executar ANTES de migration_v3_up.sql para garantir estado seguro.
-- APENAS SELECT / queries informacionais. Nenhuma modificação.
-- =============================================================================

-- 1. Confirma que o schema wpp existe
SELECT schema_name
FROM information_schema.schemata
WHERE schema_name = 'wpp';
-- Esperado: 1 linha com schema_name = 'wpp'

-- 2. Confirma que wpp.meta_ads_insights existe e NÃO será afetada
SELECT table_schema, table_name
FROM information_schema.tables
WHERE table_schema = 'wpp'
  AND table_name = 'meta_ads_insights';
-- Esperado: 1 linha. Se retornar 0, a tabela não existe (não é bloqueante, mas deve ser investigado).

-- 3. Verifica se as tabelas da Fase 3 JÁ existem (rollback necessário antes de re-executar)
SELECT table_schema, table_name
FROM information_schema.tables
WHERE table_schema = 'wpp'
  AND table_name IN (
    'meta_ads_creatives',
    'meta_ads_creative_assets',
    'meta_ads_ad_assets',
    'meta_ads_creative_metrics',
    'meta_ads_collector_runs'
  )
ORDER BY table_name;
-- Esperado: 0 linhas. Se retornar > 0, executar migration_v3_down.sql antes de continuar.

-- 4. Verifica se a função de trigger única já existe (protege contra duplicação)
SELECT routine_schema, routine_name
FROM information_schema.routines
WHERE routine_schema = 'wpp'
  AND routine_name = 'set_meta_ads_updated_at';
-- Esperado: 0 linhas. Se retornar 1, executar migration_v3_down.sql antes de continuar.

-- 5. Verifica se a função genérica compartilhada (set_updated_at) existe
-- (a migration NÃO sobrescreve esta — verificação de segurança)
SELECT routine_schema, routine_name
FROM information_schema.routines
WHERE routine_schema = 'wpp'
  AND routine_name = 'set_updated_at';
-- Informacional: se existir, não será afetada pela migration.

-- 6. Verifica bucket meta-ads-covers no storage
SELECT id, name, public, file_size_limit
FROM storage.buckets
WHERE id = 'meta-ads-covers';
-- Esperado: 1 linha com public = false (após storage_policies.sql).
-- Se 0 linhas: storage_policies.sql ainda não foi executado.
-- Se public = true: BLOQUEANTE — executar correção em storage_policies.sql.

-- 7. Conta registros em wpp.meta_ads_insights (baseline para validação pós-implantação)
SELECT COUNT(*) AS total_insights
FROM wpp.meta_ads_insights;
-- Anote este número. Deve ser IDÊNTICO após a migration.

-- 8. Verifica função rls_allow_all (usada na v3.0; migração v3.1 usa políticas específicas por role)
SELECT routine_schema, routine_name
FROM information_schema.routines
WHERE routine_name = 'rls_allow_all';
-- Informacional. As novas políticas RLS não dependem desta função.

-- 9. Verifica conflito de nome nos índices (idempotência)
SELECT indexname, tablename, schemaname
FROM pg_indexes
WHERE schemaname = 'wpp'
  AND indexname IN (
    'idx_mac_ad_id', 'idx_mac_ad_account_id', 'idx_mac_creative_id',
    'idx_maca_meta_hash', 'idx_maca_content_hash',
    'idx_maaa_ad_id', 'idx_maaa_asset_id',
    'idx_macm_ad_id', 'idx_macm_period',
    'idx_macr_started_at'
  );
-- Esperado: 0 linhas. Se > 0: executar migration_v3_down.sql antes de continuar.

-- =============================================================================
-- Resumo: a migration pode ser executada com segurança se:
--   - Query 3 retornar 0 linhas (tabelas não existem)
--   - Query 4 retornar 0 linhas (função trigger não existe)
--   - Query 9 retornar 0 linhas (índices não existem)
--   - Query 6 retornar public = false (bucket privado configurado) OU 0 linhas (criar depois)
-- =============================================================================
