"""V35 historical queue, restricted to classified configured variants.
Existing nine pilots protected. Default read-only. No automatic retry of uncertain writes.
"""
import argparse
import json
import logging
import os
import re
import sys
import time
import hashlib
import traceback
from pathlib import Path
from collections import Counter

import requests
from audit_meta_creatives import MetaAPIClient, analyze_creative
from collect_meta_creatives import ImageRecoveryPipeline
from audit_variants_v34 import expected_variants, recover_variants, build_variant_snapshot
from persist_variants_v34 import V34Client, restore, PILOTS, SINCE, UNTIL
from persist_mixed_v33 import check_asset_metadata, check_stable_links
from persist_meta_creatives import ACCOUNT, digest

PROTECTED = set(PILOTS) | {"120248718415320250","120247862774360250","120249004883880250"}
PROFILES = {("IMAGE",2,0):246,("IMAGE",3,0):20,("IMAGE",4,0):15,
            ("VIDEO",0,2):214,("VIDEO",0,3):124,("MIXED",2,2):20,
            ("IMAGE",0,0):46,("VIDEO",0,0):4}
def profile(r):
    return (r["format"],r["images"],r["videos"])

def validate_inventory(inv, rows):
    if (inv["account"]!=ACCOUNT or inv["complete"] is not True or
        (inv["since"],inv["until"])!=(SINCE,UNTIL) or len(inv["ads"])!=689 or
        len(rows)!=689 or set(rows)!={x["ad_id"] for x in inv["ads"]}):
        raise ValueError("Inventario divergente")
    for aid,r in rows.items():
        if r["ad_id"]!=aid or r["status"]!="ok" or not re.fullmatch(r"[0-9]+",aid) or not re.fullmatch(r"[0-9]+",r["creative_id"]):
            raise ValueError("Classificacao invalida")
    if Counter(profile(r) for r in rows.values())!=PROFILES or not PROTECTED<=set(rows):
        raise ValueError("Perfil do inventario mudou")
    for aid,(cid,fmt,ni,nv) in PILOTS.items():
        r=rows[aid]
        if (r["creative_id"],*profile(r))!=(cid,fmt,ni,nv):
            raise ValueError("Piloto divergente")
    if any(sum(profile(rows[aid])[1:])==0 for aid in PROTECTED):
        raise ValueError("Piloto sem variantes")
    return {aid:r for aid,r in rows.items() if sum(profile(r)[1:])>0 and aid not in PROTECTED}

def fingerprint(inv, rows):
    return hashlib.sha256(json.dumps([inv,rows],sort_keys=True,separators=(",",":")).encode()).hexdigest()

