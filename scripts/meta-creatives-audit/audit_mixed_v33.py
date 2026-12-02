#!/usr/bin/env python3
"""V33.1: piloto MIXED exclusivamente em memoria. Nao possui modo de escrita.
Base V32 9f11882. Somente imagens e miniaturas, nunca o video completo.
"""
import argparse
import json
import logging
import os
import re
import sys
from datetime import date

import requests
from audit_meta_creatives import MetaAPIClient, analyze_creative, categorize_metrics
from collect_meta_creatives import ImageRecoveryPipeline, _build_creative_row, _sanitize_spec
from persist_meta_creatives import ACCOUNT, BUCKET, LIMIT, EXT, COMPLEMENTARY, digest, identity

AD_ID = "120249004883880250"
CREATIVE_ID = "1631354208590676"

def expected_variants(creative):
    afs = creative.get("asset_feed_spec") or {}
    images = afs.get("images") or []
    videos = afs.get("videos") or []
    if not images or not videos or len(images) + len(videos) > 30:
        raise ValueError("Variacoes fora do piloto")
    result = []
    for role, items in (("image", images), ("video_thumbnail", videos)):
        for position, item in enumerate(items):
            source_id = (item.get("hash") or item.get("image_hash")) if role == "image" else item.get("video_id")
            source_id = str(source_id or "")
            pattern = r"[0-9a-fA-F]{16,128}" if role == "image" else r"[0-9]+"
            if not re.fullmatch(pattern, source_id):
                raise ValueError("Identidade de variacao ausente")
            labels = [str(x["name"]) for x in item.get("adlabels") or [] if x.get("name")]
            result.append({"role":role,"position":position,"source_id":source_id,
                           "labels":_sanitize_spec(labels)})
    return result

def recover_variants(api, pipeline, creative, account):
    variants = []
    for v in expected_variants(creative):
        if v["role"] == "image":
            candidates = pipeline._try_adimages(account, [v["source_id"]])
            candidates = [a for a in candidates if a.meta_hash == v["source_id"] and min(a.width,a.height)>=300]
            asset = pipeline._select_best(candidates)
        else:
            response = api._get("/"+v["source_id"]+"/thumbnails", params={
                "fields":"id,uri,width,height,is_preferred","limit":25})
            candidates = response.get("data") or []
            # Limited to first page and three downloads. No claim of complete thumbnail enumeration.
            candidates.sort(key=lambda t: (-int(t.get("width") or 0)*int(t.get("height") or 0),
                                           not bool(t.get("is_preferred")), str(t.get("id") or "")))
            asset = None
            for t in candidates[:3]:
                if not t.get("uri"):
                    continue
                item = pipeline._try_download(t["uri"], "thumbnail_url")
                if item and min(item.width,item.height)>=300:
                    asset = item
                    break
        if not asset:
            raise RuntimeError("Variacao sem imagem ou miniatura adequada")
        variants.append({**v, "asset":asset})
    return variants

