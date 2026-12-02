#!/usr/bin/env python3
"""V33.2 R1: persistencia de um MIXED; usa RPC V33 instalada.
Somente --write e CS_META_V33_WRITE=AUTHORIZED permitem gravacao.
Sem limpeza de Storage e sem alteracao de V32.
"""
import argparse
import json
import logging
import os
import re
import sys
from urllib.parse import quote

import requests
from audit_meta_creatives import MetaAPIClient, analyze_creative
from collect_meta_creatives import ImageRecoveryPipeline, ImageResult
from persist_meta_creatives import SupabasePilot, ACCOUNT, BUCKET, EXT, LIMIT, digest
from audit_mixed_v33 import AD_ID, CREATIVE_ID, expected_variants, recover_variants, build_mixed_snapshot

SINCE, UNTIL = "2026-06-17", "2026-12-01"
EXPECTED = [
    ("image",0,"878774c6ffb84b070af27ef8dd5702b0",["placement_asset_f931bc997b34fd89c"]),
    ("image",1,"9f8005d70d63c992a2dbe6703a33f28e",["placement_asset_fa5b3a0ee17252201"]),
    ("video_thumbnail",0,"1772527784080072",["placement_asset_f697888ec1c0af116_1786653234254"]),
    ("video_thumbnail",1,"1390734675964266",["placement_asset_f4c1f16d194e05d04_1786653234258"])
]
IDENTITY = {"ad_account_id":ACCOUNT,"ad_id":AD_ID,"creative_id":CREATIVE_ID}
LINK_KEYS = ("ad_account_id","ad_id","creative_id","asset_role","position","content_hash_sha256","meta_hash","source_field","placement_metadata")
ASSET_KEYS = ("ad_account_id","content_hash_sha256","storage_bucket","storage_path","width","height","mime_type","file_size_bytes")

def check_configuration(creative):
    if creative.get("id") != CREATIVE_ID:
        raise ValueError("Criativo fora do piloto")
    if (creative.get("asset_feed_spec") or {}).get("ad_formats") != ["AUTOMATIC_FORMAT"]:
        raise ValueError("Configuracao fora do piloto")
    rows=expected_variants(creative)
    if [(x["role"],x["position"],x["source_id"],x["labels"]) for x in rows] != EXPECTED:
        raise ValueError("Variantes mudaram; revisar antes de gravar")
    return rows

def link_projection(links):
    return sorted([{k:l.get(k) for k in LINK_KEYS} for l in links],
                  key=lambda l:(l["asset_role"],l["position"]))

def check_stable_links(old, new):
    if old is not None and link_projection(old)!=link_projection(new):
        raise ValueError("Vinculos mudaram; nenhum upload autorizado")

def check_asset_metadata(asset):
    h=asset.get("content_hash_sha256")
    ext=EXT.get(asset.get("mime_type"))
    if (asset.get("ad_account_id")!=ACCOUNT or asset.get("storage_bucket")!=BUCKET
        or not isinstance(h,str) or not re.fullmatch(r"[0-9a-f]{64}",h) or not ext
        or asset.get("storage_path")!=ACCOUNT[4:]+"/"+h+"."+ext):
        raise ValueError("Identidade Storage invalida")
    w,hgt,n=asset.get("width"),asset.get("height"),asset.get("file_size_bytes")
    if (not all(type(x) is int for x in (w,hgt,n)) or min(w,hgt)<300
        or w*hgt>25000000 or not 1<=n<=LIMIT):
        raise ValueError("Dimensoes ou tamanho Storage invalidos")

