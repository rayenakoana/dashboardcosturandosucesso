"""Graph-only usage guard. Shared per bounded run; does not count CDN or Supabase."""
import json
import math
import time

from audit_meta_creatives import MetaAPIClient

RATE_CODES={4,17,32,341,613,80000,80001,80002,80003,80004,80005,80006}

class QuotaPause(BaseException):
    """Explicit control-flow signal: must escape legacy except Exception fallbacks.
    Caught only by R3 orchestration, before any persistence can occur.
    """
    def __init__(self,reason,usage,minutes,calls):
        super().__init__(reason)
        self.reason=reason
        self.usage=usage
        self.minutes=minutes
        self.calls=calls

def numbers(headers):
    usage=[]
    minutes=[]
    fields={"call_count","total_cputime","total_time","acc_id_util_pct"}
    def visit(value):
        if isinstance(value,dict):
            for k,v in value.items():
                if k in fields and type(v) in (int,float) and math.isfinite(v) and v>=0:
                    usage.append(v)
                elif k=="estimated_time_to_regain_access" and type(v) in (int,float) and math.isfinite(v) and v>=0:
                    minutes.append(v)
                elif isinstance(v,(dict,list)):
                    visit(v)
        elif isinstance(value,list):
            for v in value: visit(v)
    for header in ("X-App-Usage","X-Business-Use-Case-Usage","X-Ad-Account-Usage"):
        raw=headers.get(header)
        if raw:
            try: visit(json.loads(raw))
            except (ValueError,TypeError,RecursionError): pass
    return max(usage,default=None),max(minutes,default=0)

class GraphGuard:
    def __init__(self,threshold=70,max_calls=80,spacing=2,clock=time.monotonic,sleeper=time.sleep,adaptive=False):
        self.threshold=threshold
        self.max_calls=max_calls
        self.adaptive=adaptive
        self.spacing=spacing
        self.clock=clock
        self.sleeper=sleeper
        self.last=None
        self.calls=0
        self.peak=None
        self.headers_seen=0
        self.last_usage=None
    def pause(self,reason,minutes=0):
        minimum=15 if reason=="rate_limit" else 5
        raise QuotaPause(reason,self.last_usage,max(minimum,math.ceil(minutes)),self.calls)
    def effective_budget(self):
        # Extend only with complete telemetry and conservative observed consumption.
        if (self.adaptive and self.max_calls==80 and self.calls>=80
                and self.headers_seen==self.calls and self.last_usage is not None
                and self.last_usage<=45 and self.peak is not None and self.peak<=60):
            return 160
        return self.max_calls
    def before(self):
        if self.calls>=self.effective_budget():
            self.pause("local_budget")
        if self.last is not None:
            self.sleeper(max(0,self.spacing-(self.clock()-self.last)))
        self.last=self.clock()
        self.calls+=1
    def inspect(self,response):
        usage,minutes=numbers(response.headers)
        if usage is not None:
            self.headers_seen+=1
            self.last_usage=usage
            self.peak=usage if self.peak is None else max(self.peak,usage)
        code=None
        if response.status_code>=400:
            try:
                code=(response.json().get("error") or {}).get("code")
                if isinstance(code,str) and code.isdigit(): code=int(code)
            except (ValueError,TypeError,AttributeError): pass
        if response.status_code==429 or code in RATE_CODES:
            self.pause("rate_limit",minutes)
        if usage is not None and usage>=self.threshold:
            self.pause("preventive_usage",minutes)
        if minutes>0:
            self.pause("reported_cooldown",minutes)
    def factory(self,*args,**kwargs):
        api=MetaAPIClient(*args,**kwargs)
        original=api._session.get
        def guarded(*a,**kw):
            self.before()
            response=original(*a,**kw)
            try:
                self.inspect(response)
            except QuotaPause:
                response.close()
                raise
            return response
        api._session.get=guarded
        return api
