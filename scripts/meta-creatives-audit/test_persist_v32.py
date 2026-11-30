"""Testes offline da persistência: sem rede, sem credenciais reais."""
import io
import json
import unittest
from unittest.mock import patch
import requests
from PIL import Image
from collect_meta_creatives import ImageResult
from persist_meta_creatives import ACCOUNT, PROJECT, BUCKET, SupabasePilot, build_snapshot

SINCE, UNTIL = "2026-06-17", "2026-11-26"

def image(w,h):
    out=io.BytesIO()
    Image.new("RGB",(w,h),"white").save(out,format="JPEG")
    return ImageResult(out.getvalue(),"image/jpeg",w,h,"adimages","",meta_hash="test-hash")

def make_snapshot():
    vertical,square=image(1080,1920),image(1080,1080)
    ad={"id":"101","name":"Teste","effective_status":"PAUSED"}
    creative={"id":"201","asset_feed_spec":{"images":[{"hash":"test-hash",
              "url":"https://scontent.fbcdn.net/x?secret=never"}]}}
    analysis={"media_format":"IMAGE","format_evidence":["asset_feed_spec.images"]}
    insights={"_raw_groups":{"direct":{"date_start":SINCE,"date_stop":UNTIL,
              "impressions":"100","outbound_clicks_ctr":[{"action_type":"outbound_click","value":"0.020873"}],
              "quality_ranking":"ABOVE_AVERAGE"},
              "actions":{"date_start":SINCE,"date_stop":UNTIL,
              "video_p25_watched_actions":[{"action_type":"video_view","value":"3"}]}}}
    return build_snapshot(ACCOUNT,ad,creative,analysis,insights,[vertical,square],vertical,SINCE,UNTIL)

def response(code,payload=None,data=None):
    r=requests.Response()
    r.status_code=code
    r._content=data if data is not None else json.dumps(payload or {}).encode()
    r._content_consumed=True
    return r

class TestSnapshot(unittest.TestCase):
    def test_contract(self):
        snap,binaries=make_snapshot()
        self.assertEqual(len(snap["assets"]),2)
        self.assertEqual(len(snap["links"]),3)
        self.assertEqual(sum(l["asset_role"]=="cover" for l in snap["links"]),1)
        self.assertEqual(len(binaries),2)
        m=snap["metrics"]["metrics"]
        self.assertAlmostEqual(m["outbound_clicks_ctr"]["value"],.020873)
        self.assertEqual(m["quality_ranking"]["value"],"ABOVE_AVERAGE")
        self.assertEqual(m["video_p25"]["value"],3)
        self.assertNotIn("impressions",m)
        self.assertEqual(snap["metrics"]["attribution_key"],"unknown")
        self.assertNotIn("secret=never",json.dumps(snap))

    def test_wrong_period_blocked(self):
        a=image(1080,1920)
        with self.assertRaises(ValueError):
            build_snapshot(ACCOUNT,{"id":"101"},{"id":"201"},{"media_format":"IMAGE"},
                {"_raw_groups":{"direct":{"date_start":"2026-01-01","date_stop":UNTIL}}},
                [a],a,SINCE,UNTIL)

class TestStorageRPC(unittest.TestCase):
    def test_project_restricted(self):
        with self.assertRaises(ValueError):
            SupabasePilot("https://example.com","test")

    def test_reexecution_and_secure_transport(self):
        snap,binaries=make_snapshot()
        client=SupabasePilot(PROJECT,"fake-key")
        objects={}
        rpc_calls=[]
        uploads=[]
        def transport(method,url,**kw):
            self.assertTrue(url.startswith(PROJECT+"/"))
            self.assertFalse(kw["allow_redirects"])
            self.assertFalse(client.session.trust_env)
            if url.endswith("/bucket/"+BUCKET):
                return response(200,{"public":False})
            if "/object/authenticated/" in url:
                path=url.split(BUCKET+"/",1)[1]
                return response(200,data=objects[path]) if path in objects else response(404)
            if "/object/"+BUCKET+"/" in url:
                path=url.split(BUCKET+"/",1)[1]
                self.assertEqual(kw["headers"]["x-upsert"],"false")
                objects[path]=kw["data"]
                uploads.append(path)
                return response(200)
            if "/rpc/" in url:
                self.assertEqual(kw["headers"]["Content-Profile"],"wpp")
                self.assertEqual(kw["json"]["p_snapshot"],snap)
                rpc_calls.append(url)
                return response(200,{"status":"ok","ad_id":"101","creative_id":"201","assets":2})
            self.fail("Chamada inesperada")
        with patch.object(client.session,"request",side_effect=transport):
            first=client.persist(snap,binaries)
            second=client.persist(snap,binaries)
        self.assertEqual(first["uploaded"],2)
        self.assertEqual(second["reused"],2)
        self.assertEqual(len(uploads),2)
        self.assertEqual(len(rpc_calls),2)

    def test_no_rpc_on_storage_error(self):
        snap,binaries=make_snapshot()
        client=SupabasePilot(PROJECT,"fake-key")
        seen=[]
        def transport(method,url,**kw):
            seen.append(url)
            if "/bucket/" in url: return response(200,{"public":False})
            return response(403)
        with patch.object(client.session,"request",side_effect=transport):
            with self.assertRaises(RuntimeError):
                client.persist(snap,binaries)
        self.assertFalse(any("/rpc/" in url for url in seen))

    def test_no_rpc_on_hash_mismatch(self):
        snap,binaries=make_snapshot()
        client=SupabasePilot(PROJECT,"fake-key")
        seen=[]
        def transport(method,url,**kw):
            seen.append(url)
            if "/bucket/" in url: return response(200,{"public":False})
            return response(200,data=b"corrupted")
        with patch.object(client.session,"request",side_effect=transport):
            with self.assertRaises(RuntimeError):
                client.persist(snap,binaries)
        self.assertFalse(any("/rpc/" in url for url in seen))

    def test_no_upload_if_bucket_public(self):
        snap,binaries=make_snapshot()
        client=SupabasePilot(PROJECT,"fake-key")
        with patch.object(client.session,"request",return_value=response(200,{"public":True})) as transport:
            with self.assertRaises(RuntimeError):
                client.persist(snap,binaries)
            self.assertEqual(transport.call_count,1)

if __name__=="__main__":
    unittest.main(verbosity=2)
