import { useState } from "react";
import { GlassCard } from "@/components/GlassCard";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { useCustosMarketing, useAddCusto, useUpdateCusto, useDeleteCusto } from "@/hooks/useCustosMarketing";
import { sendToWebhook } from "@/hooks/useWebhook";
import { Plus, Trash2, DollarSign, Pencil, X } from "lucide-react";
import { toast } from "sonner";
import { CalendarDays } from "lucide-react";
import { Calendar } from "@/components/ui/calendar";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { ptBR } from "date-fns/locale";
import "@/styles/csCustosMarketingExecutiveV11.css";

// CS_DASH_CUSTOS_MARKETING_EXEC_V11
const displayDate = (value: string) => /^\d{4}-\d{2}-\d{2}$/.test(value) ? value.split("-").reverse().join("/") : value;
function CustoDate({ value, onChange, label }: { value: string; onChange: (v: string) => void; label: string }) {
  const [open, setOpen] = useState(false);
  const [y, m, d] = value.split("-").map(Number);
  const parsed = new Date(y, m - 1, d, 12);
  const selected = /^\d{4}-\d{2}-\d{2}$/.test(value) && parsed.getFullYear() === y && parsed.getMonth() === m - 1 && parsed.getDate() === d ? parsed : undefined;
  const choose = (date?: Date) => {
    if (!date) return;
    onChange(`${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`);
    setOpen(false);
  };
  return <Popover open={open} onOpenChange={setOpen}>
    <PopoverTrigger asChild><button type="button" id="cm-data" className="cs-custos-v3-date" aria-label={`${label}: ${selected ? selected.toLocaleDateString("pt-BR") : "não definida"}`} aria-expanded={open}>
      <span>{selected ? selected.toLocaleDateString("pt-BR") : "dd/mm/aaaa"}</span><CalendarDays size={15} aria-hidden="true"/>
    </button></PopoverTrigger>
    <PopoverContent align="start" sideOffset={6} collisionPadding={12} className="cs-custos-v3-calendar cs-custos-v3-scope" aria-label={`Calendário: ${label}`}>
      <div className="cs-custos-v3-calendar-title">{label}</div>
      <Calendar mode="single" selected={selected} defaultMonth={selected ?? new Date()} onSelect={choose} locale={ptBR} showOutsideDays={false} initialFocus
        classNames={{
          months: "cs-custos-v31-cal-months", month: "cs-custos-v31-cal-month",
          caption: "cs-custos-v31-cal-caption", caption_label: "cs-custos-v31-cal-caption-label",
          nav: "cs-custos-v31-cal-nav", nav_button: "cs-custos-v31-cal-nav-button",
          nav_button_previous: "cs-custos-v31-cal-prev", nav_button_next: "cs-custos-v31-cal-next",
          table: "cs-custos-v31-cal-table", head: "cs-custos-v31-cal-head", tbody: "cs-custos-v31-cal-body",
          head_cell: "cs-custos-v3-cal-week", row: "cs-custos-v3-cal-row", head_row: "cs-custos-v3-cal-row",
          cell: "cs-custos-v3-cal-cell", day: "cs-custos-v3-cal-day", day_selected: "cs-custos-v3-cal-selected",
          day_today: "cs-custos-v3-cal-today", day_hidden: "invisible", day_disabled: "cs-custos-v31-cal-disabled"
        }}/>
      <div className="cs-custos-v3-calendar-footer"><button type="button" onClick={() => { onChange(""); setOpen(false); }}>Limpar data</button><button type="button" onClick={() => choose(new Date())}>Hoje</button></div>
    </PopoverContent>
  </Popover>;
}


const CATEGORIAS = ["Ads", "Software", "Equipe"];

const initialForm = { data: new Date().toISOString().split("T")[0], categoria: "", nome_item: "", produto: "", valor: "" };

