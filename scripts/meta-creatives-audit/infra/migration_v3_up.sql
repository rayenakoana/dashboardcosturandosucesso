-- =============================================================================
-- migration_v3_up.sql  –  Meta Ads Creatives Fase 3
-- Projeto: syecwttpsvrmhdvinjmt  |  Schema: wpp
-- NÃO EXECUTAR sem revisão técnica. Não altera wpp.meta_ads_insights.
-- =============================================================================

-- Idempotente: cria schema apenas se não existir
CREATE SCHEMA IF NOT EXISTS wpp;

-- Função trigger reutilizável para updated_at
CREATE OR REPLACE FUNCTION wpp.set_updated_at()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
  NEW.updated_at = now();
  RETURN NEW;
END;
$$;

-- =============================================================================
-- TABELA 1: wpp.meta_ads_creatives
-- Metadados de um anúncio + seu criativo, 1 linha por (account, ad_id).
-- =============================================================================
CREATE TABLE IF NOT EXISTS wpp.meta_ads_creatives (
  id                     UUID        NOT NULL DEFAULT gen_random_uuid() PRIMARY KEY,
  ad_account_id          TEXT        NOT NULL,  -- act_xxx
  ad_id                  TEXT        NOT NULL,
  campaign_id            TEXT,
  adset_id               TEXT,
  creative_id            TEXT,
  ad_name                TEXT,
  campaign_name          TEXT,
  campaign_objective     TEXT,
  adset_name             TEXT,
  ad_status              TEXT,                  -- ACTIVE | PAUSED | ARCHIVED …
  effective_status       TEXT,
  delivery_has_history   BOOLEAN,               -- NULL = sem evidência; TRUE = insights retornaram dados
  delivery_note          TEXT,
  -- Formato principal do criativo (classificado estruturalmente)
  media_format           TEXT,                  -- VIDEO | IMAGE | CAROUSEL | FLEXIBLE | MIXED | UNKNOWN
  format_configured      TEXT,                  -- primeiro valor de asset_feed_spec.ad_formats
  format_evidence        JSONB,                 -- array de strings com evidências
  format_analysis        JSONB,                 -- saída completa de analyze_creative()
  is_dynamic             BOOLEAN     DEFAULT false,
  text_variations        INTEGER     DEFAULT 0,
  image_assets_count     INTEGER     DEFAULT 0,
  video_assets_count     INTEGER     DEFAULT 0,
  has_carousel           BOOLEAN     DEFAULT false,
  ad_formats             JSONB,                 -- asset_feed_spec.ad_formats completo
  asset_feed_spec        JSONB,                 -- sanitizado (sem URLs assinadas)
  object_story_spec      JSONB,                 -- sanitizado
  creative_name          TEXT,
  creative_source        TEXT,                  -- creative | adcreatives | none
  creative_title         TEXT,
  creative_body          TEXT,
  call_to_action_type    TEXT,
  object_url             TEXT,
  -- Timestamps originais da Meta
  meta_created_time      TIMESTAMP WITH TIME ZONE,
  meta_updated_time      TIMESTAMP WITH TIME ZONE,
  -- Controle de sincronização
  sync_version           TEXT,                  -- versão do coletor (ex: 3.0.0-poc)
  synced_at              TIMESTAMP WITH TIME ZONE,
  sync_status            TEXT        DEFAULT 'pending',  -- pending | ok | error
  sync_error             TEXT,
  created_at             TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
  updated_at             TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
  CONSTRAINT uq_meta_ads_creatives_ad UNIQUE (ad_account_id, ad_id)
);

COMMENT ON TABLE  wpp.meta_ads_creatives IS 'Metadados de anúncios Meta Ads e seus criativos. Uma linha por (ad_account_id, ad_id). Fase 3 – CS Dash.';
COMMENT ON COLUMN wpp.meta_ads_creatives.media_format        IS 'Formato classificado estruturalmente pelo coletor: VIDEO, IMAGE, CAROUSEL, FLEXIBLE, MIXED, UNKNOWN.';
COMMENT ON COLUMN wpp.meta_ads_creatives.delivery_has_history IS 'TRUE somente se insights da Meta retornaram dados reais. NULL = sem evidência de entrega.';
COMMENT ON COLUMN wpp.meta_ads_creatives.format_configured   IS 'Primeiro valor de asset_feed_spec.ad_formats conforme reportado pela Meta.';
COMMENT ON COLUMN wpp.meta_ads_creatives.sync_version        IS 'Versão do coletor que gerou o registro (ex: 3.0.0-poc).';