def save(path,obj):
    temp=path.with_suffix(".tmp")
    with temp.open("w") as f:
        json.dump(obj,f,indent=2,ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    temp.replace(path)
    fd=os.open(path.parent,os.O_RDONLY)
    try: os.fsync(fd)
    finally: os.close(fd)

def validate_journal(j,key,eligible):
    if j.get("inventory_sha256")!=key or j.get("version")!=1 or not isinstance(j.get("done"),dict):
        raise ValueError("Checkpoint divergente")
    for aid,r in j["done"].items():
        if aid not in eligible or r.get("ad_id")!=aid or r.get("creative_id")!=eligible[aid]["creative_id"] or r.get("status")!="ok":
            raise ValueError("Registro de progresso invalido")
    if j.get("inflight") is not None:
        raise RuntimeError("Execucao anterior inconclusiva; auditar antes de retomar")

def choose(eligible,done,limit):
    # Highest impression volume first, deterministic order on ties.
    pending=[r for aid,r in eligible.items() if aid not in done]
    return sorted(pending,key=lambda r:(-int(r.get("impressions") or 0),r["ad_id"]))[:limit]

def verify_snapshot(s,b,old,row):
    c=s["creative"]
    if (c["ad_account_id"],c["ad_id"],c["creative_id"],c["media_format"])!=(ACCOUNT,row["ad_id"],row["creative_id"],row["format"]):
        raise ValueError("Identidade snapshot divergente")
    if row["ad_id"] in PROTECTED:
        raise ValueError("Piloto protegido")
    counts=Counter(l["asset_role"] for l in s["links"])
    if counts["image"]!=row["images"] or counts["video_thumbnail"]!=row["videos"] or counts["cover"]!=1 or len(s["links"])!=row["images"]+row["videos"]+1:
        raise ValueError("Cobertura divergente")
    check_stable_links(old,s["links"])
    hashes={a["content_hash_sha256"] for a in s["assets"]}
    if len(hashes)!=len(s["assets"]) or hashes!=set(b):
        raise ValueError("Binarios incompletos")
    for a in s["assets"]:
        check_asset_metadata(a)
        data=b[a["content_hash_sha256"]]
        if len(data)!=a["file_size_bytes"] or digest(data)!=a["content_hash_sha256"]:
            raise ValueError("Binario divergente")

def persist(client,s,b,old,row,write=False):
    if write and os.environ.get("CS_META_V34_WRITE")!="AUTHORIZED":
        raise ValueError("Escrita nao autorizada")
    verify_snapshot(s,b,old,row)
    result=client.rpc(s,True)
    if not write:
        return {**result,"uploaded":0,"reused":0}
    c=s["creative"]
    args=(c["ad_id"],c["creative_id"],c["media_format"],len(s["links"]))
    current=client.load_for(*args)
    if (current is None)!=(old is None):
        raise ValueError("Estado mudou durante preflight")
    check_stable_links(old,current)
    counts={"uploaded":0,"reused":0}
    for a in s["assets"]:
        counts[client.upload(a,b[a["content_hash_sha256"]])]+=1
    result=client.rpc(s,False)
    saved=client.load_for(*args)
    if saved is None:
        raise RuntimeError("Vinculos nao encontrados")
    check_stable_links(s["links"],saved)
    return {**result,**counts}

def check_database(client,rows,done):
    records=client.rows("meta_ads_creatives",{"ad_account_id":"eq."+ACCOUNT,
        "select":"ad_id,creative_id,media_format,is_current,sync_status","limit":1000})
    ids=set(PROTECTED)|set(done)
    if len(records)!=len(ids) or {r["ad_id"] for r in records}!=ids:
        raise ValueError("Banco e checkpoint divergentes; auditar antes de retomar")
    for rec in records:
        r=rows[rec["ad_id"]]
        if (rec["creative_id"],rec["media_format"],rec["is_current"],rec["sync_status"])!=(r["creative_id"],r["format"],True,"ok"):
            raise ValueError("Criativo cadastrado divergente")

def process(row,write,api_factory=MetaAPIClient):
    aid,cid=row["ad_id"],row["creative_id"]
    fmt,ni,nv=profile(row)
    api=api_factory(os.environ["META_ACCESS_TOKEN"],ACCOUNT,"v25.0",logging.getLogger("meta"))
    def budget():
        api._check_timeout()
        api.request_count+=1
    client=V34Client(os.environ["SUPABASE_URL"],os.environ["SUPABASE_SERVICE_ROLE_KEY"],budget=budget)
    try:
        client.check_bucket()
        api.verify_token()
        api.get_account_info()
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
        old=client.load_for(aid,cid,fmt,ni+nv+1)
        if old is not None:
            raise RuntimeError("Anuncio ja existente fora do checkpoint")
        with requests.Session() as session:
            variants=recover_variants(api,ImageRecoveryPipeline(api,session),c,ACCOUNT)
        insights=api.fetch_ad_insights(aid,date_params={"time_range":json.dumps({"since":SINCE,"until":UNTIL})})
        s,b=build_variant_snapshot(ACCOUNT,ad,c,analysis,insights,variants,SINCE,UNTIL)
        result=persist(client,s,b,old,row,write)
        return {**result,"format":fmt,"requests":api.request_count}
    finally:
        client.session.close()
        api._session.close()

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit",type=int,default=20)
    parser.add_argument("--write",action="store_true")
    args=parser.parse_args()
    if not 1<=args.limit<=25 or os.environ.get("META_AD_ACCOUNT_ID")!=ACCOUNT:
        raise ValueError("Limite ou conta invalida")
    if args.write and os.environ.get("CS_META_V34_WRITE")!="AUTHORIZED":
        raise ValueError("Escrita nao autorizada")
    directory=Path(os.environ["INVENTORY_DIR"])
    inv=json.loads((directory/"inventory.json").read_text())
    rows=json.loads((directory/"classification.json").read_text())
    eligible=validate_inventory(inv,rows)
    key=fingerprint(inv,rows)
    path=directory/"history_v35_checkpoint.json"
    j=json.loads(path.read_text()) if path.exists() else {"version":1,"inventory_sha256":key,"done":{},"inflight":None}
    validate_journal(j,key,eligible)
    client=V34Client(os.environ["SUPABASE_URL"],os.environ["SUPABASE_SERVICE_ROLE_KEY"])
    try:
        client.check_bucket()
        check_database(client,rows,j["done"])
    finally:
        client.session.close()
    selected=choose(eligible,j["done"],args.limit)
    print(json.dumps({"stage":"queue","eligible":len(eligible),"protected":len(PROTECTED),"no_asset_feed":50,
                      "already_completed_v35":len(j["done"]),"selected":len(selected),"mode":"write" if args.write else "validate_only"}),flush=True)
    results=[]
    for row in selected:
        aid=row["ad_id"]
        if args.write:
            j["inflight"]={"ad_id":aid,"creative_id":row["creative_id"],"status":"running"}
            save(path,j)
        try:
            result=process(row,args.write)
            if args.write:
                j["done"][aid]=result
                j["inflight"]=None
                save(path,j)
        except Exception as exc:
            msg=str(exc)
            result={"ad_id":aid,"status":"error","error":type(exc).__name__}
            if type(exc) is RuntimeError and re.fullmatch(r"RPC V34 HTTP [0-9]+",msg):
                result["rpc_error"]=msg
            known={"Variacao sem imagem ou miniatura adequada",
                   "Criativo mudou","Variantes mudaram","Anuncio indisponivel",
                   "Anuncio ja existente fora do checkpoint",
                   "Período de entrega não confirmado","Período de ações divergente",
                   "Falha de transporte Supabase","Objeto existente diverge do SHA-256",
                   "Estado mudou durante preflight","RPC V34 nao confirmada"}
            if msg in known:
                result["reason"]=msg
            result["trace"]=[{"file":Path(f.filename).name,"function":f.name,"line":f.lineno}
                             for f in traceback.extract_tb(exc.__traceback__)[-5:]]
            if args.write:
                j["inflight"]={**j["inflight"],**result}
                save(path,j)
        results.append(result)
        print(json.dumps(result,ensure_ascii=False),flush=True)
        if result["status"]=="error": break
        time.sleep(2)
    summary={"mode":"write" if args.write else "validate_only","selected":len(selected),"executed":len(results),
             "approved":sum(r["status"]==("ok" if args.write else "validated") for r in results),
             "failed":sum(r["status"]=="error" for r in results),
             "uploaded":sum(r.get("uploaded",0) for r in results),"reused":sum(r.get("reused",0) for r in results),
             "completed_v35":len(j["done"]),"pending_v35":len(eligible)-len(j["done"]),
             "protected":len(PROTECTED),"no_asset_feed":50,"inflight":j["inflight"]}
    save(directory/("history_v35_last_write.json" if args.write else "history_v35_last_preflight.json"),summary)
    print("=== RESUMO V35 ===")
    print(json.dumps(summary,indent=2,ensure_ascii=False))
    return 0 if summary["approved"]==len(selected) else 1

if __name__=="__main__":
    logging.basicConfig(level=logging.ERROR)
    try: sys.exit(main())
    except Exception as exc:
        print("V35 interrompida: "+type(exc).__name__,file=sys.stderr)
        sys.exit(1)