def build_mixed_snapshot(account, ad, creative, analysis, insights, variants, since, until):
    ids = identity(account,ad.get("id"),creative.get("id"))
    if analysis.get("media_format") != "MIXED":
        raise ValueError("Formato ainda não homologado para persistência")
    groups = insights.get("_raw_groups") or {}
    direct = groups.get("direct") or {}
    action = groups.get("actions") or {}
    if (direct.get("date_start"), direct.get("date_stop")) != (since,until):
        raise ValueError("Período de entrega não confirmado")
    if action and (action.get("date_start"), action.get("date_stop")) != (since,until):
        raise ValueError("Período de ações divergente")
    expected = expected_variants(creative)
    keys = [(v["role"], v["position"], v["source_id"]) for v in variants]
    if keys != [(v["role"], v["position"], v["source_id"]) for v in expected]:
        raise ValueError("Variacoes incompletas ou fora da ordem")
    for v, e in zip(variants, expected):
        if v["labels"] != e["labels"]:
            raise ValueError("Labels divergentes")
    cover_variant = max(
        (v for v in variants if v["role"] == "image"),
        key=lambda v: (v["asset"].width * v["asset"].height, -v["position"])
    )
    if min(cover_variant["asset"].width, cover_variant["asset"].height) < 300:
        raise ValueError("Capa adequada indisponivel")
    categorized = categorize_metrics(groups)
    history = categorized.get("impressions",{})
    has_history = (float(history["value"])>0 if history.get("status") in
                   ("available_with_value","available_zero") else None)
    row = _build_creative_row(ad,creative,analysis,account,has_history,"3.3-mixed-dry-run")
    cr = {**ids, **{k:row.get(k) for k in ("ad_name","campaign_id","campaign_name","campaign_objective",
                        "adset_id","adset_name","effective_status","media_format","format_evidence","delivery_has_history")}}
    cr["format_configured"] = row.get("ad_formats") or []
    cr["creative_metadata"] = _sanitize_spec({k:row.get(k) for k in (
        "format_analysis","asset_feed_spec","object_story_spec","creative_name",
        "creative_title","creative_body","call_to_action_type")})
    cr["video_evidence"] = {k:categorized.get(k) for k in ("video_play_actions","video_view_3s","thruplay")}
    cr = _sanitize_spec(cr)
    stored, links, binaries = [], [], {}
    for v in variants:
        asset = v["asset"]
        h = digest(asset.data)
        if (not 1 <= len(asset.data) <= LIMIT or asset.mime_type not in EXT
            or min(asset.width, asset.height) < 300
            or asset.width * asset.height > 25000000):
            raise ValueError("Ativo fora dos limites")
        if v["role"] == "image":
            if asset.meta_hash != v["source_id"] or asset.source_field != "adimages":
                raise ValueError("Hash de imagem nao confirmado")
        elif asset.source_field != "thumbnail_url":
            raise ValueError("Origem de miniatura invalida")
        if h not in binaries:
            path = account[4:]+"/"+h+"."+EXT[asset.mime_type]
            stored.append({"ad_account_id":account,"content_hash_sha256":h,"storage_bucket":BUCKET,
                           "storage_path":path,"width":asset.width,"height":asset.height,
                           "mime_type":asset.mime_type,"file_size_bytes":len(asset.data)})
            binaries[h] = asset.data
        else:
            previous = next(x for x in stored if x["content_hash_sha256"] == h)
            if (previous["width"], previous["height"], previous["mime_type"]) != (
                    asset.width, asset.height, asset.mime_type):
                raise ValueError("Metadados divergentes para o mesmo SHA-256")
        metadata = {"adlabels":v["labels"],"source_position":v["position"],
                    "mapping_scope":"configured_variant"}
        if v["role"] == "video_thumbnail":
            metadata["video_id"] = v["source_id"]
        else:
            metadata["image_hash"] = v["source_id"]
        link = {**ids,"content_hash_sha256":h,"meta_hash":asset.meta_hash,
                "source_field":asset.source_field,"placement_metadata":metadata,
                "asset_role":v["role"],"position":v["position"]}
        links.append(link)
        if v is cover_variant:
            links.append({**link,"asset_role":"cover","position":0})
    if sum(x["asset_role"]=="cover" for x in links)!=1:
        raise ValueError("Capa sem associacao")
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
                        "period_scope":"ad","breakdown_completeness":"not_guaranteed",
                        "variant_mapping":"configured_not_delivery","cover_selection":"largest_configured_image"},
         "sync_status":"ok"}
    return {"creative":cr,"assets":stored,"links":links,"metrics":m},binaries

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--since", default="2026-06-17")
    p.add_argument("--until", default="2026-12-01")
    args = p.parse_args()
    if date.fromisoformat(args.since)>date.fromisoformat(args.until):
        raise ValueError("Periodo invalido")
    if os.environ.get("META_AD_ACCOUNT_ID") != ACCOUNT:
        raise ValueError("Conta nao autorizada")
    token=os.environ.get("META_ACCESS_TOKEN")
    if not token:
        raise ValueError("Token Meta ausente")
    logging.basicConfig(level=logging.ERROR)
    api=MetaAPIClient(token,ACCOUNT,"v25.0",logging.getLogger("meta"))
    api.verify_token()
    api.get_account_info()
    ad=api._fetch_ad_by_id(AD_ID)
    if not ad or ad.get("id") != AD_ID:
        raise RuntimeError("Anuncio nao localizado")
    creative,_=api._extract_primary_creative(ad)
    if creative.get("id") != CREATIVE_ID:
        raise RuntimeError("Versao do criativo mudou; revisar piloto")
    creative={**creative,**{k:v for k,v in api.fetch_creative_extended(CREATIVE_ID).items() if v is not None}}
    analysis=analyze_creative(creative)
    if analysis.get("media_format") != "MIXED":
        raise ValueError("Formato do criativo mudou")
    pipeline=ImageRecoveryPipeline(api,requests.Session())
    variants=recover_variants(api,pipeline,creative,ACCOUNT)
    insights=api.fetch_ad_insights(AD_ID,date_params={"time_range":json.dumps({"since":args.since,"until":args.until})})
    snapshot,binaries=build_mixed_snapshot(ACCOUNT,ad,creative,analysis,insights,variants,args.since,args.until)
    if snapshot["creative"]["media_format"] != "MIXED":
        raise ValueError("Formato do snapshot divergente")
    assets={x["content_hash_sha256"]:x for x in snapshot["assets"]}
    print(json.dumps({
        "status":"dry-run","ad_id":AD_ID,"creative_id":CREATIVE_ID,"format":"MIXED",
        "period":[args.since,args.until],"unique_assets":len(binaries),
        "links":[{"role":l["asset_role"],"position":l["position"],
                  "width":assets[l["content_hash_sha256"]]["width"],
                  "height":assets[l["content_hash_sha256"]]["height"],
                  "sha256":l["content_hash_sha256"],
                  "metadata":l["placement_metadata"]} for l in snapshot["links"]],
        "metrics_scope":"ad","metric_statuses":{k:v["status"] for k,v in snapshot["metrics"]["metrics"].items()},
        "requests":api.request_count,"supabase_writes":0
    },indent=2,ensure_ascii=False))

if __name__=="__main__":
    try:
        main()
    except Exception as exc:
        print("Falha V33: "+type(exc).__name__,file=sys.stderr)
        sys.exit(1)
