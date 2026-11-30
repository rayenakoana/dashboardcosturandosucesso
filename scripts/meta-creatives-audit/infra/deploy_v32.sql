-- CS DASH Fase 3.2 | implantação aditiva das tabelas e RPC
-- Projeto autorizado: syecwttpsvrmhdvinjmt (conferir no painel antes de executar).
-- Corpos SQL preservados do commit 9f11882b9dcf67f5dd233600ccac000da9d0c07e, aprovados no PostgreSQL 15.
-- Única transação: qualquer conflito ou falha de verificação cancela toda a criação.
-- Não altera meta_ads_insights, Storage, workflows ou frontend.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $preflight$
DECLARE t text;
BEGIN
  IF to_regnamespace('wpp') IS NULL OR to_regclass('wpp.meta_ads_insights') IS NULL THEN
    RAISE EXCEPTION 'Banco inesperado: schema ou tabela de insights ausente';
  END IF;
  FOREACH t IN ARRAY ARRAY['meta_ads_creatives','meta_ads_creative_assets','meta_ads_ad_assets',
    'meta_ads_creative_metrics','meta_ads_collector_runs'] LOOP
    IF to_regclass('wpp.'||t) IS NOT NULL THEN
      RAISE EXCEPTION 'Conflito: wpp.% ja existe. Nao executar rollback automatico.',t;
    END IF;
  END LOOP;
  IF to_regprocedure('wpp.set_meta_ads_v32_updated_at()') IS NOT NULL
    OR to_regprocedure('wpp.persist_meta_ads_snapshot_v32(jsonb)') IS NOT NULL THEN
    RAISE EXCEPTION 'Conflito de funcoes. Revisao manual necessaria.';
  END IF;
END;
$preflight$;

-- PROPOSTA Fase 3.2, NÃO executar no Supabase real antes de homologação.
-- Criação estritamente aditiva; aborta em conflito de nomes. Sem mudanças no legado.


CREATE FUNCTION wpp.set_meta_ads_v32_updated_at()
RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
  NEW.updated_at = now();
  RETURN NEW;
END;
$$;

-- Versões observadas da associação anúncio/criativo. Não inferir qual criativo
-- estava em uso em uma data anterior à primeira observação.
CREATE TABLE wpp.meta_ads_creatives (
  ad_account_id text NOT NULL,
  ad_id text NOT NULL,
  creative_id text NOT NULL,
  ad_name text,
  campaign_id text,
  campaign_name text,
  campaign_objective text,
  adset_id text,
  adset_name text,
  effective_status text,
  media_format text NOT NULL DEFAULT 'UNKNOWN',
  format_configured jsonb NOT NULL DEFAULT '[]'::jsonb,
  format_evidence jsonb NOT NULL DEFAULT '[]'::jsonb,
  creative_metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
  video_evidence jsonb NOT NULL DEFAULT '{}'::jsonb,
  delivery_has_history boolean,
  first_seen_at timestamptz NOT NULL DEFAULT now(),
  last_seen_at timestamptz NOT NULL DEFAULT now(),
  is_current boolean NOT NULL DEFAULT true,
  sync_status text NOT NULL DEFAULT 'pending',
  sync_error_code text,
  updated_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (ad_account_id, ad_id, creative_id),
  CHECK (media_format IN ('IMAGE','VIDEO','CAROUSEL','FLEXIBLE','MIXED','UNKNOWN')),
  CHECK (sync_status IN ('pending','ok','partial','error')),
  CHECK (last_seen_at >= first_seen_at),
  CHECK (jsonb_typeof(format_configured) = 'array'),
  CHECK (jsonb_typeof(format_evidence) = 'array'),
  CHECK (jsonb_typeof(creative_metadata) = 'object'),
  CHECK (jsonb_typeof(video_evidence) = 'object')
);
CREATE UNIQUE INDEX mac32_current_one ON wpp.meta_ads_creatives (ad_account_id, ad_id) WHERE is_current;
CREATE INDEX mac32_campaign ON wpp.meta_ads_creatives (ad_account_id, campaign_id);
CREATE INDEX mac32_sync ON wpp.meta_ads_creatives (ad_account_id, sync_status, updated_at);

