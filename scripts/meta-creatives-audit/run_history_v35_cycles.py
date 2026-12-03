"""Local foreground orchestration for V35 R3, within tmux.
No credentials written to disk. Requires caller's existing persistence lock.
"""
import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--cycles",type=int,default=20)
    a=p.parse_args()
    if not 1<=a.cycles<=20 or os.environ.get("CS_META_V34_WRITE")!="AUTHORIZED":
        raise ValueError("Limite ou autorizacao invalida")
    if not os.environ.get("TMUX") or not os.environ.get("META_ACCESS_TOKEN") or not os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or os.environ.get("META_AD_ACCOUNT_ID")!="act_388021709289112" or os.environ.get("SUPABASE_URL")!="https://syecwttpsvrmhdvinjmt.supabase.co":
        raise ValueError("Ambiente incompleto")
    d=Path(os.environ["INVENTORY_DIR"])
    checkpoint=d/"history_v35_checkpoint.json"
    report=d/"history_v35_r3_last.json"
    def load():
        return json.loads(checkpoint.read_text())
    baseline=len(load()["done"])
    stop="limite_de_ciclos"
    for cycle in range(1,a.cycles+1):
        j=load()
        if j["inflight"] is not None:
            stop="checkpoint_bloqueado"
            break
        if 630-len(j["done"])-len(j.get("deferred",{}))<=0:
            stop="fila_principal_concluida"
            break
        pause=j.get("quota_pause")
        if pause:
            if pause["reason"]=="rate_limit":
                stop="restricao_meta"
                break
            seconds=max(0,(datetime.fromisoformat(pause["not_before"])-datetime.now(timezone.utc)).total_seconds())
            if seconds>900:
                stop="pausa_prolongada"
                break
            if seconds>0:
                print("Pausa preventiva:",round(seconds),"segundos",flush=True)
                time.sleep(seconds+2)
        print(f"\n=== CICLO {cycle} DE {a.cycles} ===",flush=True)
        previous=report.stat().st_mtime_ns if report.exists() else None
        try:
            result=subprocess.run([sys.executable,"persist_history_v35_r3.py","--limit","10","--write"],timeout=1800)
        except subprocess.TimeoutExpired:
            stop="timeout"
            break
        if result.returncode!=0:
            stop="erro_bloqueante"
            break
        if not report.exists() or report.stat().st_mtime_ns==previous:
            stop="relatorio_nao_atualizado"
            break
        r=json.loads(report.read_text())
        if r["inflight"] is not None or r["audit"] is None:
            stop="auditoria_pendente"
            break
        if r["stop"]=="rate_limit":
            stop="restricao_meta"
            break
        if r["stop"] not in (None,"local_budget","preventive_usage","reported_cooldown"):
            stop="interrupcao_nao_prevista"
            break
        if r["usage_headers_seen"]==0:
            stop="sem_telemetria_meta"
            break
        if r["approved"]==0 and r["deferred_batch"]==0:
            stop="ciclo_sem_progresso"
            break
        if not r.get("quota_pause") and cycle<a.cycles:
            time.sleep(60)
    j=load()
    total=9+len(j["done"])
    print("\n=== RELATORIO CONSOLIDADO ===",flush=True)
    print(json.dumps({"motivo_encerramento":stop,"novos_anuncios_persistidos":len(j["done"])-baseline,"total_persistido":total,"inventario_total":689,"progresso_percentual":round(total/689*100,2),"pendencias_tecnicas":len(j.get("deferred",{})),"pendentes_processaveis":630-len(j["done"])-len(j.get("deferred",{})),"sem_asset_feed":50,"inflight":j["inflight"],"quota_pause":j.get("quota_pause")},indent=2,ensure_ascii=False),flush=True)
    return 0 if stop in {"limite_de_ciclos","fila_principal_concluida"} else 2

if __name__=="__main__":
    sys.exit(main())
