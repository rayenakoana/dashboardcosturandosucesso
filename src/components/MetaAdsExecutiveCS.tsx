import { useMemo, useRef, useState, type ReactNode } from "react";
import { AlertTriangle, ArrowDown, ArrowUp, BarChart3, ChevronDown, Download, ExternalLink, Info, Search, Sparkles, Target, TrendingUp, X } from "lucide-react";
import {
  CartesianGrid, Legend, Line, LineChart, ResponsiveContainer,
  Tooltip, XAxis, YAxis,
} from "recharts";
import type { MetaAdsInsight } from "@/hooks/useMetaAdsInsights";
import { useMetaAdsCrmRastreado } from "@/hooks/useMetaAdsCrmRastreado";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import "@/styles/csMetaAdsExecutivoV1.css";

type Props = {
  data: MetaAdsInsight[];
  loading: boolean;
  error?: string;
  from: string;
  to: string;
  analysis?: ReactNode;
  periodControls?: ReactNode;
};
type Campanha = {
  id: string; nome: string; spend: number; leads: number; purchases: number;
  revenue: number; clicks: number; impressions: number; cpl: number; ctr: number; roas: number;
};
type PeriodoGrafico = "diario" | "semanal" | "mensal";
type Ordem = "spend" | "leads" | "cpl" | "ctr" | "roas";

const numero = (v: unknown) => { const n = Number(v); return Number.isFinite(n) ? n : 0; };
const inteiro = (v: number) => v.toLocaleString("pt-BR", { maximumFractionDigits: 0 });
const moeda = (v: number, casas = 0) => "R$ " + v.toLocaleString("pt-BR", { minimumFractionDigits: casas, maximumFractionDigits: casas });
const percentual = (v: number) => v.toLocaleString("pt-BR", { minimumFractionDigits: 1, maximumFractionDigits: 1 }) + "%";
const dataBR = (d: string) => /^\d{4}-\d{2}-\d{2}$/.test(d) ? `${d.slice(8, 10)}/${d.slice(5, 7)}/${d.slice(0, 4)}` : d;

