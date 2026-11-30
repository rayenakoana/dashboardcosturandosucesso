-- Fase 3.2: persistência transacional de um snapshot de anúncio.
-- Depende de migration_v32_up.sql. Validar primeiro em PostgreSQL descartável.
BEGIN;
CREATE FUNCTION wpp.persist_meta_ads_snapshot_v32(p_snapshot jsonb)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE
  c wpp.meta_ads_creatives%ROWTYPE;
  a wpp.meta_ads_creative_assets%ROWTYPE;
  l wpp.meta_ads_ad_assets%ROWTYPE;
  m wpp.meta_ads_creative_metrics%ROWTYPE;
  item jsonb;
  n integer := 0;
  cover_count integer := 0;
  ext text;
BEGIN
  IF jsonb_typeof(p_snapshot) IS DISTINCT FROM 'object'
     OR jsonb_typeof(p_snapshot->'creative') IS DISTINCT FROM 'object'
     OR jsonb_typeof(p_snapshot->'assets') IS DISTINCT FROM 'array'
     OR jsonb_typeof(p_snapshot->'links') IS DISTINCT FROM 'array'
     OR jsonb_typeof(p_snapshot->'metrics') IS DISTINCT FROM 'object' THEN
    RAISE EXCEPTION 'Snapshot invalido';
  END IF;
  c := jsonb_populate_record(NULL::wpp.meta_ads_creatives,p_snapshot->'creative');
  m := jsonb_populate_record(NULL::wpp.meta_ads_creative_metrics,p_snapshot->'metrics');
  IF c.ad_account_id IS NULL OR c.ad_account_id !~ '^act_[0-9]+$'
     OR c.ad_id IS NULL OR c.ad_id !~ '^[0-9]+$'
     OR c.creative_id IS NULL OR c.creative_id !~ '^[0-9]+$'
     OR c.media_format IS NULL
     OR c.media_format NOT IN ('IMAGE','VIDEO','UNKNOWN')
     OR m.ad_account_id IS DISTINCT FROM c.ad_account_id
     OR m.ad_id IS DISTINCT FROM c.ad_id
     OR m.sync_status IS DISTINCT FROM 'ok'
     OR m.period_since IS NULL OR m.period_until IS NULL
     OR m.returned_since IS DISTINCT FROM m.period_since
     OR m.returned_until IS DISTINCT FROM m.period_until
     OR jsonb_array_length(p_snapshot->'assets') NOT BETWEEN 1 AND 30
     OR jsonb_array_length(p_snapshot->'links') NOT BETWEEN 2 AND 31 THEN
    RAISE EXCEPTION 'Identidade, periodo ou ativos invalidos para piloto';
  END IF;
  -- Serializa alterações de um anúncio por transação.
  PERFORM pg_advisory_xact_lock(hashtextextended(c.ad_account_id || ':' || c.ad_id,0));
  UPDATE wpp.meta_ads_creatives SET is_current=false
    WHERE ad_account_id=c.ad_account_id AND ad_id=c.ad_id
      AND creative_id<>c.creative_id AND is_current;
  INSERT INTO wpp.meta_ads_creatives (
    ad_account_id,ad_id,creative_id,ad_name,campaign_id,campaign_name,campaign_objective,
    adset_id,adset_name,effective_status,media_format,format_configured,format_evidence,
    creative_metadata,video_evidence,delivery_has_history,is_current,sync_status,last_seen_at
  ) VALUES (
    c.ad_account_id,c.ad_id,c.creative_id,c.ad_name,c.campaign_id,c.campaign_name,c.campaign_objective,
    c.adset_id,c.adset_name,c.effective_status,c.media_format,c.format_configured,c.format_evidence,
    c.creative_metadata,c.video_evidence,c.delivery_has_history,true,'ok',now()
  ) ON CONFLICT (ad_account_id,ad_id,creative_id) DO UPDATE SET
    ad_name=excluded.ad_name,campaign_id=excluded.campaign_id,campaign_name=excluded.campaign_name,
    campaign_objective=excluded.campaign_objective,adset_id=excluded.adset_id,adset_name=excluded.adset_name,
    effective_status=excluded.effective_status,media_format=excluded.media_format,
    format_configured=excluded.format_configured,format_evidence=excluded.format_evidence,
    creative_metadata=excluded.creative_metadata,video_evidence=excluded.video_evidence,
    delivery_has_history=excluded.delivery_has_history,is_current=true,sync_status='ok',
    sync_error_code=NULL,last_seen_at=now();

  FOR item IN SELECT value FROM jsonb_array_elements(p_snapshot->'assets') LOOP
    a := jsonb_populate_record(NULL::wpp.meta_ads_creative_assets,item);
    ext := CASE a.mime_type WHEN 'image/jpeg' THEN 'jpg' WHEN 'image/png' THEN 'png'
            WHEN 'image/webp' THEN 'webp' WHEN 'image/gif' THEN 'gif' ELSE NULL END;
    IF a.ad_account_id IS DISTINCT FROM c.ad_account_id OR ext IS NULL
       OR a.storage_bucket IS DISTINCT FROM 'meta-ads-covers'
       OR a.content_hash_sha256 IS NULL OR a.content_hash_sha256 !~ '^[0-9a-f]{64}$'
       OR a.storage_path IS DISTINCT FROM substring(c.ad_account_id from 5)||'/'||a.content_hash_sha256||'.'||ext THEN
      RAISE EXCEPTION 'Identidade do ativo invalida';
    END IF;
    INSERT INTO wpp.meta_ads_creative_assets (ad_account_id,content_hash_sha256,storage_bucket,storage_path,width,height,mime_type,file_size_bytes)
      VALUES(a.ad_account_id,a.content_hash_sha256,a.storage_bucket,a.storage_path,a.width,a.height,a.mime_type,a.file_size_bytes)
    ON CONFLICT (ad_account_id,content_hash_sha256) DO NOTHING;
    IF NOT EXISTS (SELECT 1 FROM wpp.meta_ads_creative_assets x
      WHERE x.ad_account_id=a.ad_account_id AND x.content_hash_sha256=a.content_hash_sha256
        AND x.storage_path=a.storage_path AND x.width=a.width AND x.height=a.height
        AND x.mime_type=a.mime_type AND x.file_size_bytes=a.file_size_bytes) THEN
      RAISE EXCEPTION 'Metadados conflitantes para SHA-256';
    END IF;
    n := n+1;
  END LOOP;

  -- Substituição atômica apenas dos vínculos desta versão observada.
  -- Não remove arquivos, ativos compartilhados nem vínculos de versões antigas.
  DELETE FROM wpp.meta_ads_ad_assets
    WHERE ad_account_id=c.ad_account_id AND ad_id=c.ad_id AND creative_id=c.creative_id;
  FOR item IN SELECT value FROM jsonb_array_elements(p_snapshot->'links') LOOP
    l := jsonb_populate_record(NULL::wpp.meta_ads_ad_assets,item);
    IF l.ad_account_id IS DISTINCT FROM c.ad_account_id OR l.ad_id IS DISTINCT FROM c.ad_id
       OR l.creative_id IS DISTINCT FROM c.creative_id
       OR NOT EXISTS(SELECT 1 FROM jsonb_array_elements(p_snapshot->'assets') x
         WHERE x->>'content_hash_sha256'=l.content_hash_sha256) THEN
      RAISE EXCEPTION 'Vinculo invalido';
    END IF;
    IF l.asset_role='cover' THEN
      cover_count := cover_count+1;
      IF NOT EXISTS (SELECT 1 FROM wpp.meta_ads_creative_assets x
         WHERE x.ad_account_id=l.ad_account_id AND x.content_hash_sha256=l.content_hash_sha256
           AND least(x.width,x.height)>=300) THEN
        RAISE EXCEPTION 'Capa sem resolucao adequada';
      END IF;
    END IF;
    INSERT INTO wpp.meta_ads_ad_assets(ad_account_id,ad_id,creative_id,content_hash_sha256,
      asset_role,position,meta_hash,source_field,placement_metadata)
      VALUES(l.ad_account_id,l.ad_id,l.creative_id,l.content_hash_sha256,
      l.asset_role,l.position,l.meta_hash,l.source_field,coalesce(l.placement_metadata,'{}'::jsonb));
  END LOOP;
  IF cover_count<>1 THEN RAISE EXCEPTION 'Uma capa principal obrigatoria'; END IF;
  IF EXISTS(SELECT 1 FROM jsonb_array_elements(p_snapshot->'assets') x
    WHERE NOT EXISTS(SELECT 1 FROM wpp.meta_ads_ad_assets z
      WHERE z.ad_account_id=c.ad_account_id AND z.ad_id=c.ad_id AND z.creative_id=c.creative_id
        AND z.content_hash_sha256=x->>'content_hash_sha256')) THEN
    RAISE EXCEPTION 'Ativo sem vinculo';
  END IF;
  INSERT INTO wpp.meta_ads_creative_metrics(ad_account_id,ad_id,period_since,period_until,granularity,
      attribution_key,returned_since,returned_until,metrics,breakdowns,source_meta,sync_status,synced_at)
    VALUES(m.ad_account_id,m.ad_id,m.period_since,m.period_until,m.granularity,
      m.attribution_key,m.returned_since,m.returned_until,m.metrics,m.breakdowns,m.source_meta,'ok',now())
  ON CONFLICT(ad_account_id,ad_id,period_since,period_until,granularity,attribution_key)
  DO UPDATE SET returned_since=excluded.returned_since,returned_until=excluded.returned_until,
      metrics=excluded.metrics,breakdowns=excluded.breakdowns,source_meta=excluded.source_meta,
      sync_status='ok',synced_at=now();

  RETURN jsonb_build_object('status','ok','ad_id',c.ad_id,'creative_id',c.creative_id,'assets',n);
END;
$$;
REVOKE ALL ON FUNCTION wpp.persist_meta_ads_snapshot_v32(jsonb) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION wpp.persist_meta_ads_snapshot_v32(jsonb) TO service_role;
COMMIT;
