import "@/styles/csSistemaExecutiveV1.css";
import { Navigate, Link } from "react-router-dom";
import { useAuth } from "@/contexts/AuthContext";
import { Loader2, ShieldAlert } from "lucide-react";

/**
 * Guarda de rota para páginas exclusivas de administradores.
 *
 * Verifica `user.app_metadata.role === "admin"` no objeto de sessão local.
 * Esta verificação é feita sobre o JWT decodificado no browser e serve
 * APENAS para UX (ocultar a interface de não-admins).
 *
 * A autorização real e confiável está na Edge Function admin-criar-usuario,
 * que valida o JWT no servidor Supabase e verifica app_metadata.role lá.
 * Um JWT adulterado seria rejeitado pelo servidor mesmo que este guard
 * fosse contornado.
 */
export function AdminRoute({ children }: { children: React.ReactNode }) {
  const { user, loading } = useAuth();

  if (loading) {
    return (
      <div className="flex items-center justify-center h-[60vh]">
        <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
      </div>
    );
  }

  if (!user) {
    return <Navigate to="/login" replace />;
  }

  if (user.app_metadata?.role !== "admin") {
    return (
      <div className="cs-system-v1 cs-admin-denied">
        <header className="cs-system-header">
          <h1 data-cs-typo-v3="page-title">Gestão de <span>Usuários</span></h1>
          <p data-cs-typo-v3="page-subtitle">Painel administrativo · controle de acesso</p>
        </header>
        <section className="cs-system-panel" aria-labelledby="cs-denied-title">
          <div className="cs-access-title"><ShieldAlert className="h-5 w-5" aria-hidden="true" /><h2 id="cs-denied-title">Acesso administrativo necessário</h2></div>
          <p className="cs-system-description">A sessão atual não possui a identificação de administrador exigida pelo sistema. Se sua autorização foi alterada recentemente, encerre a sessão e entre novamente. Caso contrário, solicite a revisão a um administrador autorizado.</p>
          <div className="cs-access-actions">
            <Link className="cs-system-link" to="/admin/configuracoes">Voltar a Configurações</Link>
            <Link className="cs-system-link" to="/admin/perfil">Meu perfil</Link>
          </div>
        </section>
      </div>
    );
  }

  return <>{children}</>;
}
