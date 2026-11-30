-- Remover apenas a RPC desta fase. Não exclui tabelas nem arquivos.
BEGIN;
DROP FUNCTION wpp.persist_meta_ads_snapshot_v32(jsonb);
COMMIT;
