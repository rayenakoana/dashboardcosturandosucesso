import "@/styles/csSistemaExecutiveV1.css";
import { Link as RouterLink } from "react-router-dom";
import { useAuth } from "@/contexts/AuthContext";
import { useState } from "react";
import { GlassCard } from "@/components/GlassCard";
import { Input } from "@/components/ui/input";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { CONFIG_TIPOS, ConfigTipo, useConfiguracoes, useAddConfiguracao, useDeleteConfiguracao, useUpdateConfiguracaoVisibilidade } from "@/hooks/useConfiguracoes";
import { Switch } from "@/components/ui/switch";
import { useQueryClient } from "@tanstack/react-query";
import { useWebhookUrl } from "@/hooks/useWebhook";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogTrigger } from "@/components/ui/dialog";
import { Label } from "@/components/ui/label";
import { Plus, Trash2, Upload, Link, Download, Users, ArrowRight } from "lucide-react";
import { toast } from "sonner";
import { supabase } from "@/integrations/supabase/client";
import { cn } from "@/lib/utils";
import { SDRsConfigSection } from "@/components/SDRsConfigSection";



export default function Configuracoes() {
  const { user } = useAuth();
  const [search, setSearch] = useState("");
  const [activeTab, setActiveTab] = useState<ConfigTipo>("Funil");
  const [newValue, setNewValue] = useState("");
  const { data: items = [], isLoading } = useConfiguracoes(activeTab);
  const visibleItems = items.filter(i => i.valor.toLocaleLowerCase("pt-BR").includes(search.trim().toLocaleLowerCase("pt-BR")));
  const addMutation = useAddConfiguracao();
  const deleteMutation = useDeleteConfiguracao();
  const visibilidadeMutation = useUpdateConfiguracaoVisibilidade();
  const { url: webhookUrl, save: saveWebhook } = useWebhookUrl();
  const [webhookInput, setWebhookInput] = useState(webhookUrl);

  const [importOpen, setImportOpen] = useState(false);
  const [importTipo, setImportTipo] = useState<ConfigTipo>("Funil");
  const [importText, setImportText] = useState("");

  const handleAdd = () => {
    const v = newValue.trim();
    if (!v) return;
    if (items.some(i => i.valor.toLowerCase() === v.toLowerCase())) {
      toast.error("Item já existe");
      return;
    }
    addMutation.mutate({ tipo: activeTab, valor: v }, {
      onSuccess: () => { setNewValue(""); toast.success("Item adicionado"); },
      onError: () => toast.error("Erro ao adicionar"),
    });
  };

  const handleDelete = (id: string) => {
    deleteMutation.mutate(id, {
      onSuccess: () => toast.success("Item removido"),
      onError: () => toast.error("Erro ao remover"),
    });
  };

  const handleToggleVisibilidade = (id: string, visivelAtual: boolean) => {
    visibilidadeMutation.mutate({ id, visivel: !visivelAtual }, {
      onSuccess: () => toast.success(!visivelAtual ? "Funil visível no dashboard" : "Funil ocultado do dashboard"),
      onError: () => toast.error("Erro ao atualizar visibilidade"),
    });
  };

  const handleBulkImport = async () => {
    const lines = importText.split("\n").map(l => l.trim()).filter(Boolean);
    if (lines.length === 0) { toast.error("Nenhum item para importar"); return; }
    let count = 0;
    for (const valor of lines) {
      try {
        await addMutation.mutateAsync({ tipo: importTipo, valor });
        count++;
      } catch { /* skip duplicates */ }
    }
    toast.success(`${count} itens importados para ${importTipo}`);
    setImportText("");
    setImportOpen(false);
  };

  const handleSaveWebhook = () => {
    saveWebhook(webhookInput.trim());
    toast.success("URL do Webhook salva");
  };

  const handleExportCSV = async () => {
    try {
      const { data, error } = await supabase.from("vendas").select("*").order("data_entrada", { ascending: false });
      if (error) throw error;
      if (!data || data.length === 0) { toast.error("Nenhum dado para exportar"); return; }

      const headers = Object.keys(data[0]);
      const csv = [
        headers.join(","),
        ...data.map(row => headers.map(h => {
          const val = (row as any)[h];
          const str = val === null || val === undefined ? "" : String(val);
          return str.includes(",") || str.includes('"') ? `"${str.replace(/"/g, '""')}"` : str;
        }).join(","))
      ].join("\n");

      const blob = new Blob(["\uFEFF" + csv], { type: "text/csv;charset=utf-8;" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `cs-dash-vendas-${new Date().toISOString().split("T")[0]}.csv`;
      a.click();
      URL.revokeObjectURL(url);
      toast.success("CSV exportado com sucesso");
    } catch {
      toast.error("Erro ao exportar dados");
    }
  };

  return (
    <div className="cs-system-v1 cs-settings-v1">
      <div className="cs-system-header flex items-center justify-between flex-wrap gap-3">
        <div>
          <h1 data-cs-typo-v3="page-title" className="text-3xl font-bold tracking-tight">Configura<span>ções</span></h1>
          <p data-cs-typo-v3="page-subtitle" className="text-muted-foreground text-sm mt-1">Painel administrativo · cadastros, equipe e integrações</p>
        </div>
        <div className="flex gap-2 flex-wrap">
          <Button variant="outline" className="gap-1 border-border" onClick={handleExportCSV}>
            <Download className="h-4 w-4" /> Exportar Base (CSV)
          </Button>
          <Dialog open={importOpen} onOpenChange={setImportOpen}>
            <DialogTrigger asChild>
              <Button variant="outline" className="gap-1 border-border">
                <Upload className="h-4 w-4" /> Importar Opções
              </Button>
            </DialogTrigger>
            <DialogContent className="cs-system-v1 cs-system-dialog bg-card border-border max-w-lg">
              <DialogHeader><DialogTitle>Importar Opções em Massa</DialogTitle></DialogHeader>
              <p className="text-sm text-muted-foreground">Cole a lista da sua planilha (um item por linha) e selecione a categoria.</p>
              <div className="grid gap-3 py-2">
                <div>
                  <Label>Categoria</Label>
                  <Tabs value={importTipo} onValueChange={v => setImportTipo(v as ConfigTipo)}>
                    <TabsList className="bg-muted/50 flex-wrap h-auto gap-1">
                      {CONFIG_TIPOS.map(t => (
                        <TabsTrigger key={t} value={t} className="data-[state=active]:bg-primary data-[state=active]:text-primary-foreground text-xs">{t}</TabsTrigger>
                      ))}
                    </TabsList>
                  </Tabs>
                </div>
                <div>
                  <Label>Itens (um por linha)</Label>
                  <Textarea value={importText} onChange={e => setImportText(e.target.value)} placeholder={"Item 1\nItem 2\nItem 3"} className="bg-muted/50 border-border min-h-[150px] font-mono text-sm" />
                </div>
                <Button onClick={handleBulkImport} disabled={addMutation.isPending} className="w-full bg-primary hover:bg-primary/90">
                  Importar {importText.split("\n").filter(l => l.trim()).length} itens
                </Button>
              </div>
            </DialogContent>
          </Dialog>
        </div>
      </div>

      <section className="cs-system-panel cs-access-panel cs-access-permanent" aria-labelledby="cs-access-heading">
        <div className="cs-access-copy">
          <div className="cs-access-title"><Users className="h-4 w-4" aria-hidden="true" /><h2 id="cs-access-heading">Usuários e acessos</h2></div>
          <p>Contas do sistema e administração de acessos. Independente do cadastro de SDRs.</p>
          <div className="cs-access-status" role="status" data-admin={user?.app_metadata?.role === "admin"}>
            <span aria-hidden="true" />{user?.app_metadata?.role === "admin" ? "Sessão com perfil administrador" : "Sessão sem perfil administrador · acesso restrito"}
          </div>
        </div>
        <div className="cs-access-actions">
          <RouterLink className="cs-system-link" to="/admin/perfil">Meu perfil</RouterLink>
          <RouterLink className="cs-system-link cs-access-primary" to="/admin/usuarios">Gestão de usuários <ArrowRight className="h-4 w-4" aria-hidden="true" /></RouterLink>
        </div>
      </section>
      <div className="cs-system-grid">
      <div className="cs-settings-stack">
      <GlassCard className="cs-system-panel cs-system-webhook">
        <div className="flex items-center gap-2 mb-3">
          <Link className="h-4 w-4 text-primary" />
          <h3 className="font-semibold text-sm">Webhook (Saída de Dados)</h3>
        </div>
        <p className="text-xs text-muted-foreground mb-3">Toda vez que salvar um formulário, o app enviará um JSON para esta URL (n8n, Make, etc.)</p>
        <div className="flex gap-2 flex-col sm:flex-row">
          <Input value={webhookInput} onChange={e => setWebhookInput(e.target.value)} placeholder="https://hooks.n8n.cloud/webhook/..." className="bg-muted/50 border-border font-mono text-xs" />
          <Button onClick={handleSaveWebhook} className="shrink-0 bg-primary hover:bg-primary/90">Salvar</Button>
        </div>
      </GlassCard>




      <section className="cs-system-sdr"><SDRsConfigSection /></section>
      </div>

      <GlassCard className="cs-system-panel cs-system-catalog">
        <h2>Cadastros do sistema</h2>
        <p className="cs-system-description">Gerencie as opções utilizadas nos formulários e filtros.</p>
        <Tabs value={activeTab} onValueChange={(v) => { setActiveTab(v as ConfigTipo); setSearch(""); setNewValue(""); }}>
          <TabsList className="bg-muted/50 mb-6 flex-wrap h-auto gap-1">
            {CONFIG_TIPOS.map(tipo => (
              <TabsTrigger key={tipo} value={tipo} className="data-[state=active]:bg-primary data-[state=active]:text-primary-foreground text-xs">{tipo}</TabsTrigger>
            ))}
          </TabsList>
          {CONFIG_TIPOS.map(tipo => (
            <TabsContent key={tipo} value={tipo}>
              <div className="flex gap-2 mb-4">
                <Input placeholder={`Novo ${tipo.toLowerCase()}...`} value={newValue} onChange={e => setNewValue(e.target.value)} onKeyDown={e => e.key === "Enter" && handleAdd()} className="bg-muted/50 border-border" />
                <Button onClick={handleAdd} disabled={addMutation.isPending} className="gap-1 bg-primary hover:bg-primary/90">
                  <Plus className="h-4 w-4" /> Adicionar
                </Button>
              </div>
              {tipo === "Funil" && (
                <p className="text-xs text-muted-foreground mb-3">
                  Use o interruptor para mostrar ou esconder um funil em todo o dashboard (filtros, gráficos e listas), sem perder o histórico dele.
                </p>
              )}
              <div className="cs-system-search">
                <Input aria-label="Buscar cadastro" placeholder="Buscar nesta lista..." value={search} onChange={e => setSearch(e.target.value)} />
                {!isLoading && <span>{visibleItems.length} de {items.length} itens</span>}
              </div>
              {isLoading ? (
                <p className="text-muted-foreground text-sm">Carregando...</p>
              ) : visibleItems.length === 0 ? (
                <p className="text-muted-foreground text-sm">{items.length ? "Nenhum item encontrado" : "Nenhum item cadastrado"}</p>
              ) : (
                <div className="cs-system-list space-y-1.5">
                  {visibleItems.map(item => {
                    const visivel = (item as any).visivel !== false;
                    return (
                      <div key={item.id} className="flex items-center justify-between py-2 px-3 rounded-lg bg-muted/30 hover:bg-muted/50 transition-colors group">
                        <span className={cn("text-sm", tipo === "Funil" && !visivel && "text-muted-foreground line-through")}>{item.valor}</span>
                        <div className="flex items-center gap-3">
                          {tipo === "Funil" && (
                            <div className="flex items-center gap-2">
                              <Label htmlFor={`vis-${item.id}`} className="text-xs text-muted-foreground">{visivel ? "Visível" : "Oculto"}</Label>
                              <Switch
                                id={`vis-${item.id}`}
                                checked={visivel}
                                onCheckedChange={() => handleToggleVisibilidade(item.id, visivel)}
                                disabled={visibilidadeMutation.isPending}
                              />
                            </div>
                          )}
                          <Button variant="ghost" size="icon" aria-label={`Excluir ${item.valor}`} className="h-7 w-7 text-muted-foreground hover:text-destructive" onClick={() => handleDelete(item.id)} disabled={deleteMutation.isPending}>
                            <Trash2 className="h-3.5 w-3.5" />
                          </Button>
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </TabsContent>
          ))}
        </Tabs>
      </GlassCard>
      </div>
    </div>
  );
}