CREATE INDEX IF NOT EXISTS idx_mac_ad_id           ON wpp.meta_ads_creatives (ad_id);
CREATE INDEX IF NOT EXISTS idx_mac_ad_account_id   ON wpp.meta_ads_creatives (ad_account_id);
CREATE INDEX IF NOT EXISTS idx_mac_creative_id     ON wpp.meta_ads_creatives (creative_id);
CREATE INDEX IF NOT EXISTS idx_mac_sync_status     ON wpp.meta_ads_creatives (sync_status);
CREATE INDEX IF NOT EXISTS idx_mac_media_format    ON wpp.meta_ads_creatives (media_format);
CREATE INDEX IF NOT EXISTS idx_mac_synced_at       ON wpp.meta_ads_creatives (synced_at DESC);

CREATE TRIGGER trg_mac_updated_at
  BEFORE UPDATE ON wpp.meta_ads_creatives
  FOR EACH ROW EXECUTE FUNCTION wpp.set_updated_at();

ALTER TABLE wpp.meta_ads_creatives ENABLE ROW LEVEL SECURITY;
CREATE POLICY "mac_allow_select" ON wpp.meta_ads_creatives FOR SELECT USING (public.rls_allow_all());
CREATE POLICY "mac_allow_insert" ON wpp.meta_ads_creatives FOR INSERT WITH CHECK (public.rls_allow_all());
CREATE POLICY "mac_allow_update" ON wpp.meta_ads_creatives FOR UPDATE USING (public.rls_allow_all());
CREATE POLICY "mac_allow_delete" ON wpp.meta_ads_creatives FOR DELETE USING (public.rls_allow_all());


-- =============================================================================
-- TABELA 2: wpp.meta_ads_creative_assets
-- Ativos de mídia deduplificados por (ad_account_id, meta_hash).
-- Um mesmo ativo reutilizado por múltiplos anúncios aparece uma única vez.
-- =============================================================================
CREATE TABLE IF NOT EXISTS wpp.meta_ads_creative_assets (
  id                   UUID    NOT NULL DEFAULT gen_random_uuid() PRIMARY KEY,
  ad_account_id        TEXT    NOT NULL,
  creative_id          TEXT,
  meta_hash            TEXT,                -- image_hash reportado pela Meta
  content_hash_sha256  TEXT,                -- SHA-256 dos bytes realmente baixados
  source_field         TEXT,               -- image_url | thumbnail_url | adimages
  source_url_sanitized TEXT,               -- URL sem query params/assinaturas temporárias
  meta_width           INTEGER,            -- dimensão reportada pela Meta
  meta_height          INTEGER,
  original_width       INTEGER,            -- de adimages.original_width
  original_height      INTEGER,
  downloaded_width     INTEGER,            -- lido por Pillow (verdade do arquivo)
  downloaded_height    INTEGER,
  mime_type            TEXT,               -- image/jpeg | image/png | image/webp | image/gif
  file_size_bytes      INTEGER,
  -- Armazenamento permanente no bucket meta-ads-covers
  storage_bucket       TEXT    DEFAULT 'meta-ads-covers',
  storage_path         TEXT,               -- {ad_account_id}/{meta_hash}.{ext}
  storage_public_url   TEXT,               -- URL permanente (não expira)
  asset_type           TEXT,               -- cover_image | video_thumbnail | carousel_card
  -- Resultado da validação com Pillow
  validation_status    TEXT    DEFAULT 'pending',  -- pending | valid | invalid | skipped
  validation_issues    JSONB,
  download_attempts    INTEGER DEFAULT 0,
  last_download_at     TIMESTAMP WITH TIME ZONE,
  created_at           TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
  updated_at           TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
  CONSTRAINT uq_meta_ads_creative_assets_hash UNIQUE (ad_account_id, meta_hash)
);

COMMENT ON TABLE  wpp.meta_ads_creative_assets IS 'Ativos de mídia (imagens, thumbnails) deduplificados por hash. URL permanente no bucket meta-ads-covers.';
COMMENT ON COLUMN wpp.meta_ads_creative_assets.meta_hash          IS 'image_hash da Meta. Chave de deduplicação primária.';
COMMENT ON COLUMN wpp.meta_ads_creative_assets.content_hash_sha256 IS 'SHA-256 dos bytes baixados. Detecta reutilização de conteúdo idêntico com hashes Meta diferentes.';
COMMENT ON COLUMN wpp.meta_ads_creative_assets.storage_public_url  IS 'URL permanente no Supabase Storage. Não expira. Use esta no dashboard.';
COMMENT ON COLUMN wpp.meta_ads_creative_assets.source_field        IS 'Campo origem do download: image_url, thumbnail_url (HD), ou adimages.';

