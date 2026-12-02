"""V34.2: piloto de persistencia dos seis perfis homologados em memoria.
Modo padrao preflight; escrita somente com --write e CS_META_V34_WRITE=AUTHORIZED.
Nao altera os tres pilotos V32/V33, nem apaga objetos Storage.
"""
import argparse
import json
import logging
import os
import re
import sys
from collections import Counter
from pathlib import Path

import requests
from audit_meta_creatives import MetaAPIClient, analyze_creative
from collect_meta_creatives import ImageRecoveryPipeline, ImageResult
from audit_variants_v34 import expected_variants, recover_variants, build_variant_snapshot
from persist_mixed_v33 import V33Client, LINK_KEYS, check_asset_metadata, check_stable_links
from persist_meta_creatives import ACCOUNT, digest

SINCE, UNTIL = "2026-06-17", "2026-12-01"
PILOTS = {
    "120248119484160250":("1577771647139232","IMAGE",2,0),
    "120244405219910250":("2181554579054095","IMAGE",3,0),
    "120249004483800250":("1661056822250478","IMAGE",4,0),
    "120247786379510250":("1355583989891668","VIDEO",0,2),
    "120248381025430250":("1396854529023688","VIDEO",0,3),
    "120249004483510250":("1815607276553553","MIXED",2,2)
}

class V34Client(V33Client):
    def load_for(self,aid,cid,fmt,n):
        filters={"ad_account_id":"eq."+ACCOUNT,"ad_id":"eq."+aid}
        rows=self.rows("meta_ads_creatives",{**filters,"select":"creative_id,media_format,is_current,sync_status","limit":2})
        links=self.rows("meta_ads_ad_assets",{**filters,"select":",".join(LINK_KEYS),"limit":32})
        if not rows:
            if links: raise ValueError("Vinculos sem criativo")
            return None
        if rows!=[{"creative_id":cid,"media_format":fmt,"is_current":True,"sync_status":"ok"}] or len(links)!=n:
            raise ValueError("Estado anterior divergente")
        if any(l.get("ad_account_id")!=ACCOUNT or l.get("ad_id")!=aid or l.get("creative_id")!=cid for l in links):
            raise ValueError("Identidade de vinculos divergente")
        return links

    def rpc(self,snapshot,validate_only=True):
        if type(validate_only) is not bool:
            raise ValueError("Modo invalido")
        if not validate_only and os.environ.get("CS_META_V34_WRITE")!="AUTHORIZED":
            raise ValueError("Escrita V34 nao autorizada")
        with self.request("POST","/rest/v1/rpc/persist_meta_ads_snapshot_v34",
             headers={"Content-Profile":"wpp","Accept-Profile":"wpp","Content-Type":"application/json"},
             json={"p_snapshot":snapshot,"p_validate_only":validate_only}) as r:
            if r.status_code!=200:
                # Never disclose response bodies, which can contain private values.
                raise RuntimeError("RPC V34 HTTP "+str(r.status_code))
            result=r.json()
        c=snapshot["creative"]
        expected={"status":"validated" if validate_only else "ok",
                  "ad_id":c["ad_id"],"creative_id":c["creative_id"],
                  "assets":len(snapshot["assets"]),"links":len(snapshot["links"])}
        if any(result.get(k)!=v for k,v in expected.items()):
            raise RuntimeError("RPC V34 nao confirmada")
        return result

def restore(client,creative,links):
    rows=expected_variants(creative)
    by={(l["asset_role"],l["position"]):l for l in links}
    keys={(v["role"],v["position"]) for v in rows}|{("cover",0)}
    if len(links)!=len(keys) or set(by)!=keys:
        raise ValueError("Vinculos anteriores incompletos")
    cache={}
    for v in rows:
        l=by[v["role"],v["position"]]
        image=v["role"]=="image"
        field="image_hash" if image else "video_id"
        mh=v["source_id"] if image else None
        source="adimages" if image else "thumbnail_url"
        metadata={"adlabels":v["labels"],"source_position":v["position"],
                  "mapping_scope":"configured_variant",field:v["source_id"]}
        if l.get("placement_metadata")!=metadata or l.get("meta_hash")!=mh or l.get("source_field")!=source:
            raise ValueError("Identidade logica mudou")
        sha=l["content_hash_sha256"]
        if sha not in cache: cache[sha]=client.read_asset(sha)
        a,b=cache[sha]
        v["asset"]=ImageResult(b,a["mime_type"],a["width"],a["height"],source,"",meta_hash=mh)
    return rows

def verify_snapshot(snapshot,binaries,old):
    c=snapshot["creative"]
    aid=c["ad_id"]
    if aid not in PILOTS or (c["creative_id"],c["media_format"])!=PILOTS[aid][:2] or c["ad_account_id"]!=ACCOUNT:
        raise ValueError("Anuncio fora dos seis pilotos")
    check_stable_links(old,snapshot["links"])
    hashes={a["content_hash_sha256"] for a in snapshot["assets"]}
    if len(hashes)!=len(snapshot["assets"]) or hashes!=set(binaries):
        raise ValueError("Binarios incompletos")
    for a in snapshot["assets"]:
        check_asset_metadata(a)
        b=binaries[a["content_hash_sha256"]]
        if len(b)!=a["file_size_bytes"] or digest(b)!=a["content_hash_sha256"]:
            raise ValueError("Binario divergente")

