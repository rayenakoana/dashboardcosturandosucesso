-- psql -X -v ON_ERROR_STOP=1 -d csdash_meta_v32_test -f test_migration_v32.sql
-- SOMENTE PostgreSQL descartável, banco vazio, sem credenciais reais.
\set ON_ERROR_STOP on
DO $$
BEGIN
  IF current_database() <> 'csdash_meta_v32_test'
     OR to_regnamespace('wpp') IS NOT NULL
     OR EXISTS (SELECT 1 FROM pg_roles WHERE rolname IN ('anon','authenticated','service_role')) THEN
    RAISE EXCEPTION 'Teste permitido apenas em PostgreSQL descartável vazio';
  END IF;
END $$;
CREATE ROLE anon NOLOGIN;
CREATE ROLE authenticated NOLOGIN;
CREATE ROLE service_role NOLOGIN;
CREATE SCHEMA wpp;
GRANT USAGE ON SCHEMA wpp TO anon, authenticated, service_role;
CREATE TABLE wpp.meta_ads_insights (id integer PRIMARY KEY);
INSERT INTO wpp.meta_ads_insights VALUES (42);
CREATE FUNCTION wpp.set_updated_at() RETURNS integer LANGUAGE sql AS 'SELECT 42';
ALTER DEFAULT PRIVILEGES IN SCHEMA wpp GRANT ALL ON TABLES TO anon, authenticated, service_role;

\ir migration_v32_up.sql

DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['meta_ads_creatives','meta_ads_creative_assets',
    'meta_ads_ad_assets','meta_ads_creative_metrics','meta_ads_collector_runs'] LOOP
    IF has_table_privilege('anon', 'wpp.'||t, 'SELECT')
      OR has_table_privilege('authenticated','wpp.'||t,'SELECT')
      OR has_table_privilege('authenticated','wpp.'||t,'INSERT')
      OR NOT has_table_privilege('service_role','wpp.'||t,'INSERT')
      OR has_table_privilege('service_role','wpp.'||t,'DELETE') THEN
      RAISE EXCEPTION 'Permissão incorreta em %',t;
    END IF;
    IF NOT EXISTS(SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
      WHERE n.nspname='wpp' AND c.relname=t AND c.relrowsecurity) THEN
      RAISE EXCEPTION 'RLS ausente em %',t;
    END IF;
  END LOOP;
END $$;

BEGIN;
SET LOCAL ROLE service_role;
INSERT INTO wpp.meta_ads_creatives(ad_account_id,ad_id,creative_id,media_format)
VALUES ('act_test','ad1','cr1','IMAGE'),('act_test','ad2','cr2','VIDEO');
INSERT INTO wpp.meta_ads_creative_assets(ad_account_id,content_hash_sha256,storage_path,width,height,mime_type,file_size_bytes)
VALUES ('act_test',repeat('a',64),'test/a.jpg',1080,1920,'image/jpeg',15000);
INSERT INTO wpp.meta_ads_creative_assets(ad_account_id,content_hash_sha256,storage_path,width,height,mime_type,file_size_bytes)
VALUES ('act_test',repeat('a',64),'test/a.jpg',1080,1920,'image/jpeg',15000)
ON CONFLICT(ad_account_id,content_hash_sha256) DO UPDATE SET validated_at=now();
INSERT INTO wpp.meta_ads_ad_assets(ad_account_id,ad_id,creative_id,content_hash_sha256,asset_role,position,source_field)
VALUES ('act_test','ad1','cr1',repeat('a',64),'cover',0,'adimages'),
       ('act_test','ad2','cr2',repeat('a',64),'cover',0,'thumbnail_url');
INSERT INTO wpp.meta_ads_creative_metrics(ad_account_id,ad_id,period_since,period_until,granularity,returned_since,returned_until,sync_status,metrics)
VALUES ('act_test','ad1','2026-06-17','2026-11-26','range','2026-06-17','2026-11-26','ok',
  '{"outbound_clicks_ctr":{"status":"available_with_value","value":0.020873}}');
DO $$
BEGIN
  IF (SELECT count(*) FROM wpp.meta_ads_creative_assets) <> 1 THEN RAISE EXCEPTION 'Dedup falhou'; END IF;
  IF (SELECT count(*) FROM wpp.meta_ads_ad_assets) <> 2 THEN RAISE EXCEPTION 'Vínculos falharam'; END IF;
  BEGIN
    INSERT INTO wpp.meta_ads_creatives(ad_account_id,ad_id,creative_id) VALUES('act_test','ad1','cr3');
    RAISE EXCEPTION 'Aceitou duas versões atuais';
  EXCEPTION WHEN unique_violation THEN NULL; END;
  BEGIN
    INSERT INTO wpp.meta_ads_ad_assets(ad_account_id,ad_id,creative_id,content_hash_sha256,asset_role,source_field)
    VALUES('act_test','ad1','cr1',repeat('a',64),'cover','adimages');
    RAISE EXCEPTION 'Aceitou duas capas principais';
  EXCEPTION WHEN unique_violation THEN NULL; END;
  BEGIN
    INSERT INTO wpp.meta_ads_ad_assets(ad_account_id,ad_id,creative_id,content_hash_sha256,asset_role,source_field)
    VALUES('act_other','ad1','cr1',repeat('a',64),'cover','adimages');
    RAISE EXCEPTION 'Aceitou vínculo entre contas';
  EXCEPTION WHEN foreign_key_violation THEN NULL; END;
  BEGIN
    INSERT INTO wpp.meta_ads_creative_metrics(ad_account_id,ad_id,period_since,period_until,granularity,sync_status)
    VALUES ('act_test','ad1','2026-01-01','2026-01-31','range','ok');
    RAISE EXCEPTION 'Aceitou snapshot sem período confirmado';
  EXCEPTION WHEN check_violation THEN NULL; END;
END $$;
ROLLBACK;

\ir migration_v32_down.sql
DO $$
BEGIN
  IF to_regclass('wpp.meta_ads_creatives') IS NOT NULL
     OR to_regclass('wpp.meta_ads_creative_assets') IS NOT NULL
     OR to_regclass('wpp.meta_ads_ad_assets') IS NOT NULL
     OR to_regclass('wpp.meta_ads_creative_metrics') IS NOT NULL
     OR to_regclass('wpp.meta_ads_collector_runs') IS NOT NULL
     OR to_regprocedure('wpp.set_meta_ads_v32_updated_at()') IS NOT NULL
     OR (SELECT count(*) FROM wpp.meta_ads_insights WHERE id=42) <> 1
     OR wpp.set_updated_at() <> 42 THEN
    RAISE EXCEPTION 'Rollback ou preservação do legado falhou';
  END IF;
END $$;
\echo 'OK: migration, grants, RLS, deduplicacao, FKs, periodos e rollback'
