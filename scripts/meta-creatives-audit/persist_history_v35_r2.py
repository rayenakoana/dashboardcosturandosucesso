"""V35 R2: bounded historical batches and explicit media-recovery exception queue.
Uses the homologated V35 processing and RPC; never deletes Storage or DB rows.
"""
import argparse
import json
import logging
import os
import re
import sys
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path
from collections import Counter

from persist_history_v35 import (PROTECTED, validate_inventory, validate_journal,
    fingerprint, check_database, choose, process, save)
from persist_variants_v34 import V34Client
from persist_meta_creatives import ACCOUNT, BUCKET

REASON="Variacao sem imagem ou miniatura adequada"
INITIAL="120241125423590250"
INITIAL_CID="1297465995670944"

def stamp():
    return datetime.now(timezone.utc).isoformat()

def media_failure(r):
    trace=r.get("trace") or []
    return (r.get("error")=="RuntimeError" and r.get("reason")==REASON
        and len(trace)>=2
        and trace[-1].get("file")=="audit_variants_v34.py"
        and trace[-1].get("function")=="recover_variants"
        and trace[-2].get("file")=="persist_history_v35.py"
        and trace[-2].get("function")=="process")

def error_record(exc,aid,cid):
    msg=str(exc)
    result={"ad_id":aid,"creative_id":cid,"status":"error","error":type(exc).__name__,
            "trace":[{"file":Path(f.filename).name,"function":f.name,"line":f.lineno}
                     for f in traceback.extract_tb(exc.__traceback__)[-5:]]}
    if msg in {REASON,"Criativo mudou","Variantes mudaram","Anuncio indisponivel",
               "Anuncio ja existente fora do checkpoint","Período de entrega não confirmado",
               "Período de ações divergente","Falha de transporte Supabase",
               "Objeto existente diverge do SHA-256","Estado mudou durante preflight","RPC V34 nao confirmada"}:
        result["reason"]=msg
    if re.fullmatch(r"RPC V34 HTTP [0-9]+",msg):
        result["rpc_error"]=msg
    return result

def validate_state(j,key,eligible,allow_initial=False):
    initial=j.get("inflight")
    if initial is not None:
        if not (allow_initial and initial.get("ad_id")==INITIAL
                and initial.get("creative_id")==INITIAL_CID
                and initial.get("status")=="error" and media_failure(initial)
                and len(j["done"])==15 and not j.get("deferred")):
            raise RuntimeError("Checkpoint bloqueado; auditoria necessaria")
    validate_journal({**j,"inflight":None},key,eligible)
    deferred=j.get("deferred",{})
    if not isinstance(deferred,dict) or set(deferred)&set(j["done"]):
        raise ValueError("Pendencias divergentes")
    for aid,r in deferred.items():
        if aid not in eligible or r.get("ad_id")!=aid or r.get("creative_id")!=eligible[aid]["creative_id"] or r.get("status")!="deferred" or not media_failure(r):
            raise ValueError("Pendencia invalida")

def page_rows(client,table,select,order):
    results=[]
    for _ in range(100):
        page=client.rows(table,{"ad_account_id":"eq."+ACCOUNT,"select":select,
                              "order":order,"limit":500,"offset":len(results)})
        if not page: return results
        results.extend(page)
        if len(results)>20000: raise RuntimeError("Limite de auditoria")
    raise RuntimeError("Paginacao excedida")

def storage_paths(client):
    prefix=ACCOUNT[4:]
    seen=set()
    offset=0
    for _ in range(100):
        with client.request("POST","/storage/v1/object/list/"+BUCKET,
                json={"prefix":prefix,"limit":500,"offset":offset,
                      "sortBy":{"column":"name","order":"asc"}}) as response:
            if response.status_code!=200: raise RuntimeError("Storage list HTTP "+str(response.status_code))
            page=response.json()
        if not isinstance(page,list): raise ValueError("Storage list invalida")
        if not page: return seen
        for item in page:
            name=item.get("name")
            if not item.get("id") or not isinstance(name,str) or not re.fullmatch(r"[0-9a-f]{64}\.(jpg|png|webp|gif)",name):
                raise ValueError("Objeto inesperado")
            path=prefix+"/"+name
            if path in seen: raise ValueError("Storage paginacao duplicada")
            seen.add(path)
        offset+=len(page)
    raise RuntimeError("Storage paginacao excedida")

