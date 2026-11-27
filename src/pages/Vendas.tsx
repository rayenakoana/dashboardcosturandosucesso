import { useEffect, useMemo, useRef, useState } from "react";
import * as DialogPrimitive from "@radix-ui/react-dialog";
import { Calendar } from "@/components/ui/calendar";
import { ptBR } from "date-fns/locale";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Button } from "@/components/ui/button";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { Sheet, SheetContent, SheetHeader, SheetTitle, SheetFooter, SheetTrigger, SheetClose } from "@/components/ui/sheet";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { useVendas, useAddVenda, useUpdateVenda, useDeleteVenda } from "@/hooks/useVendas";
import { useConfiguracoes } from "@/hooks/useConfiguracoes";
import { useRdCatalogo } from "@/hooks/useRdCatalogo";
import { Command, CommandEmpty, CommandGroup, CommandInput, CommandItem, CommandList } from "@/components/ui/command";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { sendToWebhook } from "@/hooks/useWebhook";
import {
  Plus, Trash2, Pencil, ArrowUpDown, ArrowUp, ArrowDown, Search, X, Filter,
  Layers, Handshake, BarChart3, Target, ChevronLeft, ChevronRight,
  CalendarDays, UserRound, Briefcase, BadgeCheck, Save, Check, ChevronsUpDown,
} from "lucide-react";
import { toast } from "sonner";
import "@/styles/csVendasExecutiveV2.css";
import "@/styles/csVendasExecutiveV3.css";

const STATUS_OPTIONS = ["Lead", "MQL", "Reunião", "Fechado", "Perdido"] as const;
const today = () => {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
};
const initialForm = () => ({
  nome_cliente: "", empresa: "", email_cliente: "", responsavel: "",
  segmento: "", produto: "", funil: "", origem: "", campanha: "", valor: "",
  status: "Fechado", motivo_perda: "", is_renovacao: false,
  data_entrada: today(), data_fechamento: "",
});
type FormValues = ReturnType<typeof initialForm>;
type SortKey = "nome_cliente" | "empresa" | "status" | "produto" | "funil" | "responsavel" | "valor" | "data_entrada" | "data_fechamento" | "ciclo";
type DateField = "data_fechamento" | "data_entrada";
const currency = (v: unknown) => Number(v || 0).toLocaleString("pt-BR", { style: "currency", currency: "BRL" });
const dateLabel = (date?: string | null) => {
  if (!date) return "—";
  const [year, month, day] = date.split("-");
  return year && month && day ? `${day}/${month}/${year.slice(-2)}` : "—";
};
const cycleDays = (start?: string | null, end?: string | null) => {
  if (!start || !end) return null;
  const diff = Math.round((new Date(`${end}T12:00:00`).getTime() - new Date(`${start}T12:00:00`).getTime()) / 86400000);
  return Number.isFinite(diff) ? Math.max(0, diff) : null;
};

