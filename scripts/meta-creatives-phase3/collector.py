#!/usr/bin/env python3
"""Phase 3 review candidate. No writes unless explicitly enabled AND --apply."""
import argparse
import hashlib
import http.client
import ipaddress
import io
import json
import os
import re
import socket
import ssl
import sys
import time
from datetime import date, datetime, timezone, timedelta
from pathlib import Path
from urllib.parse import urlencode, urlsplit, urljoin, quote, parse_qs, unquote
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "meta-creatives-audit"))
from audit_meta_creatives import classify_creative, _cat

MAX_BYTES = 20 * 1024 * 1024
MAX_PIXELS = 25_000_000
Image.MAX_IMAGE_PIXELS = MAX_PIXELS
MIMES = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp", "image/gif": "gif"}
CDNS = ("fbcdn.net", "cdninstagram.com", "fbsbx.com")
CTX = ssl.create_default_context()
GRAPH = "graph.facebook.com"
SUPABASE = "syecwttpsvrmhdvinjmt.supabase.co"
BUCKET = "meta-ads-covers"
API = "v25.0"
EXTRA = ["inline_link_clicks", "inline_link_click_ctr", "outbound_clicks",
         "outbound_clicks_ctr", "cost_per_inline_link_click", "reach", "frequency",
         "video_play_actions", "video_p25_watched_actions", "video_p50_watched_actions",
         "video_p75_watched_actions", "video_p95_watched_actions", "video_p100_watched_actions",
         "video_avg_time_watched_actions", "video_thruplay_watched_actions",
         "actions", "cost_per_action_type", "action_values"]
BREAKDOWNS = ("age,gender", "impression_device", "publisher_platform",
              "publisher_platform,platform_position")

class BudgetExceeded(Exception):
    pass

class RemoteError(Exception):
    def __init__(self, status, code=None):
        self.status, self.code = status, code
        super().__init__("remote_" + str(status) + "_" + str(code or "none"))

    @property
    def temporary(self):
        return self.status in (408, 429, 500, 502, 503, 504) or self.code in (1, 2, 4, 17, 32, 613)

class Budget:
    def __init__(self, max_calls=120, seconds=215):
        self.max_calls = max_calls
        self.calls = 0
        self.end = time.monotonic() + seconds

    def check(self):
        if self.calls >= self.max_calls or time.monotonic() >= self.end:
            raise BudgetExceeded("budget")

    def take(self):
        self.check()
        self.calls += 1
        return max(0.1, min(15, self.end - time.monotonic()))

def now():
    return datetime.now(timezone.utc).isoformat()

def dates(since, until):
    a, b = date.fromisoformat(since), date.fromisoformat(until)
    if str(a) != since or str(b) != until or a > b or b > date.today() or (b-a).days > 366:
        raise ValueError("invalid_window")
    return since, until

def numeric_id(value):
    value = str(value or "")
    if not re.fullmatch(r"[0-9]{1,30}", value):
        raise ValueError("invalid_id")
    return value

def redact(value, secrets=()):
    if isinstance(value, str):
        for secret in secrets:
            if secret:
                value = value.replace(secret, "[redacted]")
        return re.sub(r"https?://[^\s<>\"']+", "[url]", value, flags=re.I)
    if isinstance(value, list):
        return [redact(v, secrets) for v in value]
    if isinstance(value, dict):
        return {k: redact(v, secrets) for k,v in value.items()
                if k.lower() not in ("access_token", "authorization", "url", "link")}
    return value

def media_target(url, token=""):
    p = urlsplit(url)
    host = (p.hostname or "").lower()
    if (p.scheme != "https" or not host or p.username or p.password or
        p.port not in (None, 443) or p.fragment or
        not (host in ("facebook.com", "www.facebook.com") or
             any(host == d or host.endswith("." + d) for d in CDNS))):
        raise ValueError("blocked_media_target")
    if (token and token in unquote(url)) or any(k.lower() in ("access_token", "authorization")
                                        for k in parse_qs(p.query, keep_blank_values=True)):
        raise ValueError("blocked_media_credential")
    return host, (p.path or "/") + (("?" + p.query) if p.query else "")

