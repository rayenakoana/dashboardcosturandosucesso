-- PROPOSTA PARA REVISAO. Nao aplicar automaticamente.
begin;
create table wpp.meta_creative_catalog (
  ad_account_id text not null, creative_id text not null,
  media_format text not null check (media_format in ('IMAGE','VIDEO','CAROUSEL','MIXED','UNKNOWN')),
  format_evidence jsonb not null default '[]', configured_formats jsonb not null default '[]',
  format_config jsonb not null default '{}', metadata jsonb not null default '{}',
  sync_summary jsonb not null default '{}',
  observed_at timestamptz not null default now(),
  primary key (ad_account_id,creative_id)
);
create table wpp.meta_creative_objects (
  ad_account_id text not null, content_sha256 text not null check (content_sha256 ~ '^[0-9a-f]{64}$'),
  object_path text not null unique, mime text not null check (mime in ('image/jpeg','image/png','image/webp','image/gif')),
  width integer not null check (width between 1 and 10000),
  height integer not null check (height between 1 and 10000),
  byte_size integer not null check (byte_size between 1 and 20971520),
  created_at timestamptz not null default now(),
  primary key (ad_account_id,content_sha256),
  check (width::bigint * height <= 25000000)
);
create table wpp.meta_creative_assets (
  ad_account_id text not null, creative_id text not null, source_key text not null,
  asset_kind text not null check (asset_kind in ('IMAGE','VIDEO','PREVIEW')),
  meta_image_hash text, meta_video_id text, content_sha256 text,
  source text not null, placement_labels jsonb not null default '[]',
  is_preferred boolean not null default false,
  observed_at timestamptz not null default now(),
  primary key (ad_account_id,creative_id,source_key),
  foreign key (ad_account_id,creative_id) references wpp.meta_creative_catalog,
  foreign key (ad_account_id,content_sha256) references wpp.meta_creative_objects
);
create unique index meta_creative_assets_preferred_idx on wpp.meta_creative_assets(ad_account_id,creative_id) where is_preferred;
create index meta_creative_assets_hash_idx on wpp.meta_creative_assets(ad_account_id,content_sha256);
create table wpp.meta_creative_ad_observations (
  ad_account_id text not null, ad_id text not null, creative_id text not null,
  first_observed_at timestamptz not null default now(), last_observed_at timestamptz not null default now(),
  effective_status text, campaign_id text, adset_id text, ad_name text,
  primary key (ad_account_id,ad_id,creative_id),
  foreign key (ad_account_id,creative_id) references wpp.meta_creative_catalog
);
create index meta_creative_ad_latest_idx on wpp.meta_creative_ad_observations(ad_account_id,ad_id,last_observed_at desc);
create table wpp.meta_creative_metrics (
  ad_account_id text not null, ad_id text not null,
  date_start date not null, date_stop date not null check (date_stop >= date_start),
  attribution_key text not null default 'api_default_unverified',
  attribution_params jsonb not null default '{}',
  metrics jsonb not null default '{}', raw_actions jsonb not null default '[]',
  breakdowns jsonb not null default '{}', api_version text,
  observed_at timestamptz not null default now(),
  primary key (ad_account_id,ad_id,date_start,date_stop,attribution_key)
);
create index meta_creative_metrics_period_idx on wpp.meta_creative_metrics(ad_account_id,date_start,date_stop);
create table wpp.meta_creative_jobs (
  ad_account_id text not null, ad_id text not null, date_start date not null,
  date_stop date not null check (date_stop >= date_start),
  discovery_source text not null,
  state text not null default 'pending' check (state in ('pending','leased','retry','done','failed')),
  attempts integer not null default 0 check (attempts >= 0),
  lease_token uuid, lease_until timestamptz, next_attempt_at timestamptz not null default now(),
  last_error text, updated_at timestamptz not null default now(),
  primary key (ad_account_id,ad_id,date_start,date_stop)
);
create index meta_creative_jobs_due_idx on wpp.meta_creative_jobs(ad_account_id,date_start,date_stop,state,next_attempt_at);
create table wpp.meta_creative_discovery (
  ad_account_id text not null, date_start date not null,
  date_stop date not null check (date_stop >= date_start),
  cursor_after text, completed boolean not null default false,
  updated_at timestamptz not null default now(),
  primary key (ad_account_id,date_start,date_stop)
);
-- A tabela de insights existente e somente lida. Normaliza o prefixo act_.
create function wpp.meta_creative_seed(p_account text,p_since date,p_until date)
returns bigint language sql security invoker set search_path = '' as $$
  with inserted as (
    insert into wpp.meta_creative_jobs(ad_account_id,ad_id,date_start,date_stop,discovery_source)
    select distinct p_account,btrim(i.ad_id::text),p_since,p_until,'existing_insights'
    from wpp.meta_ads_insights i
    where regexp_replace(i.ad_account_id::text,'^act_','')=regexp_replace(p_account,'^act_','')
      and i.date_start >= p_since and i.date_stop <= p_until
      and (coalesce(i.impressions,0)>0 or coalesce(i.spend,0)>0)
      and btrim(i.ad_id::text) ~ '^[0-9]+$'
    on conflict do nothing returning 1
  ) select count(*) from inserted;
