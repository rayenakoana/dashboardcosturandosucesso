-- PROPOSTA Fase 3.2, NÃO executar no Supabase real antes de homologação.
-- Criação estritamente aditiva; aborta em conflito de nomes. Sem mudanças no legado.
BEGIN;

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

COMMIT;
