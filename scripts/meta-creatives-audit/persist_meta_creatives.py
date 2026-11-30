"""Fase 3.2: piloto de persistência de UM anúncio. Nunca executar --write sem homologação."""
import argparse
import hashlib
import json
import logging
import os
import re
import sys
from datetime import date
from urllib.parse import quote

import requests
from audit_meta_creatives import MetaAPIClient, analyze_creative, categorize_metrics
from collect_meta_creatives import ImageRecoveryPipeline, _build_creative_row, _sanitize_spec

PROJECT = "https://syecwttpsvrmhdvinjmt.supabase.co"
ACCOUNT = "act_388021709289112"
BUCKET = "meta-ads-covers"
LIMIT = 10 * 1024 * 1024
EXT = {"image/jpeg":"jpg","image/png":"png","image/webp":"webp","image/gif":"gif"}
# Existing delivery metrics stay in meta_ads_insights. Only complementary metrics.
COMPLEMENTARY = ("cpc","inline_link_clicks","inline_link_click_ctr","outbound_clicks",
                 "outbound_clicks_ctr","cost_per_inline_link_click","video_play_actions",
                 "video_view_3s","video_p25","video_p50","video_p75","video_p95",
                 "video_p100","video_avg_time","thruplay","cost_per_purchase",
                 "quality_ranking","engagement_rate_ranking","conversion_rate_ranking")

def digest(data):
    return hashlib.sha256(data).hexdigest()

def identity(account, ad_id, creative_id):
    if account != ACCOUNT or not all(re.fullmatch(r"[0-9]+", str(x or "")) for x in (ad_id,creative_id)):
        raise ValueError("Identidade fora do piloto autorizado")
    return {"ad_account_id": account,"ad_id": ad_id,"creative_id": creative_id}

def build_snapshot(account, ad, creative, analysis, insights, assets, cover, since, until):
    ids = identity(account,ad.get("id"),creative.get("id"))
    if analysis.get("media_format") not in ("IMAGE","VIDEO","UNKNOWN"):
        raise ValueError("Formato ainda não homologado para persistência")
    groups = insights.get("_raw_groups") or {}
    direct = groups.get("direct") or {}
    action = groups.get("actions") or {}
    if (direct.get("date_start"), direct.get("date_stop")) != (since,until):
        raise ValueError("Período de entrega não confirmado")
    if action and (action.get("date_start"), action.get("date_stop")) != (since,until):
        raise ValueError("Período de ações divergente")
    if not cover or min(cover.width,cover.height)<300:
        raise ValueError("Capa adequada indisponível")
    if not assets or len(assets)>30:
        raise ValueError("Quantidade de ativos fora do piloto")
    categorized = categorize_metrics(groups)
    history = categorized.get("impressions",{})
    has_history = (float(history["value"])>0 if history.get("status") in
                   ("available_with_value","available_zero") else None)
    row = _build_creative_row(ad,creative,analysis,account,has_history,"3.2-persist-pilot")
    cr = {**ids, **{k:row.get(k) for k in ("ad_name","campaign_id","campaign_name","campaign_objective",
                        "adset_id","adset_name","effective_status","media_format","format_evidence","delivery_has_history")}}
    cr["format_configured"] = row.get("ad_formats") or []
    cr["creative_metadata"] = _sanitize_spec({k:row.get(k) for k in (
        "format_analysis","asset_feed_spec","object_story_spec","creative_name",
        "creative_title","creative_body","call_to_action_type")})
    cr["video_evidence"] = {k:categorized.get(k) for k in ("video_play_actions","video_view_3s","thruplay")}
    cr = _sanitize_spec(cr)
    stored, links, binaries = [], [], {}
    for position, asset in enumerate(assets):
        h = digest(asset.data)
        if h in binaries:
            continue
        if not 1<=len(asset.data)<=LIMIT or asset.mime_type not in EXT:
            raise ValueError("Ativo fora dos limites")
        path = account[4:]+"/"+h+"."+EXT[asset.mime_type]
        stored.append({"ad_account_id":account,"content_hash_sha256":h,"storage_bucket":BUCKET,
                       "storage_path":path,"width":asset.width,"height":asset.height,
                       "mime_type":asset.mime_type,"file_size_bytes":len(asset.data)})
        link = {**ids,"content_hash_sha256":h,"meta_hash":asset.meta_hash,
                "source_field":asset.source_field,"placement_metadata":{}}
        role = ("video_thumbnail" if analysis["media_format"]=="VIDEO" else
                "image" if asset.source_field!="thumbnail_url" else "thumbnail")
        links.append({**link,"asset_role":role,"position":position})
        if h == digest(cover.data):
            links.append({**link,"asset_role":"cover","position":0})
        binaries[h] = asset.data
    if sum(x["asset_role"]=="cover" for x in links)!=1:
        raise ValueError("Capa sem associação")
    breakdowns = {k:v for k,v in categorized.items() if k.startswith("breakdown_")}
    # Rankings preserved as text; numeric values normalized without inventing missing zeros.
    metrics = {}
    for key in COMPLEMENTARY:
        value = dict(categorized.get(key,{"status":"not_tested","value":None}))
        if key.endswith("_ranking"):
            pass
        elif value.get("value") is not None:
            try:
                import math
                n = float(value["value"])
                if not math.isfinite(n): raise ValueError()
                value["value"] = n
            except (ValueError,TypeError):
                value={"status":"available_unknown","value":None}
        metrics[key]=value
    m = {"ad_account_id":account,"ad_id":ad["id"],"period_since":since,"period_until":until,
         "returned_since":since,"returned_until":until,"granularity":"day" if since==until else "range",
         "attribution_key":"unknown","metrics":metrics,"breakdowns":_sanitize_spec(breakdowns),
         "source_meta":{"api_version":"v25.0","attribution_status":"unknown",
                        "period_scope":"ad","breakdown_completeness":"not_guaranteed"},
         "sync_status":"ok"}
    return {"creative":cr,"assets":stored,"links":links,"metrics":m},binaries

