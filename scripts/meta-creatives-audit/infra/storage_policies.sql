-- =============================================================================
-- storage_policies.sql  –  Bucket meta-ads-covers + políticas
-- Projeto: syecwttpsvrmhdvinjmt
-- NÃO EXECUTAR sem revisão técnica.
-- Executar no Supabase SQL Editor (não via migration automática).
-- =============================================================================

-- -----------------------------------------------------------------------------
-- 1. Criar bucket (idempotente via INSERT ... ON CONFLICT DO NOTHING)
-- -----------------------------------------------------------------------------
INSERT INTO storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
VALUES (
  'meta-ads-covers',
  'meta-ads-covers',
  false,                           -- privado; URLs assinadas ou service role
  10485760,                        -- 10 MB por arquivo
  ARRAY[
    'image/jpeg',
    'image/png',
    'image/webp',
    'image/gif'
  ]
)
ON CONFLICT (id) DO NOTHING;

-- -----------------------------------------------------------------------------
-- 2. Políticas de acesso (service role / authenticated)
-- Padrão: apenas service role lê e grava (coletor VPS usa service role key).
-- Ajustar conforme necessidade do dashboard.
-- -----------------------------------------------------------------------------

-- Leitura: service role sempre pode ler
CREATE POLICY "storage_mac_service_select"
  ON storage.objects FOR SELECT
  USING (
    bucket_id = 'meta-ads-covers'
    AND auth.role() = 'service_role'
  );

-- Upload (INSERT): service role
CREATE POLICY "storage_mac_service_insert"
  ON storage.objects FOR INSERT
  WITH CHECK (
    bucket_id = 'meta-ads-covers'
    AND auth.role() = 'service_role'
  );

-- Atualização (UPDATE): service role
CREATE POLICY "storage_mac_service_update"
  ON storage.objects FOR UPDATE
  USING (
    bucket_id = 'meta-ads-covers'
    AND auth.role() = 'service_role'
  );

-- Remoção (DELETE): service role
CREATE POLICY "storage_mac_service_delete"
  ON storage.objects FOR DELETE
  USING (
    bucket_id = 'meta-ads-covers'
    AND auth.role() = 'service_role'
  );

-- Leitura adicional para usuários autenticados (dashboard CS Dash)
-- Descomente se o frontend precisar acessar imagens diretamente sem service role.
-- CREATE POLICY "storage_mac_authenticated_select"
--   ON storage.objects FOR SELECT
--   USING (
--     bucket_id = 'meta-ads-covers'
--     AND auth.role() = 'authenticated'
--   );
