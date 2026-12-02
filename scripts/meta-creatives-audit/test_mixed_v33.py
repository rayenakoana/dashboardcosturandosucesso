"""Testes V33.1 offline: contrato de snapshot, nao acessam Meta ou Supabase."""
import unittest
from unittest.mock import Mock
from audit_mixed_v33 import expected_variants, recover_variants, build_mixed_snapshot, ACCOUNT, AD_ID, CREATIVE_ID
from collect_meta_creatives import ImageResult, ImageRecoveryPipeline

SINCE, UNTIL = "2026-06-17", "2026-12-01"
H1, H2 = "a"*32, "b"*32
def fixture():
    creative={"id":CREATIVE_ID,"asset_feed_spec":{
        "images":[{"hash":H1,"adlabels":[{"name":"square"}]},{"hash":H2,"adlabels":[{"name":"vertical"}]}],
        "videos":[{"video_id":"101","adlabels":[{"name":"video1"}]},{"video_id":"102","adlabels":[{"name":"video2"}]}],
        "ad_formats":["AUTOMATIC_FORMAT"]}}
    ad={"id":AD_ID,"name":"Piloto","campaign":{},"adset":{}}
    analysis={"media_format":"MIXED","format_evidence":["images and videos"]}
    insights={"_raw_groups":{"direct":{"date_start":SINCE,"date_stop":UNTIL,"impressions":"10"}}}
    variants=expected_variants(creative)
    # Bytes simulados para testar identidade, nao para validar decodificacao de imagens.
    assets=[ImageResult(b"a","image/jpeg",1080,1080,"adimages","",meta_hash=H1),
            ImageResult(b"b","image/jpeg",1080,1920,"adimages","",meta_hash=H2),
            ImageResult(b"a","image/jpeg",1080,1080,"thumbnail_url",""),
            ImageResult(b"c","image/jpeg",1080,1920,"thumbnail_url","")]
    for v,a in zip(variants,assets): v["asset"]=a
    return ad,creative,analysis,insights,variants

class MixedContract(unittest.TestCase):
    def build(self, fixture_data=None):
        return build_mixed_snapshot(ACCOUNT,*(fixture_data or fixture()),SINCE,UNTIL)
    def test_dedup_preserves_all_variants(self):
        s,b=self.build()
        self.assertEqual(len(s["assets"]),3)
        self.assertEqual(len(b),3)
        self.assertEqual(len(s["links"]),5)
        by={(x["asset_role"],x["position"]):x for x in s["links"]}
        self.assertEqual(by["image",0]["content_hash_sha256"],by["video_thumbnail",0]["content_hash_sha256"])
        self.assertEqual(by["video_thumbnail",0]["placement_metadata"]["video_id"],"101")
        self.assertEqual(by["video_thumbnail",1]["placement_metadata"]["video_id"],"102")
        self.assertEqual(by["cover",0]["content_hash_sha256"],by["image",1]["content_hash_sha256"])
        self.assertEqual(s["creative"]["media_format"],"MIXED")
        self.assertEqual(s["metrics"]["source_meta"]["period_scope"],"ad")
        self.assertEqual(s["metrics"]["source_meta"]["variant_mapping"],"configured_not_delivery")
    def test_incomplete_variants_rejected(self):
        d=fixture()
        d[-1].pop()
        with self.assertRaises(ValueError): self.build(d)
    def test_wrong_period_rejected(self):
        d=fixture()
        d[3]["_raw_groups"]["direct"]["date_stop"]="2026-11-26"
        with self.assertRaises(ValueError): self.build(d)
    def test_wrong_hash_rejected(self):
        d=fixture()
        d[-1][0]["asset"].meta_hash=H2
        with self.assertRaises(ValueError): self.build(d)
    def test_wrong_labels_rejected(self):
        d=fixture()
        d[-1][1]["labels"]=["wrong"]
        with self.assertRaises(ValueError): self.build(d)
    def test_low_resolution_rejected(self):
        d=fixture()
        d[-1][2]["asset"].width=64
        with self.assertRaises(ValueError): self.build(d)
    def test_nonmixed_rejected(self):
        d=fixture()
        d[2]["media_format"]="IMAGE"
        with self.assertRaises(ValueError): self.build(d)
    def test_missing_video_thumbnail_rejected(self):
        d=fixture()
        api=Mock()
        api._get.return_value={"data":[]}
        p=Mock()
        p._try_adimages.side_effect=lambda account, hashes: [v["asset"] for v in d[-1] if v["role"]=="image" and v["source_id"] in hashes]
        p._select_best.side_effect=ImageRecoveryPipeline._select_best
        with self.assertRaises(RuntimeError): recover_variants(api,p,d[1],ACCOUNT)

if __name__=="__main__": unittest.main()
