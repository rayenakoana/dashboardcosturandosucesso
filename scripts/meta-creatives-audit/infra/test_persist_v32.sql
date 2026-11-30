-- Apenas PostgreSQL descartável, banco vazio: executa primeiro a suíte aprovada.
\set ON_ERROR_STOP on
\ir test_migration_v32.sql
\ir migration_v32_up.sql
\ir persist_v32_up.sql
DO $$
BEGIN
  IF has_function_privilege('anon','wpp.persist_meta_ads_snapshot_v32(jsonb)','EXECUTE')
    OR has_function_privilege('authenticated','wpp.persist_meta_ads_snapshot_v32(jsonb)','EXECUTE')
    OR NOT has_function_privilege('service_role','wpp.persist_meta_ads_snapshot_v32(jsonb)','EXECUTE') THEN
    RAISE EXCEPTION 'Permissoes RPC incorretas';
  END IF;
END $$;
BEGIN;
SET LOCAL ROLE service_role;
DO $$
DECLARE
  h text := repeat('a',64);
  s jsonb;
  result jsonb;
BEGIN
  s:=jsonb_build_object(
    'creative',jsonb_build_object('ad_account_id','act_123','ad_id','101','creative_id','201',
      'media_format','VIDEO','format_configured','[]'::jsonb,'format_evidence','[]'::jsonb,
      'creative_metadata','{}'::jsonb,'video_evidence','{}'::jsonb,'delivery_has_history',true),
    'assets',jsonb_build_array(jsonb_build_object('ad_account_id','act_123','content_hash_sha256',h,
      'storage_bucket','meta-ads-covers','storage_path','123/'||h||'.jpg',
      'width',1080,'height',1920,'mime_type','image/jpeg','file_size_bytes',100)),
    'links',jsonb_build_array(
      jsonb_build_object('ad_account_id','act_123','ad_id','101','creative_id','201',
        'content_hash_sha256',h,'asset_role','cover','position',0,'source_field','adimages'),
      jsonb_build_object('ad_account_id','act_123','ad_id','101','creative_id','201',
        'content_hash_sha256',h,'asset_role','video_thumbnail','position',0,'source_field','adimages')),
    'metrics',jsonb_build_object('ad_account_id','act_123','ad_id','101','period_since','2026-06-17',
      'period_until','2026-11-26','returned_since','2026-06-17','returned_until','2026-11-26',
      'granularity','range','attribution_key','unknown','sync_status','ok',
      'metrics','{"outbound_clicks_ctr":{"status":"available_with_value","value":0.020873}}'::jsonb,
      'breakdowns','{}'::jsonb,'source_meta','{}'::jsonb));
  result:=wpp.persist_meta_ads_snapshot_v32(s);
  IF result->>'status'<>'ok' THEN RAISE EXCEPTION 'RPC falhou'; END IF;
  PERFORM wpp.persist_meta_ads_snapshot_v32(s);
  IF (SELECT count(*) FROM wpp.meta_ads_creatives)<>1
     OR (SELECT count(*) FROM wpp.meta_ads_creative_assets)<>1
     OR (SELECT count(*) FROM wpp.meta_ads_ad_assets)<>2
     OR (SELECT count(*) FROM wpp.meta_ads_creative_metrics)<>1 THEN
    RAISE EXCEPTION 'Reexecucao duplicou registros';
  END IF;
  -- Falha depois do upsert de metadados: o subtransaction deve preservar tudo.
  BEGIN
    PERFORM wpp.persist_meta_ads_snapshot_v32(
      jsonb_set(jsonb_set(s,'{creative,ad_name}','"NAO PERSISTIR"'),
                '{links,1,ad_id}','"999"'));
    RAISE EXCEPTION 'Teste aceitou vinculo invalido';
  EXCEPTION WHEN raise_exception THEN
    IF SQLERRM<>'Vinculo invalido' THEN RAISE; END IF;
  END;
  IF (SELECT count(*) FROM wpp.meta_ads_ad_assets)<>2
     OR EXISTS (SELECT 1 FROM wpp.meta_ads_creatives WHERE ad_name='NAO PERSISTIR') THEN
    RAISE EXCEPTION 'Falha nao atomica';
  END IF;
  -- Uma nova versão preserva os vínculos da anterior.
  s:=jsonb_set(jsonb_set(jsonb_set(s,'{creative,creative_id}','"202"'),
            '{links,0,creative_id}','"202"'),'{links,1,creative_id}','"202"');
  PERFORM wpp.persist_meta_ads_snapshot_v32(s);
  IF (SELECT count(*) FROM wpp.meta_ads_creatives)<>2
     OR (SELECT count(*) FROM wpp.meta_ads_creatives WHERE is_current)<>1
     OR (SELECT count(*) FROM wpp.meta_ads_creatives WHERE is_current AND creative_id='202')<>1
     OR (SELECT count(*) FROM wpp.meta_ads_creative_assets)<>1
     OR (SELECT count(*) FROM wpp.meta_ads_ad_assets)<>4
     OR (SELECT count(*) FROM wpp.meta_ads_creative_metrics)<>1 THEN
    RAISE EXCEPTION 'Versionamento ou compartilhamento falhou';
  END IF;
END $$;
ROLLBACK;
\ir persist_v32_down.sql
\ir migration_v32_down.sql
\echo 'OK: RPC, permissoes, reexecucao, atomicidade, versionamento e rollback'