function exportarCampanhas(campanhas: Campanha[]) {
  const escape = (val: string | number) => {
    let s = String(val);
    if (/^[\s]*[=+@\-\t\r]/.test(s)) s = "'" + s; // evita fórmulas executáveis em CSV
    return '"' + s.replace(/"/g, '""') + '"';
  };
  const rows: Array<Array<string | number>> = [
    ["Campanha", "Investido R$", "Leads Meta", "CPL R$", "CTR %", "Compras Meta", "Receita informada Meta R$", "ROAS Meta"],
    ...campanhas.map(c => [c.nome, c.spend, c.leads, c.cpl, c.ctr, c.purchases, c.revenue, c.roas]),
  ];
  const csv = "\uFEFF" + rows.map(row => row.map(escape).join(";")).join("\r\n");
  const url = URL.createObjectURL(new Blob([csv], { type: "text/csv;charset=utf-8;" }));
  const a = document.createElement("a"); a.href = url; a.download = "cs-meta-ads-campanhas.csv";
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
}

export function MetaAdsExecutiveCS({ data, loading, error, from, to, analysis, periodControls }: Props) {
  const { data: crmRastreado, isLoading: carregandoCrm, isError: erroCrm } = useMetaAdsCrmRastreado(from, to);
  const [campanhaId, setCampanhaId] = useState("todas");
  const [periodoGrafico, setPeriodoGrafico] = useState<PeriodoGrafico>("diario");
  const [busca, setBusca] = useState("");
  const [ordem, setOrdem] = useState<Ordem>("spend");
  const [ordemAsc, setOrdemAsc] = useState(false);
  const [mostrarTodosInsights, setMostrarTodosInsights] = useState(false);
  const tabelaRef = useRef<HTMLDivElement>(null);

  // Proteção contra fallback do hook: dados de outro período não entram na métrica atual.
  const dadosPeriodo = useMemo(() => data.filter(d => d.date_start >= from && d.date_start <= to), [data, from, to]);
  const campanhasBase = useMemo(() => {
    const mapa = new Map<string, Campanha>();
    for (const d of dadosPeriodo) {
      const id = d.campaign_id || d.campaign_name || "sem-id";
      const c = mapa.get(id) ?? {
        id, nome: d.campaign_name || "Campanha sem nome", spend: 0, leads: 0,
        purchases: 0, revenue: 0, clicks: 0, impressions: 0, cpl: 0, ctr: 0, roas: 0,
      };
      c.spend += numero(d.spend); c.leads += numero(d.leads);
      c.purchases += numero(d.purchases); c.revenue += numero(d.purchase_value);
      c.clicks += numero(d.clicks); c.impressions += numero(d.impressions);
      mapa.set(id, c);
    }
    return [...mapa.values()].map(c => ({ ...c,
      cpl: c.leads > 0 ? c.spend / c.leads : 0,
      ctr: c.impressions > 0 ? 100 * c.clicks / c.impressions : 0,
      roas: c.spend > 0 ? c.revenue / c.spend : 0,
    })).sort((a, b) => b.spend - a.spend);
  }, [dadosPeriodo]);
  const campanhaValida = campanhasBase.some(c => c.id === campanhaId) ? campanhaId : "todas";
  // Não atribuir UTM genérica a campanha ID: somente no consolidado "Todas".
  const mostrarCrm = campanhaValida === "todas" && !loading && !error && !carregandoCrm && !erroCrm && crmRastreado !== undefined;
  const detalheCrm = campanhaValida !== "todas" ? "Sem atribuição por campanha"
    : carregandoCrm ? "Consultando CRM..."
    : erroCrm ? "Consulta CRM indisponível"
    : `Formulários rastreados: ${crmRastreado?.formularios ?? 0} · parcial`;
  const mqlCrm = mostrarCrm ? inteiro(crmRastreado?.mql ?? 0) : "—";
  const propostasCrm = mostrarCrm ? inteiro(crmRastreado?.propostas ?? 0) : "—";
  const linhas = useMemo(() => campanhaValida === "todas" ? dadosPeriodo : dadosPeriodo.filter(d => (d.campaign_id || d.campaign_name || "sem-id") === campanhaValida), [dadosPeriodo, campanhaValida]);
  const resumo = useMemo(() => linhas.reduce((a, d) => ({
    spend: a.spend + numero(d.spend), leads: a.leads + numero(d.leads),
    purchases: a.purchases + numero(d.purchases), revenue: a.revenue + numero(d.purchase_value),
    impressions: a.impressions + numero(d.impressions), clicks: a.clicks + numero(d.clicks),
    reachSum: a.reachSum + numero(d.reach), reachRows: a.reachRows + (d.reach == null ? 0 : 1),
  }), { spend: 0, leads: 0, purchases: 0, revenue: 0, impressions: 0, clicks: 0, reachSum: 0, reachRows: 0 }), [linhas]);
  const temDados = !loading && linhas.length > 0;
  const clp = resumo.leads ? resumo.spend / resumo.leads : null;
  const ctr = resumo.impressions ? resumo.clicks / resumo.impressions * 100 : null;
  const cpc = resumo.clicks ? resumo.spend / resumo.clicks : null;
  const roas = resumo.spend && resumo.revenue ? resumo.revenue / resumo.spend : null;
  const freqEstimada = resumo.reachSum ? resumo.impressions / resumo.reachSum : null;
  // As etapas financeiras e de quantidade são animadas individualmente;
  // nunca usamos R$ como denominador de uma conversão de pessoas.
  const tendencia = useMemo(() => {
    const mapa = new Map<string, { data: string; investido: number; leads: number; impressoes: number; cliques: number }>();
    for (const d of linhas) {
      const dia = d.date_start;
      const data = periodoGrafico === "mensal" ? dia.slice(0, 7)
        : periodoGrafico === "semanal" ? (() => {
          const dt = new Date(`${dia}T12:00:00Z`);
          const semana = new Date(dt.getTime() - ((dt.getUTCDay() + 6) % 7) * 86400000);
          return semana.toISOString().slice(0, 10);
        })() : dia;
      const a = mapa.get(data) ?? { data, investido: 0, leads: 0, impressoes: 0, cliques: 0 };
      a.investido += numero(d.spend); a.leads += numero(d.leads);
      a.impressoes += numero(d.impressions); a.cliques += numero(d.clicks);
      mapa.set(data, a);
    }
    return [...mapa.values()].sort((a, b) => a.data.localeCompare(b.data)).map(p => ({
      ...p, legenda: periodoGrafico === "mensal" ? p.data.slice(5) + "/" + p.data.slice(2, 4)
        : p.data.slice(8, 10) + "/" + p.data.slice(5, 7),
      ctr: p.impressoes ? p.cliques / p.impressoes * 100 : 0,
    }));
  }, [linhas, periodoGrafico]);

  const selecionadas = useMemo(() => campanhasBase
    .filter(c => campanhaValida === "todas" || c.id === campanhaValida)
    .filter(c => c.nome.toLocaleLowerCase("pt-BR").includes(busca.toLocaleLowerCase("pt-BR")))
    .sort((a, b) => {
      const va = a[ordem], vb = b[ordem];
      return ordemAsc ? va - vb : vb - va;
    }), [campanhasBase, campanhaValida, busca, ordem, ordemAsc]);

  const mediaCpl = resumo.leads ? resumo.spend / resumo.leads : null;
  const melhores = campanhasBase.filter(c => c.leads > 0 && c.cpl > 0).sort((a, b) => a.cpl - b.cpl);
  const maisBarata = melhores[0];
  const maisCara = [...melhores].reverse()[0];
  const insights: Array<{ tipo: "bom" | "aviso" | "neutro"; titulo: string; corpo: string; campanhaId?: string }> = [];
  if (maisBarata && campanhaValida === "todas") insights.push({
    tipo: "bom", titulo: "MENOR CPL DO PERÍODO",
    corpo: `${maisBarata.nome} · ${moeda(maisBarata.cpl, 2)} por lead informado na Meta (${inteiro(maisBarata.leads)} leads).`,
    campanhaId: maisBarata.id,
  });
  if (maisCara && mediaCpl && maisCara.cpl > mediaCpl * 1.25 && maisCara.id !== maisBarata?.id && campanhaValida === "todas") insights.push({
    tipo: "aviso", titulo: "CPL ACIMA DA MÉDIA",
    corpo: `${maisCara.nome} · ${moeda(maisCara.cpl, 2)} por lead, acima da média de ${moeda(mediaCpl, 2)}.`,
    campanhaId: maisCara.id,
  });
  insights.push({ tipo: "neutro", titulo: "COBERTURA COMERCIAL PARCIAL",
    corpo: "MQL e propostas usam negócios de formulários pagos rastreados no CRM. Não há atribuição por ID de campanha; reuniões seguem sem vínculo validado." });
  if (resumo.reachRows > 0) insights.push({ tipo: "neutro", titulo: "ALCANCE NÃO DEDUPLICADO",
    corpo: "Os registros de alcance podem se sobrepor entre dias e campanhas. A frequência exibida é uma razão estimada." });

  const tabelasVisiveis = selecionadas;
  const rankingCpl = (campanhaValida === "todas" ? [...campanhasBase] : campanhasBase.filter(c => c.id === campanhaValida))
    .filter(c => c.leads > 0 && c.spend > 0)
    .sort((a, b) => a.cpl - b.cpl)
    .slice(0, 4);
  // Alcance histórico somado, expressamente NÃO deduplicado.
  const alcanceCampanhas = useMemo(() => {
    const mapa = new Map<string, { soma: number; registros: number }>();
    for (const linha of dadosPeriodo) {
      const id = linha.campaign_id || linha.campaign_name || "sem-id";
      const v = mapa.get(id) ?? { soma: 0, registros: 0 };
      if (linha.reach != null) { v.soma += numero(linha.reach); v.registros += 1; }
      mapa.set(id, v);
    }
    return mapa;
  }, [dadosPeriodo]);
  const buscarCampanha = (id: string) => {
    setCampanhaId(id);
    requestAnimationFrame(() => document.querySelector(".cs-meta-v1__header")?.scrollIntoView({ behavior: "smooth", block: "start" }));
  };
  const ordenar = (campo: Ordem) => {
    if (campo === ordem) setOrdemAsc(!ordemAsc);
    else { setOrdem(campo); setOrdemAsc(false); }
  };

  return (
    <div className="cs-meta-v1 cs-meta-v4">
      <header className="cs-meta-v1__header">
        <div className="cs-meta-v1__heading">
          <h1>Meta <span className="text-primary">Ads</span></h1>
          <p>PAINEL EXECUTIVO · MARKETING E PERFORMANCE DE CAMPANHAS</p>
        </div>
      </header>
      <section className="cs-meta-v1__filterbar" aria-label="Filtros de Meta Ads">
        <div className="cs-meta-v1__filtergroup cs-meta-v1__filtergroup--campaigns">
          <span className="cs-meta-v1__filterlabel">CAMPANHAS MONITORADAS</span>
          <div className="cs-meta-v1__filterrow">
            <div className="cs-meta-v1__campaign-wrap">
              <Select value={campanhaValida} onValueChange={setCampanhaId}>
                <SelectTrigger className="cs-meta-v1__campaign-trigger" aria-label="Selecionar campanha Meta Ads">
                  <SelectValue placeholder="Todas as campanhas" />
                </SelectTrigger>
                <SelectContent className="cs-meta-v1__campaign-menu" position="popper" sideOffset={6}>
                  <SelectItem value="todas" className="cs-meta-v1__campaign-option">Todas as campanhas</SelectItem>
                  {campanhasBase.map(c => <SelectItem key={c.id} value={c.id} className="cs-meta-v1__campaign-option">{c.nome}</SelectItem>)}
                </SelectContent>
              </Select>
            </div>
            <span className="cs-meta-v1__filter-muted" title="A fonte Meta Ads não informa produto para esse filtro">Todos os produtos <Info size={12} /></span>
            <button className="cs-meta-v1__export" type="button" onClick={() => exportarCampanhas(selecionadas)} disabled={!selecionadas.length}>
              <Download size={14} /> Exportar CSV
            </button>
          </div>
        </div>
        <div className="cs-meta-v1__filtergroup cs-meta-v1__filtergroup--period">
          <span className="cs-meta-v1__filterlabel">JANELA DE ANÁLISE</span>
          <div className="cs-meta-v1__filterrow cs-meta-v1__filterrow--period">
            {periodControls
              ? <div className="cs-meta-v1__period-controls">{periodControls}</div>
              : <span className="cs-meta-v1__period-range">{dataBR(from)} — {dataBR(to)}</span>}
          </div>
        </div>
      </section>

      {error && <div className="cs-meta-v1__notice" role="alert"><AlertTriangle size={16}/> {error}</div>}
      {!error && !loading && !dadosPeriodo.length && <div className="cs-meta-v1__notice"><Info size={16}/> Não existem registros de Meta Ads no intervalo selecionado.</div>}

      {/* cs-meta-premium-v4: protótipo executivo aprovado, sem dados ilustrativos */}
      <div className="cs-meta-v4__workspace">
        <section className="cs-meta-v4__media" aria-label="Desempenho do período na Meta">
          <div className="cs-meta-v4__section-head">
            <div className="cs-meta-v4__heading-with-icon">
              <span className="cs-meta-v4__head-icon"><BarChart3 size={17} aria-hidden /></span>
              <div><span className="cs-meta-v4__eyebrow">MÍDIA / META ADS</span><h2>Desempenho do período</h2></div>
            </div>
            <small>{dataBR(from)} — {dataBR(to)} · Fonte: Meta Ads</small>
          </div>
          <div className="cs-meta-v4__media-metrics">
            <div className="cs-meta-v4__media-metric"><span>Investimento</span><strong>{temDados ? moeda(resumo.spend) : "—"}</strong><small>Verba utilizada</small></div>
            <div className="cs-meta-v4__media-metric"><span>Leads reportados</span><strong>{temDados ? inteiro(resumo.leads) : "—"}</strong><small>Eventos informados pela Meta</small></div>
            <div className="cs-meta-v4__media-metric"><span>Custo por lead</span><strong>{temDados && clp !== null ? moeda(clp, 2) : "—"}</strong><small>Investimento ÷ leads Meta</small></div>
            <div className="cs-meta-v4__media-metric"><span>CTR</span><strong>{temDados && ctr !== null ? percentual(ctr) : "—"}</strong><small>Cliques ÷ impressões</small></div>
          </div>
          {/* cs-meta-refino-v5: faixa analítica integrada, sem cartões ou dados novos */}
          <div className="cs-meta-v4__media-secondary" aria-label="Indicadores complementares da Meta">
            <div className="cs-meta-v4__support-metric"><span>CPC</span><strong>{temDados && cpc !== null ? moeda(cpc, 2) : "—"}</strong></div>
            <div className="cs-meta-v4__support-metric"><span>Impressões</span><strong>{temDados ? inteiro(resumo.impressions) : "—"}</strong></div>
            <div className="cs-meta-v4__support-metric" title="Soma de alcance não deduplicada entre dias e campanhas"><span>Alcance*</span><strong>{temDados && resumo.reachRows ? inteiro(resumo.reachSum) : "—"}</strong></div>
            <div className="cs-meta-v4__support-metric" title="Razão estimada entre impressões e alcance acumulado"><span>Frequência*</span><strong>{temDados && freqEstimada !== null ? freqEstimada.toFixed(2).replace(".", ",") : "—"}</strong></div>
            <div className="cs-meta-v4__support-metric" title="Compras da Meta não equivalem a vendas no CRM"><span>Compras Meta</span><strong>{temDados ? inteiro(resumo.purchases) : "—"}</strong></div>
            <div className="cs-meta-v4__support-metric"><span>Receita Meta</span><strong>{temDados ? moeda(resumo.revenue) : "—"}</strong></div>
            <div className="cs-meta-v4__support-metric"><span>ROAS Meta</span><strong>{temDados && roas !== null ? `${roas.toFixed(2).replace(".", ",")}×` : "—"}</strong></div>
          </div>
        </section>

        {/* cs-meta-alinhamento-v7: alinhamento de duas linhas; um sinal prioritario e expansao livre */}
        <section className="cs-meta-v4__crm" id="cs-meta-v4-crm" aria-label="Resultados comerciais rastreados">
                    <div className="cs-meta-v4__section-head">
                      <div className="cs-meta-v4__heading-with-icon">
                        <span className="cs-meta-v4__head-icon"><Target size={17} aria-hidden /></span>
                        <div><span className="cs-meta-v4__eyebrow">COMERCIAL / CRM</span><h2>Rastreamento de origem paga</h2></div>
                      </div>
                      <span className="cs-meta-v4__coverage">COBERTURA PARCIAL</span>
                    </div>
                    {campanhaValida !== "todas" ? (
                      <p className="cs-meta-v4__unavailable"><Info size={15} /> Não existe atribuição comercial confirmada por ID de campanha. Selecione “Todas as campanhas” para consultar o consolidado rastreado.</p>
                    ) : carregandoCrm ? (
                      <p className="cs-meta-v4__unavailable"><Info size={15} /> Consultando os registros comerciais...</p>
                    ) : erroCrm || !crmRastreado || !mostrarCrm ? (
                      <p className="cs-meta-v4__unavailable"><AlertTriangle size={15} /> Não foi possível validar a consulta comercial para este período.</p>
                    ) : (
                      <div className="cs-meta-v4__crm-metrics">
                        <div><strong>{inteiro(crmRastreado.formularios)}</strong><span>Negócios rastreados</span></div>
                        <div><strong className="is-cs">{inteiro(crmRastreado.mql)}</strong><span>MQLs · ratings 3, 4 e 5</span></div>
                        <div><strong>{inteiro(crmRastreado.propostas)}</strong><span>Negócios com proposta</span></div>
                      </div>
                    )}
                    <p className="cs-meta-v4__method"><Info size={14} /> Origem identificada por UTM paga. Não equivale a todos os leads reportados pela Meta; reuniões e comparecimentos ainda não têm vínculo validado. As três contagens não são necessariamente etapas sequenciais da mesma jornada.</p>
                  </section>
        <aside className="cs-meta-v4__insights" aria-label="Insights automáticos">
                    <div className="cs-meta-v4__section-head cs-meta-v4__insights-header">
                      <div className="cs-meta-v4__heading-with-icon">
                        <span className="cs-meta-v4__head-icon is-glow"><Sparkles size={17} aria-hidden /></span>
                        <div><h2>Insights Automáticos</h2><p>Leituras estratégicas geradas a partir dos dados do período.</p></div>
                      </div>
                      {insights.length > 1 && <button className="cs-meta-v4__text-button" type="button" aria-haspopup="dialog" aria-expanded={mostrarTodosInsights} onClick={() => setMostrarTodosInsights(true)}>Ver todos <ChevronDown size={13} aria-hidden /></button>}
                    </div>
                    <div className="cs-meta-v4__insights-list">
                      {insights.slice(0, 1).map((ins, i) => (
                        <article key={`${ins.titulo}-${i}`} className={`cs-meta-v4__insight is-${ins.tipo}`}>
                          <div className="cs-meta-v4__insight-icon">{ins.tipo === "bom" ? <TrendingUp size={18} aria-hidden /> : ins.tipo === "aviso" ? <AlertTriangle size={18} aria-hidden /> : <Info size={18} aria-hidden />}</div>
                          <div className="cs-meta-v4__insight-copy">
                            <span>{ins.tipo === "bom" ? "DESTAQUE DE PERFORMANCE" : ins.tipo === "aviso" ? "ATENÇÃO" : ins.titulo.includes("COBERTURA") || ins.titulo.includes("VÍNCULO") ? "COBERTURA COMERCIAL" : "NOTA METODOLÓGICA"}</span>
                            <h3>{ins.titulo.toLocaleLowerCase("pt-BR").replace(/^./, s => s.toUpperCase())}</h3>
                            <p>{ins.corpo}</p>
                          </div>
                          {ins.campanhaId ? <button className="cs-meta-v4__insight-action" type="button" onClick={() => buscarCampanha(ins.campanhaId!)} title="Filtrar o painel por esta campanha">Ver campanha</button> : (ins.titulo.includes("COBERTURA") || ins.titulo.includes("VÍNCULO")) ? <button className="cs-meta-v4__insight-action" type="button" onClick={() => document.getElementById("cs-meta-v4-crm")?.scrollIntoView({behavior:"smooth",block:"center"})}>Ver dados</button> : null}
                        </article>
                      ))}
                      {!insights.length && <p className="cs-meta-v4__unavailable">Sem sinais calculáveis com o filtro atual.</p>}
                    </div>
                  </aside>
        {/* cs-meta-insights-sheet-v8: painel lateral independente do grid; dados originais */}
        {/* cs-meta-insights-sheet-v9: leitura editorial em painel lateral, sem mexer nos dados */}
        <Sheet open={mostrarTodosInsights} onOpenChange={setMostrarTodosInsights}>
          <SheetContent side="right" className="cs-meta-v4 cs-meta-v4__insights-sheet">
            <div className="cs-meta-v4__sheet-toolbar">
              <div className="cs-meta-v4__sheet-brand">
                <span className="cs-meta-v4__sheet-brand-icon"><Sparkles size={16} aria-hidden /></span>
                <span>CS INTELLIGENCE <span className="cs-meta-v4__sheet-brand-separator">/</span> META ADS</span>
              </div>
              <span className="cs-meta-v4__sheet-count">{insights.length} {insights.length === 1 ? "leitura" : "leituras"}</span>
            </div>
            <SheetHeader className="cs-meta-v4__sheet-header">
              <SheetTitle className="cs-meta-v4__sheet-title">Insights Automáticos</SheetTitle>
              <SheetDescription className="cs-meta-v4__sheet-description">
                Análises do período para identificar oportunidades, alertas e limitações dos dados.
              </SheetDescription>
            </SheetHeader>
            <div className="cs-meta-v4__sheet-context">
              <span>JANELA DE ANÁLISE</span>
              <strong>{from.slice(8, 10)}/{from.slice(5, 7)}/{from.slice(0, 4)} — {to.slice(8, 10)}/{to.slice(5, 7)}/{to.slice(0, 4)}</strong>
            </div>
            <div className="cs-meta-v4__sheet-scroll">
              <div className="cs-meta-v4__sheet-section-title">
                <span>SINAIS DO PERÍODO</span>
                <span>Ordenados por prioridade</span>
              </div>
            <div className="cs-meta-v4__insights-list cs-meta-v4__sheet-list"
              onClickCapture={(event) => {
                const target = event.target;
                if (target instanceof Element && target.closest("button")) {
                  setMostrarTodosInsights(false);
                }
              }}>
                {insights.map((ins, i) => (
                <article key={`${ins.titulo}-${i}`} className={`cs-meta-v4__insight is-${ins.tipo}`}>
                  <div className="cs-meta-v4__insight-icon">{ins.tipo === "bom" ? <TrendingUp size={18} aria-hidden /> : ins.tipo === "aviso" ? <AlertTriangle size={18} aria-hidden /> : <Info size={18} aria-hidden />}</div>
                  <div className="cs-meta-v4__insight-copy">
                    <span>{ins.tipo === "bom" ? "DESTAQUE DE PERFORMANCE" : ins.tipo === "aviso" ? "ATENÇÃO" : ins.titulo.includes("COBERTURA") || ins.titulo.includes("VÍNCULO") ? "COBERTURA COMERCIAL" : "NOTA METODOLÓGICA"}</span>
                    <h3>{ins.titulo.toLocaleLowerCase("pt-BR").replace(/^./, s => s.toUpperCase())}</h3>
                    <p>{ins.corpo}</p>
                  </div>
                  {ins.campanhaId ? <button className="cs-meta-v4__insight-action" type="button" onClick={() => buscarCampanha(ins.campanhaId!)} title="Filtrar o painel por esta campanha">Ver campanha</button> : (ins.titulo.includes("COBERTURA") || ins.titulo.includes("VÍNCULO")) ? <button className="cs-meta-v4__insight-action" type="button" onClick={() => document.getElementById("cs-meta-v4-crm")?.scrollIntoView({behavior:"smooth",block:"center"})}>Ver dados</button> : null}
                </article>
                ))}
              {!insights.length && <p className="cs-meta-v4__unavailable">Sem sinais calculáveis com o filtro atual.</p>}
            </div>
            </div>
            <div className="cs-meta-v4__sheet-footer">
              <Info size={14} aria-hidden />
              <span>Leituras baseadas nas métricas disponíveis. A cobertura comercial é parcial e não equivale à atribuição individual por campanha.</span>
            </div>
          </SheetContent>
        </Sheet>
        <section className="cs-meta-v4__trend" aria-label="Evolução dos indicadores de mídia">
                    <div className="cs-meta-v4__section-head">
                      <div className="cs-meta-v4__heading-with-icon"><span className="cs-meta-v4__head-icon"><TrendingUp size={16} aria-hidden /></span><div><h2>Evolução do período</h2><p>Investimento e leads registrados pela Meta</p></div></div>
                      <div className="cs-meta-v4__segment" role="group" aria-label="Agrupamento temporal">
                        {(["diario", "semanal", "mensal"] as const).map(p => <button type="button" key={p} className={p === periodoGrafico ? "is-active" : ""} onClick={() => setPeriodoGrafico(p)} aria-pressed={p === periodoGrafico}>{p === "diario" ? "Diário" : p === "semanal" ? "Semanal" : "Mensal"}</button>)}
                      </div>
                    </div>
                    <div className="cs-meta-v4__chart">
                      {tendencia.length ? <ResponsiveContainer width="100%" height="100%"><LineChart data={tendencia} margin={{ left: 0, right: 8, top: 14, bottom: 4 }}>
                        <CartesianGrid stroke="#263544" strokeOpacity={0.55} vertical={false}/>
                        <XAxis dataKey="legenda" tick={{fontSize:10,fill:"#8fa4ba"}} axisLine={false} tickLine={false} minTickGap={20}/>
                        <YAxis yAxisId="investido" tick={{fontSize:10,fill:"#8fa4ba"}} axisLine={false} tickLine={false} tickFormatter={v => `R$ ${inteiro(v)}`} width={65}/>
                        <YAxis yAxisId="leads" orientation="right" tick={{fontSize:10,fill:"#8fa4ba"}} axisLine={false} tickLine={false} width={32}/>
                        <Tooltip contentStyle={{background:"#101d2b",border:"1px solid #344b60",borderRadius:8}} labelStyle={{color:"#fff"}} formatter={(v:unknown, nome:unknown) => nome === "Investimento (R$)" ? moeda(numero(v),2) : inteiro(numero(v))}/>
                        <Legend iconSize={8} wrapperStyle={{fontSize:10,color:"#a9bfce"}}/>
                        <Line yAxisId="investido" name="Investimento (R$)" dataKey="investido" type="monotone" stroke="#f7304e" strokeWidth={2.25} dot={false} activeDot={{r:4}}/>
                        <Line yAxisId="leads" name="Leads" dataKey="leads" type="monotone" stroke="#14c8b2" strokeWidth={2} dot={false} activeDot={{r:4}}/>
                      </LineChart></ResponsiveContainer> : <div className="cs-meta-v4__unavailable">Sem histórico para o período e campanha selecionados.</div>}
                    </div>
                  </section>
        <section className="cs-meta-v4__ranking" aria-label="Campanhas em destaque por CPL">
                    <div className="cs-meta-v4__section-head">
                      <div className="cs-meta-v4__heading-with-icon"><span className="cs-meta-v4__head-icon"><Target size={16} aria-hidden /></span><div><h2>Campanhas em destaque</h2><p>Menor CPL dentre campanhas com leads</p></div></div>
                      <button className="cs-meta-v4__text-button" type="button" onClick={() => tabelaRef.current?.scrollIntoView({behavior:"smooth",block:"start"})}>Ver tabela</button>
                    </div>
                    <div className="cs-meta-v4__rank-head"><span>#</span><span>Campanha</span><span>CPL</span><span>Leads</span></div>
                    {rankingCpl.map((c,i) => <button className="cs-meta-v4__rank" type="button" onClick={() => buscarCampanha(c.id)} key={c.id} title={`Filtrar pela campanha ${c.nome}`}>
                      <span className="cs-meta-v4__rank-number">{i+1}</span><strong>{c.nome}</strong><span className={i === 0 ? "is-best" : ""}>{moeda(c.cpl,2)}</span><b>{inteiro(c.leads)}</b>
                    </button>)}
                    {!rankingCpl.length && <p className="cs-meta-v4__unavailable">Sem campanhas com leads para classificar neste intervalo.</p>}
                  </section>
      </div>

      <div className="cs-meta-v4__table" ref={tabelaRef} aria-label="Detalhamento de campanhas Meta Ads">
        <div className="cs-meta-v4__table-toolbar">
          <div className="cs-meta-v4__heading-with-icon"><span className="cs-meta-v4__head-icon"><BarChart3 size={16} aria-hidden /></span><div><h2>Detalhamento de campanhas</h2><p>Comparativo do período selecionado · {inteiro(tabelasVisiveis.length)} campanha(s)</p></div></div>
          <label className="cs-meta-v4__search"><Search size={14} aria-hidden /><input type="search" value={busca} onChange={e => setBusca(e.target.value)} placeholder="Buscar campanha..." aria-label="Buscar campanha"/>{busca && <button type="button" onClick={() => setBusca("")} aria-label="Limpar pesquisa"><X size={14}/></button>}</label>
        </div>
        <div className="cs-meta-v4__table-scroll"><table>
          <thead><tr>
            <th scope="col">Campanha</th>
            {([ ["spend","Investimento"], ["leads","Leads"], ["cpl","CPL"], ["ctr","CTR"] ] as const).map(([campo, rotulo]) => <th scope="col" key={campo}><button type="button" onClick={() => ordenar(campo)} aria-label={`Ordenar por ${rotulo}`}>{rotulo} {ordem === campo ? ordemAsc ? <ArrowUp size={11}/> : <ArrowDown size={11}/> : null}</button></th>)}
            <th scope="col">Impressões</th><th scope="col" title="Soma de alcance não deduplicada">Alcance*</th><th scope="col" title="Estimativa: impressões ÷ alcance acumulado">Freq.*</th>
            <th scope="col">Ação</th>
          </tr></thead>
          <tbody>{tabelasVisiveis.map(c => { const alcance = alcanceCampanhas.get(c.id); return <tr key={c.id}>
            <td title={c.nome}><strong className="cs-meta-v4__campaign-name">{c.nome}</strong></td>
            <td>{moeda(c.spend)}</td><td className="is-strong">{inteiro(c.leads)}</td>
            <td><span className={c.leads > 0 && c.cpl <= (clp ?? Infinity) ? "cs-meta-v4__cpl is-low" : "cs-meta-v4__cpl"}>{c.leads ? moeda(c.cpl,2) : "—"}</span></td>
            <td className="is-ctr">{percentual(c.ctr)}</td><td>{inteiro(c.impressions)}</td>
            <td>{alcance?.registros ? inteiro(alcance.soma) : "—"}</td><td>{alcance?.soma ? (c.impressions / alcance.soma).toFixed(2).replace(".",",") : "—"}</td>
            <td><button className="cs-meta-v4__row-action" type="button" onClick={() => buscarCampanha(c.id)} title="Filtrar o painel por esta campanha">Ver no painel</button></td>
          </tr>})}</tbody>
        </table>
        {!tabelasVisiveis.length && <div className="cs-meta-v4__unavailable">Nenhuma campanha corresponde aos filtros.</div>}
        </div>
        <p className="cs-meta-v4__table-note"><Info size={13} aria-hidden /> Alcance acumulado não é deduplicado entre dias. Frequência apresentada é estimativa. Compras e receita Meta não equivalem a vendas do CRM; atribuição comercial por campanha ainda não está comprovada.</p>
      </div>

      {analysis && <section className="cs-meta-v1__panel cs-meta-v1__analysis"><h2><Sparkles size={14}/> ANÁLISE IA — META ADS</h2>{analysis}</section>}
    </div>
  );
}
