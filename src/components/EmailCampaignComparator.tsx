import { useState } from "react";
import type { EmailCampaign } from "@/hooks/useEmailMarketing";
import { ArrowRight, ChevronDown, Download, GitCompare, Info } from "lucide-react";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import "@/styles/csEmailCampaignComparatorV1.css";

interface Props {
  items: EmailCampaign[];
  onClose: () => void;
  onOpenCampaign: (item: EmailCampaign) => void;
}

type RateKey = "open_rate" | "click_rate" | "delivery_rate" | "bounce_rate" | "spam_rate" | "unsubscribe_rate";
type Metric = { key: RateKey; label: string; direction: "high" | "low" };

const LETTERS = ["A", "B", "C"] as const;
const RESPONSE: Metric[] = [
  { key: "open_rate", label: "Abertura", direction: "high" },
  { key: "click_rate", label: "Clique", direction: "high" },
];
const QUALITY: Metric[] = [
  { key: "delivery_rate", label: "Entregabilidade", direction: "high" },
  { key: "bounce_rate", label: "Bounce", direction: "low" },
  { key: "unsubscribe_rate", label: "Descadastro", direction: "low" },
  { key: "spam_rate", label: "Spam", direction: "low" },
];

const shown = (value: number) => Math.round((Number.isFinite(Number(value)) ? Number(value) : 0) * 10) / 10;
const percent = (value: number) => `${shown(value).toLocaleString("pt-BR", { minimumFractionDigits: 1, maximumFractionDigits: 1 })}%`;
const integer = (value: number) => Math.round(Number(value) || 0).toLocaleString("pt-BR");
const pp = (value: number) => `${value < 0 ? "−" : value > 0 ? "+" : ""}${Math.abs(shown(value)).toLocaleString("pt-BR", { minimumFractionDigits: 1, maximumFractionDigits: 1 })} p.p.`;
const kind = (campaign: EmailCampaign) => campaign.type === "news" ? "CS News" : "Comercial";
const date = (campaign: EmailCampaign) => {
  const s = campaign.sent_at?.slice(0, 10);
  return s && /^\d{4}-\d{2}-\d{2}$/.test(s) ? s.split("-").reverse().join("/") : "Data não informada";
};
const columns = (n: number) => ({ gridTemplateColumns: `repeat(${n}, minmax(0, 1fr))` });
const get = (c: EmailCampaign, metric: Metric) => shown(Number(c[metric.key]));
const alike = (items: EmailCampaign[], metric: Metric) => items.every(c => get(c, metric) === get(items[0], metric));
const safeName = (s: string) => s || "Campanha sem nome";
const deltaCount = (a: number, b: number) => {
  const difference = Math.round(Number(b) || 0) - Math.round(Number(a) || 0);
  return difference === 0 ? "Mesmo volume" : `${difference > 0 ? "+" : "−"}${integer(Math.abs(difference))}`;
};
const compareRate = (items: EmailCampaign[], metric: Metric) => {
  const values = items.map(c => get(c, metric));
  if (items.length === 2) {
    const delta = shown(values[1] - values[0]);
    return delta === 0 ? "Mesmo valor" : pp(delta);
  }
  const spread = shown(Math.max(...values) - Math.min(...values));
  return spread === 0 ? "Mesmo valor" : pp(spread);
};
const compareCount = (items: EmailCampaign[], key: "recipients" | "delivered") => {
  if (items.length === 2) return deltaCount(items[0][key], items[1][key]);
  const values = items.map(c => Math.round(Number(c[key]) || 0));
  const spread = Math.max(...values) - Math.min(...values);
  return spread === 0 ? "Mesmo volume" : integer(spread);
};