export default function CustosMarketing() {
  const { data: custos = [] } = useCustosMarketing();
  const addCusto = useAddCusto();
  const updateCusto = useUpdateCusto();
  const deleteCusto = useDeleteCusto();

  const [editingId, setEditingId] = useState<string | null>(null);
  const [custoForm, setCustoForm] = useState(initialForm);

  const resetForm = () => {
    setCustoForm({ ...initialForm, data: new Date().toISOString().split("T")[0] });
    setEditingId(null);
  };

  const handleEdit = (c: any) => {
    setEditingId(c.id);
    setCustoForm({
      data: c.data,
      categoria: c.categoria,
      nome_item: c.nome_item,
      produto: c.produto || "",
      valor: String(c.valor),
    });
  };

  const handleCusto = () => {
    if (!custoForm.categoria || !custoForm.nome_item.trim()) { toast.error("Preencha todos os campos"); return; }
    const payload = { ...custoForm, valor: Number(custoForm.valor) || 0 };

    if (editingId) {
      updateCusto.mutate({ id: editingId, ...payload } as any, {
        onSuccess: () => {
          sendToWebhook("custo_marketing_atualizado", { id: editingId, ...payload });
          toast.success("Custo atualizado");
          resetForm();
        },
        onError: () => toast.error("Erro ao atualizar custo"),
      });
    } else {
      addCusto.mutate(payload, {
        onSuccess: () => {
          sendToWebhook("custo_marketing", payload);
          toast.success("Custo adicionado");
          resetForm();
        },
        onError: () => toast.error("Erro ao adicionar custo"),
      });
    }
  };

  return (
    <div className="cs-custos-v1 cs-custos-v3-scope">
      <header className="cs-custos-v1-header">
        <h1>Custos de <span>Marketing</span></h1>
        <p>Painel executivo · Gestão de investimentos e custos de marketing</p>
      </header>

      <GlassCard className="cs-custos-v1-card">
        <div className="cs-custos-heading">
          <div className="flex items-center gap-2 min-w-0">
            <DollarSign className="h-5 w-5 text-primary" />
            <h2>{editingId ? "Editando Gasto" : "Novo Gasto"}</h2>
          </div>
          {editingId && (
            <Button variant="ghost" size="sm" className="gap-1 text-xs text-muted-foreground" onClick={resetForm}>
              <X className="h-3.5 w-3.5" /> Cancelar
            </Button>
          )}
        </div>
        <div className="cs-custos-v1-form">
          <div><Label htmlFor="cm-data">Data</Label><CustoDate label="Data do gasto" value={custoForm.data} onChange={v => setCustoForm(f => ({ ...f, data: v }))} /></div>
          <div><Label htmlFor="cm-categoria">Categoria</Label>
            <Select value={custoForm.categoria} onValueChange={v => setCustoForm(f => ({ ...f, categoria: v }))}>
              <SelectTrigger id="cm-categoria" className="bg-muted/50"><SelectValue placeholder="Selecione" /></SelectTrigger>
              <SelectContent className="cs-custos-v3-select-menu cs-custos-v3-scope" align="start" sideOffset={6} collisionPadding={12}>{CATEGORIAS.map(c => <SelectItem key={c} value={c}>{c}</SelectItem>)}</SelectContent>
            </Select>
          </div>
          <div><Label htmlFor="cm-item">Ferramenta / Canal</Label><Input id="cm-item" value={custoForm.nome_item} onChange={e => setCustoForm(f => ({ ...f, nome_item: e.target.value }))} placeholder="Ex: Meta Ads, n8n..." className="bg-muted/50" /></div>
          <div><Label htmlFor="cm-produto">Produto</Label><Input id="cm-produto" value={custoForm.produto} onChange={e => setCustoForm(f => ({ ...f, produto: e.target.value }))} placeholder="Ex: Mentoria, Curso..." className="bg-muted/50" /></div>
          <div><Label htmlFor="cm-valor">Valor (R$)</Label><Input id="cm-valor" type="number" step="any" inputMode="decimal" value={custoForm.valor} onChange={e => setCustoForm(f => ({ ...f, valor: e.target.value }))} className="bg-muted/50" placeholder="0,00" /></div>
          <div className="flex items-end">
            <Button onClick={handleCusto} disabled={addCusto.isPending || updateCusto.isPending} className="cs-custos-v1-save w-full gap-1">
              {editingId ? <><Pencil className="h-4 w-4" /> Atualizar</> : <><Plus className="h-4 w-4" /> Salvar</>}
            </Button>
          </div>
        </div>
      </GlassCard>
      <GlassCard className="cs-custos-v1-standalone">
        <div className="cs-custos-v1-tablehead">
          <div><h2>Histórico de gastos</h2><p>Registros de custos de marketing · selecione para editar</p></div>
          <span className="cs-custos-count">{custos.length.toLocaleString("pt-BR")} registros carregados</span>
        </div>
        <div className="cs-custos-v1-scroll" tabIndex={0} role="region" aria-label="Histórico de gastos, tabela com rolagem">
          <Table>
            <TableHeader>
              <TableRow className="border-border hover:bg-transparent">
                <TableHead>Data</TableHead>
                <TableHead>Categoria</TableHead>
                <TableHead>Ferramenta / Canal</TableHead>
                <TableHead>Produto</TableHead>
                <TableHead>Valor</TableHead>
                <TableHead className="w-20">Ações</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {custos.length === 0 ? (
                <TableRow><TableCell colSpan={6} className="text-center text-muted-foreground py-6">Nenhum custo cadastrado</TableCell></TableRow>
              ) : custos.map(c => (
                <TableRow key={c.id} className={`border-border cursor-pointer hover:bg-muted/30 ${editingId === c.id ? "cs-custos-editing" : ""}`} onClick={() => handleEdit(c)}>
                  <TableCell className="text-muted-foreground">{displayDate(c.data)}</TableCell>
                  <TableCell><span className="cs-custos-category" data-category={c.categoria}>{c.categoria}</span></TableCell>
                  <TableCell className="font-medium">{c.nome_item}</TableCell>
                  <TableCell className="text-muted-foreground">{(c as any).produto || "—"}</TableCell>
                  <TableCell>{Number(c.valor).toLocaleString("pt-BR", { style: "currency", currency: "BRL" })}</TableCell>
                  <TableCell>
                    <div className="flex gap-1">
                      <Button variant="ghost" size="icon" className="h-7 w-7 text-muted-foreground hover:text-primary" title="Editar gasto" aria-label="Editar gasto"
                        onClick={(e) => { e.stopPropagation(); handleEdit(c); }}>
                        <Pencil className="h-3.5 w-3.5" />
                      </Button>
                      <Button variant="ghost" size="icon" className="h-7 w-7 text-muted-foreground hover:text-destructive" title="Excluir gasto" aria-label="Excluir gasto"
                        onClick={(e) => { e.stopPropagation(); deleteCusto.mutate(c.id, { onSuccess: () => toast.success("Removido"), onError: () => toast.error("Erro ao remover") }); }}>
                        <Trash2 className="h-3.5 w-3.5" />
                      </Button>
                    </div>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      </GlassCard>
    </div>
  );
}
