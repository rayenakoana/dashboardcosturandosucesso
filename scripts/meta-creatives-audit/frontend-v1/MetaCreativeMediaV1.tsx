import { useQuery } from "@tanstack/react-query";
import { useAuth } from "@/contexts/AuthContext";
import { supabase } from "@/integrations/supabase/client";
import { Image as ImageIcon } from "lucide-react";
import { useState } from "react";
import "@/styles/csMetaCreativeMediaV1.css";

const ACCOUNT="act_388021709289112";
const PROJECT="https://syecwttpsvrmhdvinjmt.supabase.co";
const FUNCTION="csdash-meta-creatives-preview-v1";
export const isCreativeAccount=(id:unknown)=>id===ACCOUNT||id===ACCOUNT.slice(4);
type Media={role:string;position:number;width:number;height:number;mime_type:string;url:string;mapping_scope:string};
type Item={ad_id:string;creative_id:string;media_format:string;ad_name:string;media:Media[]};
type Metric={status:string;value:number|null};
type Snapshot={period_since:string;period_until:string;returned_since:string;returned_until:string;granularity:string;attribution_key:string;metrics:Record<string,Metric>};
type Payload={account:string;expires_in:number;items:Item[];missing:string[];metrics:Snapshot[]};
const idOk=(x:unknown):x is string=>typeof x==="string"&&/^[0-9]{1,32}$/.test(x);
const formatLabels:Record<string,string>={IMAGE:"Imagem",VIDEO:"Vídeo",MIXED:"Misto",UNKNOWN:"Não identificado",CAROUSEL:"Carrossel",FLEXIBLE:"Flexível"};
export const creativeFormat=(item:Item|undefined)=>item?(formatLabels[item.media_format]??"Não identificado"):"Formato não disponível";
function safeUrl(s:unknown){
  if(typeof s!=="string")return false;
  try{const u=new URL(s);return u.origin===PROJECT&&u.pathname.startsWith("/storage/v1/object/sign/meta-ads-covers/")&&u.searchParams.has("token");}catch{return false;}
}
function validate(raw:unknown,ids:string[],mode:"covers"|"detail"):Payload{
  if(!raw||typeof raw!=="object")throw Error("Resposta inválida do acervo.");
  const x=raw as Payload;
  if(x.account!==ACCOUNT||x.expires_in!==600||!Array.isArray(x.items)||!Array.isArray(x.missing)||!Array.isArray(x.metrics))throw Error("Resposta inválida do acervo.");
  const found=new Set<string>();
  for(const a of x.items){
    if(!a||!ids.includes(a.ad_id)||found.has(a.ad_id)||!idOk(a.creative_id)||!Array.isArray(a.media)||a.media.length<1||a.media.length>(mode==="covers"?1:31))throw Error("Identidade inválida do acervo.");
    found.add(a.ad_id);
    if(a.media.filter(m=>m.role==="cover"&&m.position===0).length!==1||a.media.some(m=>!safeUrl(m.url)||!Number.isInteger(m.width)||!Number.isInteger(m.height)||m.width<1||m.height<1))throw Error("Imagem inválida.");
  }
  for(const id of x.missing){if(!ids.includes(id)||found.has(id))throw Error("Cobertura inválida.");found.add(id);}
  if(found.size!==ids.length)throw Error("Cobertura incompleta.");
  return x;
}
export function useMetaCreativeMedia(mode:"covers"|"detail",adIds:string[],enabled:boolean){
  const {user,session}=useAuth();
  const ids=[...new Set(adIds.filter(idOk))].sort();
  return useQuery({
    queryKey:["cs-meta-creative-media-v1",user?.id,mode,ids],
    enabled:enabled&&!!user&&!!session&&ids.length>0&&ids.length<=(mode==="covers"?20:1),
    queryFn:async()=>{
      if(!session?.access_token)throw Error("Sessão necessária.");
      const {data,error}=await supabase.functions.invoke(FUNCTION,{body:{mode,ad_ids:ids},headers:{Authorization:"Bearer "+session.access_token}});
      if(error)throw Error("Não foi possível consultar o acervo.");
      return validate(data,ids,mode);
    },
    staleTime:240000,gcTime:0,refetchInterval:240000,refetchOnWindowFocus:"always",retry:false,
  });
}
function MediaImage({media,alt}:{media:Media;alt:string}){
  const [failed,setFailed]=useState(false);
  return failed?<span className="cs-cr-media-unavailable">Imagem indisponível</span>:<img src={media.url} alt={alt} loading="lazy" decoding="async" referrerPolicy="no-referrer" onError={()=>setFailed(true)} width={media.width} height={media.height}/>;
}
export function CreativeCover({item,loading,error}:{item?:Item;loading:boolean;error:boolean}){
  const cover=item?.media.find(m=>m.role==="cover");
  return <span className="cs-cr-cover cs-cr-cover-real">{cover&&!error?<MediaImage key={cover.url} media={cover} alt="Capa do anúncio"/>:<><ImageIcon size={18}/><small>{loading?"Carregando":error?"Indisponível":"Sem capa"}</small></>}</span>;
}
const metricLabels:Record<string,string>={video_play_actions:"Reproduções",video_view_3s:"Visualizações de 3 s",video_p25:"Reproduções a 25%",video_p50:"Reproduções a 50%",video_p75:"Reproduções a 75%",video_p95:"Reproduções a 95%",video_p100:"Reproduções a 100%",video_avg_time:"Tempo médio de reprodução (s)",thruplay:"ThruPlays"};
const brDate=(x:string)=>/^\d{4}-\d{2}-\d{2}$/.test(x)?x.split("-").reverse().join("/"):"—";
export function CreativeMediaDetail({query,from,to}:{query:ReturnType<typeof useMetaCreativeMedia>;from:string;to:string}){
  if(query.isError)return <p className="cs-cr-note">Acervo indisponível. <button type="button" onClick={()=>void query.refetch()}>Tentar novamente</button></p>;
  if(query.isFetching&&!query.data)return <p className="cs-cr-note">Carregando acervo...</p>;
  const item=query.data?.items[0];
  if(!item)return <p className="cs-cr-note">Acervo ainda não homologado para este anúncio.</p>;
  const variants=item.media.filter(m=>m.role!=="cover");
  const snapshots=(query.data?.metrics??[]).filter(m=>m.returned_since===m.period_since&&m.returned_until===m.period_until);
  const exact=snapshots.find(m=>m.period_since===from&&m.period_until===to);
  const selected=exact??snapshots[0];
  const video=item.media_format==="VIDEO"||item.media_format==="MIXED";
  return <div className="cs-cr-media-detail">
    <h3>Acervo do anúncio · {creativeFormat(item)}</h3>
    <p className="cs-cr-note">Configuração coletada do criativo. As variantes não representam necessariamente as peças efetivamente veiculadas em cada data. Vídeos são exibidos como miniaturas, sem reprodução.</p>
    <div className="cs-cr-media-grid">{variants.map(m=><figure key={m.role+":"+m.position}><MediaImage key={m.url} media={m} alt={m.role==="video_thumbnail"?"Miniatura de vídeo":"Imagem do anúncio"}/><figcaption>{m.role==="video_thumbnail"?"Miniatura de vídeo":m.role==="image"?"Imagem":"Miniatura"} · {m.width} × {m.height}{m.mapping_scope!=="configured_variant"?" · variante não confirmada":""}</figcaption></figure>)}</div>
    {video&&selected&&<><h3>Métricas complementares de vídeo</h3><p className="cs-cr-note">{brDate(selected.period_since)} a {brDate(selected.period_until)} · {exact?"Período selecionado":"Histórico independente do filtro atual"} · métricas por anúncio, não por variante. Atribuição não confirmada.</p><div className="cs-cr-kpis cs-cr-metrics">{Object.entries(metricLabels).map(([k,l])=>{const m=selected.metrics?.[k];return <div key={k}><span>{l}</span><strong>{m&&["available_with_value","available_zero"].includes(m.status)&&typeof m.value==="number"&&Number.isFinite(m.value)?m.value.toLocaleString("pt-BR",{maximumFractionDigits:2}):"—"}</strong></div>;})}</div></>}
    {video&&!selected&&<p className="cs-cr-note">Métricas complementares indisponíveis.</p>}
  </div>;
}