CREATE INDEX IF NOT EXISTS idx_maca_meta_hash          ON wpp.meta_ads_creative_assets (meta_hash);
CREATE INDEX IF NOT EXISTS idx_maca_content_hash       ON wpp.meta_ads_creative_assets (content_hash_sha256);
CREATE INDEX IF NOT EXISTS idx_maca_ad_account_id      ON wpp.meta_ads_creative_assets (ad_account_id);
CREATE INDEX IF NOT EXISTS idx_maca_creative_id        ON wpp.meta_ads_creative_assets (creative_id);
CREATE INDEX IF NOT EXISTS idx_maca_validation_status  ON wpp.meta_ads_creative_assets (validation_status);

CREATE TRIGGER trg_maca_updated_at
  BEFORE UPDATE ON wpp.meta_ads_creative_assets
  FOR EACH ROW EXECUTE FUNCTION wpp.set_updated_at();

ALTER TABLE wpp.meta_ads_creative_assets ENABLE ROW LEVEL SECURITY;
CREATE POLICY "maca_allow_select" ON wpp.meta_ads_creative_assets FOR SELECT USING (public.rls_allow_all());
CREATE POLICY "maca_allow_insert" ON wpp.meta_ads_creative_assets FOR INSERT WITH CHECK (public.rls_allow_all());
CREATE POLICY "maca_allow_update" ON wpp.meta_ads_creative_assets FOR UPDATE USING (public.rls_allow_all());
CREATE POLICY "maca_allow_delete" ON wpp.meta_ads_creative_assets FOR DELETE USING (public.rls_allow_all());


-- =============================================================================
-- TABELA 3: wpp.meta_ads_ad_assets
-- Vínculo N:M entre anúncios e ativos de mídia.
-- Permite um ativo ser a capa de múltiplos anúncios (deduplicação real).
-- =============================================================================
CREATE TABLE IF NOT EXISTS wpp.meta_ads_ad_assets (
  id            UUID    NOT NULL DEFAULT gen_random_uuid() PRIMARY KEY,
  ad_id         TEXT    NOT NULL,
  asset_id      UUID    NOT NULL REFERENCES wpp.meta_ads_creative_assets(id) ON DELETE CASCADE,
  ad_account_id TEXT    NOT NULL,
  role          TEXT,             -- cover | carousel_1 | carousel_2 | thumbnail | story
  position      INTEGER,          -- ordem em carrosséis
  created_at    TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
  CONSTRAINT uq_meta_ads_ad_assets UNIQUE (ad_id, asset_id, role)
);

COMMENT ON TABLE  wpp.meta_ads_ad_assets IS 'Vínculo N:M entre anúncios e ativos de mídia. Permite deduplicação: mesmo ativo reutilizado por múltiplos anúncios.';
COMMENT ON COLUMN wpp.meta_ads_ad_assets.role     IS 'cover | carousel_1..N | thumbnail | story. Identifica função do ativo no anúncio.';
COMMENT ON COLUMN wpp.meta_ads_ad_assets.position IS 'Posição (0-based) em carrosséis ou sequências de criativos.';

CREATE INDEX IF NOT EXISTS idx_maaa_ad_id       ON wpp.meta_ads_ad_assets (ad_id);
CREATE INDEX IF NOT EXISTS idx_maaa_asset_id    ON wpp.meta_ads_ad_assets (asset_id);
CREATE INDEX IF NOT EXISTS idx_maaa_account_id  ON wpp.meta_ads_ad_assets (ad_account_id);

ALTER TABLE wpp.meta_ads_ad_assets ENABLE ROW LEVEL SECURITY;
CREATE POLICY "maaa_allow_select" ON wpp.meta_ads_ad_assets FOR SELECT USING (public.rls_allow_all());
CREATE POLICY "maaa_allow_insert" ON wpp.meta_ads_ad_assets FOR INSERT WITH CHECK (public.rls_allow_all());
CREATE POLICY "maaa_allow_update" ON wpp.meta_ads_ad_assets FOR UPDATE USING (public.rls_allow_all());
CREATE POLICY "maaa_allow_delete" ON wpp.meta_ads_ad_assets FOR DELETE USING (public.rls_allow_all());


