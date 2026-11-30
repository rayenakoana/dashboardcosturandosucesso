-- =============================================================================
-- migration_v3_down.sql  –  Rollback Fase 3.1
-- Projeto: syecwttpsvrmhdvinjmt  |  Schema: wpp
-- NÃO EXECUTAR sem revisão técnica.
-- Remove apenas o que foi criado em migration_v3_up.sql.
-- NÃO remove wpp.meta_ads_insights nem qualquer tabela pré-existente.
-- =============================================================================

-- CORREÇÃO Fase 3.1: sem DROP TABLE CASCADE.
-- Ordem importa: tabela com FK removida primeiro.
-- ON DELETE RESTRICT na FK ad_assets→assets impede remoção acidental de assets com links.

-- Remove triggers antes das tabelas
DROP TRIGGER IF EXISTS trg_macm_updated_at ON wpp.meta_ads_creative_metrics;
DROP TRIGGER IF EXISTS trg_maca_updated_at ON wpp.meta_ads_creative_assets;
DROP TRIGGER IF EXISTS trg_mac_updated_at  ON wpp.meta_ads_creatives;

-- Remove políticas RLS
DROP POLICY IF EXISTS "macm_service_all"               ON wpp.meta_ads_creative_metrics;
DROP POLICY IF EXISTS "macm_authenticated_select"      ON wpp.meta_ads_creative_metrics;
DROP POLICY IF EXISTS "maaa_service_all"               ON wpp.meta_ads_ad_assets;
DROP POLICY IF EXISTS "maaa_authenticated_select"      ON wpp.meta_ads_ad_assets;
DROP POLICY IF EXISTS "maca_service_all"               ON wpp.meta_ads_creative_assets;
DROP POLICY IF EXISTS "maca_authenticated_select"      ON wpp.meta_ads_creative_assets;
DROP POLICY IF EXISTS "mac_service_all"                ON wpp.meta_ads_creatives;
DROP POLICY IF EXISTS "mac_authenticated_select"       ON wpp.meta_ads_creatives;
DROP POLICY IF EXISTS "macr_service_all"               ON wpp.meta_ads_collector_runs;
DROP POLICY IF EXISTS "macr_authenticated_select"      ON wpp.meta_ads_collector_runs;

-- Remove tabelas (sem CASCADE — falha explicitamente se houver dependências não previstas)
DROP TABLE IF EXISTS wpp.meta_ads_ad_assets;
DROP TABLE IF EXISTS wpp.meta_ads_creative_metrics;
DROP TABLE IF EXISTS wpp.meta_ads_creative_assets;
DROP TABLE IF EXISTS wpp.meta_ads_creatives;
DROP TABLE IF EXISTS wpp.meta_ads_collector_runs;

-- CORREÇÃO Fase 3.1: remove SOMENTE a função criada por esta migration.
-- Não remove wpp.set_updated_at() caso exista (pertence a outro contexto).
DROP FUNCTION IF EXISTS wpp.set_meta_ads_updated_at();