class PinnedMedia(http.client.HTTPSConnection):
    """Resolve once, reject every non-public result, connect to validated IP with host SNI."""
    def connect(self):
        ips = list(dict.fromkeys(i[4][0] for i in socket.getaddrinfo(
            self.host, 443, type=socket.SOCK_STREAM)))
        if not ips:
            raise ValueError("empty_dns")
        for value in ips:
            addr = ipaddress.ip_address(value)
            if not addr.is_global or addr.is_multicast or addr.is_reserved or addr.is_unspecified or getattr(addr, 'is_site_local', False):
                raise ValueError("non_public_ip")
        ips.sort(key=lambda ip: ":" in ip)
        for ip in ips[:2]:
            raw = None
            try:
                raw = socket.create_connection((ip, 443), timeout=self.timeout)
                self.sock = CTX.wrap_socket(raw, server_hostname=self.host)
                return
            except OSError:
                if raw:
                    raw.close()
        raise ConnectionError("media_connection_failed")

def inspect_image(data, mime):
    if not data or len(data) > MAX_BYTES or mime not in MIMES:
        raise ValueError("invalid_mime_or_size")
    with Image.open(io.BytesIO(data)) as img:
        w, h = img.size
        if w > 10000 or h > 10000 or w*h > MAX_PIXELS or Image.MIME.get(img.format) != mime:
            raise ValueError("invalid_image_dimensions_or_mime")
        if getattr(img, "n_frames", 1) != 1:
            raise ValueError("animated_preview_not_supported")
        img.verify()
    with Image.open(io.BytesIO(data)) as img:
        img.load()
    return dict(width=w, height=h, mime=mime, byte_size=len(data),
                content_sha256=hashlib.sha256(data).hexdigest())

def download(url, budget, token):
    for hop in range(4):
        host, path = media_target(url, token)
        conn = PinnedMedia(host, timeout=budget.take(), context=CTX)
        try:
            conn.request("GET", path, headers={"Accept": "image/*"})
            response = conn.getresponse()
            if response.status in (301,302,303,307,308):
                location = response.getheader("Location")
                if not location or hop == 3:
                    raise ValueError("redirect_limit")
                url = urljoin(url, location)
                continue
            if response.status != 200:
                raise RemoteError(response.status)
            mime = response.getheader("Content-Type", "").split(";")[0].strip().lower()
            chunks, size = [], 0
            while True:
                if time.monotonic() >= budget.end:
                    raise BudgetExceeded("download_deadline")
                block = response.read(65536)
                if not block:
                    break
                size += len(block)
                if size > MAX_BYTES:
                    raise ValueError("media_too_large")
                chunks.append(block)
            data = b"".join(chunks)
            return data, inspect_image(data, mime)
        finally:
            conn.close()
    raise ValueError("redirect_limit")