-- =============================================================================
-- TABELA 4: wpp.meta_ads_creative_metrics
-- Métricas complementares por anúncio + período.
-- NÃO duplica o que já existe em wpp.meta_ads_insights.
-- Foco: rankings, breakdowns, vídeo, formato de criativo vs. entrega.
-- =============================================================================
CREATE TABLE IF NOT EXISTS wpp.meta_ads_creative_metrics (
  id                              UUID    NOT NULL DEFAULT gen_random_uuid() PRIMARY KEY,
  ad_account_id                   TEXT    NOT NULL,
  ad_id                           TEXT    NOT NULL,
  period_since                    DATE,
  period_until                    DATE,
  date_preset                     TEXT,              -- ex: lifetime, last_90d
  -- Rankings (string; UNKNOWN → quality_ranking_status = 'available_unknown')
  quality_ranking                 TEXT,
  quality_ranking_status          TEXT,
  engagement_rate_ranking         TEXT,
  engagement_rate_ranking_status  TEXT,
  conversion_rate_ranking         TEXT,
  conversion_rate_ranking_status  TEXT,
  -- Cliques (complementares a wpp.meta_ads_insights)
  clicks                          NUMERIC,
  cpc                             NUMERIC,
  inline_link_clicks              NUMERIC,
  inline_link_click_ctr           NUMERIC,
  outbound_clicks                 NUMERIC,
  outbound_clicks_ctr             NUMERIC,
  ctr                             NUMERIC,
  cost_per_inline_link_click      NUMERIC,
  -- Vídeo
  video_play_actions              NUMERIC,
  video_view_3s                   NUMERIC,  -- de actions[action_type=video_view]
  video_p25                       NUMERIC,
  video_p50                       NUMERIC,
  video_p75                       NUMERIC,
  video_p95                       NUMERIC,
  video_p100                      NUMERIC,
  video_avg_time                  NUMERIC,
  thruplay                        NUMERIC,
  -- Segmentações (dados completos até 50 linhas por breakdown)
  breakdown_age_gender            JSONB,
  breakdown_device                JSONB,
  breakdown_placement             JSONB,
  breakdown_placement_pos         JSONB,
  -- Atribuição: janela padrão Meta = 7d_click_1d_view
  attribution_window              TEXT    DEFAULT '7d_click_1d_view',
  -- Dados brutos para auditoria e reprocessamento
  raw_groups                      JSONB,
  synced_at                       TIMESTAMP WITH TIME ZONE,
  created_at                      TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
  updated_at                      TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
  CONSTRAINT uq_meta_ads_creative_metrics UNIQUE (ad_account_id, ad_id, period_since, period_until)
);

COMMENT ON TABLE  wpp.meta_ads_creative_metrics IS 'Métricas complementares de criativos: rankings, vídeo, breakdowns. Não duplica wpp.meta_ads_insights.';
COMMENT ON COLUMN wpp.meta_ads_creative_metrics.video_view_3s          IS 'Views de 3 segundos extraídas de actions[action_type=video_view]. Campo direto video_view_3s_actions rejeitado pela API v25.0.';
COMMENT ON COLUMN wpp.meta_ads_creative_metrics.quality_ranking_status IS 'Status do ranking: available_with_value | available_unknown | no_data | incompatible.';
COMMENT ON COLUMN wpp.meta_ads_creative_metrics.raw_groups             IS 'Dados brutos retornados pelo coletor para auditoria e reprocessamento sem nova chamada à API.';

CREATE INDEX IF NOT EXISTS idx_macm_ad_id        ON wpp.meta_ads_creative_metrics (ad_id);
CREATE INDEX IF NOT EXISTS idx_macm_account_id   ON wpp.meta_ads_creative_metrics (ad_account_id);
CREATE INDEX IF NOT EXISTS idx_macm_period       ON wpp.meta_ads_creative_metrics (period_since, period_until);
CREATE INDEX IF NOT EXISTS idx_macm_synced_at    ON wpp.meta_ads_creative_metrics (synced_at DESC);

CREATE TRIGGER trg_macm_updated_at
  BEFORE UPDATE ON wpp.meta_ads_creative_metrics
  FOR EACH ROW EXECUTE FUNCTION wpp.set_updated_at();

ALTER TABLE wpp.meta_ads_creative_metrics ENABLE ROW LEVEL SECURITY;
CREATE POLICY "macm_allow_select" ON wpp.meta_ads_creative_metrics FOR SELECT USING (public.rls_allow_all());
CREATE POLICY "macm_allow_insert" ON wpp.meta_ads_creative_metrics FOR INSERT WITH CHECK (public.rls_allow_all());
CREATE POLICY "macm_allow_update" ON wpp.meta_ads_creative_metrics FOR UPDATE USING (public.rls_allow_all());
CREATE POLICY "macm_allow_delete" ON wpp.meta_ads_creative_metrics FOR DELETE USING (public.rls_allow_all());
