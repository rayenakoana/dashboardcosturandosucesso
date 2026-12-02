"""Testes offline V33.2: nenhum acesso a Meta ou Supabase."""
import os
import unittest
from unittest.mock import Mock, patch
from persist_mixed_v33 import (
    EXPECTED, IDENTITY, ACCOUNT, BUCKET, CREATIVE_ID, V33Client,
    check_configuration, check_stable_links, check_asset_metadata, restore_variants, digest
)

def fixture():
    creative={"id":CREATIVE_ID,"asset_feed_spec":{"ad_formats":["AUTOMATIC_FORMAT"],"images":[],"videos":[]}}
    links=[]
    assets={}
    for i,(role,pos,source,labels) in enumerate(EXPECTED):
        field="hash" if role=="image" else "video_id"
        group="images" if role=="image" else "videos"
        creative["asset_feed_spec"][group].append({field:source,"adlabels":[{"name":x} for x in labels]})
        data=bytes([i+1])
        h=digest(data)
        assets[h]=({"ad_account_id":ACCOUNT,"content_hash_sha256":h,"storage_bucket":BUCKET,
            "storage_path":ACCOUNT[4:]+"/"+h+".jpg","width":1080,"height":1920 if pos else 1080,
            "mime_type":"image/jpeg","file_size_bytes":len(data)},data)
        links.append({**IDENTITY,"asset_role":role,"position":pos,"content_hash_sha256":h,
            "meta_hash":source if role=="image" else None,
            "source_field":"adimages" if role=="image" else "thumbnail_url",
            "placement_metadata":{"mapping_scope":"configured_variant","source_position":pos,"adlabels":labels,
            ("image_hash" if role=="image" else "video_id"):source}})
    links.append({**links[1],"asset_role":"cover","position":0})
    return creative,links,assets

class PersistenceContract(unittest.TestCase):
    def test_exact_config(self):
        c,_,_=fixture()
        self.assertEqual(len(check_configuration(c)),4)
    def test_changed_config_rejected(self):
        c,_,_=fixture()
        c["asset_feed_spec"]["videos"][0]["video_id"]="123"
        with self.assertRaises(ValueError): check_configuration(c)
    def test_existing_variants_restored_without_meta_download(self):
        c,l,a=fixture()
        client=Mock()
        client.read_asset.side_effect=lambda h:a[h]
        rows=restore_variants(client,c,l)
        self.assertEqual(client.read_asset.call_count,4)
        for row,link in zip(rows,l):
            self.assertEqual(digest(row["asset"].data),link["content_hash_sha256"])
            self.assertEqual(row["asset"].source_field,link["source_field"])
    def test_changed_video_identity_rejected(self):
        c,l,a=fixture()
        l[2]["placement_metadata"]["video_id"]="123"
        client=Mock()
        client.read_asset.side_effect=lambda h:a[h]
        with self.assertRaises(ValueError): restore_variants(client,c,l)
    def test_link_stability(self):
        _,l,_=fixture()
        check_stable_links(l,list(reversed(l)))
        new=[dict(x) for x in l]
        new[2]["content_hash_sha256"]="0"*64
        with self.assertRaises(ValueError): check_stable_links(l,new)
    def test_invalid_storage_path_rejected(self):
        _,_,a=fixture()
        asset,data=next(iter(a.values()))
        check_asset_metadata(asset)
        asset["storage_path"]="other/file.jpg"
        with self.assertRaises(ValueError): check_asset_metadata(asset)
    def test_write_kill_switch(self):
        fake=Mock()
        with patch.dict(os.environ,{"CS_META_V33_WRITE":""}):
            with self.assertRaises(RuntimeError): V33Client.persist_v33(fake,{}, {}, None)
        fake.check_bucket.assert_not_called()
    def test_verified_storage_bytes(self):
        _,_,a=fixture()
        sha,(asset,data)=next(iter(a.items()))
        fake=Mock()
        fake.rows.return_value=[asset]
        response=Mock()
        response.status_code=200
        response.iter_content.return_value=[data]
        fake.request.return_value.__enter__=Mock(return_value=response)
        fake.request.return_value.__exit__=Mock(return_value=False)
        self.assertEqual(V33Client.read_asset(fake,sha),(asset,data))
        response.iter_content.return_value=[b"x"]
        with self.assertRaises(RuntimeError): V33Client.read_asset(fake,sha)
    def test_v33_rpc_only(self):
        _,links,a=fixture()
        snapshot={"assets":[v[0] for v in a.values()],"links":links}
        binaries={k:v[1] for k,v in a.items()}
        fake=Mock()
        fake.upload.return_value="reused"
        response=Mock()
        response.status_code=200
        response.json.return_value={"status":"ok","ad_id":IDENTITY["ad_id"],"creative_id":CREATIVE_ID,"assets":4}
        fake.request.return_value.__enter__=Mock(return_value=response)
        fake.request.return_value.__exit__=Mock(return_value=False)
        with patch.dict(os.environ,{"CS_META_V33_WRITE":"AUTHORIZED"}):
            result=V33Client.persist_v33(fake,snapshot,binaries,links)
        self.assertEqual(result["reused"],4)
        self.assertEqual(result["uploaded"],0)
        self.assertEqual(fake.request.call_args.args[:2],("POST","/rest/v1/rpc/persist_meta_ads_snapshot_v33"))

if __name__=="__main__": unittest.main()