class Transport:
    def __init__(self, budget, meta_token, service_key):
        self.budget, self.meta_token, self.service_key = budget, meta_token, service_key
        self.api_versions = set()

    def request(self, host, method, path, headers, body=None, max_bytes=8*1024*1024):
        # No proxy, no redirects; credentials only to fixed TLS hosts.
        if host not in (GRAPH, SUPABASE) or not path.startswith("/") or path.startswith("//"):
            raise ValueError("blocked_api_target")
        conn = http.client.HTTPSConnection(host, timeout=self.budget.take(), context=CTX)
        try:
            conn.request(method, path, body=body, headers=headers)
            res = conn.getresponse()
            raw = res.read(max_bytes+1)
            if len(raw) > max_bytes:
                raise ValueError("api_response_too_large")
            if host == GRAPH:
                version = res.getheader("facebook-api-version")
                if version:
                    self.api_versions.add(version)
            if not 200 <= res.status < 300:
                code = None
                try:
                    code = json.loads(raw).get("error", {}).get("code")
                except (ValueError, AttributeError, TypeError):
                    pass
                raise RemoteError(res.status, code)
            return json.loads(raw) if raw else None
        finally:
            conn.close()

    def graph(self, path, params):
        if not re.fullmatch(r"(act_)?[0-9]+(?:/(?:insights|adimages))?", path):
            raise ValueError("invalid_graph_path")
        for attempt in range(2):
            try:
                return self.request(GRAPH, "GET", "/" + API + "/" + path + "?" + urlencode(params),
                                    {"Authorization": "Bearer " + self.meta_token, "Accept": "application/json"})
            except RemoteError as exc:
                if not exc.temporary or attempt:
                    raise
            except (OSError, http.client.HTTPException):
                if attempt:
                    raise
            self.budget.check()
            time.sleep(1)
        raise RuntimeError("unreachable")

    def db(self, method, endpoint, params=None, data=None, prefer=None):
        headers = {"apikey": self.service_key, "Authorization": "Bearer " + self.service_key,
                   "Accept-Profile": "wpp", "Content-Profile": "wpp", "Content-Type": "application/json"}
        if prefer:
            headers["Prefer"] = prefer
        path = "/rest/v1/" + endpoint + ("?" + urlencode(params) if params else "")
        return self.request(SUPABASE, method, path, headers,
                            json.dumps(data).encode() if data is not None else None)

    def rpc(self, name, data):
        return self.db("POST", "rpc/meta_creative_" + name, data=data)

    def upsert(self, table, row, keys, ignore=False):
        pref = "resolution=ignore-duplicates" if ignore else "resolution=merge-duplicates"
        return self.db("POST", "meta_creative_" + table, {"on_conflict": keys}, row,
                       pref + ",return=minimal")

    def store(self, account, data, info):
        sha = info["content_sha256"]
        path = account + "/" + sha[:2] + "/" + sha + "." + MIMES[info["mime"]]
        self.request(SUPABASE, "POST", "/storage/v1/object/" + BUCKET + "/" + quote(path, safe="/"),
                     {"apikey": self.service_key, "Authorization": "Bearer " + self.service_key,
                      "Content-Type": info["mime"], "x-upsert": "true"}, data)
        self.upsert("objects", {"ad_account_id": account, "object_path": path, **info},
                    "ad_account_id,content_sha256", ignore=True)
        return sha

def period_params(since, until):
    return {"time_range": json.dumps({"since": since, "until": until}), "level": "ad"}

def cursor_from(response):
    paging = response.get("paging") or {}
    cursor = (paging.get("cursors") or {}).get("after")
    if paging.get("next") and not cursor:
        raise ValueError("pagination_cursor_missing")
    return cursor if paging.get("next") else None

def pages(api, endpoint, params, max_pages):
    after, seen, rows = None, set(), []
    for _ in range(max_pages):
        result = api.graph(endpoint, {**params, **({"after": after} if after else {})})
        rows.extend(result.get("data", []))
        after = cursor_from(result)
        if not after:
            return rows, False
        if after in seen:
            raise ValueError("pagination_cycle")
        seen.add(after)
    return rows, True

