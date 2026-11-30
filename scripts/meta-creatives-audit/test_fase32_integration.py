"""Testes do piloto Fase 3.2: classes reais, somente transporte simulado."""
import contextlib
import io
import json
import os
import sys
import unittest
from unittest.mock import patch
from urllib.parse import urlparse

import requests
from PIL import Image
import collect_meta_creatives as collector
import safe_media
from audit_meta_creatives import categorize_metrics
from audit_meta_creatives import MetaAPIClient

SINCE, UNTIL = "2026-06-17", "2026-11-26"
ACCOUNT = "act_123"
CDN = "https://scontent.fbcdn.net/image.jpg?signature=never-log"
def image_bytes(w=1080, h=1920):
    out = io.BytesIO()
    Image.new("RGB", (w,h), "white").save(out, format="JPEG")
    return out.getvalue()

def response(payload, status=200, headers=None):
    r = requests.Response()
    r.status_code = status
    r._content = json.dumps(payload).encode()
    r._content_consumed = True
    r.headers.update(headers or {"facebook-api-version":"v25.0"})
    r.url = "https://graph.facebook.com/v25.0/test"
    return r

def ad(aid, cid, status):
    return {"id": aid, "name":"Teste", "effective_status": status,
            "creative":{"id":cid,"image_url":CDN,"object_type":"SHARE"}}

class TestFullMain(unittest.TestCase):
    def test_real_main_period_and_metrics_no_writes(self):
        observed=[]
        vertical=image_bytes()
        square=image_bytes(1080,1080)
        def graph_get(session, url, **kw):
            self.assertEqual(urlparse(url).hostname, "graph.facebook.com")
            self.assertFalse(kw.get("allow_redirects", True))
            self.assertFalse(session.trust_env)
            path=urlparse(url).path.split("/v25.0/")[1]
            params=kw.get("params") or {}
            observed.append((path,params.copy()))
            if path=="me":
                return response({"id":"1","name":"test"})
            if path==ACCOUNT:
                return response({"id":ACCOUNT,"name":"Conta teste","account_status":1})
            if path==ACCOUNT+"/ads":
                statuses=json.loads(params["effective_status"])
                return response({"data":[ad("101","201","ACTIVE")] if statuses==["ACTIVE"] else []})
            if path==ACCOUNT+"/insights":
                self.assertEqual(json.loads(params["time_range"]),{"since":SINCE,"until":UNTIL})
                return response({"data":[{"ad_id":"102","impressions":"100","spend":"5"}]})
            if path=="102":
                return response(ad("102","202","PAUSED"))
            if path in ("201","202"):
                result={"asset_feed_spec":{"images":[{"hash":"hash1"},{"hash":"hash2"}]}}
                if "thumbnail_width" in params:
                    self.assertEqual(str(params["thumbnail_width"]),"1080")
                    self.assertEqual(str(params["thumbnail_height"]),"1080")
                    result["thumbnail_url"]="https://scontent.fbcdn.net/square.jpg?signature=abc"
                return response(result)
            if path==ACCOUNT+"/adimages":
                self.assertEqual(json.loads(params["hashes"]),["hash1","hash2"])
                return response({"data":[{"hash":"hash1","url":CDN},
                    {"hash":"hash2","url":"https://scontent.fbcdn.net/square.jpg?signature=abc"}]})
            if path in ("101/insights","102/insights"):
                self.assertEqual(json.loads(params["time_range"]),{"since":SINCE,"until":UNTIL})
                item={"date_start":SINCE,"date_stop":UNTIL,"impressions":"100",
                      "spend":"5","clicks":"7","quality_ranking":"ABOVE_AVERAGE",
                      "video_p25_watched_actions":[{"action_type":"video_view","value":"3"}],
                      "actions":[{"action_type":"video_view","value":"19"}]}
                if params.get("breakdowns"):
                    item["age"]="25-34"
                return response({"data":[item]})
            self.fail("Endpoint inesperado: "+path)
        def media_download(url, **kw):
            if kw.get("budget"):
                kw["budget"]()
            return (square if "square.jpg" in url else vertical, "image/jpeg")
        out=io.StringIO()
        with patch.dict(os.environ,{"META_ACCESS_TOKEN":"FAKE_ONLY","META_AD_ACCOUNT_ID":ACCOUNT,
                                     "META_API_VERSION":"v25.0"},clear=True), \
             patch.object(sys,"argv",["collect_meta_creatives.py","--dry-run","--max-ads","2",
                                        "--since",SINCE,"--until",UNTIL]), \
             patch.object(requests.Session,"get",autospec=True,side_effect=graph_get), \
             patch.object(collector,"pinned_download",side_effect=media_download), \
             patch.object(requests,"post",side_effect=AssertionError("escrita proibida")), \
             patch("audit_meta_creatives.time.sleep"), contextlib.redirect_stdout(out):
            collector.main()
        result=json.loads(out.getvalue())
        self.assertEqual(result["status"],"complete")
        self.assertEqual(result["ads_processed"],2)
        self.assertEqual({a["effective_status"] for a in result["ads"]},{"ACTIVE","PAUSED"})
        for a in result["ads"]:
            self.assertEqual(a["format"],"IMAGE")
            self.assertTrue(a["metrics_period_confirmed"])
            self.assertTrue(a["delivery_has_history"])
            self.assertEqual(a["metrics"]["quality_ranking"]["value"],"ABOVE_AVERAGE")
            self.assertEqual(a["metrics"]["video_view_3s"]["value"],"19")
            self.assertEqual(len(a["assets"]),2)
            self.assertTrue(a["cover_hd"])
        self.assertNotIn("signature=",out.getvalue())
        self.assertEqual(result["creatives_written"],0)

    def test_write_mode_rejected_before_credentials(self):
        with patch.object(sys,"argv",["collect_meta_creatives.py"]), \
             patch.object(collector,"MetaAPIClient",side_effect=AssertionError("não iniciar API")):
            with self.assertRaises(SystemExit):
                collector.main()

    def test_outbound_ctr_real_meta_array(self):
        for value, expected in [
            ([{"action_type":"outbound_click","value":"0.020873"}], "0.020873"),
            ([{"action_type":"outbound_click","value":"0"}], "0"),
            ([], None),
            ("1.196474", "1.196474"),
        ]:
            with self.subTest(value=value):
                actual = categorize_metrics({"direct":{"outbound_clicks_ctr":value}})
                self.assertEqual(actual["outbound_clicks_ctr"]["value"], expected)
        row = collector._build_metrics_row(ACCOUNT,"101",{
            "_raw_groups":{"direct":{"outbound_clicks_ctr":[{"action_type":"outbound_click","value":"0.020873"}]}}
        },collector.__version__)
        self.assertAlmostEqual(row["outbound_clicks_ctr"],0.020873)

    def test_metrics_payload_real_contract(self):
        insights={"_raw_groups":{"direct":{"date_start":SINCE,"date_stop":UNTIL,
                  "quality_ranking":"ABOVE_AVERAGE","clicks":"7"},
                  "actions":{"video_p25_watched_actions":[{"action_type":"video_view","value":"3"}]},
                  "breakdown_age_gender":{"status":"available_with_value","records":1,
                                          "data":[{"age":"25-34","impressions":"100"}]}},
                  "_period":{"time_range":json.dumps({"since":SINCE,"until":UNTIL})}}
        row=collector._build_metrics_row(ACCOUNT,"101",insights,collector.__version__)
        self.assertEqual(row["period_since"],SINCE)
        self.assertEqual(row["quality_ranking"],"ABOVE_AVERAGE")
        self.assertEqual(row["clicks"],7)
        self.assertEqual(row["video_p25"],3)
        self.assertIsInstance(row["raw_groups"],dict)
        self.assertIsInstance(row["breakdown_age_gender"]["data"],list)
        self.assertIsNone(row["attribution_window"])

