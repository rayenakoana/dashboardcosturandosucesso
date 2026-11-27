import { useState, FormEvent } from "react";
import { useNavigate, Navigate, Link } from "react-router-dom";
import { useAuth } from "@/contexts/AuthContext";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Lock, Loader2, Eye, EyeOff, Mail, ShieldCheck, ArrowRight } from "lucide-react";
import brandSymbol from "@/assets/csdash-brand/csdash-symbol.png";
import brandWordmark from "@/assets/csdash-brand/csdash-wordmark-dark.png";
import loginArt from "@/assets/csdash-brand/csdash-login-threads-v12.svg";
import "@/styles/csLoginExecutiveV11.css";
import "@/styles/csLoginExecutiveV12.css";

export default function Login() {
  const { user, signIn } = useAuth();
  const navigate = useNavigate();
  const [email, setEmail] = useState("");
  const [senha, setSenha] = useState("");
  const [mostrarSenha, setMostrarSenha] = useState(false);
  const [erro, setErro] = useState<string | null>(null);
  const [enviando, setEnviando] = useState(false);

  if (user) return <Navigate to="/" replace />;

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setErro(null);
    setEnviando(true);
    const { error } = await signIn(email, senha);
    setEnviando(false);
    if (error) {
      setErro("Email ou senha incorretos.");
      return;
    }
    navigate("/", { replace: true });
  }

  return (
    <main className="cs-login-v1 cs-login-v12">
      <section className="cl-brand-panel cs-login-v12-hero" aria-label="Costurando Sucesso">
        <img className="cl-art" src={loginArt} alt="" aria-hidden="true" />
        <div className="cl-brand">
          <img className="cl-symbol" src={brandSymbol} alt="" />
          <div className="cl-brand-type"><img className="cl-wordmark" src={brandWordmark} alt="CS Dash" /><span>COSTURANDO SUCESSO</span></div>
        </div>
        <div className="cl-hero"><h1 className="cs-login-v12-headline">Gestão conectada.<br /><span>Decisões inteligentes.</span></h1>
<p className="cs-login-v12-description">Dados, indicadores e operações em um só lugar.</p></div>
        <div className="cl-brand-foot" aria-hidden="true" />
      </section>
      <section className="cl-right cs-login-v12-auth" aria-label="Login">
        <div className="cl-content cs-login-v12-wrap">
          <div className="cl-brand cl-mobile">
            <img className="cl-symbol" src={brandSymbol} alt="" />
            <div className="cl-brand-type"><img className="cl-wordmark" src={brandWordmark} alt="CS Dash" /><span>COSTURANDO SUCESSO</span></div>
          </div>
          <div className="cl-access"><ShieldCheck size={15} aria-hidden="true" /> Área administrativa</div>
          <h2 className="cl-title cs-login-v12-title">Acesse seu painel</h2>
          <div className="cl-form">
          <form onSubmit={handleSubmit} className="flex flex-col gap-5 cs-login-v12-form cs-login-v12-card">
            <div className="flex flex-col gap-1.5">
              <Label htmlFor="email">E-mail</Label>
              <div className="cl-input-wrap"><Mail className="cl-input-icon" aria-hidden="true" />
              <Input
                id="email"
                type="email"
                autoComplete="username"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="seu@email.com"
                required
                className="h-10"
              />
              </div>
            </div>
            <div className="flex flex-col gap-1.5">
              <div className="flex items-center justify-between">
                <Label htmlFor="senha">Senha</Label>
                <Link
                  to="/reset-password"
                  className="cl-forgot transition-colors"
                >
                  Esqueceu a senha?
                </Link>
              </div>
              <div className="relative cl-input-wrap"><Lock className="cl-input-icon" aria-hidden="true" />
                <Input
                  id="senha"
                  type={mostrarSenha ? "text" : "password"}
                  autoComplete="current-password"
                  value={senha}
                  onChange={(e) => setSenha(e.target.value)}
                  placeholder="••••••••"
                  required
                  className="h-10 pr-10"
                />
                <button
                  type="button"
                  onClick={() => setMostrarSenha((v) => !v)}
                  className="absolute top-1/2 -translate-y-1/2 cl-eye transition-colors"
                  aria-label={mostrarSenha ? "Ocultar senha" : "Mostrar senha"}
                >
                  {mostrarSenha ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                </button>
              </div>
            </div>
            {erro && (
              <p role="alert" className="text-sm cl-error border rounded-lg px-3 py-2">
                {erro}
              </p>
            )}
            <Button
              type="submit"
              disabled={enviando}
              className="mt-1 cl-submit"
            >
              {enviando ? (
                <span className="flex items-center gap-2">
                  <Loader2 className="h-4 w-4 animate-spin" />
                  Entrando…
                </span>
              ) : (
                <span className="flex items-center gap-2">Entrar <ArrowRight size={17} aria-hidden="true" /></span>
              )}
            </Button>
          </form>
          </div>
          <p className="cl-security"><Lock size={14} aria-hidden="true" /> Acesso restrito à equipe Costurando Sucesso</p>
        </div>
      </section>
    </main>
  );
}
