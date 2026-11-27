import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { supabase } from "@/integrations/supabase/client";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { KeyRound, Loader2, CheckCircle2, ShieldAlert, Eye, EyeOff } from "lucide-react";
import { takePasswordLink, type PasswordLink } from "@/auth/csPasswordLinkV7";
import "@/styles/csSistemaExecutiveV1.css";
import "@/styles/csPasswordV7.css";

// O token do link é usado diretamente, sem refresh e sem acesso à sessão principal.
// O endpoint Auth valida o bearer e a identidade em cada requisição.
async function authRequest(access: string, method: 'GET' | 'PUT', password?: string) {
  const origin = new URL(import.meta.env.VITE_SUPABASE_URL);
  if (origin.origin !== 'https://syecwttpsvrmhdvinjmt.supabase.co' || origin.pathname !== '/' || origin.username || origin.password || origin.search || origin.hash) throw new Error('config');
  const key = import.meta.env.VITE_SUPABASE_PUBLISHABLE_KEY;
  if (typeof key !== 'string' || !key) throw new Error('config');
  const response = await fetch(new URL('/auth/v1/user', origin), {
    method, headers: { apikey: key, Authorization: `Bearer ${access}`, 'Content-Type': 'application/json' },
    ...(method === 'PUT' ? {body: JSON.stringify({password})} : {}),
    credentials: 'omit', cache: 'no-store', redirect: 'error', referrerPolicy: 'no-referrer',
  });
  if (!response.ok) throw new Error('auth');
  const user = await response.json();
  if (typeof user?.id !== 'string') throw new Error('auth');
  return {id: user.id as string, email: typeof user.email === 'string' ? user.email as string : ''};
}
type Identity = {id: string; email: string; kind: PasswordLink['kind']; access: string};
async function initialize(link: PasswordLink): Promise<Identity> {
  const user = await authRequest(link.access, 'GET');
  return {...user, ...link};
}
// Captura única, inclusive sob StrictMode. Nenhuma sessão comum serve como fallback.
const boot = (() => {
  const captured = takePasswordLink();
  return {
    task: captured.status === 'ready' ? initialize(captured.link).then(value => ({value: value as Identity | null}), () => ({value: null as Identity | null})) : null,
    missing: captured.status === 'missing',
    error: captured.status === 'expired' ? 'Este link expirou. Solicite um novo link.' : captured.status === 'unsupported' ? 'Este formato de link ainda não está habilitado. Solicite orientação ao administrador.' : 'Abra o link de convite ou recuperação enviado ao seu e-mail.',
  };
})();
let linkTask = boot.task;
boot.task = null;
const initialError = boot.error;
// Apenas origens explicitamente previstas. O ambiente de teste não aponta para produção.
export function recoveryRedirect(origin: string, dev: boolean): string | null {
  if (origin === 'https://csdash.costurandosucesso.com') return origin + '/reset-password';
  if (dev && (origin === 'http://127.0.0.1:5173' || origin === 'http://localhost:5173')) return origin + '/reset-password';
  return null;
}
function RecoveryRequest() {
  const [email, setEmail] = useState('');
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [sent, setSent] = useState(false);
  const [error, setError] = useState('');
  const lock = useRef(false);
  const redirect = recoveryRedirect(window.location.origin, import.meta.env.DEV);
  async function request(e: FormEvent) {
    e.preventDefault();
    if (lock.current || !confirmed || !redirect || sent) return;
    setError('');
    lock.current = true; setBusy(true);
    try {
      const { error: requestError } = await supabase.auth.resetPasswordForEmail(email.trim(), { redirectTo: redirect });
      if (requestError) { setError('Não foi possível concluir a solicitação agora. Tente novamente mais tarde ou procure o administrador.'); return; }
      setSent(true);
    } catch { setError('Não foi possível concluir a solicitação agora. Tente novamente mais tarde.'); }
    finally { lock.current = false; setBusy(false); }
  }
  if (sent) return <><p role="status" className="cs-password-status"><CheckCircle2/> Se houver uma conta elegível para este e-mail, o serviço poderá enviar um link de recuperação.</p><p>Confira a caixa de entrada e o spam. Se não receber o link, procure o administrador.</p><Link className="cs-system-link" to="/login">Voltar ao login</Link></>;
  return <form className="cs-password-form" onSubmit={request}>
    <p>Informe seu e-mail para solicitar um link de recuperação.</p>
    <Label htmlFor="cs-v71-email">E-mail da conta</Label>
    <Input id="cs-v71-email" type="email" autoComplete="email" required value={email} onChange={e=>setEmail(e.target.value)} disabled={busy} placeholder="seu@email.com"/>
    <label className="cs-password-consent"><input type="checkbox" checked={confirmed} onChange={e=>setConfirmed(e.target.checked)} disabled={busy} required/><span>Entendo que a alteração de senha afeta a conta compartilhada com os demais sistemas.</span></label>
    {!redirect && <p role="alert" className="cs-password-error">Endereço não autorizado para solicitar recuperação. Procure o administrador.</p>}
    {error && <p role="alert" className="cs-password-error">{error}</p>}
    <Button type="submit" disabled={busy || !confirmed || !redirect}>{busy?<><Loader2 className="animate-spin"/> Solicitando...</>:'Solicitar link de recuperação'}</Button>
    <Link className="cs-system-link" to="/login">Voltar ao login</Link>
  </form>;
}
export default function ResetPassword() {
  const [state,setState] = useState<'checking'|'ready'|'invalid'|'success'|'request'>(linkTask ? 'checking' : boot.missing ? 'request' : 'invalid');
  const [identity,setIdentity] = useState<Identity | null>(null);
  const [error,setError] = useState('');
  const [senha,setSenha] = useState('');
  const [confirm,setConfirm] = useState('');
  const [visible,setVisible] = useState(false);
  const [busy,setBusy] = useState(false);
  const lock = useRef(false);
  useEffect(() => {
    const task = linkTask;
    if (!task) return;
    let active = true;
    const timer = window.setTimeout(() => { if (active) { active = false; linkTask = null; setState('invalid'); setError('Não foi possível verificar o link. Abra-o novamente ou solicite outro.'); } }, 20000);
    task.then(({value}) => { if (!active) return; window.clearTimeout(timer); linkTask = null; if (value) { setIdentity(value); setState('ready'); } else { setState('invalid'); setError('Link inválido, expirado ou já utilizado. Solicite um novo link.'); } });
    return () => { active = false; window.clearTimeout(timer); };
  }, []);
  async function submit(e: FormEvent) {
    e.preventDefault();
    if (state !== 'ready' || !identity || lock.current) return;
    setError('');
    if (senha.length < 8) { setError('A senha precisa ter pelo menos 8 caracteres.'); return; }
    if (senha !== confirm) { setError('As senhas não coincidem.'); return; }
    lock.current = true; setBusy(true);
    try {
      const verified = await authRequest(identity.access, 'GET');
      if (verified.id !== identity.id) { linkTask=null; setIdentity(null); setState('invalid'); setError('A sessão do link não é mais válida. Solicite outro.'); return; }
      const updated = await authRequest(identity.access, 'PUT', senha);
      if (updated.id !== identity.id) throw new Error('identity');
      linkTask=null; setSenha('');setConfirm('');setIdentity(null);setState('success');
    } catch { setError('Não foi possível confirmar a atualização. Se houver dúvida, teste o login antes de solicitar outro link.'); }
    finally { lock.current=false;setBusy(false); }
  }
  return <main className="cs-system-v1 cs-password-v7">
    <section className="cs-system-panel cs-password-card" aria-labelledby="cs-password-title">
      <header className="cs-system-header"><h1 id="cs-password-title" data-cs-typo-v3="page-title">{state === 'request' ? 'Recuperar' : 'Definir'} <span>senha</span></h1><p data-cs-typo-v3="page-subtitle">CS Dash · Conta e segurança</p></header>
      <div className="cs-password-heading"><KeyRound aria-hidden="true"/><div><h2>{state === 'request' ? 'Recuperação de acesso' : identity?.kind === 'invite' ? 'Primeiro acesso' : 'Segurança da conta'}</h2><p>Definição de senha da conta de autenticação compartilhada.</p></div></div>
      {state === 'checking' && <p role="status" className="cs-password-status"><Loader2 className="animate-spin"/> Verificando seu link...</p>}
      {state === 'request' && <RecoveryRequest/>}
      {state === 'invalid' && <><p role="alert" className="cs-password-status"><ShieldAlert/>{error || initialError}</p><Button type="button" onClick={()=>{setError('');setState('request')}}>Solicitar recuperação de senha</Button><p>Para um novo convite, procure o administrador.</p><Link className="cs-system-link" to="/login">Voltar ao login</Link></>}
      {state === 'ready' && <form className="cs-password-form" onSubmit={submit}>
        {identity?.email && <p className="cs-password-account">Conta: {identity.email}</p>}
        <Label htmlFor="cs-v7-password">Nova senha</Label><div className="cs-password-field"><Input id="cs-v7-password" type={visible?'text':'password'} autoComplete="new-password" value={senha} onChange={e=>setSenha(e.target.value)} minLength={8} required disabled={busy} placeholder="Mínimo 8 caracteres"/><button type="button" onClick={()=>setVisible(v=>!v)} aria-label={visible?'Ocultar senha':'Mostrar senha'} aria-pressed={visible}>{visible?<EyeOff/>:<Eye/>}</button></div>
        <Label htmlFor="cs-v7-confirm">Confirmar nova senha</Label><Input id="cs-v7-confirm" type={visible?'text':'password'} autoComplete="new-password" value={confirm} onChange={e=>setConfirm(e.target.value)} minLength={8} required disabled={busy} placeholder="Repita a senha"/>
        {error && <p role="alert" className="cs-password-error">{error}</p>}
        <Button type="submit" disabled={busy}>{busy?<><Loader2 className="animate-spin"/> Salvando...</>:'Salvar nova senha'}</Button>
        <p>A nova senha também se aplica aos demais sistemas que utilizam esta conta. O acesso ao CS Dash depende de vínculo e perfil autorizados.</p>
      </form>}
      {state === 'success' && <><p role="status" className="cs-password-status"><CheckCircle2/> Senha atualizada com sucesso.</p><p>Entre com sua conta. Se houver outro usuário conectado neste navegador, utilize uma janela anônima ou encerre a sessão anterior.</p><Link to="/login" className="cs-system-link">Ir para o login</Link></>}
    </section>
  </main>;
}
