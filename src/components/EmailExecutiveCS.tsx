import { useEffect, useMemo, useState } from "react";
import type { EmailCampaign } from "@/hooks/useEmailMarketing";
import {
  ArrowRight, ArrowUpRight, ChevronDown, Eye, FileText,
  Inbox, Info, Mail, MousePointer2, Search, Users, X,
} from "lucide-react";
import {
  Bar, CartesianGrid, Line, ComposedChart, ReferenceDot,
  ResponsiveContainer, Tooltip, XAxis, YAxis,
} from "recharts";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import "@/styles/csEmailExecutiveV1.css";

type Kind = "all" | "news" | "commercial";
type SortKey = "sent_at" | "open_rate" | "click_rate" | "open_rate_asc" | "delivery_rate";
interface Props {
  campaigns: EmailCampaign[];
  loading: boolean;
  kind: Kind;
  onOpenCampaign: (campaign: EmailCampaign) => void;
  onCompareCampaigns: (items: EmailCampaign[]) => void;
}

const count = (n: number) => Math.round(n).toLocaleString("pt-BR");
const compact = (n: number) => n >= 1_000_000
  ? `${(n / 1_000_000).toLocaleString("pt-BR", { maximumFractionDigits: 1 })} mi`
  : n >= 10_000
    ? `${(n / 1000).toLocaleString("pt-BR", { maximumFractionDigits: 1 })} mil`
    : count(n);
const pct = (n: number) => `${Number.isFinite(n) ? n.toLocaleString("pt-BR", { minimumFractionDigits: 1, maximumFractionDigits: 1 }) : "0,0"}%`;
const avg = (rows: EmailCampaign[], key: keyof EmailCampaign) => rows.length
  ? rows.reduce((total, row) => total + (Number(row[key]) || 0), 0) / rows.length : 0;
const signedPoints = (v: number) => `${v < 0 ? "−" : "+"}${Math.abs(v).toLocaleString("pt-BR", { minimumFractionDigits: 1, maximumFractionDigits: 1 })} p.p.`;
const dateLabel = (s: string | null) => {
  if (!s) return "—";
  const d = s.slice(0, 10).split("-");
  return d.length === 3 ? `${d[2]}/${d[1]}` : "—";
};
const tooltipStyle = {
  contentStyle: { background: "#101a25", border: "1px solid #2e3d50", borderRadius: 9, color: "#f5f7fb", fontSize: 11 },
  labelStyle: { color: "#c4d6e6", fontWeight: 650 },
};

function Panel({ title, subtitle, accessory, children, className = "" }: {
  title: string; subtitle?: string; accessory?: React.ReactNode;
  children: React.ReactNode; className?: string;
}) {
  return <section className={`cs-email-exec__panel ${className}`}>
    <div className="cs-email-exec__panel-heading">
      <div><h2>{title}</h2>{subtitle && <p>{subtitle}</p>}</div>
      {accessory}
    </div>
    {children}
  </section>;
}

function NotAvailable({ children }: { children: React.ReactNode }) {
  return <div className="cs-email-exec__not-available"><Info size={18} aria-hidden="true"/><p>{children}</p></div>;
}

