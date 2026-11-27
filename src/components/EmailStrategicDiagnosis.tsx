import { useEffect, useMemo, useState, type CSSProperties } from "react";
import { ArrowRight, Check, ClipboardCopy, GitCompare } from "lucide-react";
import type { EmailCampaign } from "@/hooks/useEmailMarketing";
import "@/styles/csEmailStrategicDiagnosisV1.css";

type Props = { campaigns: EmailCampaign[]; loading: boolean; onOpenCampaign: (campaign: EmailCampaign) => void; onCompareCampaigns: (campaigns: EmailCampaign[]) => void };
const validRate = (n: unknown): n is number => typeof n === "number" && Number.isFinite(n) && n >= 0 && n <= 100;
const validVolume = (n: unknown): n is number => typeof n === "number" && Number.isFinite(n) && n >= 0;
const pct = (n: number | null) => validRate(n) ? `${n.toLocaleString("pt-BR", { minimumFractionDigits: 1, maximumFractionDigits: 1 })}%` : "—";
const int = (n: number) => n.toLocaleString("pt-BR", { maximumFractionDigits: 0 });
const volume = (n: number) => !validVolume(n) ? "—" : n >= 1000 ? `${(n / 1000).toLocaleString("pt-BR", { maximumFractionDigits: 1 })} mil` : int(n);
const diff = (n: number) => `${n > 0 ? "+" : n < 0 ? "−" : ""}${Math.abs(n).toLocaleString("pt-BR", { minimumFractionDigits: 1, maximumFractionDigits: 1 })}`;
const date = (s: string | null, full = false) => s && Number.isFinite(Date.parse(s)) ? new Date(/^\d{4}-\d{2}-\d{2}$/.test(s) ? s + "T12:00:00" : s).toLocaleDateString("pt-BR", { day: "2-digit", month: "short", ...(full ? { year: "numeric" } : {}), timeZone: "America/Sao_Paulo" }).replace(/\./g, "") : "Sem data";
const kind = (c: EmailCampaign) => c.type === "news" ? "CS News" : "Comercial";
const cssVar = (name: string, value: string): CSSProperties => ({ [name]: value } as CSSProperties);
function volumeStep(max: number) {
  const raw = Math.max(1, max / 3);
  const magnitude = 10 ** Math.floor(Math.log10(raw));
  return Math.ceil(raw / magnitude) * magnitude;
}