function exportCsv(items: EmailCampaign[]) {
  const quote = (v: unknown) => {
    let value = String(v ?? "");
    // Impede que nomes de campanhas sejam executados como fórmula em planilhas.
    if (/^\s*[=+\-@]/.test(value)) value = "'" + value;
    return `"${value.replace(/"/g, '""')}"`;
  };
  const rows: unknown[][] = [["Campanha", "Tipo", "Data", "Destinatários", "Entregues", "Entrega (%)", "Abertura (%)", "Clique (%)", "Bounce (%)", "Spam (%)", "Descadastro (%)"]];
  items.forEach(c => rows.push([c.name, kind(c), c.sent_at ?? "", c.recipients, c.delivered,
    c.delivery_rate, c.open_rate, c.click_rate, c.bounce_rate, c.spam_rate, c.unsubscribe_rate]));
  const csv = "\ufeff" + rows.map(row => row.map(quote).join(";")).join("\r\n");
  const url = URL.createObjectURL(new Blob([csv], { type: "text/csv;charset=utf-8" }));
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = "cs-dash-email-comparacao.csv";
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function describe(items: EmailCampaign[]) {
  const open = RESPONSE[0];
  const click = RESPONSE[1];
  const displayed = items.map(c => get(c, open));
  const max = Math.max(...displayed);
  const min = Math.min(...displayed);
  const best = displayed.indexOf(max);
  const lowest = displayed.indexOf(min);
  const opensTie = alike(items, open);
  const clicksTie = alike(items, click);
  const sameType = items.every(c => c.type === items[0].type);

  let heading = "Abertura equivalente entre as campanhas";
  let detail = `Todas registram ${percent(max)} de abertura na precisão exibida.`;
  if (!opensTie && items.length === 2) {
    heading = `Campanha ${LETTERS[best]} registra ${pp(max - min)} de abertura frente à ${LETTERS[lowest]}`;
    detail = `${percent(max)} na ${LETTERS[best]} e ${percent(min)} na ${LETTERS[lowest]}.`;
  } else if (!opensTie) {
    heading = `Campanha ${LETTERS[best]} tem a maior abertura do grupo`;
    detail = `${percent(max)} na ${LETTERS[best]}; diferença de ${pp(max - min)} até a menor taxa.`;
  }
  const clickValues = items.map(c => get(c, click));
  const clickMax = Math.max(...clickValues);
  const clickMin = Math.min(...clickValues);
  const clickReading = clicksTie
    ? `Cliques iguais na precisão exibida (${percent(clickMax)}).`
    : `Cliques variam de ${percent(clickMin)} a ${percent(clickMax)}.`;
  const smallest = Math.min(...items.map(c => Number(c.recipients) || 0));
  const largest = Math.max(...items.map(c => Number(c.recipients) || 0));
  const sampleWarning = smallest < 500 || (smallest > 0 && largest / smallest >= 3);
  const caution = sampleWarning
    ? "Atenção: os volumes de destinatários são muito diferentes ou há uma base pequena."
    : !sameType ? "Tipos de campanha diferentes: o público e o objetivo podem não ser comparáveis."
    : "As diferenças observadas não demonstram a causa do desempenho.";
  return { heading, detail, clickReading, caution, sampleWarning, opensTie, clicksTie };
}

function ResponseMetric({ metric, items }: { metric: Metric; items: EmailCampaign[] }) {
  const tie = alike(items, metric);
  const max = Math.max(0.1, ...items.map(c => get(c, metric)));
  return <div className="cs-email-compare__response-row">
    <div className="cs-email-compare__response-label">
      <h4>{metric.label}</h4>
      {tie ? <span className="cs-email-compare__tie">Sem diferença na precisão exibida</span> : <span>Escala relativa ao maior valor</span>}
    </div>
    <div className="cs-email-compare__response-columns" style={columns(items.length)}>
      {items.map((c, i) => {
        const value = get(c, metric);
        return <div className="cs-email-compare__response-value" key={c.id}>
          <div className="cs-email-compare__response-top"><span className={`cs-email-compare__letter cs-email-compare__letter--${i}`}>{LETTERS[i]}</span><strong>{percent(value)}</strong></div>
          {!tie && <div className="cs-email-compare__track" role="img" aria-label={`Campanha ${LETTERS[i]}, ${metric.label.toLowerCase()} ${percent(value)}`}>
            <i className={`cs-email-compare__fill cs-email-compare__fill--${i}`} style={{ width: `${Math.max(0, Math.min(100, value / max * 100))}%` }}/>
          </div>}
        </div>;
      })}
    </div>
  </div>;
}

export function EmailCampaignComparator({ items, onClose, onOpenCampaign }: Props) {
  const [detailsOpen, setDetailsOpen] = useState(false);
  const compared = items.slice(0, 3);
  if (compared.length < 2) return null;
  const reading = describe(compared);
  const col = columns(compared.length);
  const deltaOpen = Math.max(...compared.map(c => shown(c.open_rate))) - Math.min(...compared.map(c => shown(c.open_rate)));
  const deltaClick = Math.max(...compared.map(c => shown(c.click_rate))) - Math.min(...compared.map(c => shown(c.click_rate)));

  return <Dialog open onOpenChange={open => { if (!open) onClose(); }}>
    <DialogContent className="cs-email-compare__dialog">
      <DialogHeader className="cs-email-compare__header">
        <div className="cs-email-compare__eyebrow"><GitCompare size={14} aria-hidden="true"/> E-MAIL / COMPARAÇÃO DE CAMPANHAS</div>
        <DialogTitle>Comparativo de desempenho</DialogTitle>
        <DialogDescription>{compared.length} campanhas selecionadas · taxas e volumes analisados separadamente.</DialogDescription>
        <div className="cs-email-compare__persistent-refs" style={col} aria-label="Campanhas comparadas: selecione uma para ver os detalhes">
          {compared.map((c, i) => <button type="button" key={c.id} className="cs-email-compare__persistent-item"
            title={`Abrir detalhes: ${safeName(c.name)}`} aria-label={`Abrir detalhes da campanha ${LETTERS[i]}: ${safeName(c.name)}`}
            onClick={() => { onClose(); onOpenCampaign(c); }}>
            <b className={`cs-email-compare__letter cs-email-compare__letter--${i}`}>{LETTERS[i]}</b>
            <span className="cs-email-compare__persistent-copy">
              <strong>{safeName(c.name)}</strong>
              <small>{kind(c)} · {date(c)} · {integer(c.recipients)} destinatários</small>
            </span>
            <ArrowRight size={13} aria-hidden="true"/>
          </button>)}
        </div>
      </DialogHeader>

      <div className="cs-email-compare__content">
        <div className="cs-email-compare__toolbar">
          <span>ANÁLISE COMPARATIVA</span>
          <button type="button" onClick={() => exportCsv(compared)}><Download size={14} aria-hidden="true"/> Exportar CSV</button>
        </div>

        <section className="cs-email-compare__decision" aria-label="Síntese executiva da comparação">
          <div className="cs-email-compare__decision-kicker">LEITURA DO COMPARATIVO</div>
          <h3>{reading.heading}</h3>
          <p>{reading.detail} {reading.clickReading}</p>
          <div className="cs-email-compare__decision-footer"><Info size={13} aria-hidden="true"/><span>{reading.caution}</span></div>
        </section>

        <section className="cs-email-compare__section cs-email-compare__section--response" aria-label="Resposta do público">
          <div className="cs-email-compare__section-heading"><h3>Resposta do público</h3><span>Comparação na mesma métrica</span></div>
          <ResponseMetric metric={RESPONSE[0]} items={compared}/>
          <ResponseMetric metric={RESPONSE[1]} items={compared}/>
          {compared.length === 2 && <div className="cs-email-compare__delta-strip">
            <div><span>Diferença na abertura</span><strong>{reading.opensTie ? "Empate" : pp(deltaOpen)}</strong></div>
            <div><span>Diferença no clique</span><strong>{reading.clicksTie ? "Empate" : pp(deltaClick)}</strong></div>
            <p>Amplitude entre as campanhas, sem indicar causalidade.</p>
          </div>}
        </section>

        <section className="cs-email-compare__details" aria-label="Qualidade do envio e volumes">
          <button type="button" className="cs-email-compare__details-trigger" aria-expanded={detailsOpen} onClick={() => setDetailsOpen(value => !value)}>
            <span><b>Qualidade do envio e volumes</b><small>Entrega, bounce, spam, descadastros e tamanho da base</small></span>
            <span className="cs-email-compare__details-action">{detailsOpen ? "Recolher" : "Ver indicadores"}<ChevronDown size={15} className={detailsOpen ? "is-open" : ""}/></span>
          </button>
          {detailsOpen && <div className="cs-email-compare__details-body">
            <div className="cs-email-compare__quality-header">
              <span>Métrica</span>
              <div className="cs-email-compare__quality-values" style={col}>{compared.map((c, i) => <b key={c.id}>{LETTERS[i]}</b>)}</div>
              <b className="cs-email-compare__quality-difference">{compared.length === 2 ? "Diferença B − A" : "Amplitude"}</b>
            </div>
            {QUALITY.map(metric => <div key={metric.key} className="cs-email-compare__quality-row">
              <span>{metric.label}</span>
              <div className="cs-email-compare__quality-values" style={col}>{compared.map(c => <strong key={c.id}>{percent(get(c, metric))}</strong>)}</div>
              <output className="cs-email-compare__quality-difference">{compareRate(compared, metric)}</output>
            </div>)}
            {[{label:"Destinatários", key:"recipients" as const},{label:"Entregues",key:"delivered" as const}].map(metric =>
              <div key={metric.key} className="cs-email-compare__quality-row cs-email-compare__quality-row--volume">
                <span>{metric.label}</span>
                <div className="cs-email-compare__quality-values" style={col}>{compared.map(c => <strong key={c.id}>{integer(c[metric.key])}</strong>)}</div>
                <output className="cs-email-compare__quality-difference">{compareCount(compared, metric.key)}</output>
              </div>)}
            <p className="cs-email-compare__details-note">{compared.length === 2 ? "Diferença calculada como B menos A." : "Amplitude = maior valor menos menor valor."} Taxas com uma casa decimal; volume não é indicador de qualidade. Para bounce, spam e descadastro, menor taxa é preferível. Diferenças descritivas não comprovam significância estatística.</p>
          </div>}
        </section>
        <p className="cs-email-compare__footer">Fonte: campanhas sincronizadas. Comparação descritiva; valores exibidos com uma casa decimal. As taxas podem usar denominadores diferentes.</p>
      </div>
    </DialogContent>
  </Dialog>;
}
