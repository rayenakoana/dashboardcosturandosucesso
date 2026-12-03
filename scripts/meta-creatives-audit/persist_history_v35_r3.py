"""V35 R3: conservative Graph budget and controlled resume after verified pre-write pause."""
import argparse
import json
import logging
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from meta_quota_v35 import GraphGuard, QuotaPause
from persist_history_v35 import PROTECTED, validate_inventory, fingerprint, choose, process, save
from persist_history_v35_r2 import audit, validate_state, defer, media_failure, error_record
from persist_variants_v34 import V34Client
from persist_meta_creatives import ACCOUNT

INITIAL="120248290518120250"
INITIAL_CID="3976244909350913"

def now():
    return datetime.now(timezone.utc)

def known_initial(j):
    r=j.get("inflight") or {}
    trace=r.get("trace") or []
    return (r.get("ad_id")==INITIAL and r.get("creative_id")==INITIAL_CID and
            r.get("status")=="error" and r.get("error")=="HTTPError" and
            len(j["done"])==75 and len(j.get("deferred",{}))==7 and
            [(t.get("file"),t.get("function")) for t in trace[-4:]]==
            [("persist_history_v35.py","process"),("audit_variants_v34.py","recover_variants"),
             ("audit_meta_creatives.py","_get"),("models.py","raise_for_status")])

def release_initial(j,baseline,allow):
    if not allow or not known_initial(j):
        raise RuntimeError("Checkpoint bloqueado; auditoria necessaria")
    expected={"criativos":84,"ativos":80,"vinculos":297,"metricas":84,"arquivos":80,"capas":84,
              "arquivos_sem_ativo":0,"ativos_sem_arquivo":0,"ativos_sem_vinculo":0}
    if baseline!=expected:
        raise RuntimeError("Auditoria inicial inesperada")
    return {**j,"inflight":None,"rate_resume_history":j["inflight"]}

def pause_state(j,exc,aid,cid,clock=now):
    if (j.get("inflight") or {}).get("ad_id")!=aid or aid in j["done"] or aid in j.get("deferred",{}):
        raise RuntimeError("Estado de pausa divergente")
    return {**j,"inflight":None,"quota_pause":{
        "reason":exc.reason,"ad_id":aid,"creative_id":cid,"usage_pct":exc.usage,
        "graph_calls":exc.calls,"recorded_at":clock().isoformat(),
        "not_before":(clock()+timedelta(minutes=exc.minutes)).isoformat()}}

def check_cooldown(j,clock=now):
    p=j.get("quota_pause")
    if not p:
        return None
    until=datetime.fromisoformat(p["not_before"])
    if until.tzinfo is None:
        raise ValueError("Data de pausa invalida")
    return p if clock()<until else None

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--limit",type=int,default=10)
    p.add_argument("--resume-rate-limit",action="store_true")
    p.add_argument("--write",action="store_true")
    args=p.parse_args()
    if not args.write or os.environ.get("CS_META_V34_WRITE")!="AUTHORIZED" or os.environ.get("META_AD_ACCOUNT_ID")!=ACCOUNT or not 1<=args.limit<=10:
        raise ValueError("Modo, conta ou limite invalido")
    d=Path(os.environ["INVENTORY_DIR"])
    inv=json.loads((d/"inventory.json").read_text())
    rows=json.loads((d/"classification.json").read_text())
    eligible=validate_inventory(inv,rows)
    key=fingerprint(inv,rows)
    path=d/"history_v35_checkpoint.json"
    j=json.loads(path.read_text())
    initial=j.get("inflight") is not None
    if initial and not (args.resume_rate_limit and known_initial(j)):
        raise RuntimeError("Checkpoint bloqueado; auditoria necessaria")
    validate_state({**j,"inflight":None} if initial else j,key,eligible)
    cooldown=check_cooldown(j)
    if cooldown:
        print(json.dumps({"status":"cooldown_active","quota_pause":cooldown,"graph_calls":0},indent=2),flush=True)
        return 0
    guard=GraphGuard(adaptive=os.environ.get("CS_META_ADAPTIVE_BUDGET")=="1")
    client=V34Client(os.environ["SUPABASE_URL"],os.environ["SUPABASE_SERVICE_ROLE_KEY"])
    try:
        baseline=audit(client,rows,j["done"])
        print("=== AUDITORIA INICIAL R3 ===",flush=True)
        print(json.dumps(baseline),flush=True)
        if initial:
            clean=release_initial(j,baseline,args.resume_rate_limit)
            backup=d/("history_v35_checkpoint_before_r3_"+now().strftime("%Y%m%dT%H%M%S%fZ")+".json")
            save(backup,j)
            j=clean
            save(path,j)
            print(json.dumps({"status":"checkpoint_liberado","backup":str(backup)}),flush=True)
        selected=choose(eligible,{**j["done"],**j.get("deferred",{})},args.limit)
        results=[]
        stop=None
        consecutive=0
        for row in selected:
            aid,cid=row["ad_id"],row["creative_id"]
            j["inflight"]={"ad_id":aid,"creative_id":cid,"status":"running"}
            save(path,j)
            try:
                result=process(row,True,api_factory=guard.factory)
            except QuotaPause as exc:
                # All Graph calls in process precede persist(). No speculative resume of uncertain writes.
                audit(client,rows,j["done"])
                j=pause_state(j,exc,aid,cid)
                save(path,j)
                result={"status":"paused","ad_id":aid,"creative_id":cid,**j["quota_pause"]}
                stop=exc.reason
            except Exception as exc:
                result=error_record(exc,aid,cid)
                j["inflight"]=result
                save(path,j)
                if media_failure(result):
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
                j.pop("quota_pause",None)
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
                 "uploaded":sum(r.get("uploaded",0) for r in results),"reused":sum(r.get("reused",0) for r in results),
                 "completed_v35":len(j["done"]),"persisted_total":len(PROTECTED)+len(j["done"]),
                 "deferred_total":len(j.get("deferred",{})),
                 "pending_ready":len(eligible)-len(j["done"])-len(j.get("deferred",{})),
                 "no_asset_feed":50,"stop":stop,"inflight":j["inflight"],"audit":end,
                 "graph_calls":guard.calls,"usage_headers_seen":guard.headers_seen,"peak_usage_pct":guard.peak,
                 "quota_pause":j.get("quota_pause")}
        save(d/"history_v35_r3_last.json",summary)
        print("=== RESUMO V35 R3 ===",flush=True)
        print(json.dumps(summary,indent=2,ensure_ascii=False),flush=True)
        return 2 if stop in {"blocking_error","media_failure_threshold"} else 0
    finally:
        client.session.close()

if __name__=="__main__":
    logging.basicConfig(level=logging.ERROR)
    try: sys.exit(main())
    except Exception as exc:
        print("V35 R3 interrompida: "+type(exc).__name__,file=sys.stderr)
        if str(exc) in {"Auditoria inicial inesperada","Integridade Storage divergente","Cobertura banco divergente","Checkpoint bloqueado; auditoria necessaria","Banco e checkpoint divergentes; auditar antes de retomar"}:
            print(str(exc),file=sys.stderr)
        sys.exit(1)