def discovery(api, account, since, until, refresh):
    scope = {"ad_account_id": "eq."+account, "date_start": "eq."+since, "date_stop": "eq."+until}
    rpc = {"p_account": account, "p_since": since, "p_until": until}
    api.rpc("seed", rpc)
    api.rpc("expire", rpc)
    if refresh:
        api.rpc("refresh", rpc)
    rows = api.db("GET", "meta_creative_discovery", scope) or []
    state = rows[0] if rows else {}
    after = state.get("cursor_after")
    if state.get("completed"):
        last = datetime.fromisoformat(state["updated_at"].replace("Z", "+00:00"))
        if not refresh or datetime.now(timezone.utc)-last < timedelta(hours=12):
            return True
        after = None
    seen = set()
    for _ in range(2):
        data = api.graph(account+"/insights", {**period_params(since,until),
                         "fields":"ad_id,impressions,spend","limit":50,
                         **({"after":after} if after else {})})
        ids = [numeric_id(x["ad_id"]) for x in data.get("data", [])
               if x.get("ad_id") and (float(x.get("impressions") or 0)>0 or float(x.get("spend") or 0)>0)]
        if ids:
            api.rpc("enqueue", {**rpc,"p_ids":ids})
        nxt = cursor_from(data)
        if nxt and (nxt == after or nxt in seen):
            raise ValueError("pagination_cycle")
        api.upsert("discovery", {"ad_account_id":account,"date_start":since,"date_stop":until,
                   "cursor_after":nxt,"completed":nxt is None,"updated_at":now()},
                   "ad_account_id,date_start,date_stop")
        if not nxt:
            return True
        seen.add(nxt)
        after=nxt
    return False

def format_metadata(creative):
    fmt, evidence = classify_creative(creative)
    asset = creative.get("asset_feed_spec") or {}
    formats = asset.get("ad_formats") or []
    # Separate flexible/automatic configuration from media type.
    if fmt == "FLEXIBLE":
        copy = {**creative, "asset_feed_spec": {**asset, "ad_formats": []}}
        fmt, extra = classify_creative(copy)
        evidence += extra
    config = {"automatic_format": "AUTOMATIC_FORMAT" in formats,
              "multiple_configured_formats": len(set(formats))>1,
              "placement_customization": bool(asset.get("asset_customization_rules")),
              "placement_rules": asset.get("asset_customization_rules") or [],
              "text_variations": len(asset.get("bodies") or []),
              "image_assets": len(asset.get("images") or []),
              "video_assets": len(asset.get("videos") or [])}
    return fmt, evidence, formats, config

def fetch_creative(api, ad_id):
    base_fields="id,name,effective_status,campaign_id,adset_id"
    try:
        base=api.graph(ad_id,{"fields":base_fields+",creative{id}"})
    except RemoteError as exc:
        if exc.status!=400 or exc.code!=100 or exc.temporary:
            raise
        base=api.graph(ad_id,{"fields":base_fields})
    cr_id = (base.get("creative") or {}).get("id")
    if not cr_id:
        fallback = api.graph(ad_id, {"fields":"adcreatives{id}"})
        matches = (fallback.get("adcreatives") or {}).get("data") or []
        if len(matches) != 1:
            raise ValueError("creative_missing_or_ambiguous")
        cr_id = matches[0]["id"]
    cr_id = numeric_id(cr_id)
    fields = ("id,name,object_type,title,body,image_url,thumbnail_url,image_hash,video_id,"
              "call_to_action_type,object_story_spec,asset_feed_spec,effective_object_story_id")
    params={"thumbnail_width":1080,"thumbnail_height":1080}
    try:
        creative=api.graph(cr_id,{"fields":fields,**params})
    except RemoteError as exc:
        if exc.status!=400 or exc.code!=100 or exc.temporary:
            raise
        creative,missing={},[]
        for field in fields.split(","):
            try:
                partial=api.graph(cr_id,{"fields":field,**(params if field=="thumbnail_url" else {})})
                if field in partial:
                    creative[field]=partial[field]
            except RemoteError as inner:
                if inner.status!=400 or inner.code!=100 or inner.temporary:
                    raise
                missing.append(field)
        creative["_unsupported_fields"]=missing
    return base, cr_id, creative