class V33Client(SupabasePilot):
    def rows(self,table,params):
        with self.request("GET","/rest/v1/"+table,
                headers={"Accept-Profile":"wpp"},params=params) as r:
            if r.status_code!=200:
                raise RuntimeError("Leitura wpp HTTP "+str(r.status_code))
            data=r.json()
            if not isinstance(data,list):
                raise RuntimeError("Resposta wpp inesperada")
            return data

    def load_existing(self):
        filters={"ad_account_id":"eq."+ACCOUNT,"ad_id":"eq."+AD_ID}
        rows=self.rows("meta_ads_creatives",{**filters,"select":"creative_id,media_format,is_current,sync_status","limit":2})
        links=self.rows("meta_ads_ad_assets",{**filters,"select":",".join(LINK_KEYS),"limit":6})
        if not rows:
            if links:
                raise RuntimeError("Vinculos sem criativo")
            return None
        if rows!=[{"creative_id":CREATIVE_ID,"media_format":"MIXED","is_current":True,"sync_status":"ok"}] or len(links)!=5:
            raise RuntimeError("Estado anterior fora do piloto")
        if any(any(l.get(k)!=v for k,v in IDENTITY.items()) for l in links):
            raise RuntimeError("Identidade dos vinculos divergente")
        return links

    def read_asset(self,sha):
        if not isinstance(sha,str) or not re.fullmatch(r"[0-9a-f]{64}",sha):
            raise ValueError("Hash invalido")
        rows=self.rows("meta_ads_creative_assets",{
            "ad_account_id":"eq."+ACCOUNT,"content_hash_sha256":"eq."+sha,
            "select":",".join(ASSET_KEYS),"limit":2})
        if len(rows)!=1 or rows[0].get("content_hash_sha256")!=sha:
            raise RuntimeError("Ativo anterior nao localizado")
        a=rows[0]
        check_asset_metadata(a)
        path=quote(a["storage_path"],safe="/")
        with self.request("GET","/storage/v1/object/authenticated/"+BUCKET+"/"+path,stream=True) as r:
            if r.status_code!=200:
                raise RuntimeError("Leitura objeto anterior HTTP "+str(r.status_code))
            data=bytearray()
            for chunk in r.iter_content(65536):
                data.extend(chunk)
                if len(data)>a["file_size_bytes"] or len(data)>LIMIT:
                    raise RuntimeError("Objeto anterior excede tamanho")
        if len(data)!=a["file_size_bytes"] or digest(data)!=sha:
            raise RuntimeError("Objeto anterior diverge do SHA-256")
        return a,bytes(data)

    def persist_v33(self,snapshot,binaries,old):
        if os.environ.get("CS_META_V33_WRITE")!="AUTHORIZED":
            raise RuntimeError("Escrita V33 nao autorizada")
        check_stable_links(old,snapshot["links"])
        self.check_bucket()
        # Preflight before any uploads: reject invalid identity or binary.
        for a in snapshot["assets"]:
            check_asset_metadata(a)
            b=binaries[a["content_hash_sha256"]]
            if digest(b)!=a["content_hash_sha256"] or len(b)!=a["file_size_bytes"]:
                raise ValueError("Binario divergente")
        counts={"uploaded":0,"reused":0}
        # Objects are immutable. Never delete on failure: an object can be shared.
        for a in snapshot["assets"]:
            counts[self.upload(a,binaries[a["content_hash_sha256"]])]+=1
        with self.request("POST","/rest/v1/rpc/persist_meta_ads_snapshot_v33",
            headers={"Content-Profile":"wpp","Accept-Profile":"wpp","Content-Type":"application/json"},
            json={"p_snapshot":snapshot}) as r:
            if r.status_code!=200:
                raise RuntimeError("RPC V33 HTTP "+str(r.status_code)+"; conferir Storage antes de repetir")
            result=r.json()
        if (result.get("status")!="ok" or result.get("ad_id")!=AD_ID
            or result.get("creative_id")!=CREATIVE_ID or result.get("assets")!=len(binaries)):
            raise RuntimeError("Persistencia V33 nao confirmada")
        return {**result,**counts}