// CS Dash V3 — controles exclusivos da Central de Vendas.
type SalesOption = { value: string; label: string; disabled?: boolean };
const foldSales = (s: string) => s.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLocaleLowerCase("pt-BR");
function SalesPicker({ value, onChange, options, label, placeholder = "Selecione", freeText = false }: {
  value: string; onChange: (v: string) => void; options: SalesOption[];
  label: string; placeholder?: string; freeText?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const selected = options.find(o => o.value === value);
  const rows: SalesOption[] = value && !selected ? [{ value, label: freeText ? value : `${value} (histórico)` }, ...options] : options;
  const q = foldSales(query.trim());
  const matches = rows.filter(o => foldSales(o.label).includes(q));
  const custom = freeText && query.trim() && !rows.some(o => foldSales(o.value) === q);
  const choose = (v: string) => { onChange(v); setOpen(false); };
  return <Popover open={open} onOpenChange={next => { setOpen(next); if (next) setQuery(""); }}>
    <PopoverTrigger asChild><button type="button" className="cs-sales__select cs-sales-v3-picker" aria-label={`${label}: ${selected?.label || value || placeholder}`} aria-expanded={open}>
      <span title={selected?.label || value}>{selected?.label || value || placeholder}</span><ChevronsUpDown size={15} aria-hidden="true"/>
    </button></PopoverTrigger>
    <PopoverContent align="start" sideOffset={6} collisionPadding={12} className="cs-sales-v3-menu cs-sales-v3-scope" aria-label={label}>
      <Command shouldFilter={false} loop>
        <CommandInput value={query} onValueChange={setQuery} placeholder={`Buscar ${label.toLocaleLowerCase("pt-BR")}...`} aria-label={`Buscar ${label}`}/>
        <CommandList>
          <CommandEmpty>Nenhuma opção encontrada.</CommandEmpty>
          <CommandGroup>
            {matches.map((o, i) => <CommandItem key={o.value} value={`option-${i}-${o.value}`} disabled={o.disabled} onSelect={() => choose(o.value)}>
              <Check size={15} className={o.value === value ? "cs-sales-v3-check" : "cs-sales-v3-check cs-sales-v3-check-hidden"}/><span>{o.label}</span>
            </CommandItem>)}
            {custom && <CommandItem value="__cs_custom_owner__" onSelect={() => choose(query.trim())}><Plus size={15}/><span>Usar “{query.trim()}”</span></CommandItem>}
            {freeText && value && <CommandItem value="__cs_clear_owner__" onSelect={() => choose("")}><X size={15}/><span>Limpar responsável</span></CommandItem>}
          </CommandGroup>
        </CommandList>
      </Command>
    </PopoverContent>
  </Popover>;
}
function SalesDate({ value, onChange, label }: { value: string; onChange: (v: string) => void; label: string }) {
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
    <PopoverTrigger asChild><button type="button" className="cs-sales-v3-date" aria-label={`${label}: ${selected ? selected.toLocaleDateString("pt-BR") : "não definida"}`} aria-expanded={open}>
      <span>{selected ? selected.toLocaleDateString("pt-BR") : "dd/mm/aaaa"}</span><CalendarDays size={15} aria-hidden="true"/>
    </button></PopoverTrigger>
    <PopoverContent align="start" sideOffset={6} collisionPadding={12} className="cs-sales-v3-calendar cs-sales-v3-scope" aria-label={`Calendário: ${label}`}>
      <div className="cs-sales-v3-calendar-title">{label}</div>
      <Calendar mode="single" selected={selected} defaultMonth={selected ?? new Date()} onSelect={choose} locale={ptBR} showOutsideDays={false} initialFocus
        classNames={{
          months: "cs-sales-v31-cal-months", month: "cs-sales-v31-cal-month",
          caption: "cs-sales-v31-cal-caption", caption_label: "cs-sales-v31-cal-caption-label",
          nav: "cs-sales-v31-cal-nav", nav_button: "cs-sales-v31-cal-nav-button",
          nav_button_previous: "cs-sales-v31-cal-prev", nav_button_next: "cs-sales-v31-cal-next",
          table: "cs-sales-v31-cal-table", head: "cs-sales-v31-cal-head", tbody: "cs-sales-v31-cal-body",
          head_cell: "cs-sales-v3-cal-week", row: "cs-sales-v3-cal-row", head_row: "cs-sales-v3-cal-row",
          cell: "cs-sales-v3-cal-cell", day: "cs-sales-v3-cal-day", day_selected: "cs-sales-v3-cal-selected",
          day_today: "cs-sales-v3-cal-today", day_hidden: "invisible", day_disabled: "cs-sales-v31-cal-disabled"
        }}/>
      <div className="cs-sales-v3-calendar-footer"><button type="button" onClick={() => { onChange(""); setOpen(false); }}>Limpar data</button><button type="button" onClick={() => choose(new Date())}>Hoje</button></div>
    </PopoverContent>
  </Popover>;
}

export default function Vendas() {
  const { data: vendas = [], isLoading: loadingVendas, isError: errorVendas } = useVendas();
  const addMutation = useAddVenda();
  const updateMutation = useUpdateVenda();
  const deleteMutation = useDeleteVenda();
  const { data: funis = [] } = useConfiguracoes("Funil");
  const { data: produtos = [] } = useConfiguracoes("Produto");
  // Catálogos RD CRM usados SOMENTE no formulário Nova Venda.
  // A listagem e seus filtros seguem usando os valores históricos do CS Dash.
  const { data: rdFunis = [], isError: rdFunisError } = useRdCatalogo("Funil");
  const { data: rdProdutos = [], isError: rdProdutosError } = useRdCatalogo("Produto");
  const { data: rdCampanhas = [], isError: rdCampanhasError } = useRdCatalogo("Campanha");
  const { data: rdOrigens = [], isError: rdOrigensError } = useRdCatalogo("Origem");
  const { data: rdSegmentos = [], isError: rdSegmentosError } = useRdCatalogo("Segmento");
  const { data: motivos = [] } = useConfiguracoes("Motivo de Perda");

  const [drawerOpen, setDrawerOpen] = useState(false);
  const returnFocus = useRef<HTMLElement | null>(null);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<{ id: string; nome: string } | null>(null);
  const [form, setForm] = useState<FormValues>(initialForm);
  const setField = <K extends keyof FormValues>(k: K, v: FormValues[K]) => setForm(f => ({ ...f, [k]: v }));

  const [search, setSearch] = useState("");
  const [dateStart, setDateStart] = useState("");
  const [dateEnd, setDateEnd] = useState("");
  const [dateField, setDateField] = useState<DateField>("data_fechamento");
  const [filterOwner, setFilterOwner] = useState("all");
  const [filterProduct, setFilterProduct] = useState("all");
  const [filterStatus, setFilterStatus] = useState("all");
  const [filterPipelines, setFilterPipelines] = useState<string[]>([]);
  const [sortKey, setSortKey] = useState<SortKey>("data_entrada");
  const [sortDir, setSortDir] = useState<"asc" | "desc">("desc");
  const [page, setPage] = useState(1);

  const availableOwners = useMemo(() =>
    Array.from(new Set(vendas.map(v => v.responsavel).filter((v): v is string => !!v))).sort(), [vendas]);
  const availableProducts = useMemo(() =>
    Array.from(new Set([...produtos.map(p => p.valor), ...funis.map(f => f.valor), ...vendas.flatMap(v => [v.produto, v.funil]).filter((x): x is string => !!x)])).sort(),
    [produtos, funis, vendas]);
  const visiblePipelines = funis.filter(f => (f as any).visivel !== false);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    const found = vendas.filter(v => {
      if (q && ![v.nome_cliente, v.empresa, v.produto].some(x => String(x || "").toLowerCase().includes(q))) return false;
      const d = v[dateField];
      if ((dateStart || dateEnd) && (!d || (dateStart && d < dateStart) || (dateEnd && d > dateEnd))) return false;
      if (filterOwner !== "all" && v.responsavel !== filterOwner) return false;
      if (filterStatus !== "all" && v.status !== filterStatus) return false;
      if (filterProduct !== "all" && v.produto !== filterProduct && v.funil !== filterProduct) return false;
      if (filterPipelines.length && !filterPipelines.includes(v.funil || "")) return false;
      return true;
    });
    return found.sort((a, b) => {
      let av: string | number;
      let bv: string | number;
      if (sortKey === "ciclo") {
        av = cycleDays(a.data_entrada, a.data_fechamento) ?? -1;
        bv = cycleDays(b.data_entrada, b.data_fechamento) ?? -1;
      } else if (sortKey === "valor") {
        av = Number(a.valor) || 0;
        bv = Number(b.valor) || 0;
      } else {
        av = String(a[sortKey] ?? "");
        bv = String(b[sortKey] ?? "");
      }
      const comparison = typeof av === "number" && typeof bv === "number"
        ? av - bv : String(av).localeCompare(String(bv), "pt-BR");
      return sortDir === "asc" ? comparison : -comparison;
    });
  }, [vendas, search, dateField, dateStart, dateEnd, filterOwner, filterStatus, filterProduct, filterPipelines, sortKey, sortDir]);

  const resumo = useMemo(() => {
    const closed = filtered.filter(v => v.status === "Fechado");
    const revenue = closed.reduce((sum, v) => sum + (Number(v.valor) || 0), 0);
    return { total: filtered.length, closed: closed.length, revenue, ticket: closed.length ? revenue / closed.length : 0 };
  }, [filtered]);

  useEffect(() => { setPage(1); }, [search, dateField, dateStart, dateEnd, filterOwner, filterStatus, filterProduct, filterPipelines]);


  const pageSize = 5;
  const totalPages = Math.max(1, Math.ceil(filtered.length / pageSize));
  const activePage = Math.min(page, totalPages);
  const visibleRows = filtered.slice((activePage - 1) * pageSize, activePage * pageSize);
  const firstPage = Math.max(1, Math.min(activePage - 2, totalPages - 4));
  const displayedPages = Array.from({ length: Math.min(totalPages, 5) }, (_, i) => firstPage + i);
  const quickPipeline = filterPipelines.length === 0 ? "all" : filterPipelines.length === 1 ? filterPipelines[0] : "multiple";
  const appliedCount = [dateStart, dateEnd, filterOwner !== "all", filterProduct !== "all", filterStatus !== "all", filterPipelines.length > 0].filter(Boolean).length;
  const hasFilters = !!(search || appliedCount);

  function sortBy(key: SortKey) {
    if (sortKey === key) setSortDir(d => d === "asc" ? "desc" : "asc");
    else { setSortKey(key); setSortDir("desc"); }
  }
  function SortHead({ field, title }: { field: SortKey; title: string }) {
    const Icon = sortKey !== field ? ArrowUpDown : sortDir === "asc" ? ArrowUp : ArrowDown;
    return <th scope="col"><button type="button" className="cs-sales__sort" onClick={() => sortBy(field)}>{title}<Icon size={11}/></button></th>;
  }
  function clearFilters() {
    setSearch(""); setDateStart(""); setDateEnd(""); setDateField("data_fechamento");
    setFilterOwner("all"); setFilterProduct("all"); setFilterStatus("all"); setFilterPipelines([]);
  }
  function quickPeriod(preset: "today" | "month" | "quarter") {
    const d = new Date();
    const iso = (x: Date) => `${x.getFullYear()}-${String(x.getMonth() + 1).padStart(2, "0")}-${String(x.getDate()).padStart(2, "0")}`;
    setDateEnd(iso(d));
    if (preset === "today") setDateStart(iso(d));
    if (preset === "month") setDateStart(iso(new Date(d.getFullYear(), d.getMonth(), 1)));
    if (preset === "quarter") setDateStart(iso(new Date(d.getFullYear(), d.getMonth() - 2, 1)));
  }
  function closeDrawer() { setDrawerOpen(false); setEditingId(null); setForm(initialForm()); }
  function newSale() { returnFocus.current = document.activeElement as HTMLElement; setEditingId(null); setForm(initialForm()); setDrawerOpen(true); }
  function editSale(v: (typeof vendas)[number]) {
    returnFocus.current = document.activeElement as HTMLElement;
    setEditingId(v.id);
    setForm({
      nome_cliente: v.nome_cliente || "", empresa: v.empresa || "", email_cliente: v.email_cliente || "",
      responsavel: v.responsavel || "", segmento: v.segmento || "", produto: v.produto || "",
      funil: v.funil || "", origem: v.origem || "", campanha: v.campanha || "", valor: String(v.valor || ""),
      status: v.status || "Lead", motivo_perda: v.motivo_perda || "", is_renovacao: Boolean(v.is_renovacao),
      data_entrada: v.data_entrada || today(), data_fechamento: v.data_fechamento || "",
    });
    setDrawerOpen(true);
  }
  function saveSale() {
    if (!form.nome_cliente.trim()) { toast.error("Informe o nome do cliente."); return; }
    if (form.status === "Fechado") {
      if (!form.produto || !form.funil) { toast.error("Informe produto e funil para fechar uma venda."); return; }
      if (!(Number(form.valor) > 0)) { toast.error("Uma venda fechada precisa ter valor positivo."); return; }
      if (!form.data_fechamento) { toast.error("Informe a data de fechamento."); return; }
      if (form.data_fechamento < form.data_entrada) { toast.error("A data de fechamento é anterior à entrada."); return; }
    }
    const payload = {
      ...form,
      valor: Number(form.valor) || 0,
      data_fechamento: form.data_fechamento || null,
      motivo_perda: form.status === "Perdido" ? form.motivo_perda : null,
    };
    if (editingId) {
      updateMutation.mutate({ id: editingId, ...payload } as any, {
        onSuccess: () => { void sendToWebhook("venda_atualizada", { id: editingId, ...payload }); closeDrawer(); toast.success("Venda atualizada"); },
        onError: () => toast.error("Erro ao atualizar venda"),
      });
    } else {
      addMutation.mutate(payload as any, {
        onSuccess: () => { void sendToWebhook("venda", payload); closeDrawer(); toast.success("Venda adicionada"); },
        onError: () => toast.error("Erro ao adicionar venda"),
      });
    }
  }
  function deleteSale() {
    if (!deleteTarget) return;
    deleteMutation.mutate(deleteTarget.id, {
      onSuccess: () => { setDeleteTarget(null); toast.success("Registro removido"); },
      onError: () => toast.error("Erro ao excluir registro"),
    });
  }
  // Evita opções duplicadas por nome no select sem descartar IDs no catálogo.
  const uniqueNames = (rows: Array<{ id: string; valor: string }>) => {
    const seen = new Set<string>();
    return rows.filter(row => {
      const key = row.valor.trim().toLocaleLowerCase("pt-BR");
      if (!key || seen.has(key)) return false;
      seen.add(key);
      return true;
    });
  };
  const selection = (value: string, change: (v: string) => void, rows: Array<{ id: string; valor: string }>, label: string) =>
    <SalesPicker label={label} value={value} onChange={change} options={uniqueNames(rows).map(row => ({ value: row.valor, label: row.valor }))}/>;
  // O nome RD é exibido, mas o valor canônico CS Dash permanece no banco de vendas.
  const opcoesFunil = rdFunis.filter(f => !!f.valor_canonico);
  const origensUnicas = uniqueNames(rdOrigens);
  const catalogosComErro = rdFunisError || rdProdutosError || rdCampanhasError || rdOrigensError || rdSegmentosError;

  return (
    <div className="cs-sales cs-sales-v3-scope" data-drawer-open={drawerOpen ? "true" : "false"}>
      <div className="cs-sales-v3-main">
      <header className="cs-sales__hero">
        <div className="cs-sales__hero-text">
          <h1>Central de <span>Vendas</span></h1>
          <p>Painel executivo · Comercial e operações de vendas</p>
        </div>
        <button type="button" className="cs-sales__primary cs-sales__new" onClick={newSale}><Plus size={17}/> Nova Venda</button>
      </header>

      <section className="cs-sales__toolbar" aria-label="Filtros comerciais">
        <div className="cs-sales-v3-filter"><span>Localizar registro</span><label className="cs-sales__search"><Search size={17}/><Input value={search} onChange={e => setSearch(e.target.value)} placeholder="Buscar cliente, empresa ou produto..." aria-label="Buscar cliente, empresa ou produto"/></label></div>
        <div className="cs-sales-v3-filter"><span>Data de referência</span><Select value={dateField} onValueChange={v => setDateField(v as DateField)}>
          <SelectTrigger className="cs-sales__toolbar-select cs-sales__date-mode" aria-label="Data de referência"><CalendarDays size={15}/><SelectValue/></SelectTrigger>
          <SelectContent className="cs-sales-v3-select-menu cs-sales-v3-scope" collisionPadding={12}><SelectItem value="data_fechamento">Data de fechamento</SelectItem><SelectItem value="data_entrada">Data de entrada</SelectItem></SelectContent>
        </Select></div>
        <div className="cs-sales-v3-filter"><span>Funil</span><Select value={quickPipeline} onValueChange={v => { if (v !== "multiple") setFilterPipelines(v === "all" ? [] : [v]); }}>
          <SelectTrigger className="cs-sales__toolbar-select cs-sales__pipeline" aria-label="Filtrar funil"><SelectValue/></SelectTrigger>
          <SelectContent className="cs-sales-v3-select-menu cs-sales-v3-scope" collisionPadding={12}><SelectItem value="all">Funil: Todos</SelectItem>{quickPipeline === "multiple" && <SelectItem value="multiple" disabled>Vários funis</SelectItem>}{visiblePipelines.map(f => <SelectItem key={f.id} value={f.valor}>{f.valor}</SelectItem>)}</SelectContent>
        </Select></div>
        <div className="cs-sales-v3-filter"><span>Status</span><Select value={filterStatus} onValueChange={setFilterStatus}>
          <SelectTrigger className="cs-sales__toolbar-select cs-sales__status-filter" aria-label="Filtrar status"><SelectValue/></SelectTrigger>
          <SelectContent className="cs-sales-v3-select-menu cs-sales-v3-scope" collisionPadding={12}><SelectItem value="all">Status: Todos</SelectItem>{STATUS_OPTIONS.map(s => <SelectItem key={s} value={s}>{s}</SelectItem>)}</SelectContent>
        </Select></div>
        <div className="cs-sales-v3-filter cs-sales-v3-filter-more"><span>Refinar seleção</span><Sheet><SheetTrigger asChild><button type="button" className="cs-sales__more"><Filter size={17}/> Mais filtros{appliedCount > 0 && <b>{appliedCount}</b>}</button></SheetTrigger>
          <SheetContent className="cs-sales__filter-sheet cs-sales-v3-scope overflow-y-auto"><SheetHeader><SheetTitle>Filtros avançados</SheetTitle></SheetHeader>
            <div className="cs-sales__filter-body">
              <div><Label>Período por {dateField === "data_fechamento" ? "fechamento" : "entrada"}</Label>
                <div className="cs-sales__presets"><button type="button" onClick={() => quickPeriod("today")}>Hoje</button><button type="button" onClick={() => quickPeriod("month")}>Este mês</button><button type="button" onClick={() => quickPeriod("quarter")}>Trimestre</button></div>
                <div className="cs-sales__two"><div><Label>De</Label><SalesDate label="Data inicial" value={dateStart} onChange={setDateStart}/></div><div><Label>Até</Label><SalesDate label="Data final" value={dateEnd} onChange={setDateEnd}/></div></div>
              </div>
              <div className="cs-sales__pipeline-filter">
                <div className="cs-sales__checks-head">
                  <Label>Funis (múltipla seleção)</Label>
                  <span className="cs-sales__checks-count">{filterPipelines.length === 0 ? "Todos" : `${filterPipelines.length} selecionado${filterPipelines.length === 1 ? "" : "s"}`}</span>
                </div>
                <div className="cs-sales__checks" role="group" aria-label="Selecionar funis">
                  {visiblePipelines.map(f => {
                    const checked = filterPipelines.includes(f.valor);
                    return (
                      <label key={f.id} className={`cs-sales__check-row ${checked ? "cs-sales__check-row--checked" : ""}`}>
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={() => setFilterPipelines(prev => prev.includes(f.valor) ? prev.filter(x => x !== f.valor) : [...prev, f.valor])}
                        />
                        <span className="cs-sales__check-name">{f.valor}</span>
                      </label>
                    );
                  })}
                </div>
                {filterPipelines.length > 0 && (
                  <button type="button" className="cs-sales__checks-clear" onClick={() => setFilterPipelines([])}>Limpar seleção dos funis</button>
                )}
              </div>
              <div><Label>Vendedor / SDR</Label><SalesPicker label="Vendedor / SDR" value={filterOwner} onChange={setFilterOwner} options={[{value:"all",label:"Todos"}, ...availableOwners.filter(x => x !== "all").map(x => ({value:x,label:x}))]}/></div>
              <div><Label>Produto / Funil</Label><SalesPicker label="Produto / Funil" value={filterProduct} onChange={setFilterProduct} options={[{value:"all",label:"Todos"}, ...availableProducts.filter(x => x !== "all").map(x => ({value:x,label:x}))]}/></div>
            </div>
            <SheetFooter className="cs-sales__filter-actions"><Button variant="outline" type="button" onClick={clearFilters}>Limpar filtros</Button><SheetClose asChild><Button>Aplicar filtros</Button></SheetClose></SheetFooter>
          </SheetContent>
        </Sheet></div>
      </section>
      {hasFilters && <div className="cs-sales__active-filters"><span>Filtros aplicados</span>{dateStart && <em>{dateLabel(dateStart)}</em>}{dateEnd && <em>até {dateLabel(dateEnd)}</em>}{filterPipelines.length > 0 && <em>{filterPipelines.length} funil(is)</em>}<button type="button" onClick={clearFilters}><X size={13}/> Limpar tudo</button></div>}

      <section className="cs-sales-v3-summary" aria-label="Indicadores de vendas">
        <div className="cs-sales-v3-section-head"><div><h2>Resultados comerciais</h2><p>Registros, fechamentos e valor das vendas</p></div><span>Resumo da seleção</span></div>
        <div className="cs-sales__kpis">
        <article className="cs-sales__kpi cs-sales__kpi--revenue"><div className="cs-sales__kpi-icon"><BarChart3 size={21}/></div><div><small>FATURAMENTO FECHADO</small><strong>{(loadingVendas || errorVendas) ? "—" : currency(resumo.revenue)}</strong><span className="cs-sales-v3-kpi-note">Valor das vendas fechadas</span></div></article>
        <article className="cs-sales__kpi"><div className="cs-sales__kpi-icon"><Handshake size={21}/></div><div><small>VENDAS FECHADAS</small><strong className="cs-sales__success">{(loadingVendas || errorVendas) ? "—" : resumo.closed.toLocaleString("pt-BR")}</strong><span className="cs-sales-v3-kpi-note">Registros com status fechado</span></div></article>
        <article className="cs-sales__kpi"><div className="cs-sales__kpi-icon"><Target size={21}/></div><div><small>TICKET MÉDIO</small><strong>{(loadingVendas || errorVendas) ? "—" : currency(resumo.ticket)}</strong><span className="cs-sales-v3-kpi-note">Por venda fechada</span></div></article>
        <article className="cs-sales__kpi"><div className="cs-sales__kpi-icon"><Layers size={21}/></div><div><small>REGISTROS COMERCIAIS</small><strong>{(loadingVendas || errorVendas) ? "—" : resumo.total.toLocaleString("pt-BR")}</strong><span className="cs-sales-v3-kpi-note">Registros da seleção</span></div></article>
        </div>
      </section>

      <section className="cs-sales__table-panel" aria-label="Lista de registros comerciais">
        <div className="cs-sales-v3-section-head"><div><h2>Registros de vendas</h2><p>Acompanhamento e atualização dos lançamentos comerciais</p></div><span>{loadingVendas || errorVendas ? "—" : filtered.length.toLocaleString("pt-BR")} registros</span></div>
        {errorVendas && <div className="cs-sales__error" role="alert">Falha ao consultar as vendas. Indicadores temporariamente indisponíveis.</div>}
        <div className="cs-sales__table-scroll"><table className="cs-sales__table">
          <thead><tr><SortHead field="nome_cliente" title="CLIENTE / EMPRESA"/><SortHead field="responsavel" title="RESPONSÁVEL"/><SortHead field="status" title="STATUS"/><SortHead field="produto" title="PRODUTO / FUNIL"/><SortHead field="valor" title="VALOR"/><SortHead field="data_entrada" title="ENTRADA"/><SortHead field="data_fechamento" title="FECHAMENTO"/><SortHead field="ciclo" title="CICLO"/><th scope="col">AÇÕES</th></tr></thead>
          <tbody>
            {visibleRows.length === 0 && <tr><td colSpan={9} className="cs-sales__empty">{loadingVendas ? "Carregando..." : "Nenhum registro encontrado."}</td></tr>}
            {visibleRows.map(v => <tr key={v.id}>
              <td><button type="button" className="cs-sales__client" onClick={() => editSale(v)}><b>{v.nome_cliente}</b><span>{v.empresa || "—"}</span></button></td>
              <td>{v.responsavel || "—"}</td>
              <td><span className={"cs-sales__badge " + (v.status === "Fechado" ? "cs-sales__badge--closed" : v.status === "Perdido" ? "cs-sales__badge--lost" : "cs-sales__badge--pending")}>{v.status}</span></td>
              <td><span className="cs-sales__product">{v.produto || "—"}</span><span className="cs-sales__product-sub">{v.funil || "—"}</span></td>
              <td className="cs-sales__money">{currency(v.valor)}</td>
              <td className="cs-sales__date">{dateLabel(v.data_entrada)}</td>
              <td className="cs-sales__date cs-sales__date--closing">{dateLabel(v.data_fechamento)}</td>
              <td className="cs-sales__cycle">{cycleDays(v.data_entrada, v.data_fechamento) === null ? "—" : `${cycleDays(v.data_entrada, v.data_fechamento)}d`}</td>
              <td><div className="cs-sales__row-actions"><button type="button" onClick={() => editSale(v)} title="Editar" aria-label={`Editar ${v.nome_cliente}`}><Pencil size={16}/></button><button type="button" onClick={() => setDeleteTarget({ id: v.id, nome: v.nome_cliente })} title="Excluir" aria-label={`Excluir ${v.nome_cliente}`}><Trash2 size={16}/></button></div></td>
            </tr>)}
          </tbody>
        </table></div>
        <footer className="cs-sales__pagination"><span>{loadingVendas ? "Carregando..." : filtered.length > 0 ? `Mostrando ${(activePage-1)*pageSize+1} a ${Math.min(activePage*pageSize,filtered.length)} de ${filtered.length.toLocaleString("pt-BR")} registros` : "Nenhum registro"}</span>
          <div className="cs-sales__page-buttons"><button type="button" aria-label="Página anterior" disabled={activePage <= 1} onClick={() => setPage(p => Math.max(1, p-1))}><ChevronLeft size={16}/></button>{displayedPages.map(n => <button key={n} type="button" aria-label={`Página ${n}`} aria-current={activePage === n ? "page" : undefined} className={activePage === n ? "active" : ""} onClick={() => setPage(n)}>{n}</button>)}{totalPages > 5 && firstPage + 4 < totalPages && <span>…</span>}<button type="button" aria-label="Próxima página" disabled={activePage >= totalPages} onClick={() => setPage(p => Math.min(totalPages, p+1))}><ChevronRight size={16}/></button></div>
        </footer>
      </section>

      </div>
      <DialogPrimitive.Root open={drawerOpen} onOpenChange={open => { if (!open && !addMutation.isPending && !updateMutation.isPending) closeDrawer(); }}>
        <DialogPrimitive.Portal>
          <DialogPrimitive.Overlay className="cs-sales-v3-overlay"/>
          <DialogPrimitive.Content className="cs-sales__drawer cs-sales-v3-scope" onCloseAutoFocus={e => { e.preventDefault(); returnFocus.current?.focus(); }}>
            <div className="cs-sales__drawer-header"><div className="cs-sales-v3-drawer-mark"/><div><span className="cs-sales-v3-drawer-kicker">COMERCIAL / OPERAÇÃO</span><DialogPrimitive.Title>{editingId ? "Editar venda" : "Nova venda"}</DialogPrimitive.Title><DialogPrimitive.Description>{editingId ? "Atualizar registro comercial" : "Registrar um novo fechamento comercial"}</DialogPrimitive.Description></div><button type="button" aria-label="Fechar" disabled={addMutation.isPending || updateMutation.isPending} onClick={closeDrawer} className="cs-sales__drawer-close"><X size={20}/></button></div>
        <form className="cs-sales__form" onSubmit={e => { e.preventDefault(); saveSale(); }}>
          <div className="cs-sales__form-scroll">
            <section className="cs-sales__form-section"><h3><span className="cs-sales-v3-step">01</span> Identificação<span className="cs-sales-v3-step-icon"><UserRound size={16}/></span></h3>
              <div className="cs-sales__form-field"><Label>Cliente <em>*</em></Label><Input autoFocus value={form.nome_cliente} onChange={e => setField("nome_cliente", e.target.value)} placeholder="Nome do cliente" required/></div>
              <div className="cs-sales__two"><div className="cs-sales__form-field"><Label>Empresa</Label><Input value={form.empresa} onChange={e => setField("empresa", e.target.value)} placeholder="Nome da empresa"/></div><div className="cs-sales__form-field"><Label>Responsável</Label><SalesPicker label="Responsável" value={form.responsavel} onChange={v => setField("responsavel", v)} options={availableOwners.map(x => ({value:x,label:x}))} placeholder="Selecione ou digite" freeText/></div></div>
              <div className="cs-sales__form-field"><Label>E-mail do cliente</Label><Input type="email" value={form.email_cliente} onChange={e => setField("email_cliente", e.target.value)} placeholder="email@empresa.com.br"/></div>
            </section>
            <section className="cs-sales__form-section"><h3><span className="cs-sales-v3-step">02</span> Informações comerciais<span className="cs-sales-v3-step-icon"><Briefcase size={16}/></span></h3>
              {catalogosComErro && <p className="cs-sales__catalog-warning" role="status">Não foi possível carregar uma ou mais listas do RD. Os valores históricos continuam disponíveis na edição.</p>}
              <div className="cs-sales__two">
                <div className="cs-sales__form-field"><Label>Segmento</Label>{selection(form.segmento, v => setField("segmento", v), rdSegmentos, "Segmento")}</div>
                <div className="cs-sales__form-field"><Label>Produto <em>*</em></Label>{selection(form.produto, v => setField("produto", v), rdProdutos, "Produto")}</div>
                <div className="cs-sales__form-field"><Label>Funil <em>*</em></Label>
                  <SalesPicker label="Funil" value={form.funil} onChange={v => setField("funil", v)} options={[
                    ...Array.from(new Map(opcoesFunil.map(f => [f.valor_canonico!, f])).values()).map(f => ({value:f.valor_canonico!,label:f.valor})),
                    ...rdFunis.filter(f => !f.valor_canonico).map(f => ({value:"__pendente__"+f.rd_id,label:`${f.valor} · pendente de mapeamento`,disabled:true})),
                  ]}/>
                </div>
                <div className="cs-sales__form-field"><Label>Fonte / Origem</Label>
                  <SalesPicker label="Origem" value={form.origem} onChange={v => setField("origem", v)} options={origensUnicas.map(o => ({value:o.valor,label:o.valor}))} placeholder="Selecione uma origem"/>
                </div>
              </div>
              <div className="cs-sales__form-field"><Label>Campanha</Label>{selection(form.campanha, v => setField("campanha", v), rdCampanhas, "Campanha")}</div>
            </section>
            <section className="cs-sales__form-section"><h3><span className="cs-sales-v3-step">03</span> Fechamento<span className="cs-sales-v3-step-icon"><BadgeCheck size={16}/></span></h3>
              <div className="cs-sales__form-field"><Label>Valor total (R$) <em>*</em></Label><Input type="number" inputMode="decimal" min="0" step="0.01" value={form.valor} onChange={e => setField("valor", e.target.value)} placeholder="0,00"/></div>
              <div className="cs-sales__two"><div className="cs-sales__form-field"><Label>Data de entrada <em>*</em></Label><SalesDate label="Data de entrada" value={form.data_entrada} onChange={v => setField("data_entrada", v)}/></div><div className="cs-sales__form-field"><Label>Data de fechamento</Label><SalesDate label="Data de fechamento" value={form.data_fechamento} onChange={v => setField("data_fechamento", v)}/></div></div>
              <div className="cs-sales__two cs-sales__two--end"><div className="cs-sales__form-field"><Label>Status <em>*</em></Label><Select value={form.status} onValueChange={v => setField("status", v)}><SelectTrigger className="cs-sales__select" aria-label="Status da venda"><SelectValue/></SelectTrigger><SelectContent className="cs-sales-v3-select-menu cs-sales-v3-scope" collisionPadding={12}>{STATUS_OPTIONS.map(s => <SelectItem key={s} value={s}>{s}</SelectItem>)}</SelectContent></Select></div><label className="cs-sales__renew"><Switch checked={form.is_renovacao} onCheckedChange={v => setField("is_renovacao", v)}/> É uma Renovação?</label></div>
              {form.status === "Perdido" && <div className="cs-sales__form-field"><Label>Motivo da perda</Label>{selection(form.motivo_perda, v => setField("motivo_perda", v), motivos, "Motivo da perda")}</div>}
            </section>
          </div>
          <footer className="cs-sales__drawer-footer"><button type="submit" className="cs-sales__primary" disabled={addMutation.isPending || updateMutation.isPending}><Save size={17}/>{addMutation.isPending || updateMutation.isPending ? "Salvando..." : editingId ? "Salvar Alterações" : "Salvar Venda"}</button><button type="button" disabled={addMutation.isPending || updateMutation.isPending} onClick={closeDrawer} className="cs-sales__secondary">Cancelar</button></footer>
        </form>
          </DialogPrimitive.Content>
        </DialogPrimitive.Portal>
      </DialogPrimitive.Root>

      <Dialog open={!!deleteTarget} onOpenChange={v => { if (!v) setDeleteTarget(null); }}><DialogContent className="cs-sales__confirm cs-sales-v3-scope"><DialogHeader><DialogTitle>Excluir registro comercial?</DialogTitle></DialogHeader><p>Você está prestes a excluir o registro de <strong>{deleteTarget?.nome}</strong>. Isso poderá alterar os indicadores de faturamento do CS Dash.</p><div className="cs-sales__confirm-buttons"><Button type="button" variant="outline" onClick={() => setDeleteTarget(null)}>Cancelar</Button><Button type="button" variant="destructive" disabled={deleteMutation.isPending} onClick={deleteSale}>Excluir registro</Button></div></DialogContent></Dialog>
    </div>
  );
}
