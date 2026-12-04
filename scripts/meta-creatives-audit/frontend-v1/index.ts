// CS Dash Meta Ads: staged read-only endpoint. No Meta API, no writes.
// Deploy only after validation in an isolated environment.
import { createClient } from "https://esm.sh/@supabase/supabase-js@2";

const PROJECT = "https://syecwttpsvrmhdvinjmt.supabase.co";
const ACCOUNT = "act_388021709289112";
const BUCKET = "meta-ads-covers";
const TTL = 600;
const headers = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Headers": "authorization, apikey, x-client-info, content-type",
  "Access-Control-Allow-Methods": "POST, OPTIONS",
  "Content-Type": "application/json",
  "Cache-Control": "no-store",
};
const json = (status: number, body: object) => new Response(JSON.stringify(body), {status, headers});
const authOptions = {persistSession:false,autoRefreshToken:false,detectSessionInUrl:false};
const idOk = (x: unknown): x is string => typeof x === "string" && /^[0-9]{1,32}$/.test(x);
const shaOk = (x: unknown): x is string => typeof x === "string" && /^[a-f0-9]{64}$/.test(x);
export function allowed(a: unknown): boolean {
  if (!a || typeof a !== "object") return false;
  const x = a as Record<string, unknown>;
  return x.ativo === true && typeof x.admin === "boolean" &&
    Array.isArray(x.paginas) && x.paginas.every(p=>typeof p==="string") &&
    (x.admin === true || x.paginas.includes("/marketing") || x.paginas.includes("/marketing?tab=meta"));
}
export function parseInput(x: unknown) {
  if (!x || typeof x !== "object" || Array.isArray(x)) throw Error("input");
  const v = x as Record<string, unknown>;
  if (Object.keys(v).some(k=>!["mode","ad_ids"].includes(k)) ||
      (v.mode !== "covers" && v.mode !== "detail") ||
      !Array.isArray(v.ad_ids) || v.ad_ids.length < 1 ||
      v.ad_ids.length > (v.mode === "detail" ? 1 : 20) ||
      !v.ad_ids.every(idOk) || new Set(v.ad_ids).size !== v.ad_ids.length) throw Error("input");
  return {mode:v.mode,ids:v.ad_ids as string[]};
}
async function boundedBody(req: Request): Promise<unknown> {
  const r = req.body?.getReader();
  if (!r) throw Error("body");
  const d = new TextDecoder("utf-8",{fatal:true});
  let n=0,s="";
  try {
    for (;;) {
      const {done,value}=await r.read();
      if(done) break;
      n+=value.byteLength;
      if(n>4096){await r.cancel();throw Error("body");}
      s+=d.decode(value,{stream:true});
    }
    return JSON.parse(s+d.decode());
  } finally {r.releaseLock();}
}
const metricKeys = ["video_play_actions","video_view_3s","video_p25","video_p50","video_p75","video_p95","video_p100","video_avg_time","thruplay"];
const metricStates = ["available_with_value","available_zero","available_unknown","not_tested","not_returned","not_applicable","error"];
function safeMetrics(x: unknown) {
  const out: Record<string,{status:string;value:number|null}> = {};
  if (!x || typeof x !== "object") return out;
  const obj=x as Record<string,unknown>;
  for(const k of metricKeys){
    const m=obj[k] as {status?:unknown;value?:unknown}|undefined;
    if(!m || typeof m.status!=="string")continue;
    const value=(m.status==="available_with_value"||m.status==="available_zero")&&typeof m.value==="number"&&Number.isFinite(m.value)?m.value:null;
    out[k]={status:metricStates.includes(m.status)?m.status:"unavailable",value};
  }
  return out;
}
export async function handler(req: Request): Promise<Response> {
  if (req.method==="OPTIONS") return new Response(null,{status:204,headers});
  if (req.method!=="POST") return json(405,{error:"Método não permitido."});
  const token=req.headers.get("Authorization")?.match(/^Bearer (\S+)$/i)?.[1];
  if(!token || token.length>16384) return json(401,{error:"Sessão necessária."});
  const url=Deno.env.get("SUPABASE_URL");
  const anon=Deno.env.get("SUPABASE_ANON_KEY");
  const service=Deno.env.get("SUPABASE_SERVICE_ROLE_KEY");
  if(url!==PROJECT || !anon || !service) return json(503,{error:"Integração indisponível."});
  try {
    // IMPORTANT: run authorization RPC as the caller, never as service_role.
    const caller=createClient(url,anon,{auth:authOptions,global:{headers:{Authorization:"Bearer "+token}}});
    const identity=await caller.auth.getUser(token);
    if(identity.error || !identity.data.user) return json(401,{error:"Sessão inválida."});
    const access=await caller.rpc("csdash_v5_my_access");
    if(access.error) return json(503,{error:"Verificação de acesso indisponível."});
    if(!allowed(access.data)) return json(403,{error:"Acesso ao Meta Ads restrito."});
    let input: ReturnType<typeof parseInput>;
    try {input=parseInput(await boundedBody(req));}catch{return json(400,{error:"Consulta inválida."});}
    const db=createClient(url,service,{auth:authOptions});
    const current=await db.auth.admin.getUserById(identity.data.user.id);
    if(current.error || !current.data.user) return json(503,{error:"Verificação de acesso indisponível."});
    if(current.data.user.banned_until && Date.parse(current.data.user.banned_until)>Date.now()) return json(403,{error:"Acesso restrito."});
    const wpp=db.schema("wpp");
    const {data:creatives,error:ce}=await wpp.from("meta_ads_creatives")
      .select("ad_id,creative_id,media_format,ad_name").eq("ad_account_id",ACCOUNT)
      .eq("is_current",true).eq("sync_status","ok").in("ad_id",input.ids).limit(21);
    if(ce || !creatives || creatives.length>input.ids.length)throw Error("creatives");
    const byId=new Map(creatives.map(c=>[c.ad_id,c]));
    if(byId.size!==creatives.length || creatives.some(c=>!input.ids.includes(c.ad_id)||!idOk(c.creative_id)))throw Error("identity");
    const items=[];
    if(creatives.length){
      let query=wpp.from("meta_ads_ad_assets").select("ad_id,creative_id,asset_role,position,content_hash_sha256,placement_metadata")
        .eq("ad_account_id",ACCOUNT).in("ad_id",creatives.map(c=>c.ad_id));
      if(input.mode==="covers")query=query.eq("asset_role","cover");
      const {data:links,error:le}=await query.limit(input.mode==="covers"?21:32);
      if(le || !links || links.length>(input.mode==="covers"?creatives.length:31))throw Error("links");
      if(links.some(l=>byId.get(l.ad_id)?.creative_id!==l.creative_id||!shaOk(l.content_hash_sha256)))throw Error("identity");
      for(const c of creatives){
        if(links.filter(l=>l.ad_id===c.ad_id&&l.asset_role==="cover"&&l.position===0).length!==1)throw Error("cover");
      }
      const hashes=[...new Set(links.map(l=>l.content_hash_sha256))];
      const {data:assets,error:ae}=await wpp.from("meta_ads_creative_assets")
        .select("content_hash_sha256,storage_bucket,storage_path,width,height,mime_type")
        .eq("ad_account_id",ACCOUNT).in("content_hash_sha256",hashes).limit(32);
      if(ae || !assets || assets.length!==hashes.length)throw Error("assets");
      const byHash=new Map(assets.map(a=>[a.content_hash_sha256,a]));
      const ext:Record<string,string>={"image/jpeg":"jpg","image/png":"png","image/webp":"webp","image/gif":"gif"};
      if(byHash.size!==hashes.length||assets.some(a=>!hashes.includes(a.content_hash_sha256)||a.storage_bucket!==BUCKET||!ext[a.mime_type]||a.storage_path!==ACCOUNT.slice(4)+"/"+a.content_hash_sha256+"."+ext[a.mime_type]))throw Error("path");
      const paths=assets.map(a=>a.storage_path);
      const signed=await db.storage.from(BUCKET).createSignedUrls(paths,TTL);
      if(signed.error || !signed.data || signed.data.length!==paths.length)throw Error("sign");
      const urls=new Map<string,string>();
      for(const s of signed.data){
        if(s.error || !s.path || !paths.includes(s.path) || !s.signedUrl || urls.has(s.path))throw Error("sign");
        const u=new URL(s.signedUrl);
        if(u.origin!==PROJECT || !u.pathname.startsWith("/storage/v1/object/sign/"+BUCKET+"/"))throw Error("url");
        urls.set(s.path,s.signedUrl);
      }
      for(const c of creatives){
        const media=links.filter(l=>l.ad_id===c.ad_id).sort((a,b)=>a.asset_role.localeCompare(b.asset_role)||a.position-b.position).map(l=>{
          const a=byHash.get(l.content_hash_sha256);
          if(!a || !urls.has(a.storage_path))throw Error("asset");
          return {role:l.asset_role,position:l.position,width:a.width,height:a.height,mime_type:a.mime_type,url:urls.get(a.storage_path),mapping_scope:l.placement_metadata?.mapping_scope==="configured_variant"?"configured_variant":"not_confirmed"};
        });
        items.push({ad_id:c.ad_id,creative_id:c.creative_id,media_format:c.media_format,ad_name:c.ad_name,media});
      }
    }
    let metrics:unknown[]=[];
    if(input.mode==="detail" && items.length){
      const {data,error}=await wpp.from("meta_ads_creative_metrics")
        .select("period_since,period_until,returned_since,returned_until,granularity,attribution_key,metrics")
        .eq("ad_account_id",ACCOUNT).eq("ad_id",input.ids[0]).eq("sync_status","ok")
        .order("period_until",{ascending:false}).limit(21);
      if(error||!data||data.length>20)throw Error("metrics");
      metrics=data.map(m=>({period_since:m.period_since,period_until:m.period_until,returned_since:m.returned_since,returned_until:m.returned_until,granularity:m.granularity,attribution_key:m.attribution_key,metrics:safeMetrics(m.metrics)}));
    }
    return json(200,{account:ACCOUNT,expires_in:TTL,items,missing:input.ids.filter(id=>!byId.has(id)),metrics});
  }catch{return json(502,{error:"Não foi possível consultar o acervo."});}
}
if(import.meta.main) Deno.serve(handler);
