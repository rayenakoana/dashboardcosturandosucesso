-- =============================================================================
-- migration_v3_down.sql  –  Rollback Fase 3
-- Projeto: syecwttpsvrmhdvinjmt  |  Schema: wpp
-- NÃO EXECUTAR sem revisão técnica.
-- Remove apenas o que foi criado em migration_v3_up.sql.
-- NÃO remove wpp.meta_ads_insights nem qualquer tabela pré-existente.
-- =============================================================================

-- Ordem importa: remover FK dependente antes da tabela referenciada.

DROP TABLE IF EXISTS wpp.meta_ads_ad_assets      CASCADE;
DROP TABLE IF EXISTS wpp.meta_ads_creative_metrics CASCADE;
DROP TABLE IF EXISTS wpp.meta_ads_creative_assets CASCADE;
DROP TABLE IF EXISTS wpp.meta_ads_creatives       CASCADE;

DROP FUNCTION IF EXISTS wpp.set_updated_at();
