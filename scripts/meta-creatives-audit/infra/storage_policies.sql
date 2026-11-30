-- =============================================================================
-- storage_policies.sql  –  Bucket privado meta-ads-covers + políticas
-- Projeto: syecwttpsvrmhdvinjmt
-- NÃO EXECUTAR sem revisão técnica.
-- Executar no Supabase SQL Editor (não via migration automática).
-- =============================================================================

-- -----------------------------------------------------------------------------
-- 1. Criar bucket PRIVADO (idempotente via INSERT ... ON CONFLICT DO NOTHING)
-- CORREÇÃO Fase 3.1: public = false garantido explicitamente.
-- Acesso ao conteúdo somente via signed URL temporária ou service_role.
-- -----------------------------------------------------------------------------
INSERT INTO storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
VALUES (
  'meta-ads-covers',
  'meta-ads-covers',
  false,                           -- PRIVADO: sem acesso público direto
  10485760,                        -- 10 MB por arquivo
  ARRAY[
    'image/jpeg',
    'image/png',
    'image/webp',
    'image/gif'
  ]
)
ON CONFLICT (id) DO UPDATE
  SET public = false;              -- Garante que nunca seja tornado público por acidente

-- -----------------------------------------------------------------------------
-- 2. Políticas de acesso para storage.objects
-- Estratégia de mínimo privilégio:
--   - service_role: leitura + escrita (coletor VPS)
--   - authenticated: somente via signed URL gerada pelo backend (sem SELECT direto)
-- -----------------------------------------------------------------------------

-- Upload (INSERT): somente service_role (coletor VPS)
CREATE POLICY "storage_mac_service_insert"
  ON storage.objects FOR INSERT
  WITH CHECK (
    bucket_id = 'meta-ads-covers'
    AND auth.role() = 'service_role'
  );

-- Atualização (UPDATE / upsert): somente service_role
CREATE POLICY "storage_mac_service_update"
  ON storage.objects FOR UPDATE
  USING (
    bucket_id = 'meta-ads-covers'
    AND auth.role() = 'service_role'
  );

-- Remoção (DELETE): somente service_role
CREATE POLICY "storage_mac_service_delete"
  ON storage.objects FOR DELETE
  USING (
    bucket_id = 'meta-ads-covers'
    AND auth.role() = 'service_role'
  );

-- Leitura (SELECT): service_role sempre pode ler
CREATE POLICY "storage_mac_service_select"
  ON storage.objects FOR SELECT
  USING (
    bucket_id = 'meta-ads-covers'
    AND auth.role() = 'service_role'
  );

-- -----------------------------------------------------------------------------
-- 3. Mecanismo de URL temporária (signed URL)
-- O coletor chama POST /storage/v1/object/sign/meta-ads-covers/{path}
-- com body {"expiresIn": 3600} usando service_role key.
-- A URL retornada expira em expiresIn segundos e não exige autenticação do cliente.
--
-- Exemplo de chamada (Python):
--   resp = requests.post(
--     f"{SUPABASE_URL}/storage/v1/object/sign/meta-ads-covers/{path}",
--     headers={"Authorization": f"Bearer {SERVICE_ROLE_KEY}", "apikey": SERVICE_ROLE_KEY},
--     json={"expiresIn": 3600},
--   )
--   signed_url = resp.json()["signedURL"]
--
-- O dashboard NUNCA deve receber ou armazenar o service_role key.
-- O backend gera a signed URL e a repassa ao frontend com TTL adequado.
-- -----------------------------------------------------------------------------

-- -----------------------------------------------------------------------------
-- 4. Rollback: remover políticas e bucket (APENAS se necessário reverter)
-- NÃO EXECUTAR em produção sem revisão técnica.
-- Salvo em storage_policies_down.sql para segurança.
-- -----------------------------------------------------------------------------
