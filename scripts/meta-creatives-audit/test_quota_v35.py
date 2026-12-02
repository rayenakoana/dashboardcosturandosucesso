"""Offline quota and checkpoint contracts for R3."""
import json
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, patch

from meta_quota_v35 import GraphGuard, QuotaPause, numbers
from persist_history_v35_r3 import known_initial, release_initial, pause_state, check_cooldown, INITIAL, INITIAL_CID

def response(status=200,headers=None,code=None):
    r=Mock()
    r.status_code=status
    r.headers=headers or {}
    r.json.return_value={"error":{"code":code}} if code is not None else {}
    return r

class QuotaContract(unittest.TestCase):
    def test_nested_headers_and_maximum(self):
        headers={"X-App-Usage":json.dumps({"call_count":30,"total_time":42}),
                 "X-Business-Use-Case-Usage":json.dumps({"123":[{"call_count":65,"total_cputime":69,"estimated_time_to_regain_access":7}]}),
                 "X-Ad-Account-Usage":json.dumps({"acc_id_util_pct":51})}
        self.assertEqual(numbers(headers),(69,7))
        self.assertEqual(numbers({"X-App-Usage":"invalid"}),(None,0))
    def test_preventive_threshold(self):
        g=GraphGuard()
        g.inspect(response(headers={"X-App-Usage":"{\"call_count\":69}"}))
        with self.assertRaises(QuotaPause) as e:
            g.inspect(response(headers={"X-App-Usage":"{\"call_count\":70}"}))
        self.assertEqual(e.exception.reason,"preventive_usage")
        self.assertEqual(g.peak,70)
    def test_error_four_and_retry_estimate(self):
        g=GraphGuard()
        with self.assertRaises(QuotaPause) as e:
            g.inspect(response(403,{"X-Business-Use-Case-Usage":'{"123":[{"estimated_time_to_regain_access":24}]}'},4))
        self.assertEqual(e.exception.reason,"rate_limit")
        self.assertEqual(e.exception.minutes,24)
    def test_http_429(self):
        with self.assertRaises(QuotaPause) as e:
            GraphGuard().inspect(response(429))
        self.assertEqual(e.exception.reason,"rate_limit")
    def test_nonquota_error_unchanged(self):
        GraphGuard().inspect(response(400,code=100))
    def test_local_budget_and_spacing(self):
        sleeper=Mock()
        g=GraphGuard(max_calls=2,clock=lambda:0,sleeper=sleeper)
        g.before()
        g.before()
        sleeper.assert_called_once_with(2)
        with self.assertRaises(QuotaPause) as e:
            g.before()
        self.assertEqual(e.exception.reason,"local_budget")
        self.assertEqual(g.calls,2)
    def test_guard_escapes_legacy_fallback_and_closes_response(self):
        api=Mock()
        r=response(403,code=4)
        api._session.get.return_value=r
        with patch("meta_quota_v35.MetaAPIClient",return_value=api):
            wrapped=GraphGuard().factory("unused")
            def legacy():
                try: wrapped._session.get("unused")
                except Exception: return None
            with self.assertRaises(QuotaPause): legacy()
        r.close.assert_called_once()
    def test_release_only_exact_audited_incident(self):
        trace=[{"file":f,"function":fn} for f,fn in [
            ("persist_history_v35.py","process"),("audit_variants_v34.py","recover_variants"),
            ("audit_meta_creatives.py","_get"),("models.py","raise_for_status")]]
        j={"done":{str(i):{} for i in range(75)},"deferred":{str(i):{} for i in range(7)},
           "inflight":{"ad_id":INITIAL,"creative_id":INITIAL_CID,"status":"error","error":"HTTPError","trace":trace}}
        audit={"criativos":84,"ativos":80,"vinculos":297,"metricas":84,"arquivos":80,"capas":84,
               "arquivos_sem_ativo":0,"ativos_sem_arquivo":0,"ativos_sem_vinculo":0}
        self.assertTrue(known_initial(j))
        with self.assertRaises(RuntimeError): release_initial(j,audit,False)
        with self.assertRaises(RuntimeError): release_initial(j,{**audit,"ativos":79},True)
        clean=release_initial(j,audit,True)
        self.assertIsNone(clean["inflight"])
        self.assertEqual(clean["rate_resume_history"],j["inflight"])
        self.assertEqual(clean["done"],j["done"])
        self.assertEqual(clean["deferred"],j["deferred"])
    def test_pause_does_not_defer_or_mark_done(self):
        t=datetime(2026,12,2,tzinfo=timezone.utc)
        j={"done":{},"deferred":{},"inflight":{"ad_id":"1","creative_id":"2"}}
        clean=pause_state(j,QuotaPause("rate_limit",90,15,12),"1","2",lambda:t)
        self.assertIsNone(clean["inflight"])
        self.assertEqual(clean["done"],{})
        self.assertEqual(clean["deferred"],{})
        self.assertIsNotNone(check_cooldown(clean,lambda:t))
        self.assertIsNone(check_cooldown(clean,lambda:t+timedelta(minutes=16)))

if __name__=="__main__": unittest.main()