export function EmailExecutiveCS({ campaigns, loading, kind, onOpenCampaign, onCompareCampaigns }: Props) {
  const [search, setSearch] = useState("");
  const [selectedForCompare, setSelectedForCompare] = useState<string[]>([]);
  const [sortBy, setSortBy] = useState<SortKey>("sent_at");
  const [evolutionMetric, setEvolutionMetric] = useState<"abertura" | "cliques">("abertura");
  const [showMoreInsights, setShowMoreInsights] = useState(false);
  const [showAllCampaigns, setShowAllCampaigns] = useState(false);
  const filtered = useMemo(() => kind === "all" ? campaigns : campaigns.filter(c => c.type === kind), [campaigns, kind]);

  const stats = useMemo(() => {
    const commercial = filtered.filter(c => c.type === "commercial");
    const news = filtered.filter(c => c.type === "news");
    const recipients = filtered.reduce((s, c) => s + (Number(c.recipients) || 0), 0);
    const delivered = filtered.reduce((s, c) => s + (Number(c.delivered) || 0), 0);
    return {
      campaigns: filtered.length, recipients, delivered,
      delivery: recipients > 0 ? delivered / recipients * 100 : 0,
      opening: avg(filtered, "open_rate"), clicks: avg(filtered, "click_rate"),
      unsub: avg(filtered, "unsubscribe_rate"), bounce: avg(filtered, "bounce_rate"),
      commercial, news,
    };
  }, [filtered]);

  const evolution = useMemo(() => {
    const days = new Map<string, EmailCampaign[]>();
    filtered.forEach(c => {
      if (!c.sent_at) return;
      const date = c.sent_at.slice(0, 10);
      days.set(date, [...(days.get(date) ?? []), c]);
    });
    return Array.from(days.entries()).sort(([a], [b]) => a.localeCompare(b)).map(([date, rows]) => ({
      date: dateLabel(date), dateKey: date,
      envios: rows.reduce((s, c) => s + (Number(c.recipients) || 0), 0),
      abertura: avg(rows, "open_rate"), cliques: avg(rows, "click_rate"),
      qtd: rows.length,
    }));
  }, [filtered]);

  const estimated = useMemo(() => ({
    opens: filtered.reduce((sum, c) => sum + (Number(c.delivered) || 0) * (Number(c.open_rate) || 0) / 100, 0),
    clicks: filtered.reduce((sum, c) => sum + (Number(c.delivered) || 0) * (Number(c.click_rate) || 0) / 100, 0),
  }), [filtered]);

  const hours = useMemo(() => {
    const byHour = new Map<number, EmailCampaign[]>();
    filtered.forEach(c => {
      if (!c.sent_at || !/T\d{2}:\d{2}/.test(c.sent_at)) return;
      const time = c.sent_at;
      let hour = Number(time.slice(11, 13));
      // Use fuso de São Paulo apenas quando o registro contém informação explícita de timezone.
      if (/(Z|[+-]\d{2}:?\d{2})$/i.test(time)) {
        const dt = new Date(time);
        if (!Number.isNaN(dt.getTime())) hour = Number(new Intl.DateTimeFormat("en-US", { timeZone: "America/Sao_Paulo", hour: "2-digit", hourCycle: "h23" }).format(dt));
      }
      if (hour < 0 || hour > 23) return;
      byHour.set(hour, [...(byHour.get(hour) ?? []), c]);
    });
    return [...byHour.entries()].sort(([a], [b]) => a - b).map(([hour, rows]) => ({
      hora: `${String(hour).padStart(2, "0")}h`, media: avg(rows, "open_rate"), campanhas: rows.length,
    }));
  }, [filtered]);

  const campaignsWithSubject = useMemo(() => filtered.filter(c => c.subject?.trim()), [filtered]);
  const withoutSubject = useMemo(() => filtered.filter(c => !c.subject?.trim()), [filtered]);
  const withHour = useMemo(() => filtered.filter(c => c.sent_at && /T\d{2}:\d{2}/.test(c.sent_at)), [filtered]);
  const subjects = useMemo(() => [...campaignsWithSubject]
    .sort((a, b) => b.open_rate - a.open_rate).slice(0, 5), [campaignsWithSubject]);
  const bestCampaign = useMemo(() => [...filtered].filter(c => c.recipients > 0).sort((a, b) => b.click_rate - a.click_rate)[0], [filtered]);
  const lowestDelivery = useMemo(() => [...filtered].filter(c => c.recipients > 0).sort((a, b) => a.delivery_rate - b.delivery_rate)[0], [filtered]);
  const comparison = stats.commercial.length && stats.news.length
    ? avg(stats.news, "open_rate") - avg(stats.commercial, "open_rate") : null;

  // Leituras comparativas exclusivamente sobre campanhas consultadas. Sem benchmarks inventados.
  const insights = useMemo(() => {
    type Insight = { type: "attention" | "opportunity" | "context"; title: string; body: string; action?: string; campaign?: EmailCampaign };
    const result: Insight[] = [];
    const chronological = [...filtered].filter(c => c.sent_at).sort((a,b) => (b.sent_at || "").localeCompare(a.sent_at || ""));
    const newest = chronological[0];
    if (newest) {
      const previous = chronological.filter(c => c.id !== newest.id && c.type === newest.type).slice(0, 3);
      if (previous.length >= 3) {
        const baseline = avg(previous, "open_rate");
        const variation = newest.open_rate - baseline;
        if (Math.abs(variation) >= 2) result.push({
          type: variation < 0 ? "attention" : "opportunity",
          title: variation < 0 ? "Queda de abertura no envio recente" : "Abertura recente acima do histórico",
          body: `${newest.name}: ${pct(newest.open_rate)} de abertura (${signedPoints(variation)} frente à média de ${pct(baseline)} dos três envios anteriores do mesmo tipo).`,
          action: "Examinar campanha", campaign: newest,
        });
      }
    }
    if (stats.campaigns >= 3 && stats.opening > 0) result.push({
      type: "attention", title: `Clique médio de ${pct(stats.clicks)} no período`,
      body: `Média de abertura: ${pct(stats.opening)}. Próximo teste: rever a clareza da chamada para ação e o destino do link. As taxas têm bases próprias; não foi analisado o conteúdo dos e-mails.`,
    });
    if (withoutSubject.length) result.push({
      type: "context", title: "Análise de assuntos ainda incompleta",
      body: `${count(withoutSubject.length)} de ${count(filtered.length)} campanhas sem assunto cadastrado. Não é possível associar desempenho às linhas de assunto sem esse registro.`,
      action: "Cadastrar assunto", campaign: withoutSubject[0],
    });
    if (lowestDelivery && lowestDelivery.delivery_rate < 95) result.push({
      type: "attention", title: "Entrega abaixo de 95% em uma campanha",
      body: `${lowestDelivery.name}: ${pct(lowestDelivery.delivery_rate)} de entrega. Verifique a lista e os erros de envio. O valor de 95% é um gatilho operacional de investigação, não benchmark setorial.`,
      action: "Examinar campanha", campaign: lowestDelivery,
    });
    if (comparison !== null && stats.commercial.length >= 2 && stats.news.length >= 2) result.push({
      type: "context", title: comparison >= 0 ? "CS News abre mais que Comercial" : "Comercial abre mais que CS News",
      body: `Diferença de ${Math.abs(comparison).toLocaleString("pt-BR", { maximumFractionDigits: 1 })} p.p. entre médias simples; amostras de ${stats.commercial.length} campanhas comerciais e ${stats.news.length} CS News.`,
    });
    if (bestCampaign && bestCampaign.delivered > 0) result.push({
      type: "context", title: "Maior clique relativo do período",
      body: `${bestCampaign.name}: ${pct(bestCampaign.click_rate)} sobre ${count(bestCampaign.delivered)} entregues. Uma posição no ranking não comprova bom desempenho; confira o tamanho da amostra.`,
      action: "Examinar campanha", campaign: bestCampaign,
    });
    if (stats.unsub > 0.5) result.push({ type: "attention", title: "Descadastro requer investigação",
      body: `Média simples de ${pct(stats.unsub)} nas campanhas consultadas. Revise segmentação e frequência; 0,5% é gatilho operacional configurado, não referência setorial comprovada.` });
    return result;
  }, [filtered, stats, withoutSubject, lowestDelivery, comparison, bestCampaign]);

  const tableRows = useMemo(() => {
    const matches = filtered.filter(c => `${c.name} ${c.subject || ""}`.toLocaleLowerCase("pt-BR").includes(search.trim().toLocaleLowerCase("pt-BR")));
    matches.sort((a, b) => {
      if (sortBy === "sent_at") return (b.sent_at || "").localeCompare(a.sent_at || "");
      if (sortBy === "open_rate_asc") return a.open_rate - b.open_rate;
      return (Number(b[sortBy]) || 0) - (Number(a[sortBy]) || 0);
    });
    return showAllCampaigns ? matches : matches.slice(0, 10);
  }, [filtered, search, sortBy, showAllCampaigns]);

  // Seleções não atravessam períodos ou categorias.
  useEffect(() => { setSelectedForCompare([]); }, [kind, campaigns]);
  // Apenas seleções que continuam na categoria e no período consultados.
  const compareSelection = filtered.filter(c => selectedForCompare.includes(c.id)).slice(0, 3);
  const toggleCompare = (id: string) => setSelectedForCompare(prev => prev.includes(id)
    ? prev.filter(key => key !== id)
    : (prev.filter(key => filtered.some(c => c.id === key)).length < 3 ? [...prev, id] : prev));

  const evolutionMax = Math.max(...evolution.map(row => Number(row[evolutionMetric]) || 0), 0);
  const evolutionCeiling = evolutionMetric === "abertura"
    ? Math.max(5, Math.ceil(evolutionMax * 1.2 / 5) * 5)
    : Math.max(0.2, Math.ceil(evolutionMax * 1.25 * 10) / 10);

  // Comparação apenas dentro do mesmo tipo e da seleção atual; sem benchmark setorial.
  const recentSignal = useMemo(() => {
    const ordered = [...filtered]
      .filter(c => Boolean(c.sent_at) && c.recipients > 0)
      .sort((a, b) => (b.sent_at || "").localeCompare(a.sent_at || ""));
    const latest = ordered[0];
    if (!latest) return null;
    const previous = ordered.filter(c => c.id !== latest.id && c.type === latest.type).slice(0, 3);
    if (previous.length < 3) return null;
    const baseline = avg(previous, "open_rate");
    const delta = latest.open_rate - baseline;
    if (Math.abs(delta) < 1.5) return null;
    return { latest, baseline, delta };
  }, [filtered]);

  const latestDate = evolution.length ? evolution[evolution.length - 1] : null;
  const previousDate = evolution.length > 1 ? evolution[evolution.length - 2] : null;
  const latestRate = latestDate ? Number(latestDate[evolutionMetric]) : null;
  const previousRate = previousDate ? Number(previousDate[evolutionMetric]) : null;

  const kpis = [
    { label: "CAMPANHAS", value: count(stats.campaigns), note: "No intervalo selecionado", icon: Mail, role: "volume" },
    { label: "DESTINATÁRIOS", value: compact(stats.recipients), note: "Soma das campanhas", icon: ArrowUpRight, role: "volume" },
    { label: "ENTREGABILIDADE", value: stats.recipients ? pct(stats.delivery) : "—", note: "Entregues / destinatários", icon: Inbox, role: "quality" },
    { label: "ABERTURA MÉDIA", value: stats.campaigns ? pct(stats.opening) : "—", note: "Média por campanha", icon: Eye, role: "response", highlight: "opening" },
    { label: "CLIQUE MÉDIO", value: stats.campaigns ? pct(stats.clicks) : "—", note: "Média por campanha", icon: MousePointer2, role: "response", highlight: "click" },
    { label: "DESCADASTRO MÉDIO", value: stats.campaigns ? pct(stats.unsub) : "—", note: "Média por campanha", icon: Users, role: "quality" },
  ];

  if (loading) return <div className="cs-email-exec__loading" role="status">Carregando indicadores das campanhas de E-mail...</div>;
  if (!filtered.length) return <div className="cs-email-exec__empty"><Mail size={26}/><h2>Nenhuma campanha no período</h2><p>Altere a categoria ou a janela de análise para consultar outros envios.</p></div>;

  return <div className="cs-email-exec__workspace">
    <Panel
      title="Resumo do período"
      subtitle="Volume de envios, entrega e resposta às campanhas"
      className="cs-email-exec__summary"
      accessory={<div className="cs-email-exec__summary-aside">
        <div className="cs-email-exec__summary-base" aria-label={`Base analisada: ${stats.commercial.length} campanhas comerciais e ${stats.news.length} edições CS News`}>
          <span>BASE CONSULTADA</span>
          <strong>{count(stats.commercial.length)} Comercial <i aria-hidden="true"/> {count(stats.news.length)} CS News</strong>
        </div>
        <details className="cs-email-exec__method">
          <summary><Info size={13} aria-hidden="true"/> Como calculamos</summary>
          <div className="cs-email-exec__method-content">
            <strong>Critérios de leitura</strong>
            <p>Destinatários: soma dos públicos de cada disparo; não são pessoas únicas.</p>
            <p>Entregabilidade: total entregue dividido pelo total de destinatários.</p>
            <p>Abertura, clique e descadastro: médias simples por campanha, sem ponderação por volume.</p>
          </div>
        </details>
      </div>}
    >
      <div className="cs-email-exec__brief" aria-label="Resumo executivo de e-mail">
        <section className="cs-email-exec__brief-response" aria-labelledby="cs-email-response-title">
          <div className="cs-email-exec__brief-header">
            <span className="cs-email-exec__brief-code">01 / RESPOSTA</span>
            <h3 id="cs-email-response-title">Interação com os envios</h3>
          </div>
          <div className="cs-email-exec__brief-response-metrics">
            {kpis.filter(item => item.role === "response").map(({ label, value, note, icon: Icon, highlight }) =>
              <div key={label} className={`cs-email-exec__brief-hero cs-email-exec__brief-hero--${highlight}`}>
                <div className="cs-email-exec__brief-label"><Icon size={15} aria-hidden="true"/><span>{label}</span></div>
                <strong>{value}</strong>
                <small>{note}</small>
              </div>)}
          </div>
          <div className={`cs-email-exec__brief-signal${recentSignal && recentSignal.delta < 0 ? " cs-email-exec__brief-signal--down" : ""}`}>
            <div className="cs-email-exec__brief-signal-text">
              <span>{recentSignal ? "ÚLTIMO ENVIO · COMPARAÇÃO INTERNA" : "LEITURA DO PERÍODO"}</span>
              {recentSignal ? <p>
                <strong>{recentSignal.delta < 0 ? "Abertura em queda" : "Abertura acima do histórico"} ({signedPoints(recentSignal.delta)})</strong>
                <span> · {pct(recentSignal.latest.open_rate)} na última campanha, contra {pct(recentSignal.baseline)} de média nos três envios anteriores do mesmo tipo.</span>
              </p> : <p>As taxas de abertura e clique são médias por campanha. Entrega alta não indica, por si só, engajamento.</p>}
            </div>
            {recentSignal && <button type="button" onClick={() => onOpenCampaign(recentSignal.latest)} aria-label={`Ver campanha ${recentSignal.latest.name}`}>
              Ver campanha <ArrowRight size={13} aria-hidden="true"/>
            </button>}
          </div>
        </section>
        <section className="cs-email-exec__brief-operation" aria-labelledby="cs-email-operation-title">
          <div className="cs-email-exec__brief-header">
            <span className="cs-email-exec__brief-code">02 / OPERAÇÃO</span>
            <h3 id="cs-email-operation-title">Alcance e integridade da base</h3>
          </div>
          <div className="cs-email-exec__brief-operational-grid">
            {kpis.filter(item => item.role !== "response").map(({ label, value, note, icon: Icon, role }) =>
              <div key={label} className={`cs-email-exec__brief-compact cs-email-exec__brief-compact--${role}`}>
                <div className="cs-email-exec__brief-label"><Icon size={14} aria-hidden="true"/><span>{label}</span></div>
                <strong>{value}</strong>
                <small>{note}</small>
              </div>)}
          </div>
        </section>
      </div>
    </Panel>

    <div className="cs-email-exec__main-grid">
      <Panel title="Desempenho por tipo" subtitle="Comercial × CS News · médias por campanha" className="cs-email-exec__compare-panel">
        <div className="cs-email-exec__compare-head" aria-label="Amostras de campanhas por tipo">
          <div className="cs-email-exec__compare-kind"><i className="cs-email-exec__compare-swatch cs-email-exec__compare-swatch--commercial" aria-hidden="true"/><strong>Comercial</strong><span>{count(stats.commercial.length)} campanhas</span></div>
          <div className="cs-email-exec__compare-kind"><i className="cs-email-exec__compare-swatch cs-email-exec__compare-swatch--news" aria-hidden="true"/><strong>CS News</strong><span>{count(stats.news.length)} campanhas</span></div>
        </div>
        {stats.commercial.length && stats.news.length ? <>
          <div className="cs-email-exec__compare-rows">
            {[
              { id: "open", label: "Abertura", commercial: avg(stats.commercial, "open_rate"), news: avg(stats.news, "open_rate") },
              { id: "click", label: "Clique", commercial: avg(stats.commercial, "click_rate"), news: avg(stats.news, "click_rate") },
            ].map(metric => {
              const top = Math.max(metric.commercial, metric.news, 0);
              const widthOf = (v: number) => top > 0 ? `${Math.max(0, v) / top * 100}%` : "0%";
              return <div key={metric.id} className="cs-email-exec__compare-row">
                <div className="cs-email-exec__compare-row-head"><strong>{metric.label}</strong><span>{signedPoints(metric.commercial - metric.news)} Comercial − CS News</span></div>
                <div className="cs-email-exec__compare-lanes">
                  <div className="cs-email-exec__compare-lane"><span className="cs-email-exec__compare-lane-label">COM</span><div className="cs-email-exec__compare-track" role="img" aria-label={`Comercial: ${pct(metric.commercial)}; maior valor da linha: ${pct(top)}`}><i className="cs-email-exec__compare-fill cs-email-exec__compare-fill--commercial" style={{width: widthOf(metric.commercial)}}/></div><strong>{pct(metric.commercial)}</strong></div>
                  <div className="cs-email-exec__compare-lane"><span className="cs-email-exec__compare-lane-label">NEWS</span><div className="cs-email-exec__compare-track" role="img" aria-label={`CS News: ${pct(metric.news)}; maior valor da linha: ${pct(top)}`}><i className="cs-email-exec__compare-fill cs-email-exec__compare-fill--news" style={{width: widthOf(metric.news)}}/></div><strong>{pct(metric.news)}</strong></div>
                </div>
              </div>;
            })}
          </div>
          <div className="cs-email-exec__compare-health" aria-label="Indicadores operacionais sem escala comparativa">
            <div><span>Entrega</span><strong>{pct(avg(stats.commercial, "delivery_rate"))} <i>×</i> {pct(avg(stats.news, "delivery_rate"))}</strong><small>Comercial / CS News</small></div>
            <div><span>Bounce</span><strong>{pct(avg(stats.commercial, "bounce_rate"))} <i>×</i> {pct(avg(stats.news, "bounce_rate"))}</strong><small>Menor taxa é preferível</small></div>
          </div>
          <p className="cs-email-exec__compare-note">As barras comparam apenas os dois tipos na mesma linha; a maior taxa ocupa todo o trilho. Não representam uma meta ou 100% de desempenho.</p>
        </> : <div className="cs-email-exec__compare-single">
          <p>Há apenas um tipo de campanha na seleção atual. Comparar barras seria enganoso.</p>
          {(stats.commercial.length ? [{label: "Comercial", rows: stats.commercial}] : stats.news.length ? [{label:"CS News",rows:stats.news}] : []).map(item => <div key={item.label} className="cs-email-exec__compare-single-values">
            <span>{item.label}</span><strong>{pct(avg(item.rows, "open_rate"))} abertura</strong><strong>{pct(avg(item.rows, "click_rate"))} clique</strong>
          </div>)}
          <span>Selecione “Todas as campanhas” para comparar Comercial e CS News.</span>
        </div>}
      </Panel>

      <Panel title="Evolução no período" subtitle="Destinatários e taxa selecionada por data de disparo"
        accessory={<div className="cs-email-exec__evolution-actions"><span className="cs-email-exec__micro">{evolution.length} datas</span>
          <div className="cs-email-exec__metric-switch" aria-label="Taxa exibida no gráfico">
            <button aria-pressed={evolutionMetric === "abertura"} onClick={() => setEvolutionMetric("abertura")}>Abertura</button>
            <button aria-pressed={evolutionMetric === "cliques"} onClick={() => setEvolutionMetric("cliques")}>Clique</button>
          </div>
        </div>}>
        <div className="cs-email-exec__legend"><span><i className="red"/> Destinatários</span><span><i className={evolutionMetric === "abertura" ? "blue" : "green"}/> {evolutionMetric === "abertura" ? "Taxa de abertura" : "Taxa de clique"}</span><span className="cs-email-exec__legend-tip">Dois eixos · escalas diferentes</span></div>
        {evolution.length > 1 ? <>
          <div className="cs-email-exec__chart cs-email-exec__chart--executive">
            <ResponsiveContainer width="100%" height="100%"><ComposedChart data={evolution} margin={{ top: 7, right: 5, bottom: 0, left: -20 }}>
              <CartesianGrid stroke="rgba(140,160,184,.11)" vertical={false}/>
              <XAxis dataKey="date" stroke="#94acc3" tickLine={false} axisLine={false} tick={{ fontSize: 10 }}/>
              <YAxis yAxisId="left" tickFormatter={compact} stroke="#94acc3" tickLine={false} axisLine={false} tick={{ fontSize: 10 }}/>
              <YAxis yAxisId="right" orientation="right" domain={[0, evolutionCeiling]} tickFormatter={v => `${Number(v).toLocaleString("pt-BR", { maximumFractionDigits: 1 })}%`} stroke="#94acc3" tickLine={false} axisLine={false} tick={{ fontSize: 10 }}/>
              <Tooltip {...tooltipStyle} formatter={(v: number | string, name: string | number, item: any) => [name === "Destinatários" ? count(Number(v)) : pct(Number(v)), `${String(name)}${item.payload?.qtd ? ` · ${item.payload.qtd} campanha(s)` : ""}`]}/>
              <Bar yAxisId="left" dataKey="envios" name="Destinatários" fill="rgba(247,48,78,.30)" stroke="#f7304e" radius={[3,3,0,0]} maxBarSize={30}/>
              <Line yAxisId="right" type="monotone" dataKey={evolutionMetric} name={evolutionMetric === "abertura" ? "Abertura" : "Clique"} stroke={evolutionMetric === "abertura" ? "#74b3fa" : "#11d7af"} strokeWidth={2.5} dot={{ r: 2.6, fill: "#172536" }} activeDot={{ r: 5.5 }}/>
              {latestDate && <ReferenceDot yAxisId="right" x={latestDate.date} y={Number(latestDate[evolutionMetric])} r={5} fill={evolutionMetric === "abertura" ? "#74b3fa" : "#11d7af"} stroke="#f6f8fb" strokeWidth={1.5}/>}
            </ComposedChart></ResponsiveContainer>
          </div>
          {latestDate && <div className="cs-email-exec__evolution-last" aria-label="Leitura da última data consultada">
            <div><span>ÚLTIMA DATA</span><strong>{latestDate.date} <small>· {count(latestDate.qtd)} {latestDate.qtd === 1 ? "campanha" : "campanhas"}</small></strong></div>
            <div><span>{evolutionMetric === "abertura" ? "ABERTURA" : "CLIQUE"}</span><strong>{pct(latestRate ?? 0)}</strong></div>
            {previousRate !== null && latestRate !== null && <div className={latestRate < previousRate ? "cs-email-exec__evolution-delta--down" : "cs-email-exec__evolution-delta--up"}>
              <span>VS. DATA ANTERIOR</span><strong>{signedPoints(latestRate - previousRate)}</strong>
            </div>}
          </div>}
          <p className="cs-email-exec__chart-note">Colunas: destinatários somados por data (não únicos). Linha: média simples da taxa por campanha naquele dia.</p>
        </> : <NotAvailable>São necessárias campanhas em pelo menos duas datas diferentes para mostrar a evolução.</NotAvailable>}
      </Panel>

      <Panel title="Leitura executiva" subtitle="Diagnósticos e próximos testes a partir das campanhas"
        accessory={insights.length > 3 ? <button type="button" className="cs-email-exec__text-btn" onClick={() => setShowMoreInsights(true)} aria-haspopup="dialog" aria-expanded={showMoreInsights}>Ver todas ({insights.length}) <ArrowRight size={13}/></button> : undefined}>
        <div className="cs-email-exec__insights">
          {insights.length ? insights.slice(0, 3).map((ins, i) => <article key={`${ins.title}-${i}`} className={`cs-email-exec__insight cs-email-exec__insight--${ins.type} ${i === 0 ? "cs-email-exec__insight--priority" : ""}`}>
            <span className="cs-email-exec__insight-index">{String(i + 1).padStart(2, "0")}</span>
            <div><strong>{ins.title}</strong><p>{ins.body}</p>{ins.campaign && <button type="button" onClick={() => onOpenCampaign(ins.campaign!)}>{ins.action ?? "Examinar campanha"} <ArrowRight size={12}/></button>}</div>
          </article>) : <NotAvailable>É preciso ter mais campanhas para comparar tendências e prioridades.</NotAvailable>}
        </div>
      </Panel>
    </div>

    <Sheet open={showMoreInsights} onOpenChange={setShowMoreInsights}>
      <SheetContent side="right" className="cs-email-exec__insights-sheet">
        <SheetHeader className="cs-email-exec__insights-sheet-head">
          <span className="cs-email-exec__insights-sheet-kicker">CS DASH / INTELIGÊNCIA DE CAMPANHAS</span>
          <SheetTitle className="cs-email-exec__insights-sheet-title">Leitura executiva</SheetTitle>
          <SheetDescription className="cs-email-exec__insights-sheet-desc">
            {insights.length} leituras sobre {count(filtered.length)} campanhas selecionadas. Comparações internas, sem geração por IA.
          </SheetDescription>
        </SheetHeader>
        <div className="cs-email-exec__insights-sheet-body">
          {insights.map((ins, i) => <article key={`sheet-${ins.title}-${i}`} className={`cs-email-exec__insight cs-email-exec__insight--${ins.type} ${i === 0 ? "cs-email-exec__insight--priority" : ""}`}>
            <span className="cs-email-exec__insight-index">{String(i + 1).padStart(2, "0")}</span>
            <div><strong>{ins.title}</strong><p>{ins.body}</p>
              {ins.campaign && <button type="button" onClick={() => { setShowMoreInsights(false); onOpenCampaign(ins.campaign!); }}>
                {ins.action ?? "Examinar campanha"} <ArrowRight size={12}/>
              </button>}
            </div>
          </article>)}
        </div>
        <div className="cs-email-exec__insights-sheet-foot">Leituras calculadas apenas a partir dos registros consultados. Não substituem a análise do conteúdo e do design dos e-mails.</div>
      </SheetContent>
    </Sheet>

    <div className={`cs-email-exec__secondary-grid${subjects.length ? " cs-email-exec__secondary-grid--with-subjects" : ""}`}>
      <Panel title="Horário dos envios" subtitle="Taxa média de abertura por horário registrado" className="cs-email-exec__hours-panel">
        {hours.reduce((sum, h) => sum + h.campanhas, 0) >= 3 && hours.length >= 2 ? <>
          <div className="cs-email-exec__hours-list" aria-label="Comparação de abertura por horário">
            {hours.map(h => {
              const maximum = Math.max(0, ...hours.map(row => row.media));
              const width = maximum > 0 ? Math.max(0, Math.min(100, h.media / maximum * 100)) : 0;
              const isHighest = h.media === maximum && maximum > 0;
              return <div className={`cs-email-exec__hour-row${isHighest ? " cs-email-exec__hour-row--highest" : ""}`} key={h.hora}>
                <span className="cs-email-exec__hour-time">{h.hora}</span>
                <div className="cs-email-exec__hour-track" role="img" aria-label={`${h.hora}: ${pct(h.media)} de abertura média em ${h.campanhas} ${h.campanhas === 1 ? "campanha" : "campanhas"}`}>
                  <span style={{ width: `${width}%` }} />
                </div>
                <strong>{pct(h.media)}</strong>
                <small>{h.campanhas} {h.campanhas === 1 ? "envio" : "envios"}</small>
              </div>;
            })}
          </div>
          {(() => {
            // A maior média pode ter pouca amostra; separe-a do horário mais observado.
            const top = [...hours].sort((a, b) => b.media - a.media || b.campanhas - a.campanhas)[0];
            const mostObserved = [...hours].sort((a, b) => b.campanhas - a.campanhas || a.hora.localeCompare(b.hora))[0];
            const topCount = hours.filter(h => h.media === top.media).length;
            return <div className="cs-email-exec__hours-reading" aria-label="Síntese das amostras por horário">
              <div className="cs-email-exec__hours-facts">
                <div className="cs-email-exec__hours-fact">
                  <span>MAIOR MÉDIA OBSERVADA</span>
                  <strong>{top.hora} <i>·</i> {pct(top.media)}</strong>
                  <small>{top.campanhas} {top.campanhas === 1 ? "envio" : "envios"}{topCount > 1 ? ` · ${topCount} horários empatados na taxa exata` : ""}</small>
                </div>
                <div className="cs-email-exec__hours-fact">
                  <span>MAIOR AMOSTRA</span>
                  <strong>{mostObserved.hora} <i>·</i> {mostObserved.campanhas} {mostObserved.campanhas === 1 ? "envio" : "envios"}</strong>
                  <small>{pct(mostObserved.media)} de abertura média</small>
                </div>
              </div>
              <p>{top.campanhas < 3 ? "O maior resultado vem de amostra pequena; ainda não indica o melhor horário." : "Comparação descritiva: os horários têm amostras de tamanhos diferentes."}</p>
            </div>;
          })()}
        </> : <NotAvailable>Não há horários distintos suficientes para uma comparação confiável.</NotAvailable>}
        <p className="cs-email-exec__footnote">Barras com escala relativa ao maior horário; não representam cumprimento de meta.</p>
      </Panel>

      <Panel title="Cobertura dos dados" subtitle="O que está disponível para análise" className="cs-email-exec__coverage-panel">
        <div className="cs-email-exec__coverage-refined">
          {[
            { label: "Assuntos cadastrados", value: campaignsWithSubject.length, denominator: filtered.length, tone: "subject" },
            { label: "Horário identificado", value: withHour.length, denominator: filtered.length, tone: "hour" },
          ].map(item => <div className={`cs-email-exec__coverage-line cs-email-exec__coverage-line--${item.tone}`} key={item.label}>
            <div className="cs-email-exec__coverage-line-head"><span>{item.label}</span><strong>{count(item.value)} <small>/ {count(item.denominator)}</small></strong></div>
            <div className="cs-email-exec__coverage-track" role="progressbar" aria-label={item.label} aria-valuenow={item.value} aria-valuemin={0} aria-valuemax={item.denominator || 1}>
              <span style={{width: `${item.denominator > 0 ? Math.min(100, item.value / item.denominator * 100) : 0}%`}} />
            </div>
          </div>)}
          <div className="cs-email-exec__coverage-unavailable">
            <div><span>Formato do e-mail</span><strong>Não informado</strong></div>
            <p>Campo indisponível na integração atual.</p>
          </div>
        </div>
        {withoutSubject.length > 0 ? <div className="cs-email-exec__coverage-next">
          <div><strong>{count(withoutSubject.length)} {withoutSubject.length === 1 ? "campanha pendente" : "campanhas pendentes"}</strong><span>Sem assunto cadastrado, não é possível comparar a performance das linhas de assunto.</span></div>
          <button type="button" className="cs-email-exec__coverage-action" onClick={() => onOpenCampaign(withoutSubject[0])}>Cadastrar <ArrowRight size={13}/></button>
        </div> : <p className="cs-email-exec__coverage-complete">Todos os assuntos da seleção estão cadastrados.</p>}
      </Panel>

      <Panel title="Entrega e resposta" subtitle="Volume entregue e interação estimada" className="cs-email-exec__engagement-panel">
        <div className="cs-email-exec__engagement-refined">
          <div className="cs-email-exec__delivery-row">
            <div className="cs-email-exec__engagement-metric-head"><span>ENTREGA CONFIRMADA</span><strong>{pct(stats.recipients ? stats.delivered / stats.recipients * 100 : 0)}</strong></div>
            <div className="cs-email-exec__engagement-value">{count(stats.delivered)} <span>de {count(stats.recipients)} destinatários</span></div>
            <div className="cs-email-exec__engagement-track cs-email-exec__engagement-track--delivery" role="progressbar" aria-label="Percentual de entregas sobre destinatários" aria-valuemin={0} aria-valuemax={100} aria-valuenow={stats.recipients ? Math.round(stats.delivered / stats.recipients * 1000) / 10 : 0}>
              <span style={{width: `${stats.recipients ? Math.min(100, Math.max(0, stats.delivered / stats.recipients * 100)) : 0}%`}} />
            </div>
          </div>
          <div className="cs-email-exec__engagement-response-grid">
            <div className="cs-email-exec__response-block cs-email-exec__response-block--opens">
              <span>ABERTURAS ESTIMADAS</span><strong>{compact(estimated.opens)}</strong><small>{pct(stats.delivered ? estimated.opens / stats.delivered * 100 : 0)} dos entregues</small>
              <div className="cs-email-exec__engagement-track cs-email-exec__engagement-track--open" role="progressbar" aria-label="Aberturas estimadas sobre entregues" aria-valuemin={0} aria-valuemax={100} aria-valuenow={stats.delivered ? Math.round(estimated.opens / stats.delivered * 1000) / 10 : 0}>
                <span style={{width: `${stats.delivered ? Math.min(100, Math.max(0, estimated.opens / stats.delivered * 100)) : 0}%`}} />
              </div>
            </div>
            <div className="cs-email-exec__response-block cs-email-exec__response-block--clicks">
              <span>CLIQUES ESTIMADOS</span><strong>{count(estimated.clicks)}</strong><small>{pct(stats.delivered ? estimated.clicks / stats.delivered * 100 : 0)} dos entregues</small>
              <p>Próximo teste: clareza do CTA e destino do link.</p>
            </div>
          </div>
        </div>
        <p className="cs-email-exec__footnote">Aberturas e cliques calculados com taxas de cada campanha; não são usuários únicos nem etapas sequenciais.</p>
      </Panel>

      {subjects.length > 0 && <Panel title="Assuntos com mais abertura" subtitle="Entre os assuntos efetivamente cadastrados">
        <div className="cs-email-exec__subjects">{subjects.map((c, i) => <button key={c.id} onClick={() => onOpenCampaign(c)}>
          <span>{i+1}</span><b title={c.subject || ""}>{c.subject}</b><strong>{pct(c.open_rate)}</strong>
        </button>)}</div>
        <p className="cs-email-exec__footnote">Ranking descritivo; audiências e tamanhos de amostra podem variar.</p>
      </Panel>}
    </div>

    <Panel title={`Campanhas do período (${count(filtered.length)})`} subtitle="Comparação operacional · selecione uma campanha para investigar"
      className="cs-email-exec__table-panel" accessory={<div className="cs-email-exec__toolbar">
        <label><Search size={14}/><input aria-label="Buscar campanha" placeholder="Buscar campanha ou assunto..." value={search} onChange={e => setSearch(e.target.value)}/>{search && <button onClick={() => setSearch("")} aria-label="Limpar busca"><X size={13}/></button>}</label>
        <span className="cs-email-exec__table-count">Exibindo {count(tableRows.length)} de {count(filtered.length)}</span>
        <select aria-label="Ordenar campanhas" value={sortBy} onChange={e => setSortBy(e.target.value as SortKey)}>
          <option value="sent_at">Mais recentes</option><option value="open_rate">Maior abertura</option><option value="open_rate_asc">Menor abertura</option><option value="click_rate">Maior clique</option><option value="delivery_rate">Maior entrega</option>
        </select>
        {filtered.length > 10 && <button type="button" className="cs-email-exec__view-all" onClick={() => setShowAllCampaigns(v => !v)}>{showAllCampaigns ? "Ver menos" : "Ver todas"} <ArrowRight size={13}/></button>}
      </div>}>
      <div className="cs-email-exec__compare-selection">
        <p>Selecione de 2 a 3 campanhas para comparar o desempenho lado a lado.</p>
        <div>
          <span>{compareSelection.length}/3 selecionadas</span>
          {compareSelection.length > 0 && <button type="button" className="cs-email-exec__compare-clear" onClick={() => setSelectedForCompare([])}>Limpar</button>}
          <button type="button" disabled={compareSelection.length < 2} onClick={() => onCompareCampaigns(compareSelection)}>
            Comparar campanhas ({compareSelection.length}) <ArrowRight size={13}/>
          </button>
        </div>
      </div>
      <div className="cs-email-exec__table-scroll"><table><thead><tr><th className="cs-email-exec__compare-select-heading"><span className="sr-only">Comparar</span></th><th>Campanha</th><th>Tipo</th><th>Data</th><th>Envios</th><th>Entrega</th><th>Abertura</th><th>Clique</th><th>Bounce</th><th>Detalhes</th></tr></thead>
        <tbody>{tableRows.map(c => <tr key={c.id} className={compareSelection.some(x => x.id === c.id) ? "cs-email-exec__table-selected" : ""}>
          <td className="cs-email-exec__compare-select-cell"><input type="checkbox" aria-label={`Selecionar ${c.name} para comparar`}
            checked={compareSelection.some(x => x.id === c.id)} disabled={!compareSelection.some(x => x.id === c.id) && compareSelection.length >= 3}
            onChange={() => toggleCompare(c.id)}/></td>
          <td title={c.name}><span className="cs-email-exec__campaign-name">{c.name}</span></td>
          <td><span className={`cs-email-exec__badge cs-email-exec__badge--${c.type}`}>{c.type === "news" ? "CS News" : "Comercial"}</span></td>
          <td>{dateLabel(c.sent_at)}</td><td>{count(c.recipients)}</td><td>{pct(c.delivery_rate)}</td>
          <td className="cs-email-exec__strong" title={`Média de ${c.type === "news" ? "CS News" : "Comercial"}: ${pct(avg(c.type === "news" ? stats.news : stats.commercial, "open_rate"))}`}>
            {pct(c.open_rate)}
            {(c.type === "news" ? stats.news : stats.commercial).length >= 3 && Math.abs(c.open_rate - avg(c.type === "news" ? stats.news : stats.commercial, "open_rate")) >= 1.5 &&
              <span className={`cs-email-exec__rate-delta${c.open_rate < avg(c.type === "news" ? stats.news : stats.commercial, "open_rate") ? " cs-email-exec__rate-delta--down" : ""}`}>{signedPoints(c.open_rate - avg(c.type === "news" ? stats.news : stats.commercial, "open_rate"))}</span>}
          </td><td>{pct(c.click_rate)}</td><td>{pct(c.bounce_rate)}</td>
          <td><button className="cs-email-exec__detail" onClick={() => onOpenCampaign(c)}>Ver detalhes</button></td>
        </tr>)}</tbody></table>
        {!tableRows.length && <p className="cs-email-exec__table-empty">Nenhuma campanha corresponde à busca.</p>}
      </div>
    </Panel>
    <p className="cs-email-exec__data-note"><Info size={13}/> Indicadores de campanhas sincronizadas (limite de 500 registros por consulta). Taxas médias são simples por campanha; contagens de abertura e clique são estimativas, não pessoas únicas. Comparações são apenas internas ao período e à seleção atual.</p>
  </div>;
}
