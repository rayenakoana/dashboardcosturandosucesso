import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { BrowserRouter, Route, Routes, useLocation } from "react-router-dom";
import { Toaster as Sonner } from "@/components/ui/sonner";
import { TooltipProvider } from "@/components/ui/tooltip";
import { AppSidebar } from "@/components/AppSidebar";
import { Topbar } from "@/components/Topbar";
import { ThemeProvider } from "@/contexts/ThemeContext";
import { AuthProvider } from "@/contexts/AuthContext";
import { ProtectedRoute } from "@/components/ProtectedRoute";
import { AdminRoute } from "@/components/AdminRoute";
import { CSDashAccessV4 } from "@/components/CSDashAccessV4";
import Index from "./pages/Index";
import AnalisesDetalhes from "./pages/AnalisesDetalhes";
import Vendas from "./pages/Vendas";
import InputDiario from "./pages/InputDiario";
import GestaoSafras from "./pages/GestaoSafras";
import CustosMarketing from "./pages/CustosMarketing";
import Metas from "./pages/Metas";
import Configuracoes from "./pages/Configuracoes";
import CSLive from "./pages/CSLive";
import FunilXPTO from "./pages/FunilXPTO";
import { Navigate as CSMapaNavigate } from "react-router-dom";
import Login from "./pages/Login";
import ResetPassword from "./pages/ResetPassword";
import Usuarios from "./pages/admin/Usuarios";
import NotFound from "./pages/NotFound";
import MarketingDashboard from "./pages/MarketingDashboard";
import Perfil from "./pages/Perfil";
import FunilDemo from "./pages/FunilDemo";

const queryClient = new QueryClient();

function Shell() {
  const { pathname } = useLocation();
  const isLive = pathname.startsWith("/live");
  const isAuth = pathname === "/login" || pathname === "/reset-password";

  // Live e auth rodam sem sidebar
  if (isLive) {
    return (
      <Routes>
        <Route path="/live" element={<CSLive />} />
      </Routes>
    );
  }
  if (isAuth) {
    return (
      <Routes>
        <Route path="/login" element={<Login />} />
        <Route path="/reset-password" element={<ResetPassword />} />
      </Routes>
    );
  }

  return (
    <div className="flex h-screen overflow-hidden bg-background">
      <AppSidebar />
      <div className="flex-1 flex flex-col overflow-hidden">
        <Topbar />
        <main className="flex-1 overflow-y-auto px-4 md:px-6 py-5">
          <Routes>
            {/* Públicas */}
            <Route path="/" element={<ProtectedRoute><Index /></ProtectedRoute>} />
            <Route path="/analises" element={<ProtectedRoute><AnalisesDetalhes /></ProtectedRoute>} />
            <Route path="/funil-xpto" element={<FunilXPTO />} />
            {import.meta.env.DEV && <Route path="/funil-demo" element={<FunilDemo />} />}
            <Route path="/mapa" element={<CSMapaNavigate to="/analises?tab=geografico" replace />} />
            <Route path="/marketing" element={<MarketingDashboard />} />

            {/* Admin (protegidas) */}
            <Route path="/admin/comercial"     element={<ProtectedRoute><Vendas /></ProtectedRoute>} />
            <Route path="/admin/input-diario"  element={<ProtectedRoute><InputDiario /></ProtectedRoute>} />
            <Route path="/admin/safras"        element={<ProtectedRoute><GestaoSafras /></ProtectedRoute>} />
            <Route path="/admin/marketing"     element={<ProtectedRoute><CustosMarketing /></ProtectedRoute>} />
            <Route path="/admin/metas"         element={<ProtectedRoute><Metas /></ProtectedRoute>} />
            <Route path="/admin/configuracoes" element={<ProtectedRoute><Configuracoes /></ProtectedRoute>} />
            <Route path="/admin/perfil"        element={<ProtectedRoute><Perfil /></ProtectedRoute>} />
            <Route path="/admin/usuarios"      element={<AdminRoute><Usuarios /></AdminRoute>} />

            <Route path="*" element={<NotFound />} />
          </Routes>
        </main>
      </div>
    </div>
  );
}

const App = () => (
  <ThemeProvider>
    <QueryClientProvider client={queryClient}>
      <AuthProvider>
        <TooltipProvider>
          <Sonner />
          <BrowserRouter>
            <CSDashAccessV4><Shell /></CSDashAccessV4>
          </BrowserRouter>
        </TooltipProvider>
      </AuthProvider>
    </QueryClientProvider>
  </ThemeProvider>
);

export default App;
