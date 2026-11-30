-- =============================================================================
-- storage_policies_down.sql  –  Rollback do bucket meta-ads-covers
-- Projeto: syecwttpsvrmhdvinjmt
-- NÃO EXECUTAR sem revisão técnica.
-- Separado de migration_v3_down.sql pois o bucket é gerenciado pelo Supabase Storage.
-- =============================================================================

-- Remove políticas (ordem não importa para storage.objects)
DROP POLICY IF EXISTS "storage_mac_service_insert" ON storage.objects;
DROP POLICY IF EXISTS "storage_mac_service_update" ON storage.objects;
DROP POLICY IF EXISTS "storage_mac_service_delete" ON storage.objects;
DROP POLICY IF EXISTS "storage_mac_service_select" ON storage.objects;

-- Remove bucket (somente se estiver VAZIO — Supabase rejeita remoção de buckets não-vazios)
-- Para esvaziar antes: DELETE FROM storage.objects WHERE bucket_id = 'meta-ads-covers';
DELETE FROM storage.buckets WHERE id = 'meta-ads-covers';
