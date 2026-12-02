"""Offline exception queue contracts."""
import unittest
from unittest.mock import Mock
from test_history_v35 import inventory
from persist_history_v35 import validate_inventory,fingerprint,choose
from persist_history_v35_r2 import media_failure,validate_state,defer,page_rows,REASON

def fixture():
    inv,rows=inventory()
    e=validate_inventory(inv,rows)
    aid=next(iter(e))
    r={"ad_id":aid,"creative_id":e[aid]["creative_id"],"status":"error",
       "error":"RuntimeError","reason":REASON,"trace":[
        {"file":"persist_history_v35.py","function":"process","line":156},
        {"file":"audit_variants_v34.py","function":"recover_variants","line":86}]}
    j={"version":1,"inventory_sha256":fingerprint(inv,rows),"done":{},"inflight":r}
    return e,j,r

class DeferredContract(unittest.TestCase):
    def test_media_failure_requires_exact_origin(self):
        _,_,r=fixture()
        self.assertTrue(media_failure(r))
        self.assertFalse(media_failure({**r,"reason":"RPC V34 nao confirmada"}))
        self.assertFalse(media_failure({**r,"trace":[]}))
        self.assertFalse(media_failure({**r,"error":"ValueError"}))
    def test_defer_preserves_record_and_excludes_from_ready_queue(self):
        e,j,r=fixture()
        updated=defer(j,r)
        self.assertIsNone(updated["inflight"])
        self.assertEqual(updated["deferred"][r["ad_id"]]["status"],"deferred")
        self.assertEqual(updated["done"],j["done"])
        self.assertEqual(updated["deferred"][r["ad_id"]]["trace"],r["trace"])
        validate_state(updated,j["inventory_sha256"],e)
        self.assertNotIn(r["ad_id"],{x["ad_id"] for x in choose(e,updated["deferred"],630)})
    def test_uncertain_write_never_deferred(self):
        _,j,r=fixture()
        with self.assertRaises(ValueError):
            defer(j,{**r,"reason":"RPC V34 nao confirmada"})
        with self.assertRaises(RuntimeError):
            validate_state(j,j["inventory_sha256"],{})
    def test_wrong_inflight_rejected(self):
        _,j,r=fixture()
        with self.assertRaises(ValueError): defer(j,{**r,"ad_id":"9999"})
    def test_deferred_and_done_cannot_overlap(self):
        e,j,r=fixture()
        updated=defer(j,r)
        updated["done"][r["ad_id"]]={**r,"status":"ok"}
        with self.assertRaises(ValueError): validate_state(updated,j["inventory_sha256"],e)
    def test_pagination_uses_actual_page_length(self):
        c=Mock()
        c.rows.side_effect=[[{"id":1},{"id":2}],[{"id":3}],[]]
        result=page_rows(c,"table","id","id.asc")
        self.assertEqual(len(result),3)
        self.assertEqual([x.args[1]["offset"] for x in c.rows.call_args_list],[0,2,3])

if __name__=="__main__": unittest.main()