def restore_variants(client,creative,old):
    rows=check_configuration(creative)
    by={(l["asset_role"],l["position"]):l for l in old}
    if len(old)!=5 or set(by)!={("image",0),("image",1),("video_thumbnail",0),("video_thumbnail",1),("cover",0)}:
        raise ValueError("Vinculos anteriores incompletos")
    cache={}
    for v in rows:
        l=by[v["role"],v["position"]]
        field="image_hash" if v["role"]=="image" else "video_id"
        expected_metadata={"adlabels":v["labels"],"source_position":v["position"],
                           "mapping_scope":"configured_variant",field:v["source_id"]}
        expected_hash=v["source_id"] if field=="image_hash" else None
        expected_source="adimages" if field=="image_hash" else "thumbnail_url"
        if (l.get("placement_metadata")!=expected_metadata or l.get("meta_hash")!=expected_hash
            or l.get("source_field")!=expected_source):
            raise ValueError("Identidade logica do ativo anterior divergente")
        sha=l["content_hash_sha256"]
        if sha not in cache:
            cache[sha]=client.read_asset(sha)
        a,b=cache[sha]
        v["asset"]=ImageResult(b,a["mime_type"],a["width"],a["height"],expected_source,"",meta_hash=expected_hash)
    return rows

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--write",action="store_true")
    args=p.parse_args()
    if os.environ.get("META_AD_ACCOUNT_ID")!=ACCOUNT:
        raise ValueError("Conta fora do piloto")
    if args.write and os.environ.get("CS_META_V33_WRITE")!="AUTHORIZED":
        raise RuntimeError("Escrita V33 nao autorizada")
    token=os.environ.get("META_ACCESS_TOKEN")
    if not token:
        raise ValueError("Credencial Meta ausente")
    logging.basicConfig(level=logging.ERROR)
    api=MetaAPIClient(token,ACCOUNT,"v25.0",logging.getLogger("meta"))
    api.verify_token()
    api.get_account_info()
    client=V33Client(os.environ.get("SUPABASE_URL",""),os.environ.get("SUPABASE_SERVICE_ROLE_KEY",""))
    def budget():
        api._check_timeout()
        api.request_count+=1
    client.budget=budget
    client.check_bucket()
    ad=api._fetch_ad_by_id(AD_ID)
    if not ad or ad.get("id")!=AD_ID:
        raise RuntimeError("Anuncio nao localizado")
    creative,_=api._extract_primary_creative(ad)
    if creative.get("id")!=CREATIVE_ID:
        raise RuntimeError("Versao do criativo mudou")
    creative={**creative,**{k:v for k,v in api.fetch_creative_extended(CREATIVE_ID).items() if v is not None}}
    check_configuration(creative)
    analysis=analyze_creative(creative)
    if analysis.get("media_format")!="MIXED":
        raise ValueError("Formato mudou")
    old=client.load_existing()
    if old is None:
        variants=recover_variants(api,ImageRecoveryPipeline(api,requests.Session()),creative,ACCOUNT)
    else:
        variants=restore_variants(client,creative,old)
    insights=api.fetch_ad_insights(AD_ID,date_params={"time_range":json.dumps({"since":SINCE,"until":UNTIL})})
    snapshot,binaries=build_mixed_snapshot(ACCOUNT,ad,creative,analysis,insights,variants,SINCE,UNTIL)
    check_stable_links(old,snapshot["links"])
    print(json.dumps({"stage":"preflight","mode":"write" if args.write else "dry-run",
        "previous_links":len(old or []),"assets":len(binaries),"links":len(snapshot["links"]),
        "asset_source":"storage_verified" if old is not None else "meta",
        "hashes":[a["content_hash_sha256"] for a in snapshot["assets"]]}),flush=True)
    if args.write:
        # Recheck before uploading; SQL independently checks existing links.
        current=client.load_existing()
        if (old is None)!=(current is None):
            raise RuntimeError("Estado mudou durante piloto")
        if old is not None:
            check_stable_links(old,current)
        result=client.persist_v33(snapshot,binaries,old)
    else:
        result={"status":"dry-run","assets":len(binaries),"uploaded":0,"reused":0}
    print(json.dumps({**result,"ad_id":AD_ID,"creative_id":CREATIVE_ID,
        "format":"MIXED","period":[SINCE,UNTIL],"links":len(snapshot["links"])}))

if __name__=="__main__":
    try:
        main()
    except Exception as exc:
        # Never print exception URLs, credentials or response bodies.
        safe = str(exc) if type(exc) is RuntimeError and re.fullmatch(r"RPC V33 HTTP [0-9]+; conferir Storage antes de repetir",str(exc)) else type(exc).__name__
        print("Falha V33.2: "+safe,file=sys.stderr)
        sys.exit(1)