def audit(client,rows,done):
    client.check_bucket()
    check_database(client,rows,done)
    ids=set(PROTECTED)|set(done)
    assets=page_rows(client,"meta_ads_creative_assets","content_hash_sha256,storage_bucket,storage_path","content_hash_sha256.asc")
    links=page_rows(client,"meta_ads_ad_assets","ad_id,creative_id,asset_role,position,content_hash_sha256","ad_id.asc,creative_id.asc,asset_role.asc,position.asc")
    metrics=page_rows(client,"meta_ads_creative_metrics","ad_id,period_since,period_until","ad_id.asc,period_since.asc,period_until.asc")
    paths=storage_paths(client)
    hashes={a["content_hash_sha256"] for a in assets}
    registered={a["storage_path"] for a in assets if a["storage_bucket"]==BUCKET}
    if len(hashes)!=len(assets) or len(registered)!=len(assets) or paths!=registered or hashes!={l["content_hash_sha256"] for l in links}:
        raise RuntimeError("Integridade Storage divergente")
    if {l["ad_id"] for l in links}!=ids or len(metrics)!=len(ids) or {m["ad_id"] for m in metrics}!=ids:
        raise RuntimeError("Cobertura banco divergente")
    keys={(l["ad_id"],l["creative_id"],l["asset_role"],l["position"]) for l in links}
    if len(keys)!=len(links) or any(l["creative_id"]!=rows[l["ad_id"]]["creative_id"] for l in links):
        raise RuntimeError("Vinculos divergentes")
    covers=Counter(l["ad_id"] for l in links if l["asset_role"]=="cover")
    if covers!=Counter({aid:1 for aid in ids}): raise RuntimeError("Capas divergentes")
    counts=Counter(l["ad_id"] for l in links)
    if any(counts[aid]!=r["links"] for aid,r in done.items()):
        raise RuntimeError("Vinculos checkpoint divergentes")
    return {"criativos":len(ids),"ativos":len(assets),"vinculos":len(links),
            "metricas":len(metrics),"arquivos":len(paths),"capas":sum(covers.values()),
            "arquivos_sem_ativo":0,"ativos_sem_arquivo":0,"ativos_sem_vinculo":0}

