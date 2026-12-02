"""Pilotos reais V34.1 somente leitura, um anuncio por perfil de asset feed."""
import json
import logging
import os
import sys
from pathlib import Path
from collections import Counter

import requests
from audit_meta_creatives import MetaAPIClient, analyze_creative
from collect_meta_creatives import ImageRecoveryPipeline
from audit_variants_v34 import ACCOUNT, expected_variants, recover_variants, build_variant_snapshot

PROFILES=[("IMAGE",2,0),("IMAGE",3,0),("IMAGE",4,0),("VIDEO",0,2),("VIDEO",0,3),("MIXED",2,2)]
PILOTS={"120248718415320250","120247862774360250","120249004883880250"}
def main():
    if os.environ.get("META_AD_ACCOUNT_ID")!=ACCOUNT:
        raise ValueError("Conta invalida")
    p=Path(os.environ["INVENTORY_DIR"])
    inv=json.loads((p/"inventory.json").read_text())
    rows=json.loads((p/"classification.json").read_text())
    if (inv["account"]!=ACCOUNT or inv["complete"] is not True or len(inv["ads"])!=689
        or len(rows)!=689 or set(rows)!={x["ad_id"] for x in inv["ads"]}
        or any(x["status"]!="ok" for x in rows.values())):
        raise ValueError("Inventario incompleto")
    since,until=inv["since"],inv["until"]
    if (since,until)!=("2026-06-17","2026-12-01"):
        raise ValueError("Periodo invalido")
    results=[]
    for fmt,ni,nv in PROFILES:
        candidates=[x for x in rows.values() if (x["format"],x["images"],x["videos"])==(fmt,ni,nv) and x["ad_id"] not in PILOTS]
        if not candidates:
            raise ValueError("Perfil ausente")
        row=max(candidates,key=lambda x:int(x.get("impressions") or 0))
        aid,cid=row["ad_id"],row["creative_id"]
        try:
            api=MetaAPIClient(os.environ["META_ACCESS_TOKEN"],ACCOUNT,"v25.0",logging.getLogger("meta"))
            api.verify_token()
            api.get_account_info()
            ad=api._fetch_ad_by_id(aid)
            if not ad or ad.get("id")!=aid:
                raise ValueError("Anuncio invalido")
            c,_=api._extract_primary_creative(ad)
            if c.get("id")!=cid:
                raise ValueError("Criativo mudou")
            extended=api._get("/"+cid,params={"fields":"object_story_spec,asset_feed_spec"})
            c.update({k:v for k,v in extended.items() if v is not None})
            analysis=analyze_creative(c)
            expected=expected_variants(c)
            roles=Counter(v["role"] for v in expected)
            if analysis.get("media_format")!=fmt or roles["image"]!=ni or roles["video_thumbnail"]!=nv:
                raise ValueError("Configuracao mudou")
            with requests.Session() as session:
                variants=recover_variants(api,ImageRecoveryPipeline(api,session),c,ACCOUNT)
            insights=api.fetch_ad_insights(aid,date_params={"time_range":json.dumps({"since":since,"until":until})})
            s,b=build_variant_snapshot(ACCOUNT,ad,c,analysis,insights,variants,since,until)
            counts=Counter(l["asset_role"] for l in s["links"])
            if counts["image"]!=ni or counts["video_thumbnail"]!=nv or counts["cover"]!=1 or len(s["links"])!=ni+nv+1:
                raise ValueError("Cobertura divergente")
            result={"status":"dry-run","format":fmt,"ad_id":aid,"creative_id":cid,
                "configured_images":ni,"configured_videos":nv,"unique_assets":len(b),"links":dict(counts),
                "variants":[{"role":l["asset_role"],"position":l["position"],"metadata":l["placement_metadata"],
                "sha256":l["content_hash_sha256"]} for l in s["links"]],
                "metric_scope":s["metrics"]["source_meta"]["period_scope"],"requests":api.request_count}
        except Exception as exc:
            result={"status":"error","format":fmt,"ad_id":aid,"configured_images":ni,"configured_videos":nv,"error":type(exc).__name__}
        results.append(result)
        print(json.dumps(result,indent=2,ensure_ascii=False),flush=True)
        if result["status"]=="error":
            break
    summary={"selected":len(PROFILES),"executed":len(results),"approved":sum(x["status"]=="dry-run" for x in results),
        "failed":sum(x["status"]=="error" for x in results),"supabase_writes":0}
    temp=p/"audit_v34_1.tmp"
    temp.write_text(json.dumps({"summary":summary,"results":results},indent=2,ensure_ascii=False))
    temp.replace(p/"audit_v34_1.json")
    print("=== RESUMO V34.1 ===")
    print(json.dumps(summary,indent=2))
    return 0 if summary["approved"]==len(PROFILES) else 1

if __name__=="__main__":
    logging.basicConfig(level=logging.ERROR)
    try:
        sys.exit(main())
    except Exception as exc:
        print("Falha V34.1: "+type(exc).__name__,file=sys.stderr)
        sys.exit(1)
