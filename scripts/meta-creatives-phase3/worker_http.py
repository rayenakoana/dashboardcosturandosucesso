#!/usr/bin/env python3
"""Proposed private worker endpoint; not deployed. No shell interpolation."""
import hmac
import json
import os
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from collector import dates

class Handler(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(15)
        super().setup()
    def log_message(self,*args):
        pass
    def send_json(self,status,data):
        body=json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type","application/json")
        self.send_header("Content-Length",str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def do_POST(self):
        token=os.environ.get("CS_META_WORKER_AUTH","")
        if self.path!="/run" or not token or not hmac.compare_digest(
            self.headers.get("Authorization",""),"Bearer "+token):
            self.send_json(403,{"error":"forbidden"})
            return
        if os.environ.get("CS_META_ENABLE_WRITES")!="yes":
            self.send_json(503,{"error":"write_gate_closed"})
            return
        try:
            length=int(self.headers.get("Content-Length","0"))
            if not 0<length<=4096:
                raise ValueError()
            payload=json.loads(self.rfile.read(length))
            since,until=dates(payload["since"],payload["until"])
            limit=payload.get("limit",3)
            refresh=payload.get("refresh",False)
            if type(limit) is not int or not 1<=limit<=5 or type(refresh) is not bool:
                raise ValueError()
        except (ValueError,KeyError,TypeError):
            self.send_json(400,{"error":"invalid_request"})
            return
        cmd=[sys.executable,str(Path(__file__).with_name("collector.py")),
             "--since",since,"--until",until,"--limit",str(limit),"--apply"]
        if refresh:
            cmd.append("--refresh")
        try:
            result=subprocess.run(cmd,capture_output=True,text=True,timeout=240,check=False)
            data=json.loads(result.stdout)
            self.send_json(200 if result.returncode==0 else 503,data)
        except (subprocess.TimeoutExpired,ValueError,OSError):
            self.send_json(503,{"error":"worker_failed_or_timed_out"})

if __name__=="__main__":
    if not os.environ.get("CS_META_WORKER_AUTH") or os.environ.get("CS_META_ENABLE_WRITES")!="yes":
        sys.exit("worker gate closed")
    # Bind ONLY inside an isolated private container network; never expose this port publicly.
    HTTPServer(("0.0.0.0",8080),Handler).serve_forever()