export function EmailStrategicDiagnosis({ campaigns, loading, onOpenCampaign, onCompareCampaigns }: Props) {
  const [copyStatus, setCopyStatus] = useState<"idle" | "done" | "error">("idle");
  const d = useMemo(() => {
    const sorted = campaigns.filter(c => c.sent_at && Number.isFinite(Date.parse(c.sent_at))).sort((a,b) => Date.parse(b.sent_at!) - Date.parse(a.sent_at!));
    const latest = sorted[0];
    const group = latest ? sorted.filter(c => c.type === latest.type) : [];
    const peers = group.slice(1).filter(c => validRate(c.open_rate)).slice(0,3);
    const baseline = peers.length >= 2 ? peers.reduce((sum,c) => sum + c.open_rate, 0) / peers.length : null;
    const delta = latest && validRate(latest.open_rate) && baseline !== null ? latest.open_rate - baseline : null;
    const history = latest ? [latest, ...peers] : [];
    const samples = history.filter(c => validVolume(c.recipients)).sort((a,b) => b.recipients - a.recipients);
    const max = samples[0]?.recipients ?? 0;
    const min = samples[samples.length - 1]?.recipients ?? 0;
    const step = volumeStep(max);
    const axis = step * 3;
    const top = Math.max(25, Math.ceil(Math.max(0, ...history.map(c => validRate(c.open_rate) ? c.open_rate : 0)) / 5) * 5);
    const pending = campaigns.filter(c => !c.subject?.trim());
    const missing = (latest && !latest.subject?.trim() ? latest : sorted.find(c => !c.subject?.trim())) ?? pending[0];
    const similar = latest && validVolume(latest.recipients) && latest.recipients > 0 ? group.slice(1).filter(c => validVolume(c.recipients) && c.recipients > 0).sort((a,b) => Math.abs(Math.log(a.recipients / latest.recipients)) - Math.abs(Math.log(b.recipients / latest.recipients)))[0] : undefined;
    return { latest, history, peers, baseline, delta, samples, min, max, step, axis, top, missing, pending: pending.length, covered: campaigns.length - pending.length, commercial: campaigns.filter(c => c.type === "commercial").length, news: campaigns.filter(c => c.type === "news").length, pair: latest && similar ? [latest, similar] : group.slice(0,2) };
  }, [campaigns]);
  useEffect(() => { setCopyStatus("idle"); }, [campaigns]);
  const c = d.latest;
  const zero = c && c.open_rate === 0;
  const unavailable = !c || !validRate(c.open_rate);
  const roundedDelta = d.delta === null ? null : Number(d.delta.toFixed(1));
  const down = roundedDelta !== null && roundedDelta < 0;
  const title = !c ? "Nenhum envio datado na seleção" : unavailable ? "Abertura ainda não disponível" : zero ? `Nenhuma abertura registrada em ${c.name}.` : roundedDelta === null ? "Histórico insuficiente para avaliar a variação" : down ? "Abertura abaixo da referência interna" : roundedDelta > 0 ? "Abertura acima da referência interna" : "Abertura próxima da referência interna";
  const action = zero || unavailable ? "Confirmar a atualização dos eventos de abertura e a janela de apuração antes de avaliar assunto, público ou criativo." : "Conferir assunto, audiência e contexto do disparo antes de atribuir uma causa à diferença observada.";
  const checks = zero || unavailable ? [["Conferir eventos", "O RD registrou as aberturas corretamente?"], ["Validar apuração", "Há tempo suficiente desde o disparo?"], ["Revisar a campanha", "Depois, examinar assunto e audiência."]] : [["Conferir o assunto", "A linha de assunto foi registrada?"], ["Validar a audiência", "O público e a finalidade são comparáveis?"], ["Revisar o envio", "Examinar cliques, entrega e contexto."]];
  const copy = async () => {
    const text = [`CS Dash | Diagnóstico do período`, title, c ? `${c.name} · ${date(c.sent_at,true)} · ${pct(c.open_rate)} de abertura` : "Sem campanha datada", d.baseline !== null ? `Referência: ${pct(d.baseline)} em ${d.peers.length} envios anteriores do mesmo tipo. Diferença: ${d.delta === null ? "indisponível" : `${diff(d.delta)} p.p.`}.` : "Referência insuficiente", action, `Assuntos cadastrados: ${d.covered}/${campaigns.length}.`, "Comparação descritiva; públicos e objetivos podem diferir."].join("\n");
    try { await navigator.clipboard.writeText(text); setCopyStatus("done"); } catch { setCopyStatus("error"); }
  };
  if (loading) return <div className="cs-email-v75" aria-busy="true"><div className="empty">Consultando campanhas…</div></div>;
  return <div className="cs-email-v75" aria-label="Diagnóstico executivo de campanhas de e-mail">
    <header className="topline"><div><div className="overline">MARKETING / INTELIGÊNCIA DE CAMPANHAS</div><h2>Diagnóstico do período</h2><p>Desempenho recente e verificações prioritárias.</p></div><div className="topcontext"><span><i />{int(campaigns.length)} campanhas consultadas</span><span><b>{d.commercial}</b> comerciais · <b>{d.news}</b> CS News</span><button type="button" className="export" onClick={copy} disabled={!campaigns.length}>{copyStatus === "done" ? <Check size={13}/> : <ClipboardCopy size={13}/>} {copyStatus === "done" ? "Copiado" : "Copiar leitura"}</button><span role="status">{copyStatus === "error" ? "Não foi possível copiar." : ""}</span></div></header>
    {c ? <section className="incident"><div className="incidentmain">
      <div className="incidentintro"><div className="eyebrow"><span className="dot"/> CASO EM INVESTIGAÇÃO · ENVIO MAIS RECENTE</div><h3>{title}</h3><div className="name"><strong>{c.name}</strong><span className="pill">{kind(c)}</span><span>{date(c.sent_at,true)} · {volume(c.recipients)} destinatários</span></div>
      <div className="metrics"><div className="metric big"><span className="metriclabel">Abertura registrada</span><strong>{pct(c.open_rate)}</strong><span>Campanha mais recente</span></div><div className="metric"><span className="metriclabel">{d.peers.length === 3 ? "Três envios anteriores" : `${d.peers.length} envios anteriores`}</span><strong>{pct(d.baseline)}</strong><span>Média de abertura</span></div><div className="metric"><span className="metriclabel">Diferença observada</span><strong className={down ? "down" : ""}>{roundedDelta === null ? "—" : <>{diff(roundedDelta)}<span className="pp"> p.p.</span></>}</strong><span>Variação observada</span></div></div>
      <div className="incidentbottom"><p><strong>Primeira verificação:</strong> {action}</p><button type="button" className="link" onClick={() => onOpenCampaign(c)}>Examinar envio <ArrowRight size={13}/></button></div></div>
      <div className="history"><div className="eyebrow history-eyebrow">LEITURA COMPARATIVA</div><h3>Como se comportaram os envios anteriores?</h3><p className="description">Disparos independentes · escala comum de 0 a {d.top}%.</p><div className="historyhead"><span>Abertura por disparo</span><span className="axis">0% — {d.top}%</span></div>
      {d.history.map((row, i) => <div key={row.id} className={`histrow ${i === 0 ? "iscurrent" : ""}`}><button type="button" className="label campaign-label" title={row.name} onClick={() => onOpenCampaign(row)}><span>{row.name}</span><small>{date(row.sent_at)} · {i === 0 ? "mais recente" : kind(row)}</small></button><div className={`track ${d.baseline === null ? "no-ref" : ""}`} style={cssVar("--ref", `${(d.baseline ?? 0) / d.top * 100}%`)} aria-hidden="true">{validRate(row.open_rate) && <i className={`point ${i === 0 ? "last" : ""}`} style={cssVar("--x", `${row.open_rate / d.top * 100}%`)}/>}</div><b className="value">{pct(row.open_rate)}</b></div>)}
      <div className="histnote">{d.baseline !== null ? <><strong>Traço de referência:</strong> {pct(d.baseline)} é a média dos {d.peers.length} anteriores do mesmo tipo, não uma meta. Públicos e objetivos podem diferir.</> : "São necessários ao menos dois envios anteriores do mesmo tipo com taxa válida para calcular a referência."}</div></div></div>
      <div className="checkline"><div className="checktitle">SEQUÊNCIA DE INVESTIGAÇÃO<b>{zero || unavailable ? "Antes de interpretar a taxa" : "Antes de concluir a análise"}</b></div>{checks.map(([heading, description], i) => <div className="checkitem" key={heading}><span className="checknum">0{i+1}</span><div><strong>{heading}</strong><p>{description}</p></div></div>)}</div>
    </section> : <section className="incident empty">Nenhum envio com data válida. Ajuste a janela de análise ou o tipo de campanha.</section>}
    <div className="chapter"><span className="num">02 /</span><h3>Contexto para uma comparação confiável</h3><span className="sublabel">Dados complementares do período</span></div>
    <div className="lower"><section className="analysis"><div className="analysishead"><div><h3>{d.samples.length > 1 && d.min * 2 < d.max ? "Bases de envio muito diferentes" : "Bases de envio por campanha"}</h3><p>Destinatários por campanha · escala de 0 a {volume(d.axis)}</p></div></div>
      {d.samples.length ? <div className="barlist">{d.samples.map(row => <div key={row.id} className="barrow"><button type="button" className="barlabel campaign-label" title={row.name} onClick={() => onOpenCampaign(row)}><span>{row.name}</span><small>{date(row.sent_at)}</small></button><div className="bar" aria-hidden="true"><i style={cssVar("--w", `${row.recipients / d.axis * 100}%`)}/></div><strong title={`${int(row.recipients)} destinatários`}>{volume(row.recipients)}</strong></div>)}<div className="baraxis" aria-hidden="true"><span/><div className="ticks">{[0,d.step,d.step*2,d.axis].map(v => <span key={v}>{volume(v)}</span>)}</div><span/></div></div> : <p className="empty">Sem volumes válidos para comparação.</p>}
      <div className="mutedfoot">{d.samples.length > 1 && <strong>{volume(d.min)} × {volume(d.max)}. </strong>}Compare taxas considerando a finalidade e o tamanho do público.</div></section>
      <section className="analysis"><div className="analysishead"><div><h3>{!campaigns.length ? "Cobertura dos assuntos" : d.pending ? "Assuntos ainda não registrados" : "Assuntos registrados"}</h3><p>Cobertura dos campos necessários à análise.</p></div></div><div className="coverage"><div className="bigcount">{int(d.covered)}<small> / {int(campaigns.length)}</small></div><div className="coverdesc"><b>Assuntos de e-mail cadastrados</b><p>{!campaigns.length ? "Nenhuma campanha na seleção." : d.pending ? `${int(d.pending)} ${d.pending === 1 ? "campanha aguarda" : "campanhas aguardam"} cadastro.` : "Todos os assuntos estão registrados."}</p></div></div><div className="coverage-detail"><b>{d.pending ? "O que isso limita" : "Como interpretar"}</b><p>{d.pending ? "Os envios sem assunto não permitem investigar a relação entre a linha utilizada e a taxa de abertura." : "O assunto ajuda a investigar a abertura, mas não comprova a causa nem substitui a análise do conteúdo."}</p></div><div className="actionrow"><span>Próximo passo</span>{d.missing ? <button type="button" onClick={() => onOpenCampaign(d.missing!)}>Cadastrar assunto <ArrowRight size={13}/></button> : c ? <button type="button" onClick={() => onOpenCampaign(c)}>Examinar envio <ArrowRight size={13}/></button> : <span>Sem registros</span>}</div></section></div>
    <footer className="footer"><span><strong>Critério:</strong> diferenças observadas não demonstram causalidade ou significância estatística.</span>{d.pair.length === 2 && <button type="button" className="link" onClick={() => onCompareCampaigns(d.pair)} title="Último envio e campanha do mesmo tipo com volume mais próximo"> <GitCompare size={13}/> Comparar campanhas <ArrowRight size={13}/></button>}</footer>
    <details className="method"><summary>Critérios e limites da leitura</summary><p>Até três envios anteriores do mesmo tipo com taxa válida, dentro do filtro; mínimo de dois para a média. O comparador prioriza volume próximo, sem afirmar que os públicos são iguais. Pontos mostram taxas isoladas e barras representam destinatários em escala comum, não metas. Consulta limitada a 500 campanhas. Assunto não equivale ao conteúdo completo do e-mail. Uma taxa zerada pode depender da apuração ou da sincronização.</p></details>
  </div>;
}
