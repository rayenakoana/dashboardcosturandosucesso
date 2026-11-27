import { createContext, useContext, ReactNode } from "react";
import { useLocation, Navigate, Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { useAuth } from "@/contexts/AuthContext";
import { supabase } from "@/integrations/supabase/client";
import { Loader2, ShieldAlert } from "lucide-react";
import "@/styles/csSistemaExecutiveV1.css";
import { canOpenPageV9 } from "@/auth/csMarketingAccessV9";

export type DashAccess={ativo:boolean;admin:boolean;paginas:string[];perfil:string|null};
const AccessContext=createContext<DashAccess|null>(null);
export function useCSDashPagesV5(){return useContext(AccessContext);}
export function canOpenV5(access:DashAccess|null,path:string){return canOpenPageV9(access,path);}
function MemberGate({children}:{children:ReactNode}) {
 const {user,loading}=useAuth();
 const {pathname,search}=useLocation();
 const query=useQuery({
  queryKey:["csdash-v5-access",user?.id,pathname,search],enabled:!!user&&!loading,
  queryFn:async({signal})=>{
   const {data,error}=await (supabase as any).rpc("csdash_v5_my_access").abortSignal(signal);
   if(error||!data||typeof data.ativo!=="boolean"||typeof data.admin!=="boolean"||!Array.isArray(data.paginas)||data.paginas.some((x:unknown)=>typeof x!=="string"))throw Error("Não foi possível verificar o vínculo e perfil.");
   return data as DashAccess;
  },staleTime:0,gcTime:0,retry:false,refetchOnMount:"always",refetchOnWindowFocus:"always",refetchOnReconnect:"always",refetchInterval:15000,refetchIntervalInBackground:true,
 });
 if(loading||(!!user&&query.isPending))return <div className="flex min-h-screen items-center justify-center"><Loader2 className="h-6 w-6 animate-spin text-muted-foreground"/></div>;
 if(!user)return <Navigate to="/login" replace/>;
 const access=query.isError?null:query.data??null;
 const firstPage=access?.paginas.find(p=>p!=="/mapa");
 if(access?.ativo&&!access.admin&&pathname==='/'&&!access.paginas.includes('/')&&firstPage)return <Navigate to={firstPage} replace/>;
 if(!canOpenV5(access,pathname+search))return <div className="cs-system-v1 mx-auto max-w-xl p-6"><section className="cs-system-panel"><div className="cs-access-title"><ShieldAlert className="h-5 w-5"/><h2>{query.isError?"Verificação indisponível":"Acesso ao CS Dash restrito"}</h2></div><p className="cs-system-description">{query.isError?"Não foi possível validar seu vínculo e perfil. Tente novamente.":!access?.ativo?"Sua conta não possui vínculo ativo com o CS Dash. Os outros sistemas não foram alterados.":"Seu perfil não permite abrir esta página. Solicite a revisão ao administrador."}</p><div className="cs-access-actions"><button className="cs-system-link" onClick={()=>void query.refetch()}>Verificar novamente</button>{access?.ativo&&firstPage&&<Link className="cs-system-link" to={firstPage}>Ir para página autorizada</Link>}<Link className="cs-system-link" to="/login" onClick={e=>{e.preventDefault();void supabase.auth.signOut({scope:"local"}).then(({error})=>{if(!error)window.location.assign("/login");});}}>Sair desta sessão</Link></div></section></div>;
 return <AccessContext.Provider value={access}>{children}</AccessContext.Provider>;
}
export function CSDashAccessV4({children}:{children:ReactNode}) {
 const {pathname}=useLocation();
 if(pathname==="/mapa")return <Navigate to="/analises?tab=geografico" replace/>;
 if(pathname==="/login"||pathname==="/reset-password")return <>{children}</>;
 return <MemberGate>{children}</MemberGate>;
}
