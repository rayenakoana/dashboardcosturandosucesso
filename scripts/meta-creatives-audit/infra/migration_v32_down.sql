-- PROPOSTA: rollback apenas do schema v3.2 vazio, sem CASCADE.
-- Nunca usar para apagar uma implantação com dados; nesse caso exportar e revisar.
BEGIN;
LOCK TABLE wpp.meta_ads_creatives, wpp.meta_ads_creative_assets,
  wpp.meta_ads_ad_assets, wpp.meta_ads_creative_metrics,
  wpp.meta_ads_collector_runs IN ACCESS EXCLUSIVE MODE;
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM wpp.meta_ads_creatives)
     OR EXISTS (SELECT 1 FROM wpp.meta_ads_creative_assets)
     OR EXISTS (SELECT 1 FROM wpp.meta_ads_ad_assets)
     OR EXISTS (SELECT 1 FROM wpp.meta_ads_creative_metrics)
     OR EXISTS (SELECT 1 FROM wpp.meta_ads_collector_runs) THEN
    RAISE EXCEPTION 'Rollback bloqueado: existem dados da Fase 3.2';
  END IF;
END;
$$;
DROP TABLE wpp.meta_ads_ad_assets;
DROP TABLE wpp.meta_ads_creative_metrics;
DROP TABLE wpp.meta_ads_creative_assets;
DROP TABLE wpp.meta_ads_creatives;
DROP TABLE wpp.meta_ads_collector_runs;
DROP FUNCTION wpp.set_meta_ads_v32_updated_at();
COMMIT;