class SupabasePilot:
    def __init__(self,url,key,budget=None):
        if url.rstrip("/")!=PROJECT or not key:
            raise ValueError("Projeto Supabase não autorizado")
        self.session=requests.Session()
        self.session.trust_env=False
        self.session.headers.update({"apikey":key,"Authorization":"Bearer "+key})
        self.budget=budget or (lambda:None)

    def request(self,method,path,**kwargs):
        self.budget()
        try:
            return self.session.request(method,PROJECT+path,timeout=20,allow_redirects=False,**kwargs)
        except requests.RequestException:
            raise RuntimeError("Falha de transporte Supabase") from None

    def check_bucket(self):
        with self.request("GET","/storage/v1/bucket/"+BUCKET) as r:
            if r.status_code!=200 or r.json().get("public") is not False:
                raise RuntimeError("Bucket privado não confirmado")

    def verify_object(self,asset):
        path=quote(asset["storage_path"],safe="/")
        with self.request("GET","/storage/v1/object/authenticated/"+BUCKET+"/"+path,stream=True) as r:
            if r.status_code==404:
                return False
            if r.status_code==400:
                # Storage pode responder 400 com statusCode 404 para objeto inexistente.
                try:
                    info=r.json()
                    missing=str(info.get("statusCode"))=="404"
                except (ValueError,AttributeError):
                    missing=False
                if missing:
                    return False
            if r.status_code!=200:
                raise RuntimeError("Leitura Storage HTTP "+str(r.status_code))
            sha=hashlib.sha256()
            length=0
            for chunk in r.iter_content(65536):
                length+=len(chunk)
                if length>LIMIT:
                    raise RuntimeError("Objeto excede limite")
                sha.update(chunk)
            if length!=asset["file_size_bytes"] or sha.hexdigest()!=asset["content_hash_sha256"]:
                raise RuntimeError("Objeto existente diverge do SHA-256")
            return True

    def upload(self,asset,data):
        if digest(data)!=asset["content_hash_sha256"]:
            raise ValueError("Hash do conteúdo divergente")
        if self.verify_object(asset):
            return "reused"
        path=quote(asset["storage_path"],safe="/")
        with self.request("POST","/storage/v1/object/"+BUCKET+"/"+path,
            headers={"Content-Type":asset["mime_type"],"x-upsert":"false"},data=data) as r:
            if r.status_code not in (200,201,409):
                raise RuntimeError("Upload HTTP "+str(r.status_code))
        if not self.verify_object(asset):
            raise RuntimeError("Upload não confirmado")
        return "uploaded"

    def persist(self,snapshot,binaries):
        self.check_bucket()
        counts={"uploaded":0,"reused":0}
        for asset in snapshot["assets"]:
            counts[self.upload(asset,binaries[asset["content_hash_sha256"]])]+=1
        with self.request("POST","/rest/v1/rpc/persist_meta_ads_snapshot_v32",
            headers={"Content-Profile":"wpp","Accept-Profile":"wpp","Content-Type":"application/json"},
            json={"p_snapshot":snapshot}) as r:
            if r.status_code!=200:
                raise RuntimeError("RPC HTTP "+str(r.status_code))
            result=r.json()
            cr=snapshot["creative"]
            if (result.get("status")!="ok" or result.get("ad_id")!=cr["ad_id"]
                or result.get("creative_id")!=cr["creative_id"]):
                raise RuntimeError("Persistência não confirmada")
        return {**result,**counts}

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--ad-id",required=True)
    p.add_argument("--since",required=True)
    p.add_argument("--until",required=True)
    p.add_argument("--write",action="store_true",help="Somente após homologação e autorização explícita")
    args=p.parse_args()
    if not re.fullmatch(r"[0-9]+",args.ad_id) or date.fromisoformat(args.since)>date.fromisoformat(args.until):
        raise ValueError("ID ou período inválido")
    if os.environ.get("META_AD_ACCOUNT_ID")!=ACCOUNT:
        raise ValueError("Conta Meta não autorizada")
    if args.write:
        # Kill switch independente: nenhuma escrita por padrão.
        if os.environ.get("CS_META_PILOT_WRITE")!="AUTHORIZED":
            raise RuntimeError("Escrita não autorizada")
        client=SupabasePilot(os.environ.get("SUPABASE_URL",""),os.environ.get("SUPABASE_SERVICE_ROLE_KEY",""))
    else:
        client=None
    token=os.environ.get("META_ACCESS_TOKEN")
    if not token:
        raise ValueError("Credencial Meta ausente")
    api=MetaAPIClient(token,ACCOUNT,"v25.0",logging.getLogger("meta"))
    if client:
        def budget():
            api._check_timeout()
            api.request_count+=1
        client.budget=budget
    api.verify_token()
    api.get_account_info()
    ad=api._fetch_ad_by_id(args.ad_id)
    if not ad or ad.get("id")!=args.ad_id:
        raise RuntimeError("Anúncio não localizado")
    creative,_=api._extract_primary_creative(ad)
    if not creative.get("id"):
        raise RuntimeError("Criativo ausente")
    creative={**creative,**{k:v for k,v in api.fetch_creative_extended(creative["id"]).items() if v is not None}}
    analysis=analyze_creative(creative)
    insights=api.fetch_ad_insights(args.ad_id, date_params={"time_range":json.dumps({"since":args.since,"until":args.until})})
    pipeline=ImageRecoveryPipeline(api,requests.Session())
    assets=pipeline.recover_all(creative,ACCOUNT)
    snapshot,binaries=build_snapshot(ACCOUNT,ad,creative,analysis,insights,assets,pipeline._select_best(assets),args.since,args.until)
    result=client.persist(snapshot,binaries) if client else {"status":"dry-run","assets":len(binaries)}
    print(json.dumps({**result,"ad_id":args.ad_id,"creative_id":creative["id"],
                      "period":[args.since,args.until],"format":analysis["media_format"]},ensure_ascii=False))

if __name__=="__main__":
    try:
        main()
    except Exception as exc:
        print("Falha: "+type(exc).__name__,file=sys.stderr)
        sys.exit(1)
