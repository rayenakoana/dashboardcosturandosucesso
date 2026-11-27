import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { CSSystemSelect } from "@/components/CSSystemSelect";
import { expandPagesV9 } from "@/auth/csMarketingAccessV9";
import { supabase } from "@/integrations/supabase/client";
import "@/styles/csOperationsV10B.css";

type Profile = {id:string;nome:string;paginas:string[];protegido:boolean};
type Draft = {versao:number;paginas:string[];paginas_salvas:string[]|null;operacoes:string[]};
const modules = [
 {id:"/",nome:"Visão Geral",ops:[]}, {id:"/analises",nome:"Análises e Detalhes",ops:[]},
 {id:"/funil-xpto",nome:"Funil XPTO e SDRs",ops:[]}, {id:"/live",nome:"CS Live",ops:[]},
 {id:"/admin/comercial",nome:"Vendas",ops:["criar","editar","excluir"]},
 {id:"/admin/input-diario",nome:"Input diário",ops:["criar","editar","excluir"]},
 {id:"/admin/safras",nome:"Gestão de safras",ops:[],pendente:true},
 {id:"/marketing?tab=instagram",nome:"Marketing · Instagram",ops:[]}, {id:"/marketing?tab=meta",nome:"Marketing · Meta Ads",ops:[]},
 {id:"/marketing?tab=email",nome:"Marketing · E-mail Marketing",ops:["editar"],pendente:true},
 {id:"/admin/marketing",nome:"Custos Marketing",ops:["criar","editar","excluir"]},
 {id:"/admin/metas",nome:"Metas",ops:["editar"]},
 {id:"/admin/configuracoes",nome:"Configurações",ops:["criar","editar","excluir"]},
 {id:"/admin/perfil",nome:"Meu perfil",ops:[]},
] as const;
const actions=[{id:"criar",label:"Criar"},{id:"editar",label:"Editar"},{id:"excluir",label:"Excluir"}] as const;
const same=(a:readonly string[],b:readonly string[])=>JSON.stringify([...a].sort())===JSON.stringify([...b].sort());
function validDraft(d:unknown):d is Draft {
 if(!d||typeof d!=="object")return false;
 const v=d as Draft;
 const strings=(x:unknown):x is string[]=>Array.isArray(x)&&x.every(a=>typeof a==="string");
 return Number.isSafeInteger(v.versao)&&v.versao>=0&&strings(v.paginas)&&strings(v.operacoes)&&(v.paginas_salvas===null||strings(v.paginas_salvas));
}
async function call(name:string,args:object){
 const {data,error}=await (supabase as any).rpc(name,args);
 if(error)throw new Error(error.code==="40001"?"O perfil ou rascunho mudou. Recarregue antes de salvar.":error.code==="42501"?"Acesso administrativo necessário.":"Não foi possível consultar ou salvar. Confira a instalação SQL V10B.");
 if(!validDraft(data))throw new Error("Resposta V10B inválida.");
 return data;
}
function Editor({profile,disabled}:{profile:Profile;disabled:boolean}){
 const [draft,setDraft]=useState<Draft|null>(null),[selected,setSelected]=useState<string[]>([]),[err,setErr]=useState(""),[msg,setMsg]=useState(""),[busy,setBusy]=useState(false),[rev,setRev]=useState(0);
 useEffect(()=>{let alive=true;setDraft(null);setErr("");setMsg("");call("csdash_v10b_get_draft",{p_id:profile.id}).then(d=>{if(alive){setDraft(d);setSelected(d.operacoes);}}).catch(e=>{if(alive)setErr(e.message);});return()=>{alive=false;};},[profile.id,rev]);
 const pages=expandPagesV9(draft?.paginas??profile.paginas);
 const permitted=modules.flatMap(m=>pages.includes(m.id)?m.ops.map(o=>m.id+":"+o):[]);
 const chosen=selected.filter(o=>permitted.includes(o));
 const stale=!!draft&&(!same(draft.paginas,profile.paginas)||(draft.paginas_salvas!==null&&!same(draft.paginas_salvas,draft.paginas)));
 async function save(){if(!draft||busy||disabled||profile.protegido)return;setBusy(true);setErr("");setMsg("");try{const d=await call("csdash_v10b_save_draft",{p_id:profile.id,p_operacoes:chosen,p_versao:draft.versao,p_paginas:draft.paginas});setDraft(d);setSelected(d.operacoes);setMsg("Rascunho salvo. Nenhum bloqueio foi ativado.");}catch(e){setErr(e instanceof Error?e.message:"Falha ao salvar.");}finally{setBusy(false);}}
 return <div className="cs-v10b-editor">
  <div className="cs-v10b-info"><span>{profile.protegido?"Perfil protegido":draft?.versao?"Rascunho registrado":"Sem rascunho registrado"}</span><span>{chosen.length} operações selecionadas</span></div>
  {profile.id==="legacy"&&<p className="cs-system-description">Perfil de transição protegido. Nenhuma operação será definida automaticamente para este perfil.</p>}
  {profile.id==="tv"&&<p className="cs-system-description">Painel TV: somente leitura do CS Live. Não concede acesso direto a dados comerciais.</p>}
  {stale&&<p className="cs-system-description" role="status">As páginas do perfil mudaram desde a configuração anterior. Recarregue se a lista estiver desatualizada e revise as operações antes de salvar.</p>}
  {err&&<p className="cs-u2-error" role="alert">{err}</p>}{msg&&<p role="status">{msg}</p>}
  {!draft&&!err&&<p role="status">Consultando rascunho...</p>}
  {draft&&<div className="cs-u2-scroll" tabIndex={0} aria-label="Permissões por operação"><table className="cs-u2-table cs-v10b-table"><thead><tr><th>Módulo</th><th>Visualizar</th>{actions.map(a=><th key={a.id}>{a.label}</th>)}</tr></thead><tbody>{modules.map(m=><tr key={m.id}><th scope="row">{m.nome}{"pendente" in m&&<small>Operações adicionais a confirmar</small>}</th><td>{pages.includes(m.id)?"Permitido":"Restrito"}</td>{actions.map(a=>{const key=m.id+":"+a.id;const applicable=(m.ops as readonly string[]).includes(a.id);return <td key={a.id}>{applicable?<input type="checkbox" aria-label={`${a.label} · ${m.nome}`} checked={chosen.includes(key)} disabled={disabled||busy||profile.protegido||!pages.includes(m.id)||!same(draft.paginas,profile.paginas)} onChange={e=>setSelected(old=>e.target.checked?[...new Set([...old,key])]:old.filter(x=>x!==key))}/>:<span aria-label="Não configurável nesta etapa">—</span>}</td>})}</tr>)}</tbody></table></div>}
  <div className="cs-u2-actions"><Button type="button" variant="outline" disabled={busy} onClick={()=>setRev(x=>x+1)}>Recarregar rascunho</Button><Button type="button" disabled={!draft||disabled||busy||profile.protegido||!same(draft.paginas,profile.paginas)} onClick={()=>void save()}>{busy?"Salvando...":"Salvar rascunho"}</Button></div>
 </div>;
}
export function CSOperationsV10B({perfis,disabled}:{perfis:Profile[];disabled:boolean}){
 const [id,setId]=useState("");const profile=perfis.find(p=>p.id===id);
 return <section className="cs-v10b-module"><div className="cs-u2-head"><div><h2>Permissões por operação</h2><p>Configuração preparatória · não restringe operações internas ou APIs nesta versão.</p></div><span className="cs-v10b-stage">Homologação</span></div>
 <p className="cs-system-description">Visualizar segue a matriz de páginas acima. Administrador protegido; Meu perfil permanece individual. As operações só serão aplicadas após a V10C.</p>
 <div className="cs-system-filter-field cs-v10b-select"><span>Perfil para configurar</span><CSSystemSelect ariaLabel="Perfil para configurar operações" value={id} onChange={setId} options={[{value:"",label:"Selecione um perfil"},...perfis.map(p=>({value:p.id,label:p.nome}))]}/></div>
 {profile&&<Editor key={profile.id} profile={profile} disabled={disabled}/>}
 </section>;
}
