"""Contratos V34.1 offline. Nenhuma requisicao externa."""
import unittest
from unittest.mock import Mock
from audit_variants_v34 import thumbnail_candidates, expected_variants, configured_format, recover_variants, build_variant_snapshot, ACCOUNT
from collect_meta_creatives import ImageResult
from test_mixed_v33 import AD_ID, CREATIVE_ID, SINCE, UNTIL

def fixture(ni,nv):
    c={"id":CREATIVE_ID,"asset_feed_spec":{
        "images":[{"hash":format(i+1,"032x"),"adlabels":[{"name":"i"+str(i)}]} for i in range(ni)],
        "videos":[{"video_id":str(101+i),"adlabels":[{"name":"v"+str(i)}]} for i in range(nv)],
        "ad_formats":["AUTOMATIC_FORMAT"]}}
    ad={"id":AD_ID,"name":"Teste","campaign":{},"adset":{}}
    analysis={"media_format":configured_format(c),"format_evidence":[]}
    insights={"_raw_groups":{"direct":{"date_start":SINCE,"date_stop":UNTIL,"impressions":"10"}}}
    rows=expected_variants(c)
    for i,v in enumerate(rows):
        image=v["role"]=="image"
        v["asset"]=ImageResult(bytes([i+1]),"image/jpeg",1080,1080 if i==0 else 1920,
            "adimages" if image else "thumbnail_url","",meta_hash=v["source_id"] if image else None)
    return ad,c,analysis,insights,rows

class VariantContract(unittest.TestCase):
    def build(self,d): return build_variant_snapshot(ACCOUNT,*d,SINCE,UNTIL)
    def check_counts(self,ni,nv):
        d=fixture(ni,nv)
        s,b=self.build(d)
        self.assertEqual(len(s["assets"]),ni+nv)
        self.assertEqual(len(s["links"]),ni+nv+1)
        for v in d[-1]:
            l=next(x for x in s["links"] if x["asset_role"]==v["role"] and x["position"]==v["position"])
            field="image_hash" if v["role"]=="image" else "video_id"
            self.assertEqual(l["placement_metadata"][field],v["source_id"])
            self.assertEqual(l["placement_metadata"]["adlabels"],v["labels"])
        self.assertEqual(s["metrics"]["source_meta"]["period_scope"],"ad")
        self.assertEqual(s["creative"]["media_format"],d[2]["media_format"])
        self.assertEqual(sum(x["asset_role"]=="cover" for x in s["links"]),1)
    def test_two_images(self): self.check_counts(2,0)
    def test_three_images(self): self.check_counts(3,0)
    def test_four_images(self): self.check_counts(4,0)
    def test_two_videos(self): self.check_counts(0,2)
    def test_three_videos(self): self.check_counts(0,3)
    def test_mixed(self): self.check_counts(2,2)
    def test_same_thumbnail_preserves_distinct_video_links(self):
        d=fixture(0,2)
        d[-1][1]["asset"]=d[-1][0]["asset"]
        s,b=self.build(d)
        self.assertEqual(len(b),1)
        self.assertEqual(len(s["links"]),3)
        self.assertEqual({l["placement_metadata"]["video_id"] for l in s["links"] if l["asset_role"]=="video_thumbnail"},{"101","102"})
    def test_missing_variant_rejected(self):
        d=fixture(0,3)
        d[-1].pop()
        with self.assertRaises(ValueError): self.build(d)
    def test_wrong_image_identity_rejected(self):
        d=fixture(2,0)
        d[-1][0]["asset"].meta_hash="f"*32
        with self.assertRaises(ValueError): self.build(d)
    def test_format_mismatch_rejected(self):
        d=fixture(0,2)
        d[2]["media_format"]="IMAGE"
        with self.assertRaises(ValueError): self.build(d)
    def test_empty_feed_rejected(self):
        with self.assertRaises(ValueError): expected_variants({"asset_feed_spec":{}})
    def test_video_requests_by_id(self):
        d=fixture(0,3)
        api=Mock()
        api._get.side_effect=lambda path,params: {"data":[{"uri":path,"width":1080,"height":1920}]}
        p=Mock()
        p._try_download.side_effect=lambda url,source: next(v["asset"] for v in d[-1] if "/"+v["source_id"]+"/thumbnails"==url)
        rows=recover_variants(api,p,d[1],ACCOUNT)
        self.assertEqual(len(rows),3)
        self.assertEqual([c.args[0] for c in api._get.call_args_list],["/101/thumbnails","/102/thumbnails","/103/thumbnails"])
    def test_missing_thumbnail_rejected(self):
        d=fixture(0,2)
        api=Mock()
        api._get.return_value={"data":[]}
        with self.assertRaises(RuntimeError): recover_variants(api,Mock(),d[1],ACCOUNT)

    def test_cdn_fallback_last_candidate(self):
        d=fixture(0,1)
        api=Mock()
        candidates=[{"uri":"candidate"+str(i),"width":1080,"height":1920} for i in range(35)]
        api._get.return_value={"data":candidates}
        p=Mock()
        p._try_download.side_effect=lambda url,source: d[-1][0]["asset"] if url=="candidate34" else None
        result=recover_variants(api,p,d[1],ACCOUNT)
        self.assertEqual(len(result),1)
        self.assertEqual([call.args[0] for call in p._try_download.call_args_list],["candidate0","candidate1","candidate2","candidate34"])

    def test_thumbnail_fallback_is_bounded_and_unique(self):
        candidates=[{"uri":"candidate"+str(i),"width":1080,"height":1920} for i in range(100)]
        candidates.insert(1,candidates[0])
        items=thumbnail_candidates(candidates)
        urls=[x["uri"] for x in items]
        self.assertEqual(len(urls),8)
        self.assertEqual(len(set(urls)),8)
        self.assertIn("candidate99",urls)
        self.assertEqual(thumbnail_candidates([]),[])

    def test_all_cdn_candidates_fail_closed(self):
        d=fixture(0,1)
        api=Mock()
        api._get.return_value={"data":[{"uri":"candidate"+str(i),"width":1080,"height":1920} for i in range(35)]}
        p=Mock()
        p._try_download.return_value=None
        with self.assertRaises(RuntimeError): recover_variants(api,p,d[1],ACCOUNT)
        self.assertEqual(p._try_download.call_count,8)

if __name__=="__main__": unittest.main()
