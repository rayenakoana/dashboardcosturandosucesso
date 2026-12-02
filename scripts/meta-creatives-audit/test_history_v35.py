"""Offline tests for historical queue V35."""
import os
import unittest
from unittest.mock import Mock, patch
from tempfile import TemporaryDirectory
from pathlib import Path
import json
from test_variants_v34 import fixture, SINCE, UNTIL
from audit_variants_v34 import build_variant_snapshot, ACCOUNT
from persist_history_v35 import (
    PROTECTED, PROFILES, choose, validate_inventory, fingerprint,
    validate_journal, save, verify_snapshot, persist, check_database
)
from persist_variants_v34 import PILOTS

def row(aid,cid,fmt,ni,nv,impressions=0):
    return {"ad_id":aid,"creative_id":cid,"format":fmt,"images":ni,"videos":nv,
            "status":"ok","impressions":str(impressions)}
def inventory():
    rows={aid:row(aid,*values) for aid,values in PILOTS.items()}
    rows["120248718415320250"]=row("120248718415320250","2307826663320824","IMAGE",2,0)
    rows["120247862774360250"]=row("120247862774360250","990999270624348","VIDEO",0,2)
    rows["120249004883880250"]=row("120249004883880250","1631354208590676","MIXED",2,2)
    from collections import Counter
    used=Counter((r["format"],r["images"],r["videos"]) for r in rows.values())
    i=1
    for (fmt,ni,nv),n in PROFILES.items():
        for _ in range(n-used[fmt,ni,nv]):
            aid=str(i)
            rows[aid]=row(aid,str(10000+i),fmt,ni,nv,i)
            i+=1
    return {"account":ACCOUNT,"complete":True,"since":SINCE,"until":UNTIL,
            "ads":[{"ad_id":aid} for aid in rows]},rows

def sample():
    ad,c,a,i,v=fixture(0,2)
    ad["id"]="12345"
    c["id"]="98765"
    s,b=build_variant_snapshot(ACCOUNT,ad,c,a,i,v,SINCE,UNTIL)
    return s,b,row(ad["id"],c["id"],"VIDEO",0,2)

class HistoryContract(unittest.TestCase):
    def test_queue_excludes_protected_and_empty_feeds(self):
        inv,rows=inventory()
        eligible=validate_inventory(inv,rows)
        self.assertEqual(len(eligible),630)
        self.assertFalse(set(eligible)&PROTECTED)
        self.assertTrue(all(r["images"]+r["videos"]>0 for r in eligible.values()))
    def test_inventory_drift_rejected(self):
        inv,rows=inventory()
        rows["1"]["videos"]=5
        with self.assertRaises(ValueError): validate_inventory(inv,rows)
    def test_resume_selects_only_pending_in_priority_order(self):
        inv,rows=inventory()
        e=validate_inventory(inv,rows)
        first=choose(e,{},20)
        self.assertEqual(len(first),20)
        self.assertEqual([int(r["impressions"]) for r in first],sorted([int(r["impressions"]) for r in first],reverse=True))
        second=choose(e,{r["ad_id"]:r for r in first},20)
        self.assertFalse({r["ad_id"] for r in first}&{r["ad_id"] for r in second})
    def test_inflight_blocks_resume(self):
        inv,rows=inventory()
        e=validate_inventory(inv,rows)
        k=fingerprint(inv,rows)
        with self.assertRaises(RuntimeError):
            validate_journal({"version":1,"inventory_sha256":k,"done":{},"inflight":{"status":"running"}},k,e)
    def test_checkpoint_fingerprint_and_atomic_save(self):
        inv,rows=inventory()
        k=fingerprint(inv,rows)
        j={"version":1,"inventory_sha256":k,"done":{},"inflight":None}
        with TemporaryDirectory() as directory:
            p=Path(directory)/"checkpoint.json"
            save(p,j)
            self.assertEqual(json.loads(p.read_text()),j)
            self.assertFalse(p.with_suffix(".tmp").exists())
        with self.assertRaises(ValueError): validate_journal(j,"other",{})
    def test_database_drift_blocks_queue(self):
        inv,rows=inventory()
        client=Mock()
        client.rows.return_value=[]
        with self.assertRaises(ValueError): check_database(client,rows,{})
        client.rows.return_value=[{"ad_id":aid,"creative_id":rows[aid]["creative_id"],"media_format":rows[aid]["format"],"is_current":True,"sync_status":"ok"} for aid in PROTECTED]
        check_database(client,rows,{})
    def test_wrong_creative_or_coverage_rejected(self):
        s,b,r=sample()
        verify_snapshot(s,b,None,r)
        with self.assertRaises(ValueError): verify_snapshot(s,b,None,{**r,"creative_id":"1"})
        with self.assertRaises(ValueError): verify_snapshot(s,b,None,{**r,"videos":3})
    def test_preflight_never_uploads(self):
        s,b,r=sample()
        client=Mock()
        client.rpc.return_value={"status":"validated"}
        persist(client,s,b,None,r)
        client.rpc.assert_called_once_with(s,True)
        client.upload.assert_not_called()
    def test_rejected_preflight_blocks_write(self):
        s,b,r=sample()
        client=Mock()
        client.rpc.side_effect=RuntimeError("rejected")
        with patch.dict(os.environ,{"CS_META_V34_WRITE":"AUTHORIZED"}):
            with self.assertRaises(RuntimeError): persist(client,s,b,None,r,True)
        client.upload.assert_not_called()
    def test_write_authorization(self):
        s,b,r=sample()
        client=Mock()
        with patch.dict(os.environ,{"CS_META_V34_WRITE":""}):
            with self.assertRaises(ValueError): persist(client,s,b,None,r,True)
        client.rpc.assert_not_called()
    def test_write_order_and_confirmed_links(self):
        s,b,r=sample()
        client=Mock()
        client.rpc.side_effect=[{"status":"validated"},{"status":"ok"}]
        client.load_for.side_effect=[None,s["links"]]
        client.upload.return_value="reused"
        with patch.dict(os.environ,{"CS_META_V34_WRITE":"AUTHORIZED"}):
            result=persist(client,s,b,None,r,True)
        self.assertEqual(result["uploaded"],0)
        self.assertEqual(result["reused"],len(b))
        self.assertEqual(client.method_calls[0].args,(s,True))
        self.assertEqual(client.method_calls[-2].args,(s,False))
        self.assertEqual(client.method_calls[-1].args,(r["ad_id"],r["creative_id"],"VIDEO",3))

if __name__=="__main__": unittest.main()