-- Identidade dos bytes, e não da URL efêmera ou do anúncio.
CREATE TABLE wpp.meta_ads_creative_assets (
  ad_account_id text NOT NULL,
  content_hash_sha256 text NOT NULL CHECK (content_hash_sha256 ~ '^[0-9a-f]{64}$'),
  storage_bucket text NOT NULL DEFAULT 'meta-ads-covers' CHECK (storage_bucket = 'meta-ads-covers'),
  storage_path text NOT NULL CHECK (length(storage_path) > 0),
  width integer NOT NULL CHECK (width > 0),
  height integer NOT NULL CHECK (height > 0),
  mime_type text NOT NULL CHECK (mime_type IN ('image/jpeg','image/png','image/webp','image/gif')),
  file_size_bytes integer NOT NULL CHECK (file_size_bytes BETWEEN 1 AND 10485760),
  validated_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (ad_account_id, content_hash_sha256),
  UNIQUE (storage_bucket, storage_path),
  CHECK (width::bigint * height::bigint <= 25000000)
);

-- Metadados de origem pertencem à associação, não ao objeto compartilhado.
CREATE TABLE wpp.meta_ads_ad_assets (
  ad_account_id text NOT NULL,
  ad_id text NOT NULL,
  creative_id text NOT NULL,
  content_hash_sha256 text NOT NULL,
  asset_role text NOT NULL CHECK (asset_role IN ('cover','image','video_thumbnail','carousel_card','thumbnail')),
  position integer NOT NULL DEFAULT 0 CHECK (position >= 0),
  meta_hash text,
  source_field text NOT NULL CHECK (source_field IN ('image_url','thumbnail_url','adimages')),
  placement_metadata jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(placement_metadata) = 'object'),
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (ad_account_id, ad_id, creative_id, asset_role, position),
  FOREIGN KEY (ad_account_id, ad_id, creative_id)
    REFERENCES wpp.meta_ads_creatives (ad_account_id, ad_id, creative_id) ON DELETE RESTRICT,
  FOREIGN KEY (ad_account_id, content_hash_sha256)
    REFERENCES wpp.meta_ads_creative_assets (ad_account_id, content_hash_sha256) ON DELETE RESTRICT,
  CHECK (asset_role <> 'cover' OR position = 0)
);
CREATE INDEX maa32_content ON wpp.meta_ads_ad_assets (ad_account_id, content_hash_sha256);

-- Métricas de anúncio, sem atribuir retroativamente a uma versão de criativo.
-- Períodos agregados são snapshots exatos, não somáveis a outros snapshots.
-- Dados principais continuam em wpp.meta_ads_insights.
CREATE TABLE wpp.meta_ads_creative_metrics (
  ad_account_id text NOT NULL,
  ad_id text NOT NULL,
  period_since date NOT NULL,
  period_until date NOT NULL,
  granularity text NOT NULL CHECK (granularity IN ('day','range')),
  attribution_key text NOT NULL DEFAULT 'unknown' CHECK (length(attribution_key) > 0),
  returned_since date,
  returned_until date,
  metrics jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(metrics) = 'object'),
  breakdowns jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(breakdowns) = 'object'),
  source_meta jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(source_meta) = 'object'),
  sync_status text NOT NULL DEFAULT 'pending' CHECK (sync_status IN ('pending','ok','partial','error')),
  synced_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (ad_account_id, ad_id, period_since, period_until, granularity, attribution_key),
  CHECK (period_since <= period_until),
  CHECK (granularity <> 'day' OR period_since = period_until),
  CHECK ((returned_since IS NULL AND returned_until IS NULL)
      OR (returned_since IS NOT NULL AND returned_until IS NOT NULL AND returned_since <= returned_until)),
  CHECK (sync_status <> 'ok' OR
      (returned_since IS NOT NULL AND returned_until IS NOT NULL
       AND returned_since = period_since AND returned_until = period_until))
);
CREATE INDEX mam32_period ON wpp.meta_ads_creative_metrics (ad_account_id, period_since, period_until);