def sources(api, account, creative):
    asset = creative.get("asset_feed_spec") or {}
    story = creative.get("object_story_spec") or {}
    images = list(asset.get("images") or [])
    if creative.get("image_hash"):
        images.append({"hash":creative["image_hash"]})
    for child in (story.get("link_data") or {}).get("child_attachments") or []:
        if child.get("image_hash"):
            images.append({"hash":child["image_hash"]})
    by_hash = {}
    for item in images:
        h = item.get("hash") or item.get("image_hash")
        if isinstance(h,str) and re.fullmatch(r"[a-fA-F0-9]{16,128}",h):
            entry=by_hash.setdefault(h,[])
            for label in item.get("adlabels") or []:
                if label not in entry:
                    entry.append(label)
    candidates=[]
    errors=[]
    hashes=list(by_hash)
    if len(hashes)>20:
        errors.append("asset_hash_limit")
    if hashes:
        try:
            library,truncated=pages(api, account+"/adimages", {"hashes":json.dumps(hashes[:20]),
                        "fields":"hash,url,width,height,original_width,original_height","limit":50},2)
            if truncated:
                errors.append("asset_library_truncated")
            returned=set()
            for item in library:
                h=item.get("hash")
                if h in by_hash and item.get("url"):
                    returned.add(h)
                    candidates.append(("hash:"+h,"IMAGE","adimages",item["url"],h,by_hash[h]))
            if set(hashes[:20])-returned:
                errors.append("asset_library_missing_hash")
        except BudgetExceeded:
            raise
        except (RemoteError,OSError,http.client.HTTPException,ValueError) as exc:
            errors.append("asset_library_"+type(exc).__name__)
    for field in ("image_url","thumbnail_url"):
        if creative.get(field):
            candidates.append((field,"PREVIEW",field,creative[field],None,[]))
    videos=[]
    if creative.get("video_id"):
        videos.append({"video_id":creative["video_id"]})
    if (story.get("video_data") or {}).get("video_id"):
        videos.append(story["video_data"])
    videos += asset.get("videos") or []
    for child in (story.get("link_data") or {}).get("child_attachments") or []:
        if child.get("video_id"):
            videos.append(child)
    return candidates,videos,errors

def validate_metric_window(row,since,until):
    if (row.get("date_start") not in (None,since) or
        row.get("date_stop") not in (None,until)):
        raise ValueError("insights_window_mismatch")

def metric_group(api, ad, fields, since, until):
    values, errors = {}, {}
    params = period_params(since,until)
    try:
        data = api.graph(ad+"/insights",{**params,"fields":",".join(fields)})
        rows = data.get("data",[])
        if len(rows)>1 or cursor_from(data):
            raise ValueError("unexpected_insights_grain")
        values = rows[0] if rows else {}
        validate_metric_window(values,since,until)
        return values,errors
    except RemoteError as exc:
        if exc.temporary:
            raise
        if exc.status != 400 or exc.code != 100:
            raise
    for field in fields:
        try:
            data = api.graph(ad+"/insights",{**params,"fields":field})
            rows=data.get("data",[])
            if len(rows)>1 or cursor_from(data):
                raise ValueError("unexpected_insights_grain")
            if rows:
                validate_metric_window(rows[0],since,until)
                if field in rows[0]:
                    values[field]=rows[0][field]
        except RemoteError as exc:
            if exc.status==400 and exc.code==100 and not exc.temporary:
                errors[field]="incompatible"
            else:
                raise
    return values,errors

def metric_payload(api, ad, since, until):
    direct, errors = metric_group(api,ad,EXTRA[:7],since,until)
    video, more = metric_group(api,ad,EXTRA[7:],since,until)
    raw={**direct,**video}
    errors.update(more)
    metrics={}
    for field in EXTRA:
        if field in ("actions","cost_per_action_type","action_values"):
            continue
        value=raw.get(field)
        metrics[field] = ({"status":errors[field],"value":None} if field in errors else
                          {"status":"available_with_value","value":value} if isinstance(value,list) and value else
                          {"status":"no_data","value":None} if isinstance(value,list) else _cat(value))
    for key in ("cost_per_action_type","action_values"):
        metrics[key]={"status":errors.get(key,"available_with_value" if raw.get(key) else "no_data"),
                      "value":raw.get(key)}
    actions=raw.get("actions") or []
    metrics["actions_status"]={"status":errors.get("actions","available_with_value" if actions else "no_data"),"value":None}
    video_views=[a for a in actions if a.get("action_type")=="video_view"]
    metrics["video_view_reported"]={"status":"available_with_value" if video_views else errors.get("actions","no_data"),
                                   "value":video_views or None}
    breakdowns={}
    for bd in BREAKDOWNS:
        for fields in ("impressions,reach,spend,inline_link_clicks","impressions,reach"):
            try:
                rows,partial=pages(api,ad+"/insights",{**period_params(since,until),
                     "fields":fields,"breakdowns":bd,"limit":100},2)
                for row in rows:
                    validate_metric_window(row,since,until)
                breakdowns[bd]={"status":"partial" if partial else ("available_with_value" if rows else "no_data"),
                                "data":rows,"fields":fields}
                break
            except RemoteError as exc:
                if exc.status==400 and exc.code==100 and not exc.temporary:
                    breakdowns[bd]={"status":"incompatible","data":[]}
                    continue
                raise
    return metrics,actions,breakdowns

