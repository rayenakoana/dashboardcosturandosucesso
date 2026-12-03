"""Opt-in local budget extension: never weakens Graph usage threshold or cooldown."""
import unittest
from meta_quota_v35 import GraphGuard, QuotaPause

def guard():
    g=GraphGuard(adaptive=True,clock=lambda:0,sleeper=lambda _:None)
    g.calls=80
    g.headers_seen=80
    g.last_usage=29
    g.peak=50
    return g

class AdaptiveBudgetContract(unittest.TestCase):
    def test_low_usage_extension_and_hard_cap(self):
        g=guard()
        self.assertEqual(g.effective_budget(),160)
        g.before()
        self.assertEqual(g.calls,81)
        g.calls=g.headers_seen=160
        with self.assertRaises(QuotaPause) as e: g.before()
        self.assertEqual(e.exception.reason,"local_budget")
        self.assertEqual(e.exception.minutes,5)
    def test_missing_telemetry_falls_back(self):
        g=guard()
        g.headers_seen=79
        with self.assertRaises(QuotaPause): g.before()
    def test_high_usage_falls_back(self):
        for key,value in (("last_usage",46),("peak",61)):
            g=guard()
            setattr(g,key,value)
            with self.assertRaises(QuotaPause): g.before()
    def test_default_unchanged(self):
        g=guard()
        g.adaptive=False
        with self.assertRaises(QuotaPause): g.before()

if __name__=="__main__": unittest.main()