def persist(client,snapshot,binaries,old,write=False):
    if write and os.environ.get("CS_META_V34_WRITE")!="AUTHORIZED":
        raise ValueError("Escrita V34 nao autorizada")
    verify_snapshot(snapshot,binaries,old)
    result=client.rpc(snapshot,True)
    if not write:
        return {**result,"uploaded":0,"reused":0}
    c=snapshot["creative"]
    current=client.load_for(c["ad_id"],c["creative_id"],c["media_format"],len(snapshot["links"]))
    if (current is None)!=(old is None):
        raise ValueError("Estado mudou durante preflight")
    check_stable_links(old,current)
    counts={"uploaded":0,"reused":0}
    for a in snapshot["assets"]:
        counts[client.upload(a,binaries[a["content_hash_sha256"]])]+=1
    result=client.rpc(snapshot,False)
    saved=client.load_for(c["ad_id"],c["creative_id"],c["media_format"],len(snapshot["links"]))
    if saved is None: raise RuntimeError("Vinculos gravados nao localizados")
    check_stable_links(snapshot["links"],saved)
    return {**result,**counts}

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write",action="store_true")
    args=parser.parse_args()
    if args.write and os.environ.get("CS_META_V34_WRITE")!="AUTHORIZED":
        raise ValueError("Escrita V34 nao autorizada")
    if os.environ.get("META_AD_ACCOUNT_ID")!=ACCOUNT:
        raise ValueError("Conta invalida")
    directory=Path(os.environ["INVENTORY_DIR"])
    inv=json.loads((directory/"inventory.json").read_text())
    rows=json.loads((directory/"classification.json").read_text())
    if inv["account"]!=ACCOUNT or inv["complete"] is not True or (inv["since"],inv["until"])!=(SINCE,UNTIL) or len(rows)!=689 or set(rows)!={x["ad_id"] for x in inv["ads"]}:
        raise ValueError("Inventario divergente")
    for aid,(cid,fmt,ni,nv) in PILOTS.items():
        r=rows[aid]
        if (r["creative_id"],r["format"],r["images"],r["videos"],r["status"])!=(cid,fmt,ni,nv,"ok"):
            raise ValueError("Piloto divergente do inventario")
    report=directory/("persist_v34_write.json" if args.write else "persist_v34_preflight.json")
    results=[]
    for aid,(cid,fmt,ni,nv) in PILOTS.items():
        stage="initialization"
        try:
            api=MetaAPIClient(os.environ["META_ACCESS_TOKEN"],ACCOUNT,"v25.0",logging.getLogger("meta"))
            def budget():
                api._check_timeout()
                api.request_count+=1
            client=V34Client(os.environ["SUPABASE_URL"],os.environ["SUPABASE_SERVICE_ROLE_KEY"],budget=budget)
            client.check_bucket()
            api.verify_token()
            api.get_account_info()
            stage="meta_configuration"
            ad=api._fetch_ad_by_id(aid)
            if not ad or ad.get("id")!=aid: raise ValueError("Anuncio indisponivel")
            c,_=api._extract_primary_creative(ad)
            if c.get("id")!=cid: raise ValueError("Criativo mudou")
            extended=api._get("/"+cid,params={"fields":"object_story_spec,asset_feed_spec"})
            c.update({k:v for k,v in extended.items() if v is not None})
            analysis=analyze_creative(c)
            counts=Counter(v["role"] for v in expected_variants(c))
            if analysis.get("media_format")!=fmt or counts["image"]!=ni or counts["video_thumbnail"]!=nv:
                raise ValueError("Variantes mudaram")
            stage="asset_recovery"
            old=client.load_for(aid,cid,fmt,ni+nv+1)
            if old is None:
                with requests.Session() as session:
                    variants=recover_variants(api,ImageRecoveryPipeline(api,session),c,ACCOUNT)
            else:
                variants=restore(client,c,old)
            stage="metrics"
            insights=api.fetch_ad_insights(aid,date_params={"time_range":json.dumps({"since":SINCE,"until":UNTIL})})
            s,b=build_variant_snapshot(ACCOUNT,ad,c,analysis,insights,variants,SINCE,UNTIL)
            stage="preflight_or_persist"
            result=persist(client,s,b,old,args.write)
            result.update({"format":fmt,"source":"storage_verified" if old is not None else "meta",
                          "requests":api.request_count})
        except Exception as exc:
            msg=str(exc)
            result={"status":"error","ad_id":aid,"stage":stage,"error":type(exc).__name__}
            if type(exc) is RuntimeError and re.fullmatch(r"RPC V34 HTTP [0-9]+",msg):
                result["rpc_error"]=msg
        results.append(result)
        print(json.dumps(result,ensure_ascii=False),flush=True)
        summary={"mode":"write" if args.write else "validate_only","selected":len(PILOTS),"executed":len(results),
                 "approved":sum(x["status"]==("ok" if args.write else "validated") for x in results),
                 "failed":sum(x["status"]=="error" for x in results),
                 "confirmed_uploads":sum(x.get("uploaded",0) for x in results),
                 "confirmed_reused":sum(x.get("reused",0) for x in results)}
        temp=report.with_suffix(".tmp")
        temp.write_text(json.dumps({"summary":summary,"results":results},indent=2,ensure_ascii=False))
        temp.replace(report)
        if result["status"]=="error": break
    print("=== RESUMO V34.2 ===")
    print(json.dumps(summary,indent=2))
    return 0 if summary["approved"]==len(PILOTS) else 1

if __name__=="__main__":
    logging.basicConfig(level=logging.ERROR)
    try:
        sys.exit(main())
    except Exception as exc:
        print("Falha V34.2: "+type(exc).__name__,file=sys.stderr)
        sys.exit(1)