def process(api, account, job, since, until):
    ad=numeric_id(job["ad_id"])
    base,cid,creative=fetch_creative(api,ad)
    stamp=now()
    fmt,evidence,formats,config=format_metadata(creative)
    safe=lambda x:redact(x,(api.meta_token,api.service_key))
    key={"ad_account_id":account,"creative_id":cid}
    api.upsert("catalog",{**key,"media_format":fmt,"format_evidence":safe(evidence),
        "configured_formats":safe(formats),"format_config":safe(config),
        "metadata":safe({k:creative.get(k) for k in ("name","object_type","title","body",
                          "call_to_action_type","effective_object_story_id")}),"observed_at":stamp},
        "ad_account_id,creative_id")
    scope={"ad_account_id":"eq."+account,"ad_id":"eq."+ad,"creative_id":"eq."+cid}
    old=api.db("GET","meta_creative_ad_observations",{**scope,"select":"first_observed_at"}) or []
    api.upsert("ad_observations",{**key,"ad_id":ad,
        "first_observed_at":old[0]["first_observed_at"] if old else stamp,
        "last_observed_at":stamp,"effective_status":base.get("effective_status"),
        "campaign_id":base.get("campaign_id"),"adset_id":base.get("adset_id"),"ad_name":safe(base.get("name"))},
        "ad_account_id,ad_id,creative_id")
    candidates,videos,issues=sources(api,account,creative)
    issues += ["unsupported_"+field for field in creative.get("_unsupported_fields",[])]
    assets=[]
    # Prefer originals, but try preview sources independently. No live URL persistence.
    for sk,kind,source,url,meta_hash,labels in candidates:
        try:
            data,info=download(url,api.budget,api.meta_token)
            sha=api.store(account,data,info)
            assets.append(({**key,"source_key":sk,"asset_kind":kind,"source":source,
                "meta_image_hash":meta_hash,"content_sha256":sha,"placement_labels":safe(labels),
                "observed_at":stamp,"is_preferred":False},info))
        except BudgetExceeded:
            raise
        except (RemoteError,OSError,http.client.HTTPException,ValueError,Image.DecompressionBombError) as exc:
            issues.append(source+"_"+(str(exc) if isinstance(exc,RemoteError) else type(exc).__name__))
    adequate=[x for x in assets if min(x[1]["width"],x[1]["height"])>=300]
    best=max(adequate,key=lambda x:(x[0]["source"]=="adimages",
         x[1]["height"]>x[1]["width"],x[1]["width"]*x[1]["height"]),default=None)
    if best:
        best[0]["is_preferred"]=True
        api.db("PATCH","meta_creative_assets",{"ad_account_id":"eq."+account,"creative_id":"eq."+cid},
               {"is_preferred":False},"return=minimal")
    for item,_ in assets:
        api.upsert("assets",item,"ad_account_id,creative_id,source_key")
    seen=set()
    for video in videos[:20]:
        vid=video.get("video_id")
        if not vid or vid in seen:
            continue
        vid=numeric_id(vid)
        seen.add(vid)
        api.upsert("assets",{**key,"source_key":"video:"+vid,"asset_kind":"VIDEO","source":"metadata",
                  "meta_video_id":vid,"placement_labels":safe(video.get("adlabels") or []),
                  "observed_at":stamp,"is_preferred":False},"ad_account_id,creative_id,source_key")
    metrics,actions,breakdowns=metric_payload(api,ad,since,until)
    api.upsert("metrics",{"ad_account_id":account,"ad_id":ad,"date_start":since,"date_stop":until,
        "attribution_key":"api_default_unverified","attribution_params":{"explicit":False},
        "metrics":safe(metrics),"raw_actions":safe(actions),"breakdowns":safe(breakdowns),
        "api_version":",".join(sorted(api.api_versions)) or None,"observed_at":stamp},
        "ad_account_id,ad_id,date_start,date_stop,attribution_key")
    api.db("PATCH","meta_creative_catalog",{"ad_account_id":"eq."+account,"creative_id":"eq."+cid},
           {"sync_summary":{"adequate_cover":bool(best),"valid_images":len(assets),
                            "issue_codes":issues,"observed_at":stamp}},"return=minimal")
    if not best:
        return False,"no_adequate_cover"
    # Partial library recovery and breakdown truncation are observable and retryable.
    if issues or any(x["status"]=="partial" for x in breakdowns.values()):
        return False,"partial_assets_or_breakdowns"
    return True,None

