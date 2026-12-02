"""Contratos offline do piloto de persistencia V34.2."""
import os
import unittest
from unittest.mock import Mock, MagicMock, patch
from test_variants_v34 import fixture, SINCE, UNTIL
from audit_variants_v34 import build_variant_snapshot, ACCOUNT
from persist_variants_v34 import V34Client, persist, restore, PILOTS

AID="120247786379510250"
CID=PILOTS[AID][0]

def sample():
    ad,c,analysis,insights,variants=fixture(0,2)
    ad["id"]=AID
    c["id"]=CID
    s,b=build_variant_snapshot(ACCOUNT,ad,c,analysis,insights,variants,SINCE,UNTIL)
    return c,s,b

def client_for(s):
    client=Mock()
    result={"ad_id":AID,"creative_id":CID,"assets":len(s["assets"]),"links":len(s["links"])}
    client.rpc.side_effect=lambda snapshot,validate: {**result,"status":"validated" if validate else "ok"}
    client.load_for.side_effect=[None,s["links"]]
    client.upload.return_value="uploaded"
    return client

class V34Persistence(unittest.TestCase):
    def test_preflight_never_uploads(self):
        _,s,b=sample()
        c=client_for(s)
        result=persist(c,s,b,None)
        self.assertEqual(result["status"],"validated")
        c.rpc.assert_called_once_with(s,True)
        c.upload.assert_not_called()
    def test_requires_explicit_write_authorization(self):
        _,s,b=sample()
        c=client_for(s)
        with patch.dict(os.environ,{"CS_META_V34_WRITE":""}):
            with self.assertRaises(ValueError): persist(c,s,b,None,True)
        c.rpc.assert_not_called()
        c.upload.assert_not_called()
    def test_preflight_failure_blocks_upload(self):
        _,s,b=sample()
        c=client_for(s)
        c.rpc.side_effect=RuntimeError("rejected")
        with patch.dict(os.environ,{"CS_META_V34_WRITE":"AUTHORIZED"}):
            with self.assertRaises(RuntimeError): persist(c,s,b,None,True)
        c.upload.assert_not_called()
    def test_binary_divergence_blocks_rpc(self):
        _,s,b=sample()
        c=client_for(s)
        b[next(iter(b))]=b"invalid"
        with self.assertRaises(ValueError): persist(c,s,b,None)
        c.rpc.assert_not_called()
    def test_write_order_and_confirmation(self):
        _,s,b=sample()
        c=client_for(s)
        with patch.dict(os.environ,{"CS_META_V34_WRITE":"AUTHORIZED"}):
            result=persist(c,s,b,None,True)
        self.assertEqual(result["uploaded"],len(b))
        calls=c.method_calls
        self.assertEqual(calls[0].args,(s,True))
        self.assertEqual(calls[-2].args,(s,False))
        self.assertEqual(calls[-1].args,(AID,CID,"VIDEO",len(s["links"])))
    def test_changed_state_blocks_upload(self):
        _,s,b=sample()
        c=client_for(s)
        c.load_for.side_effect=None
        c.load_for.return_value=s["links"]
        with patch.dict(os.environ,{"CS_META_V34_WRITE":"AUTHORIZED"}):
            with self.assertRaises(ValueError): persist(c,s,b,None,True)
        c.upload.assert_not_called()
    def test_resume_preserves_links_and_reuses_files(self):
        creative,s,b=sample()
        c=client_for(s)
        assets={a["content_hash_sha256"]:a for a in s["assets"]}
        c.read_asset.side_effect=lambda h:(assets[h],b[h])
        restored=restore(c,creative,s["links"])
        self.assertEqual(len(restored),2)
        self.assertEqual(c.read_asset.call_count,len(b))
        c.load_for.side_effect=[s["links"],s["links"]]
        c.upload.return_value="reused"
        with patch.dict(os.environ,{"CS_META_V34_WRITE":"AUTHORIZED"}):
            result=persist(c,s,b,s["links"],True)
        self.assertEqual(result["uploaded"],0)
        self.assertEqual(result["reused"],len(b))
    def test_changed_video_id_rejected(self):
        creative,s,b=sample()
        link=next(l for l in s["links"] if l["asset_role"]=="video_thumbnail")
        link["placement_metadata"]["video_id"]="999999"
        with self.assertRaises(ValueError): restore(Mock(),creative,s["links"])
    def test_rpc_explicit_boolean(self):
        _,s,_=sample()
        c=Mock()
        response=Mock()
        response.status_code=200
        response.json.return_value={"status":"validated","ad_id":AID,"creative_id":CID,"assets":len(s["assets"]),"links":len(s["links"])}
        c.request.return_value=MagicMock()
        c.request.return_value.__enter__.return_value=response
        V34Client.rpc(c,s)
        self.assertEqual(c.request.call_args.args,("POST","/rest/v1/rpc/persist_meta_ads_snapshot_v34"))
        self.assertIs(c.request.call_args.kwargs["json"]["p_validate_only"],True)

if __name__=="__main__": unittest.main()