def defer(j,r):
    if not media_failure(r) or r["ad_id"] in j["done"] or r["ad_id"] in j.get("deferred",{}):
        raise ValueError("Pendencia nao autorizada")
    if not j.get("inflight") or j["inflight"]["ad_id"]!=r["ad_id"]:
        raise ValueError("Inflight divergente")
    return {**j,"deferred":{**j.get("deferred",{}),r["ad_id"]:{**r,"status":"deferred","recorded_at":stamp()}},
            "inflight":None}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--limit",type=int,default=25)
    p.add_argument("--defer-initial",action="store_true")
    p.add_argument("--write",action="store_true")
    args=p.parse_args()
    if not args.write or os.environ.get("CS_META_V34_WRITE")!="AUTHORIZED" or os.environ.get("META_AD_ACCOUNT_ID")!=ACCOUNT or not 1<=args.limit<=25:
        raise ValueError("Modo, conta ou limite invalido")
    d=Path(os.environ["INVENTORY_DIR"])
    inv=json.loads((d/"inventory.json").read_text())
    rows=json.loads((d/"classification.json").read_text())
    eligible=validate_inventory(inv,rows)
    key=fingerprint(inv,rows)
    path=d/"history_v35_checkpoint.json"
    j=json.loads(path.read_text())
    validate_state(j,key,eligible,args.defer_initial)
    client=V34Client(os.environ["SUPABASE_URL"],os.environ["SUPABASE_SERVICE_ROLE_KEY"])
    try:
        baseline=audit(client,rows,j["done"])
        print("=== AUDITORIA INICIAL R2 ===",flush=True)
        print(json.dumps(baseline),flush=True)
        if j.get("inflight") is not None:
            if baseline!={"criativos":24,"ativos":34,"vinculos":93,"metricas":24,"arquivos":34,"capas":24,
                          "arquivos_sem_ativo":0,"ativos_sem_arquivo":0,"ativos_sem_vinculo":0}:
                raise RuntimeError("Auditoria inicial inesperada")
            backup=d/("history_v35_checkpoint_before_r2_"+datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")+".json")
            save(backup,j)
            j=defer(j,j["inflight"])
            save(path,j)
            print(json.dumps({"status":"deferred","ad_id":INITIAL,"backup":str(backup)}),flush=True)
        selected=choose(eligible,{**j["done"],**j.get("deferred",{})},args.limit)
        print(json.dumps({"selected":len(selected),"completed":len(j["done"]),"deferred":len(j.get("deferred",{}))}),flush=True)
        results=[]
        consecutive=0
        stop=None
        for row in selected:
            aid,cid=row["ad_id"],row["creative_id"]
            j["inflight"]={"ad_id":aid,"creative_id":cid,"status":"running"}
            save(path,j)
            try:
                result=process(row,True)
            except Exception as exc:
                result=error_record(exc,aid,cid)
                j["inflight"]=result
                save(path,j)
                if media_failure(result):
                    # Before releasing inflight, prove the DB and Storage still match the completed journal.
                    audit(client,rows,j["done"])
                    j=defer(j,result)
                    save(path,j)
                    result=j["deferred"][aid]
                    consecutive+=1
                else:
                    stop="blocking_error"
            else:
                if result.get("status")!="ok" or result.get("ad_id")!=aid or result.get("creative_id")!=cid:
                    raise RuntimeError("Resultado nao confirmado")
                j["done"][aid]=result
                j["inflight"]=None
                save(path,j)
                consecutive=0
            results.append(result)
            print(json.dumps(result,ensure_ascii=False),flush=True)
            if stop: break
            if consecutive>=3 or sum(r["status"]=="deferred" for r in results)>=5:
                stop="media_failure_threshold"
                break
            time.sleep(2)
        end=audit(client,rows,j["done"]) if j["inflight"] is None else None
        summary={"selected":len(selected),"executed":len(results),"approved":sum(r["status"]=="ok" for r in results),
                 "deferred_batch":sum(r["status"]=="deferred" for r in results),
                 "blocking_errors":sum(r["status"]=="error" for r in results),
                 "uploaded":sum(r.get("uploaded",0) for r in results),"reused":sum(r.get("reused",0) for r in results),
                 "completed_v35":len(j["done"]),"persisted_total":len(PROTECTED)+len(j["done"]),
                 "deferred_total":len(j.get("deferred",{})),
                 "pending_ready":len(eligible)-len(j["done"])-len(j.get("deferred",{})),
                 "pending_total_v35":len(eligible)-len(j["done"]),"no_asset_feed":50,
                 "stop":stop,"inflight":j["inflight"],"audit":end}
        save(d/"history_v35_r2_last.json",summary)
        print("=== RESUMO V35 R2 ===",flush=True)
        print(json.dumps(summary,indent=2,ensure_ascii=False),flush=True)
        return 2 if stop else 0
    finally:
        client.session.close()

if __name__=="__main__":
    logging.basicConfig(level=logging.ERROR)
    try: sys.exit(main())
    except Exception as exc:
        print("V35 R2 interrompida: "+type(exc).__name__,file=sys.stderr)
        if str(exc) in {"Auditoria inicial inesperada","Integridade Storage divergente","Cobertura banco divergente","Checkpoint bloqueado; auditoria necessaria","Banco e checkpoint divergentes; auditar antes de retomar"}:
            print(str(exc),file=sys.stderr)
        sys.exit(1)