$$;
create function wpp.meta_creative_enqueue(p_account text,p_since date,p_until date,p_ids text[])
returns bigint language sql security invoker set search_path = '' as $$
  with inserted as (
    insert into wpp.meta_creative_jobs(ad_account_id,ad_id,date_start,date_stop,discovery_source)
    select distinct p_account,id,p_since,p_until,'meta_insights'
    from unnest(p_ids) as a(id) where id ~ '^[0-9]+$'
    on conflict do nothing returning 1
  ) select count(*) from inserted;
$$;
create function wpp.meta_creative_claim(p_account text,p_since date,p_until date,p_limit integer)
returns setof wpp.meta_creative_jobs language sql security invoker set search_path = '' as $$
  with picked as (
    select ad_account_id,ad_id,date_start,date_stop
    from wpp.meta_creative_jobs
    where ad_account_id=p_account and date_start=p_since and date_stop=p_until
      and attempts<5
      and ((state in ('pending','retry') and next_attempt_at<=now())
           or (state='leased' and lease_until<=now()))
    order by next_attempt_at,ad_id
    limit greatest(0,least(p_limit,5)) for update skip locked
  )
  update wpp.meta_creative_jobs j
  set state='leased',attempts=j.attempts+1,lease_token=gen_random_uuid(),
      lease_until=now()+interval '10 minutes',updated_at=now()
  from picked p where (j.ad_account_id,j.ad_id,j.date_start,j.date_stop)
    =(p.ad_account_id,p.ad_id,p.date_start,p.date_stop)
  returning j.*;
$$;
create function wpp.meta_creative_finish(p_account text,p_ad text,p_since date,p_until date,
  p_lease uuid,p_ok boolean,p_error text)
returns boolean language sql security invoker set search_path = '' as $$
  with changed as (
    update wpp.meta_creative_jobs
    set state=case when p_ok then 'done' when attempts>=5 then 'failed' else 'retry' end,
        lease_token=null,lease_until=null,
        next_attempt_at=now()+make_interval(mins=>least(120,5*attempts)),
        last_error=case when p_ok then null else left(p_error,100) end,updated_at=now()
    where ad_account_id=p_account and ad_id=p_ad and date_start=p_since and date_stop=p_until
      and state='leased' and lease_token=p_lease and lease_until>now()
    returning 1
  ) select exists(select 1 from changed);
$$;
create function wpp.meta_creative_refresh(p_account text,p_since date,p_until date)
returns bigint language sql security invoker set search_path = '' as $$
  with changed as (
    update wpp.meta_creative_jobs set state='pending',attempts=0,next_attempt_at=now(),updated_at=now()
    where ad_account_id=p_account and date_start=p_since and date_stop=p_until
      and state='done' and updated_at<now()-interval '12 hours'
    returning 1
  ) select count(*) from changed;
$$;
create function wpp.meta_creative_expire(p_account text,p_since date,p_until date)
returns bigint language sql security invoker set search_path = '' as $$
  with changed as (
    update wpp.meta_creative_jobs set state='failed',lease_token=null,lease_until=null,
      last_error='lease_expired',updated_at=now()
    where ad_account_id=p_account and date_start=p_since and date_stop=p_until
      and state='leased' and lease_until<=now() and attempts>=5
    returning 1
  ) select count(*) from changed;
$$;
create function wpp.meta_creative_counts(p_account text,p_since date,p_until date)
returns jsonb language sql security invoker set search_path = '' as $
  select coalesce(jsonb_object_agg(state,n),'{}'::jsonb)
  from (select state,count(*) n from wpp.meta_creative_jobs
        where ad_account_id=p_account and date_start=p_since and date_stop=p_until group by state) q;
$;
do $
declare t text;
begin
  foreach t in array array['meta_creative_catalog','meta_creative_objects','meta_creative_assets',
    'meta_creative_ad_observations','meta_creative_metrics','meta_creative_jobs','meta_creative_discovery']
  loop
    execute format('alter table wpp.%I enable row level security',t);
    execute format('revoke all on wpp.%I from public, anon, authenticated',t);
    execute format('grant select,insert,update,delete on wpp.%I to service_role',t);
  end loop;
end $$;
revoke all on function wpp.meta_creative_seed(text,date,date), wpp.meta_creative_enqueue(text,date,date,text[]),
 wpp.meta_creative_claim(text,date,date,integer),wpp.meta_creative_finish(text,text,date,date,uuid,boolean,text),
 wpp.meta_creative_refresh(text,date,date),wpp.meta_creative_expire(text,date,date),wpp.meta_creative_counts(text,date,date) from public,anon,authenticated;
grant execute on function wpp.meta_creative_seed(text,date,date), wpp.meta_creative_enqueue(text,date,date,text[]),
 wpp.meta_creative_claim(text,date,date,integer),wpp.meta_creative_finish(text,text,date,date,uuid,boolean,text),
 wpp.meta_creative_refresh(text,date,date),wpp.meta_creative_expire(text,date,date),wpp.meta_creative_counts(text,date,date) to service_role;
-- Bucket privado. Sem policy de leitura para anon/authenticated nesta fase.
-- Antes de aprovar: auditar policies EXISTENTES de storage.objects (inclusive abrangentes).
insert into storage.buckets(id,name,public,file_size_limit,allowed_mime_types)
values ('meta-ads-covers','meta-ads-covers',false,20971520,array['image/jpeg','image/png','image/webp','image/gif']);
commit;