CREATE TABLE wpp.meta_ads_collector_runs (
  run_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  ad_account_id text NOT NULL,
  period_since date NOT NULL,
  period_until date NOT NULL,
  mode text NOT NULL CHECK (mode IN ('pilot','backfill','incremental')),
  status text NOT NULL DEFAULT 'running' CHECK (status IN ('running','complete','partial','failed')),
  started_at timestamptz NOT NULL DEFAULT now(),
  finished_at timestamptz,
  processed_count integer NOT NULL DEFAULT 0 CHECK (processed_count >= 0),
  failed_count integer NOT NULL DEFAULT 0 CHECK (failed_count >= 0),
  request_count integer NOT NULL DEFAULT 0 CHECK (request_count >= 0),
  checkpoint jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(checkpoint) = 'object'),
  result_summary jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(result_summary) = 'object'),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CHECK (period_since <= period_until),
  CHECK (finished_at IS NULL OR finished_at >= started_at)
);
CREATE INDEX macr32_account ON wpp.meta_ads_collector_runs (ad_account_id, started_at DESC);

-- Bloqueia grants implícitos/defaults. Nenhum usuário do navegador nesta fase.
-- service_role no Supabase costuma possuir BYPASSRLS; credencial exclusiva do servidor.
DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY[
    'meta_ads_creatives','meta_ads_creative_assets','meta_ads_ad_assets',
    'meta_ads_creative_metrics','meta_ads_collector_runs'
  ] LOOP
    EXECUTE format('ALTER TABLE wpp.%I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('REVOKE ALL ON TABLE wpp.%I FROM PUBLIC, anon, authenticated, service_role', t);
    EXECUTE format('GRANT SELECT, INSERT, UPDATE ON TABLE wpp.%I TO service_role', t);
    EXECUTE format('CREATE POLICY mac32_service_select ON wpp.%I FOR SELECT TO service_role USING (true)', t);
    EXECUTE format('CREATE POLICY mac32_service_insert ON wpp.%I FOR INSERT TO service_role WITH CHECK (true)', t);
    EXECUTE format('CREATE POLICY mac32_service_update ON wpp.%I FOR UPDATE TO service_role USING (true) WITH CHECK (true)', t);
    EXECUTE format('CREATE TRIGGER mac32_updated_at BEFORE UPDATE ON wpp.%I FOR EACH ROW EXECUTE FUNCTION wpp.set_meta_ads_v32_updated_at()', t);
  END LOOP;
END;
$$;
REVOKE ALL ON FUNCTION wpp.set_meta_ads_v32_updated_at() FROM PUBLIC, anon, authenticated;

-- Fase 3.2: persistência transacional de um snapshot de anúncio.
-- Depende de migration_v32_up.sql. Validar primeiro em PostgreSQL descartável.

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

DO $verify$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['meta_ads_creatives','meta_ads_creative_assets','meta_ads_ad_assets',
    'meta_ads_creative_metrics','meta_ads_collector_runs'] LOOP
    IF has_table_privilege('anon','wpp.'||t,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE')
      OR has_table_privilege('authenticated','wpp.'||t,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE')
      OR NOT has_table_privilege('service_role','wpp.'||t,'SELECT')
      OR NOT has_table_privilege('service_role','wpp.'||t,'INSERT')
      OR NOT has_table_privilege('service_role','wpp.'||t,'UPDATE')
      OR has_table_privilege('service_role','wpp.'||t,'DELETE,TRUNCATE')
      OR NOT EXISTS(SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='wpp' AND c.relname=t AND c.relrowsecurity) THEN
      RAISE EXCEPTION 'Permissoes/RLS inesperadas em %',t;
    END IF;
  END LOOP;
  IF has_function_privilege('anon','wpp.persist_meta_ads_snapshot_v32(jsonb)','EXECUTE')
    OR has_function_privilege('authenticated','wpp.persist_meta_ads_snapshot_v32(jsonb)','EXECUTE')
    OR NOT has_function_privilege('service_role','wpp.persist_meta_ads_snapshot_v32(jsonb)','EXECUTE') THEN
    RAISE EXCEPTION 'Permissoes RPC inesperadas';
  END IF;
END;
$verify$;

COMMIT;
SELECT 'OK: cinco tabelas e RPC criadas; legado preservado' AS resultado;
