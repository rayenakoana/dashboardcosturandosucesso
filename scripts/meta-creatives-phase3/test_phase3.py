import io
import os
import unittest
from unittest.mock import patch
from PIL import Image
import collector as c

class Safety(unittest.TestCase):
    def test_window(self):
        self.assertEqual(c.dates("2026-06-17","2026-11-26"),("2026-06-17","2026-11-26"))
        for a,b in [("2026-11-26","2026-06-17"),("2026-02-30","2026-03-01")]:
            with self.assertRaises(ValueError): c.dates(a,b)
    def test_media_blocked(self):
        for url in ["http://scontent.fbcdn.net/a","https://fbcdn.net.evil.com/x",
                    "https://127.0.0.1/x","https://user@fbcdn.net/a","https://fbcdn.net:80/x",
                    "https://fbcdn.net/a?access_token=secret"]:
            with self.assertRaises(ValueError): c.media_target(url)
    def test_public_target(self):
        self.assertEqual(c.media_target("https://scontent.fbcdn.net/x?a=1"),
                         ("scontent.fbcdn.net","/x?a=1"))
    def test_dns_private_before_connect(self):
        with patch.object(c.socket,"getaddrinfo",return_value=[(2,1,6,"",("127.0.0.1",443))]), \
             patch.object(c.socket,"create_connection") as connect:
            with self.assertRaises(ValueError): c.PinnedMedia("fbcdn.net").connect()
            connect.assert_not_called()
    def test_image_integrity_and_mime(self):
        f=io.BytesIO()
        Image.new("RGB",(1080,1920)).save(f,format="PNG")
        info=c.inspect_image(f.getvalue(),"image/png")
        self.assertEqual((info["width"],info["height"]),(1080,1920))
        with self.assertRaises(ValueError): c.inspect_image(f.getvalue(),"image/jpeg")
        with self.assertRaises(Exception): c.inspect_image(f.getvalue()[:40],"image/png")
    def test_encoded_token_blocked(self):
        with self.assertRaises(ValueError):
            c.media_target("https://fbcdn.net/a?x=%54OKEN","TOKEN")
    def test_metric_window_mismatch(self):
        with self.assertRaises(ValueError):
            c.validate_metric_window({"date_start":"2026-06-18"},"2026-06-17","2026-11-26")
    def test_budget(self):
        b=c.Budget(max_calls=1)
        b.take()
        with self.assertRaises(c.BudgetExceeded): b.take()
    def test_cursor(self):
        self.assertIsNone(c.cursor_from({"paging":{"cursors":{"after":"abc"}}}))
        with self.assertRaises(ValueError): c.cursor_from({"paging":{"next":"https://example.com"}})
    def test_redaction(self):
        self.assertEqual(c.redact({"body":"abc https://example.com/?secret=123 TOKEN",
                                   "access_token":"TOKEN"},("TOKEN",)),
                         {"body":"abc [url] [redacted]"})
    def test_configuration_separate(self):
        creative={"asset_feed_spec":{"ad_formats":["SINGLE_IMAGE","SINGLE_VIDEO"],
                                     "images":[{"hash":"abcd"}],"bodies":[{},{}]}}
        fmt,_,_,config=c.format_metadata(creative)
        self.assertEqual(fmt,"IMAGE")
        self.assertTrue(config["multiple_configured_formats"])

if __name__=="__main__":
    unittest.main()
