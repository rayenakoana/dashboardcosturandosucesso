-- PROPOSTA DE ROLLBACK DESTRUTIVO. Exportar dados, desativar somente o novo workflow,
-- parar o worker, verificar leases e excluir arquivos/bucket pela Storage API APOS aprovacao.
-- Nao manipular storage.objects diretamente por SQL.
begin;
do $$ begin
  if exists(select 1 from storage.buckets where id='meta-ads-covers')
  or exists(select 1 from storage.objects where bucket_id='meta-ads-covers') then
    raise exception 'Bucket/objetos ainda existem; rollback bloqueado. Usar Storage API primeiro.';
  end if;
  if exists(select 1 from wpp.meta_creative_jobs where state='leased' and lease_until>now()) then
    raise exception 'Existem leases ativos; rollback bloqueado.';
  end if;
end $$;
drop function wpp.meta_creative_counts(text,date,date);
drop function wpp.meta_creative_expire(text,date,date);
drop function wpp.meta_creative_refresh(text,date,date);
drop function wpp.meta_creative_finish(text,text,date,date,uuid,boolean,text);
drop function wpp.meta_creative_claim(text,date,date,integer);
drop function wpp.meta_creative_enqueue(text,date,date,text[]);
drop function wpp.meta_creative_seed(text,date,date);
drop table wpp.meta_creative_discovery;
drop table wpp.meta_creative_jobs;
drop table wpp.meta_creative_metrics;
drop table wpp.meta_creative_ad_observations;
drop table wpp.meta_creative_assets;
drop table wpp.meta_creative_objects;
drop table wpp.meta_creative_catalog;
commit;