class TestMedia(unittest.TestCase):
    def test_block_non_meta_destinations_before_dns(self):
        for url in ("http://scontent.fbcdn.net/x","https://example.org/x",
                    "https://user@scontent.fbcdn.net/x","https://scontent.fbcdn.net:8443/x"):
            with self.subTest(url=url), patch("safe_media.socket.getaddrinfo") as dns:
                with self.assertRaises(ValueError):
                    safe_media.download(url)
                dns.assert_not_called()

    def test_pin_to_resolved_public_ip(self):
        conn=safe_media.PinnedHTTPS("scontent.fbcdn.net",timeout=1)
        with patch("safe_media.public_addresses",return_value=["8.8.8.8"]), \
             patch("safe_media.socket.create_connection") as connect, \
             patch.object(conn._context,"wrap_socket") as tls:
            conn.connect()
            connect.assert_called_once_with(("8.8.8.8",443),timeout=1)
            tls.assert_called_once_with(connect.return_value,server_hostname="scontent.fbcdn.net")

    def test_mime_mismatch(self):
        self.assertIsNone(collector.ImageRecoveryPipeline._parse_image(
            image_bytes(),"test",CDN,"image/png"))

    def test_graph_redirect_never_followed(self):
        import logging
        client=MetaAPIClient("FAKE",ACCOUNT,"v25.0",logging.getLogger("test"))
        with patch.object(client._session,"get",return_value=response({},302,
                  {"Location":"http://graph.facebook.com/v25.0/me"})) as get:
            with self.assertRaises(RuntimeError):
                client._get("me")
            self.assertEqual(get.call_count,1)

if __name__=="__main__":
    unittest.main(verbosity=2)
