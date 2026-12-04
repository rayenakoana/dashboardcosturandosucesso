// Run locally only. Credentials arrive over stdin and are never printed.
import { allowed, parseInput, handler } from "./index.ts";
const project="https://syecwttpsvrmhdvinjmt.supabase.co";
const account="act_388021709289112";
const image="120248119484160250", video="120247786379510250", mixed="120249004483510250";
function assert(ok:unknown, label:string): asserts ok {
  if(!ok)throw new Error(label);
}
function rejected(v:unknown) {
  try {parseInput(v);return false;}catch{return true;}
}
async function request(token:string|null, body:unknown) {
  return await handler(new Request("http://localhost/test",{
    method:"POST",headers:{"Content-Type":"application/json",...(token?{Authorization:"Bearer "+token}:{})},body:JSON.stringify(body)
  }));
}
async function run(){
  assert(allowed({ativo:true,admin:true,paginas:[]}),"admin ativo");
  assert(allowed({ativo:true,admin:false,paginas:["/marketing"]}),"marketing legado");
  assert(allowed({ativo:true,admin:false,paginas:["/marketing?tab=meta"]}),"meta autorizado");
  assert(!allowed({ativo:true,admin:false,paginas:["/marketing?tab=instagram","/marketing?tab=email"]}),"marketing sem meta");
  assert(!allowed({ativo:false,admin:true,paginas:[]}),"inativo");
  assert(!allowed({ativo:true,admin:"true",paginas:[]}),"perfil malformado");
  assert(rejected({mode:"covers",ad_ids:[image,image]}),"duplicata");
  assert(rejected({mode:"detail",ad_ids:[image,video]}),"limite detalhe");
  assert(rejected({mode:"covers",ad_ids:[image],account:"outro"}),"conta arbitraria");
  assert(rejected({mode:"covers",ad_ids:Array.from({length:21},(_,i)=>String(i))}),"limite capas");
  assert(parseInput({mode:"covers",ad_ids:[image,video,mixed]}).ids.length===3,"entrada valida");
  console.log("OK: 11 testes de autorizacao e entrada");
  const input=JSON.parse(await new Response(Deno.stdin.readable).text());
  for(const k of ["anon","service","email","password"]) assert(typeof input[k]==="string"&&input[k].length>0,"credencial ausente");
  Deno.env.set("SUPABASE_URL",project);
  Deno.env.set("SUPABASE_ANON_KEY",input.anon);
  Deno.env.set("SUPABASE_SERVICE_ROLE_KEY",input.service);
  const login=await fetch(project+"/auth/v1/token?grant_type=password",{
    method:"POST",headers:{"apikey":input.anon,"Content-Type":"application/json"},body:JSON.stringify({email:input.email,password:input.password})
  });
  input.password="";
  assert(login.ok,"login HTTP "+login.status);
  const session=await login.json();
  const token=session.access_token;
  assert(typeof token==="string"&&token.length>0,"sessao ausente");
  try {
    const body={mode:"covers",ad_ids:[image,video,mixed,"0"]};
    assert((await request(null,body)).status===401,"sem token");
    assert((await request("token-invalido",body)).status===401,"token invalido");
    console.log("OK: solicitacoes sem sessao e com token invalido bloqueadas");
    const response=await request(token,body);
    assert(response.status===200,"consulta de capas HTTP "+response.status);
    const result=await response.json();
    assert(result.account===account && result.expires_in===600 && result.items?.length===3 &&
      result.missing?.length===1 && result.missing[0]==="0","resposta de capas");
    for(const [id,format] of [[image,"IMAGE"],[video,"VIDEO"],[mixed,"MIXED"]]){
      const item=result.items.find((x:{ad_id:string})=>x.ad_id===id);
      assert(item?.media_format===format && item.media?.length===1,"formato "+format);
      const cover=item.media[0];
      assert(cover.role==="cover"&&cover.position===0&&cover.width>=300&&cover.height>=300,"capa "+format);
      const r=await fetch(cover.url,{redirect:"error"});
      assert(r.ok&&r.headers.get("content-type")?.split(";")[0]===cover.mime_type,"imagem "+format+" HTTP "+r.status);
      const data=await r.arrayBuffer();
      assert(data.byteLength>0&&data.byteLength<=10*1024*1024,"imagem vazia ou excessiva");
      const hash=[...new Uint8Array(await crypto.subtle.digest("SHA-256",data))].map(x=>x.toString(16).padStart(2,"0")).join("");
      assert(new URL(cover.url).pathname.split("/").pop()?.startsWith(hash+"."),"hash da imagem "+format);
      console.log("OK: capa "+format+" "+cover.width+"x"+cover.height+" (SHA-256 validado)");
    }
    for(const [id,n] of [[image,3],[video,3],[mixed,5]] as const){
      const r=await request(token,{mode:"detail",ad_ids:[id]});
      assert(r.status===200,"detalhe HTTP "+r.status);
      const data=await r.json();
      assert(data.items?.length===1&&data.items[0].media?.length===n,"variantes");
      assert(data.metrics?.length===1&&data.metrics[0].period_since==="2026-06-17"&&data.metrics[0].period_until==="2026-12-01"&&data.metrics[0].returned_since===data.metrics[0].period_since&&data.metrics[0].returned_until===data.metrics[0].period_until,"periodo de metricas");
      console.log("OK: detalhe "+data.items[0].media_format+" ("+(n-1)+" variantes, periodo exato confirmado)");
    }
    assert((await request(token,{mode:"detail",ad_ids:[image,video]})).status===400,"entrada invalida");
    console.log("APROVADO: leitura real de tres anuncios e bloqueios basicos; nenhuma gravacao.");
  } finally {
    try {
      const r=await fetch(project+"/auth/v1/logout?scope=local",{method:"POST",headers:{"apikey":input.anon,Authorization:"Bearer "+token}});
      console.log(r.ok?"Sessao de teste encerrada.":"Nao foi possivel encerrar a sessao de teste.");
    }catch{console.log("Nao foi possivel encerrar a sessao de teste.");}
  }
}
try{await run();}catch(e){
  // Never print SDK/network error bodies or signed URLs.
  const msg=e instanceof Error?e.message:"";
  console.error("FALHA NO TESTE: "+(/^[A-Za-z0-9 _():.+-]{1,100}$/.test(msg)?msg:"erro interno; revisar sem expor credenciais"));
  Deno.exitCode=1;
}