def run(since,until,limit,refresh):
    account=os.environ.get("META_AD_ACCOUNT_ID","")
    if not re.fullmatch(r"act_[0-9]{1,30}",account):
        raise ValueError("invalid_account")
    meta=os.environ.get("META_ACCESS_TOKEN")
    service=os.environ.get("CS_META_SUPABASE_SERVICE_KEY")
    if not meta or not service:
        raise ValueError("missing_credentials")
    api=Transport(Budget(),meta,service)
    complete=discovery(api,account,since,until,refresh)
    scope={"p_account":account,"p_since":since,"p_until":until}
    result={"discovery_completed":complete,"done":0,"retry":0,"claimed":0}
    for _ in range(limit):
        # Claim one at a time; avoid consuming leases for unstarted work.
        if api.budget.calls>api.budget.max_calls-20 or api.budget.end-time.monotonic()<40:
            break
        jobs=api.rpc("claim",{**scope,"p_limit":1}) or []
        if not jobs:
            break
        job=jobs[0]
        result["claimed"]+=1
        try:
            ok,error=process(api,account,job,since,until)
        except BudgetExceeded:
            # Lease recovery will retry on a subsequent run. No unbounded calls.
            raise
        except Exception as exc:
            ok,error=False,str(exc) if isinstance(exc,RemoteError) else type(exc).__name__
        saved=api.rpc("finish",{**scope,"p_ad":job["ad_id"],"p_lease":job["lease_token"],
                                "p_ok":ok,"p_error":error})
        if saved is not True:
            raise RuntimeError("lease_lost")
        result["done" if ok else "retry"]+=1
    result["queue"]=api.rpc("counts",scope)
    result["requests"]=api.budget.calls
    return result

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--since",required=True)
    p.add_argument("--until",required=True)
    p.add_argument("--limit",type=int,default=3,choices=range(1,6))
    p.add_argument("--refresh",action="store_true")
    p.add_argument("--apply",action="store_true")
    args=p.parse_args()
    try:
        dates(args.since,args.until)
        if not args.apply:
            print(json.dumps({"mode":"plan_only","since":args.since,"until":args.until,"limit":args.limit}))
            return
        if os.environ.get("CS_META_ENABLE_WRITES")!="yes":
            raise ValueError("write_gate_closed")
        print(json.dumps(run(args.since,args.until,args.limit,args.refresh)))
    except Exception as exc:
        # Never emit URLs, HTTP response bodies or exception messages.
        print(json.dumps({"error":type(exc).__name__}))
        sys.exit(1)

if __name__=="__main__":
    main()
