import { useState, useMemo, useCallback, useEffect } from "react";
import { authHeader } from "@/lib/apiClient";
import { EmailExecutiveCS } from "@/components/EmailExecutiveCS";
import { EmailStrategicDiagnosis } from "@/components/EmailStrategicDiagnosis";
import { InstagramExecutiveDatePicker } from "@/components/InstagramExecutiveDatePicker";
import { EmailCampaignComparator } from "@/components/EmailCampaignComparator";
import "@/styles/csInstagramCalendarioV5.css";
import "@/styles/csEmailCampaignDetailV2.css";
import { GlassCard } from "@/components/GlassCard";
import { Skeleton } from "@/components/ui/skeleton";
import { useEmailCampaigns, EmailCampaign } from "@/hooks/useEmailMarketing";
import { supabaseWpp } from "@/integrations/supabase/wppClient";
import {
  Mail, TrendingUp, Users, MousePointerClick,
  BarChart2, ChevronDown, ChevronUp, X, ArrowUpDown,
  CheckCircle2, AlertCircle, Newspaper, ShoppingBag,
  Sparkles, Shield, GitCompare, Clock, ArrowLeft, ExternalLink,
  TriangleAlert, Trophy, Layers, Pencil, Check, ArrowRight,
} from "lucide-react";
import {
  LineChart, Line, XAxis, YAxis, Tooltip, ResponsiveContainer,
  Cell, Legend,
} from "recharts";
import { cn } from "@/lib/utils";

// ── Visuais ───────────────────────────────────────────────────────────────────

const TT = {
  contentStyle: {
    background: "hsl(240 20% 11%)",
    border: "1px solid hsl(240 15% 14%)",
    borderRadius: 10, fontSize: 11,
    color: "hsl(0 0% 96%)",
    minWidth: 140, padding: "8px 12px",
  },
  labelStyle: { color: "hsl(0 0% 96%)", fontWeight: 600, marginBottom: 2 },
  itemStyle:  { color: "hsl(0 0% 80%)" },
  cursor:     { fill: "hsl(0 0% 100% / 0.03)" },
};

const P     = "hsl(355 82% 51%)";
const GOLD  = "hsl(43 96% 56%)";
const GREEN = "hsl(142 71% 45%)";

const pct  = (n: number) => n.toFixed(1) + "%";
const fmt  = (n: number) => n >= 1000 ? (n / 1000).toFixed(1) + "k" : String(Math.round(n));

// Benchmark do setor — educação/confecção B2B Brasil
const BENCHMARK = {
  open_rate:        { good: 30, warn: 20,  label: "Abertura",     ref: "Setor B2B Educação" },
  click_rate:       { good: 3,  warn: 1.5, label: "Clique",       ref: "Setor B2B Educação" },
  bounce_rate:      { good: 1,  warn: 2,   label: "Bounce",       ref: "Máx recomendado",   invert: true },
  spam_rate:        { good: 0.05, warn: 0.1, label: "Spam",       ref: "Máx recomendado",   invert: true },
  unsubscribe_rate: { good: 0.3, warn: 0.5, label: "Descadastro", ref: "Máx recomendado",   invert: true },
  delivery_rate:    { good: 98, warn: 95,  label: "Entrega",      ref: "Mínimo esperado" },
};

type EmailTab = "visao-geral" | "campanhas" | "analise";

function TypeBadge({ type }: { type: "news" | "commercial" }) {
  return (
    <span className={cn(
      "inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[9px] font-bold uppercase tracking-wider",
      type === "news"
        ? "bg-blue-500/15 text-blue-400"
        : "bg-primary/15 text-primary"
    )}>
      {type === "news"
        ? <Newspaper className="h-2.5 w-2.5" />
        : <ShoppingBag className="h-2.5 w-2.5" />}
      {type === "news" ? "News" : "Comercial"}
    </span>
  );
}

// ── Score de entregabilidade ──────────────────────────────────────────────────

function calcDelivScore(c: EmailCampaign): { score: number; level: "green" | "yellow" | "red"; label: string } {
  let score = 100;
  // Penalidades
  if (c.bounce_rate > 2)      score -= 30;
  else if (c.bounce_rate > 1) score -= 15;
  if (c.spam_rate > 0.1)      score -= 25;
  else if (c.spam_rate > 0.05) score -= 10;
  if (c.unsubscribe_rate > 0.5) score -= 15;
  else if (c.unsubscribe_rate > 0.3) score -= 7;
  if (c.delivery_rate < 95)   score -= 20;
  else if (c.delivery_rate < 98) score -= 8;
  score = Math.max(0, Math.min(100, score));
  const level = score >= 75 ? "green" : score >= 50 ? "yellow" : "red";
  const label = score >= 75 ? "Boa entregabilidade" : score >= 50 ? "Atenção necessária" : "Risco de reputação";
  return { score, level, label };
}

function DelivScore({ campaign }: { campaign: EmailCampaign }) {
  const { score, level, label } = calcDelivScore(campaign);
  const color = level === "green" ? GREEN : level === "yellow" ? GOLD : P;
  const pctW  = `${score}%`;

  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between">
        <span className="text-[11px] font-semibold">{label}</span>
        <span className="text-lg font-bold" style={{ color }}>{score}/100</span>
      </div>
      <div className="h-2 rounded-full bg-muted/30 overflow-hidden">
        <div className="h-full rounded-full transition-all" style={{ width: pctW, background: color }} />
      </div>
      <div className="flex items-center justify-between text-[10px] text-muted-foreground mt-1.5 pt-1.5 border-t border-border/30">
        <span className="flex items-center gap-1">
          <Users className="h-3 w-3" />
          {fmt(campaign.recipients)} destinatários
        </span>
        <span>{fmt(campaign.delivered)} entregues</span>
      </div>
      <div className="grid grid-cols-3 gap-2 mt-3">
        {[
          {
            key: "bounce_rate",      val: campaign.bounce_rate,      good: 1,    warn: 2,    inv: true,
            abs: fmt(campaign.recipients - campaign.delivered),
          },
          {
            key: "spam_rate",        val: campaign.spam_rate,        good: 0.05, warn: 0.1,  inv: true,
            abs: fmt(Math.round(campaign.delivered * campaign.spam_rate / 100)),
          },
          {
            key: "unsubscribe_rate", val: campaign.unsubscribe_rate, good: 0.3,  warn: 0.5,  inv: true,
            abs: fmt(Math.round(campaign.delivered * campaign.unsubscribe_rate / 100)),
          },
        ].map(({ key, val, good, warn, inv, abs }) => {
          const ok  = inv ? val <= good : val >= good;
          const med = inv ? val <= warn : val >= warn;
          const col = ok ? GREEN : med ? GOLD : P;
          const lbl = BENCHMARK[key as keyof typeof BENCHMARK]?.label ?? key;
          return (
            <div key={key} className="text-center">
              <p className="text-[9px] text-muted-foreground">{lbl}</p>
              <p className="text-sm font-bold" style={{ color: col }}>{pct(val)}</p>
              <p className="text-[9px] text-muted-foreground">({abs})</p>
            </div>
          );
        })}
      </div>
    </div>
  );
}

// ── Análise IA por campanha ───────────────────────────────────────────────────

function CampaignAI({ campaign }: { campaign: EmailCampaign }) {
  const [result, setResult] = useState<{
    insight_assunto: string | null;
    pontos: string[];
    riscos: string[];
    recomendacoes: string[];
  } | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError]     = useState("");

  const generate = useCallback(async () => {
    setLoading(true);
    setError("");
    setResult(null);
    try {
      // Assunto vem do campo já atualizado (campaign.subject inclui edição local)
      const subject = campaign.subject ?? "";
      const temAssunto = subject.trim().length > 0;

      // Análise do assunto (só se tiver)
      const temNumero   = temAssunto && /\d/.test(subject);
      const temEmoji    = temAssunto && /[\u{1F300}-\u{1FAFF}]/u.test(subject);
      const temPergunta = temAssunto && subject.includes("?");
      const temUrgencia = temAssunto && /agora|hoje|últim|última|encerr|limit|vagas|expira/i.test(subject);
      const tamanho     = subject.length;
      const tipoPalavra = !temAssunto ? null
        : temPergunta ? "pergunta" : temUrgencia ? "urgência" : temNumero ? "número/dado" : "declarativo";

      const blocoAssunto = temAssunto
        ? [
            "ASSUNTO DO EMAIL (linha de subject que o lead vê na caixa de entrada):",
            subject,
            "",
            "ANÁLISE DO ASSUNTO:",
            "- Tipo de gatilho: " + String(tipoPalavra),
            "- Tem número/dado: " + (temNumero ? "sim" : "não"),
            "- Tem emoji: " + (temEmoji ? "sim" : "não"),
            "- Tem urgência: " + (temUrgencia ? "sim" : "não"),
            "- Comprimento: " + tamanho + " caracteres (ideal: 40-60 para mobile)",
          ].join("\n")
        : "ASSUNTO: não disponível via API. Análise baseada nas métricas e nome da campanha.";

      const insightPrompt = temAssunto
        ? '"insight_assunto": "2 frases analisando o assunto: qual gatilho foi usado, como impactou a abertura de ' + pct(campaign.open_rate) + '.",'
        : '"insight_assunto": null,';

      const prompt = [
        "Você é especialista em email marketing para educação empresarial voltada a confecções no Brasil.",
        "Empresa: Costurando Sucesso (CS) — cursos, mentorias e consultorias para gestores de confecções.",
        "",
        "CAMPANHA:",
        "- Nome: " + campaign.name,
        "- Tipo: " + (campaign.type === "news" ? "Newsletter" : "Comercial"),
        "- Enviado: " + (campaign.sent_at ? new Date(campaign.sent_at).toLocaleDateString("pt-BR", { weekday: "long", day: "2-digit", month: "long" }) : "N/A"),
        "- Destinatários: " + campaign.recipients.toLocaleString("pt-BR"),
        "",
        blocoAssunto,
        "",
        "MÉTRICAS:",
        "- Abertura: " + pct(campaign.open_rate) + " (benchmark 25-35%)",
        "- Clique: " + pct(campaign.click_rate) + " (benchmark 2-4%)",
        "- Bounce: " + pct(campaign.bounce_rate) + " (max 2%)",
        "- Spam: " + pct(campaign.spam_rate) + " (max 0.1%)",
        "- Descadastros: " + pct(campaign.unsubscribe_rate) + " (max 0.5%)",
        "- Entrega: " + pct(campaign.delivery_rate),
        "",
        "PÚBLICO: Empresários de confecções, práticos, leem email cedo (6h-8h) ou no almoço.",
        "",
        "Responda APENAS com JSON válido sem texto antes ou depois:",
        "{",
        "  " + insightPrompt,
        '  "pontos": ["ponto positivo 1 com número real", "ponto 2", "ponto 3"],',
        '  "riscos": ["risco 1 com número real", "risco 2"],',
        '  "recomendacoes": ["recomendação acionável 1", "recomendação 2", "recomendação 3"]',
        "}",
      ].join("\n");

      const auth = await authHeader();
      const resp = await fetch("/api/claude", {
        method: "POST",
        headers: { ...auth, "Content-Type": "application/json" },
        body: JSON.stringify({
          model: "claude-sonnet-5-5",
          max_tokens: 1200,
          messages: [{ role: "user", content: prompt }],
        }),
      });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}: ${resp.statusText}`);
      let data: any;
      try { data = await resp.json(); } catch { throw new Error("Resposta inválida da API"); }
      const text = data.content?.find((b: any) => b.type === "text")?.text ?? "";
      // Extrair primeiro bloco JSON da resposta (robusto a texto antes/depois)
      const jsonMatch = text.match(/\{[\s\S]*\}/);
      if (!jsonMatch) throw new Error("Nenhum JSON na resposta da API");
      let parsed: any;
      try { parsed = JSON.parse(jsonMatch[0]); } catch (pe) {
        throw new Error("JSON inválido: " + String(pe).slice(0, 60));
      }
      if (!parsed.pontos || !parsed.recomendacoes) throw new Error("Estrutura inesperada na resposta");
      setResult(parsed);
    } catch (e: unknown) {
      const msg = e instanceof Error ? e.message : String(e);
      console.error("[CampaignAI] erro:", msg);
      setError(`Erro: ${msg}`);
    } finally {
      setLoading(false);
    }
  }, [campaign]);

  if (!result && !loading && !error) {
    return (
      <div className="space-y-3">
        <button onClick={() => generate()}
          className="w-full flex items-center justify-center gap-2 py-2.5 rounded-xl border border-dashed border-primary/30 text-xs font-semibold text-primary hover:bg-primary/5 transition-colors">
          <Sparkles className="h-3.5 w-3.5" />
          Gerar análise com IA
        </button>
        {!campaign.subject && (
          <p className="text-[9px] text-muted-foreground text-center">
            Sem assunto cadastrado · informe o assunto no cabeçalho acima para análise mais precisa
          </p>
        )}
      </div>
    );
  }

  if (loading) {
    return (
      <div className="space-y-3">
        <div className="flex items-center gap-2 text-[11px] text-muted-foreground">
          <Sparkles className="h-3.5 w-3.5 text-primary animate-pulse" />
          Analisando campanha...
        </div>
        <div className="space-y-2">
          {Array.from({ length: 5 }).map((_, i) => (
            <Skeleton key={i} className="h-3.5 rounded" style={{ width: `${88 - i * 10}%` }} />
          ))}
        </div>
      </div>
    );
  }

  if (error) {
    return (
      <div className="space-y-2">
        <p className="text-xs text-primary">{error}</p>
        <button onClick={generate}
          className="flex items-center gap-1.5 text-[10px] text-muted-foreground hover:text-foreground transition-colors">
          <Sparkles className="h-3 w-3" /> Tentar novamente
        </button>
      </div>
    );
  }

  if (!result) return null;

  return (
    <div className="space-y-5">
      {/* Insight do assunto — destaque visual */}
      {result.insight_assunto && (
        <div className="p-4 rounded-xl bg-primary/5 border border-primary/20 flex gap-3">
          <Sparkles className="h-4 w-4 text-primary shrink-0 mt-0.5" />
          <div>
            <p className="text-[10px] font-bold uppercase tracking-wider text-primary mb-1.5">
              Insight do assunto
            </p>
            <p className="text-[11px] text-foreground/90 leading-relaxed">{result.insight_assunto}</p>
          </div>
        </div>
      )}
      {!result.insight_assunto && (
        <div className="flex items-center gap-2 p-3 rounded-xl bg-muted/20 border border-border/40">
          <AlertCircle className="h-3.5 w-3.5 text-muted-foreground shrink-0" />
          <p className="text-[10px] text-muted-foreground">
            Assunto não cadastrado — análise baseada nas métricas e nome da campanha. Informe o assunto no cabeçalho acima e regere a análise.
          </p>
        </div>
      )}

      <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
        {/* Pontos positivos */}
        <div>
          <p className="text-[10px] font-bold uppercase tracking-wider text-emerald-400 mb-2 flex items-center gap-1">
            <Trophy className="h-3 w-3" /> Pontos positivos
          </p>
          <ul className="space-y-1.5">
            {result.pontos.map((p, i) => (
              <li key={i} className="flex gap-2 text-[11px] text-foreground/80">
                <CheckCircle2 className="h-3 w-3 text-emerald-400 shrink-0 mt-0.5" />
                {p}
              </li>
            ))}
          </ul>
        </div>

        {/* Riscos */}
        <div>
          <p className="text-[10px] font-bold uppercase tracking-wider text-primary mb-2 flex items-center gap-1">
            <TriangleAlert className="h-3 w-3" /> Pontos de atenção
          </p>
          <ul className="space-y-1.5">
            {result.riscos.map((r, i) => (
              <li key={i} className="flex gap-2 text-[11px] text-foreground/80">
                <AlertCircle className="h-3 w-3 text-primary shrink-0 mt-0.5" />
                {r}
              </li>
            ))}
          </ul>
        </div>

        {/* Recomendações */}
        <div>
          <p className="text-[10px] font-bold uppercase tracking-wider text-gold mb-2 flex items-center gap-1">
            <Sparkles className="h-3 w-3" /> Para o próximo
          </p>
          <ul className="space-y-1.5">
            {result.recomendacoes.map((rec, i) => (
              <li key={i} className="flex gap-2 text-[11px] text-foreground/80">
                <span className="text-gold font-bold shrink-0">{i + 1}.</span>
                {rec}
              </li>
            ))}
          </ul>
        </div>
      </div>

      <button onClick={generate}
        className="text-[10px] text-muted-foreground hover:text-foreground transition-colors flex items-center gap-1 mt-1">
        <Sparkles className="h-3 w-3" /> Regerar análise
      </button>
    </div>
  );
}

// ── Editor de Subject inline ──────────────────────────────────────────────────

function SubjectEditor({
  campaign,
  onSaved,
}: {
  campaign: EmailCampaign;
  onSaved: (subject: string) => void;
}) {
  const [editing, setEditing]   = useState(false);
  const [value, setValue]       = useState(campaign.subject ?? "");
  const [saving, setSaving]     = useState(false);
  const [saved, setSaved]       = useState(false);
  const [err, setErr]           = useState("");

  const save = async () => {
    const trimmed = value.trim();
    if (!trimmed) { setEditing(false); return; }
    setSaving(true);
    setErr("");
    try {
      const { error } = await supabaseWpp
        .from("email_campaigns")
        .update({ subject: trimmed })
        .eq("id", campaign.id);
      if (error) throw error;
      onSaved(trimmed);
      setSaved(true);
      setEditing(false);
      setTimeout(() => setSaved(false), 2500);
    } catch (e: unknown) {
      setErr("Erro ao salvar. Tente novamente.");
    } finally {
      setSaving(false);
    }
  };

  if (editing) {
    return (
      <div className="flex items-center gap-2 mt-1.5">
        <input
          autoFocus
          value={value}
          onChange={e => setValue(e.target.value)}
          onKeyDown={e => { if (e.key === "Enter") save(); if (e.key === "Escape") setEditing(false); }}
          placeholder="Ex: 3 erros que aumentam seu custo de produção"
          className="flex-1 text-[11px] px-3 py-1.5 rounded-lg border border-primary/40 bg-card/80 text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-1 focus:ring-primary/50 min-w-0"
        />
        <button
          onClick={save}
          disabled={saving}
          className="p-1.5 rounded-lg bg-primary/20 text-primary hover:bg-primary/30 transition-colors disabled:opacity-50"
        >
          {saving ? <Sparkles className="h-3.5 w-3.5 animate-pulse" /> : <Check className="h-3.5 w-3.5" />}
        </button>
        <button onClick={() => setEditing(false)} className="p-1.5 rounded-lg hover:bg-muted/40 transition-colors">
          <X className="h-3.5 w-3.5 text-muted-foreground" />
        </button>
        {err && <span className="text-[10px] text-primary">{err}</span>}
      </div>
    );
  }

  return (
    <div className="flex items-center gap-1.5 mt-1.5">
      {campaign.subject || saved ? (
        <>
          <p className="text-[11px] text-muted-foreground">
            Assunto: &ldquo;{value || campaign.subject}&rdquo;
          </p>
          {saved && <span className="text-[10px] text-emerald-400 font-semibold">✓ salvo</span>}
          <button
            onClick={() => setEditing(true)}
            className="p-0.5 rounded hover:bg-muted/40 transition-colors text-muted-foreground hover:text-foreground"
            title="Editar assunto"
          >
            <Pencil className="h-3 w-3" />
          </button>
        </>
      ) : (
        <button
          onClick={() => setEditing(true)}
          className="flex items-center gap-1 text-[10px] text-primary/70 hover:text-primary border border-dashed border-primary/30 hover:border-primary/60 px-2 py-1 rounded-lg transition-all"
        >
          <Pencil className="h-3 w-3" />
          Informar assunto do e-mail
        </button>
      )}
    </div>
  );
}

// ── Detalhamento executivo de campanha • CS E-mail V2 ────────────────────────
// CS_DASH_EMAIL_DETAIL_V4.1: responsividade e acesso externo.
// CS_DASH_EMAIL_DETAIL_V4: análise descritiva, sem score ou geração IA.
function detailValidRate(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value) && value >= 0 && value <= 100;
}
function detailValidCount(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value) && value >= 0 && Number.isInteger(value);
}
function detailDistribution(c: EmailCampaign) {
  return detailValidCount(c.recipients) && detailValidCount(c.delivered) && c.recipients > 0 && c.delivered > 0 && c.delivered <= c.recipients;
}
function detailRate(c: EmailCampaign, key: "open_rate" | "click_rate" | "delivery_rate" | "bounce_rate" | "spam_rate" | "unsubscribe_rate"): number | null {
  const value = c[key];
  return detailValidRate(value) ? value : null;
}
function detailPct(value: number | null) { return value === null ? "—" : value.toLocaleString("pt-BR", {minimumFractionDigits:1,maximumFractionDigits:1}) + "%"; }
function detailNum(value: unknown) { return detailValidCount(value) ? value.toLocaleString("pt-BR") : "—"; }
function detailMedian(values: (number | null)[]) {
  const s = values.filter((v): v is number => v !== null).sort((a,b)=>a-b);
  if (s.length < 3) return null;
  const m = Math.floor(s.length / 2);
  return s.length % 2 ? s[m] : (s[m-1]+s[m])/2;
}
function detailDate(value: string | null, full = false) {
  if (!value || !Number.isFinite(Date.parse(value))) return "Data indisponível";
  return new Date(value).toLocaleDateString("pt-BR", {day:"2-digit",month:"short", ...(full ? {year:"numeric" as const} : {})});
}
function detailDelta(a: number | null, b: number | null) {
  if (a === null || b === null) return "—";
  const d = Number((Number(a.toFixed(1))-Number(b.toFixed(1))).toFixed(1));
  return (d>0?"+":"") + d.toLocaleString("pt-BR",{minimumFractionDigits:1,maximumFractionDigits:1}) + " p.p.";
}
function CampaignPage({campaign, allCampaigns, onBack, onSelect}: {
  campaign: EmailCampaign; allCampaigns: EmailCampaign[]; onBack: () => void; onSelect: (campaign: EmailCampaign) => void;
}) {
  const [localSubject,setLocalSubject]=useState(campaign.subject ?? "");
  const [metric,setMetric]=useState<"open_rate"|"click_rate">("open_rate");
  const [copyStatus,setCopyStatus]=useState<"idle"|"ok"|"error">("idle");
  useEffect(()=>{setLocalSubject(campaign.subject ?? "");setMetric("open_rate");setCopyStatus("idle");},[campaign.id]);
  const current={...campaign,subject:localSubject};
  const confirmed=detailDistribution(campaign);
  const peers=useMemo(()=>allCampaigns.filter(c=>c.id!==campaign.id && c.type===campaign.type && c.sent_at && campaign.sent_at && Date.parse(c.sent_at)<Date.parse(campaign.sent_at) && detailDistribution(c) && detailValidCount(campaign.recipients) && campaign.recipients>0 && c.recipients>=campaign.recipients/2 && c.recipients<=campaign.recipients*2 && (!campaign.ab_group_id || c.ab_group_id!==campaign.ab_group_id))
    .sort((a,b)=>Date.parse(b.sent_at ?? "")-Date.parse(a.sent_at ?? "")).slice(0,8),[allCampaigns,campaign]);
  const definitions=[{key:"open_rate",label:"Abertura",icon:Mail},{key:"click_rate",label:"Clique",icon:MousePointerClick},{key:"delivery_rate",label:"Entrega",icon:CheckCircle2},{key:"bounce_rate",label:"Bounce",icon:AlertCircle},{key:"unsubscribe_rate",label:"Descadastro",icon:Users}] as const;
  const metrics=definitions.map(d=>({...d,raw:detailRate(campaign,d.key),ref:detailMedian(peers.map(c=>detailRate(c,d.key))),sample:peers.filter(c=>detailRate(c,d.key)!==null).length}));
  const opening=metrics[0],click=metrics[1];
  const openingComparable=confirmed && opening.raw!==null && opening.ref!==null;
  const clickComparable=confirmed && click.raw!==null && click.ref!==null;
  const openDifference=openingComparable ? detailDelta(opening.raw,opening.ref):"—";
  const clickDifference=clickComparable ? detailDelta(click.raw,click.ref):"—";
  const pendingTitle="Distribuição ainda não confirmada";
  const headline=!confirmed ? pendingTitle : openingComparable ? "Abertura: " + openDifference + " frente à mediana" : "Comparação de abertura indisponível";
  const evidence=!confirmed ? `${detailNum(campaign.recipients)} destinatários e ${detailNum(campaign.delivered)} entregues registrados. Os dados não permitem confirmar o resultado da distribuição.` : openingComparable ? `${detailPct(opening.raw)} nesta campanha; mediana de ${detailPct(opening.ref)} em ${opening.sample} envios anteriores selecionados.` : "A comparação exige uma taxa atual válida e pelo menos três taxas anteriores válidas em campanhas com volume próximo.";
  const actions=!confirmed ? ["No RD Station, acesse Relacionar → E-mail, localize a campanha e confira as entregas.","Verificar a última sincronização e o tempo de apuração.","Somente após confirmar os dados, avaliar conteúdo e audiência."] : [openingComparable && (opening.raw ?? 0) < (opening.ref ?? 0) ? "Testar assunto e remetente em audiência semelhante." : "Documentar assunto e audiência para o próximo envio.",clickComparable && (click.raw ?? 0) < (click.ref ?? 0) ? "Testar a chamada para ação e conferir o rastreamento dos links." : "Conferir a resposta aos links e o objetivo do disparo.","Comparar novamente com campanhas de finalidade semelhante."];
  const summary=[`CS Dash | ${campaign.name}`,headline,evidence,...metrics.map(k=>`${k.label}: ${detailPct(k.raw)} (registrado${confirmed?"":"; não validado para interpretação"})`),...actions.map((a,i)=>`${i+1}. ${a}`),"Comparação descritiva: mesmo tipo, volume entre metade e dobro da base, até 8 anteriores; não garante mesmo público ou finalidade."].join("\n");
  const copy=async()=>{try{await navigator.clipboard.writeText(summary);setCopyStatus("ok");}catch{setCopyStatus("error");}};
  const siblings=useMemo(()=>allCampaigns.filter(c=>c.type===campaign.type).sort((a,b)=>(b.sent_at??"").localeCompare(a.sent_at??"")),[allCampaigns,campaign.type]);
  const idx=siblings.findIndex(c=>c.id===campaign.id);
  const older=idx>=0?siblings[idx+1]:undefined,newer=idx>0?siblings[idx-1]:undefined;
  const variants=campaign.ab_group_id?allCampaigns.filter(c=>c.ab_group_id===campaign.ab_group_id):[];
  const history=[campaign,...peers];
  const chosen=metrics[metric==="open_rate"?0:1];
  const values=history.filter(c=>c.id!==campaign.id||confirmed).map(c=>detailRate(c,metric)).filter((v):v is number=>v!==null);
  const maximum=Math.max(0,...values,chosen.ref??0);
  const step=metric==="open_rate"?Math.max(5,Math.ceil(maximum/4/5)*5):Math.max(.1,Math.ceil(maximum/4*10)/10);
  const axisMax=Math.min(100,Math.max(step*4,maximum));
  const rateLabel=metric==="open_rate"?"Abertura":"Clique";
  const recordedShare=confirmed ? campaign.delivered/campaign.recipients*100 : null;
  return <div className="cs-email-detail cs-email-detail-v4" aria-label={`Análise da campanha ${campaign.name}`}>
    <div className="cs-email-detail__topbar"><button type="button" className="cs-email-detail__back" onClick={onBack}><ArrowLeft size={15}/> Todas as campanhas</button><div className="cs-email-detail__top-actions"><button type="button" onClick={copy} className="cs-email-detail__button"><Layers size={14}/>{copyStatus==="ok"?"Leitura copiada":copyStatus==="error"?"Falha ao copiar":"Copiar leitura"}</button><a className="cs-email-detail__button" href="https://app.rdstation.com.br/" title="No RD Station Marketing, acesse Relacionar → E-mail e procure esta campanha" target="_blank" rel="noopener noreferrer"><ExternalLink size={14}/> Abrir RD Station</a><span className="v41-rd-hint">Relacionar → E-mail · localizar pelo nome da campanha</span></div></div>
    <header className="cs-email-detail__hero v4-hero"><div className="cs-email-detail__hero-main"><p className="cs-email-detail__eyebrow">MARKETING / E-MAIL · ANÁLISE DE CAMPANHA</p><div className="cs-email-detail__hero-title"><h1>{campaign.name}</h1><TypeBadge type={campaign.type}/></div><SubjectEditor key={campaign.id} campaign={current} onSaved={setLocalSubject}/><div className="cs-email-detail__meta"><span><Clock size={13}/>{detailDate(campaign.sent_at,true)}</span><span><Users size={13}/>{detailNum(campaign.recipients)} destinatários</span>{campaign.version!=="general"&&<span>Versão {campaign.version}</span>}</div></div><aside className="cs-email-detail__hero-verdict"><div className="v4-kicker">LEITURA DO ENVIO</div><strong>{headline}</strong><p>{evidence}</p><div className="v4-next"><b>Primeira ação</b> · {actions[0]}</div></aside></header>
    <section className="cs-email-detail__panel v4-metrics v43-results" aria-label="Resultado registrado">
      <div className="cs-email-detail__heading v43-heading"><div><h2>Resultado registrado</h2><p>{confirmed?"Resposta do público e qualidade da distribuição.":"Taxas recebidas da integração, ainda sem validação da distribuição."}</p></div></div>
      <div className="v43-groups">
        {[{title:"Resposta do público",items:metrics.slice(0,2),kind:"response"},{title:"Distribuição e base",items:metrics.slice(2),kind:"distribution"}].map(group=><div key={group.kind} className={`v43-group v43-${group.kind}`}>
          <div className="v43-group-title">{group.title}</div>
          <div className="v43-values">{group.items.map(({key,label,icon:Icon,raw,ref,sample})=><div key={key} className="v43-metric">
            <div className="v4-kicker"><Icon size={14}/>{label}</div><strong>{detailPct(raw)}</strong>
            {confirmed&&<span className="v43-reference">{raw===null?"Taxa indisponível":ref!==null?`${detailDelta(raw,ref)} vs. mediana (${sample})`:"Sem referência suficiente"}</span>}
          </div>)}</div>
        </div>)}
      </div>
      {!confirmed&&<div className="v43-result-note"><AlertCircle size={15}/><span><b>Distribuição não confirmada.</b> As taxas exibidas são registros da integração, não uma avaliação de desempenho.</span></div>}
    </section>
    <div className="v4-analysis-grid"><section className="cs-email-detail__panel v4-history"><div className="cs-email-detail__heading"><div><h2>Resposta frente aos envios anteriores</h2><p>Mesmo tipo e bases de tamanho próximo · até oito anteriores.</p></div><div className="v4-toggle" aria-label="Indicador do gráfico"><button type="button" aria-pressed={metric==="open_rate"} onClick={()=>setMetric("open_rate")}>Abertura</button><button type="button" aria-pressed={metric==="click_rate"} onClick={()=>setMetric("click_rate")}>Clique</button></div></div><div className="v4-chart-header"><span>{rateLabel} por envio</span><span>Escala 0–{detailPct(axisMax)}</span></div><div className="v4-dots">{history.map(c=>{const active=c.id===campaign.id;const rate=active&&!confirmed?null:detailRate(c,metric);return <div className="v4-dotrow" key={c.id}><button type="button" title={c.name} onClick={()=>!active&&onSelect(c)} className="v4-campaign-name" aria-current={active?"true":undefined}><b>{c.name}</b><small>{detailDate(c.sent_at)} · {active?"Atual":detailNum(c.recipients)+" destinatários"}</small></button><div className="v4-axis-track" aria-label={`${c.name}: ${detailPct(rate)}`} >{chosen.ref!==null&&<i className="v4-median" style={{left:`${chosen.ref/axisMax*100}%`}}/>}{rate!==null&&<i className={`v4-dot ${active?"v4-dot-current":""}`} style={{left:`${rate/axisMax*100}%`}}/>}</div><b className="v4-dotvalue">{rate===null?"—":detailPct(rate)}</b></div>})}<div className="v4-dotrow v4-axis-labels"><span/><div>{[0,1,2,3,4].map(i=><span key={i}>{(axisMax*i/4).toLocaleString("pt-BR",{maximumFractionDigits:2})}%</span>)}</div><span/></div></div><p className="v4-note">{chosen.ref!==null?`Traço âmbar: mediana de ${detailPct(chosen.ref)} em ${chosen.sample} envios anteriores.`:"Sem mediana: mínimo de três taxas válidas."} {!confirmed?"Envio atual sem ponto até confirmar a distribuição.":"Pontos são disparos independentes, não uma tendência contínua."}</p></section>
    <aside className="cs-email-detail__panel v4-delivery"><div className="cs-email-detail__heading"><div><h2>Distribuição do envio</h2><p>Volumes registrados na integração.</p></div></div><div className="v4-volume"><div><span className="v4-kicker">Destinatários</span><strong>{detailNum(campaign.recipients)}</strong></div><div><span className="v4-kicker">Entregues registrados</span><strong>{detailNum(campaign.delivered)}</strong></div></div>{recordedShare!==null?<div className="v4-share"><div><span>Entregues / destinatários</span><b>{detailPct(recordedShare)}</b></div><div className="v4-delivery-track" role="img" aria-label={`Proporção entregue ${detailPct(recordedShare)}`}><i style={{width:`${recordedShare}%`}}/></div></div>:<div className="v4-pending"><AlertCircle size={15}/><span>Distribuição não confirmada. Zero entregas não comprova falha da lista.</span></div>}<div className="v4-checks">{[{label:"Bounce",key:"bounce_rate"},{label:"Spam",key:"spam_rate"},{label:"Descadastros",key:"unsubscribe_rate"}].map(k=><div key={k.key}><span>{k.label}</span><b>{detailPct(detailRate(campaign,k.key as "bounce_rate"|"spam_rate"|"unsubscribe_rate"))}</b></div>)}</div><p className="v4-note">{confirmed?"Taxas informadas pela fonte; podem ter denominadores distintos.":"Taxas zeradas não indicam qualidade positiva sem distribuição confirmada."}<br/>Última sincronização: {campaign.synced_at&&Number.isFinite(Date.parse(campaign.synced_at))?new Date(campaign.synced_at).toLocaleString("pt-BR"):"Não informada"}.</p></aside></div>
    <div className="v4-bottom-grid"><section className="cs-email-detail__panel v4-actions"><div className="cs-email-detail__heading"><div><h2>{confirmed?"Próximas verificações":"Sequência de investigação"}</h2><p>{confirmed?"Testes sugeridos, não causas comprovadas.":"Antes de interpretar o desempenho."}</p></div></div><div className="v4-action-list">{actions.map((a,i)=><div key={i}><b>0{i+1}</b><span>{a}</span></div>)}</div></section><section className="cs-email-detail__panel"><div className="cs-email-detail__heading"><div><h2>Contexto e rastreabilidade</h2><p>Limites da comparação e do conteúdo.</p></div></div><div className="v4-checks"><div><span>Envios anteriores selecionados</span><b>{peers.length}</b></div><div><span>Assunto cadastrado</span><b>{localSubject.trim()?"Sim":"Pendente"}</b></div><div><span>Diferença de clique</span><b>{clickDifference}</b></div></div><p className="v4-note">O critério de volume (½ a 2×) é uma regra interna de seleção, não prova públicos ou objetivos iguais. Sem assunto e conteúdo disponíveis, não há avaliação editorial completa.</p></section></div>
    {variants.length>1&&<section className="cs-email-detail__panel"><div className="cs-email-detail__heading"><div><h2>Variantes A/B</h2><p>Resultados registrados, sem vencedor estatístico.</p></div></div><div className="v4-checks">{variants.map(c=><div key={c.id}><span>{c.version} · {c.name}</span><b>{detailPct(detailRate(c,"open_rate"))}</b>{c.id!==campaign.id&&<button type="button" className="cs-email-detail__button" onClick={()=>onSelect(c)}>Ver versão</button>}</div>)}</div></section>}
    <footer className="cs-email-detail__footer"><span>Fonte: campanhas sincronizadas na janela consultada (até 500). Diferenças descritivas não comprovam causalidade.</span><div><button type="button" disabled={!older} onClick={()=>older&&onSelect(older)}><ArrowLeft size={14}/> Anterior</button><button type="button" disabled={!newer} onClick={()=>newer&&onSelect(newer)}>Próxima <ArrowRight size={14}/></button></div></footer>
  </div>;
}

/* CS_DASH_EMAIL_DIAGNOSTICO_V7: diagnóstico factual no componente EmailStrategicDiagnosis. */

// ── Aba Campanhas ─────────────────────────────────────────────────────────────

type SortKey = "sent_at" | "open_rate" | "click_rate" | "recipients" | "bounce_rate";

function Campanhas({
  campaigns,
  loading,
  onOpenCampaign,
  onCompareCampaigns,
}: {
  campaigns: EmailCampaign[];
  loading: boolean;
  onOpenCampaign: (c: EmailCampaign) => void;
  onCompareCampaigns: (items: EmailCampaign[]) => void;
}) {
  const [filterType, setFilterType]   = useState<"all" | "news" | "commercial">("all");
  const [sortKey, setSortKey]         = useState<SortKey>("sent_at");
  const [sortDir, setSortDir]         = useState<"asc" | "desc">("desc");
  const [selected, setSelected]       = useState<Set<string>>(new Set());

  const sorted = useMemo(() => {
    const filtered = filterType === "all" ? campaigns : campaigns.filter(c => c.type === filterType);
    return [...filtered].sort((a, b) => {
      const av = a[sortKey] ?? "";
      const bv = b[sortKey] ?? "";
      return sortDir === "desc" ? (av < bv ? 1 : -1) : (av > bv ? 1 : -1);
    });
  }, [campaigns, filterType, sortKey, sortDir]);

  const toggleSort = (key: SortKey) => {
    if (sortKey === key) setSortDir(d => d === "desc" ? "asc" : "desc");
    else { setSortKey(key); setSortDir("desc"); }
  };

  const toggleSelect = (id: string) => {
    setSelected(prev => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else if (next.size < 3) next.add(id);
      return next;
    });
  };

  const selectedCampaigns = sorted.filter(c => selected.has(c.id));

  const SortBtn = ({ k, label }: { k: SortKey; label: string }) => (
    <button onClick={() => toggleSort(k)} className="flex items-center gap-0.5 hover:text-foreground transition-colors">
      {label}
      {sortKey === k
        ? sortDir === "desc" ? <ChevronDown className="h-3 w-3" /> : <ChevronUp className="h-3 w-3" />
        : <ArrowUpDown className="h-3 w-3 opacity-40" />}
    </button>
  );

  if (loading) return <Skeleton className="h-64 rounded-xl" />;

  return (
    <div className="space-y-4">
      {/* Filtros + comparador */}
      <div className="flex items-center gap-2 flex-wrap">
        {(["all", "commercial", "news"] as const).map(t => (
          <button key={t} onClick={() => setFilterType(t)}
            className={cn(
              "px-3 py-1.5 rounded-lg text-xs font-semibold transition-all border",
              filterType === t
                ? "bg-primary text-primary-foreground border-primary"
                : "border-border text-muted-foreground hover:text-foreground"
            )}>
            {t === "all" ? "Todas" : t === "commercial" ? "Comercial" : "News"}
          </button>
        ))}

        <div className="ml-auto flex items-center gap-2">
          {selected.size > 0 && (
            <>
              <span className="text-[10px] text-muted-foreground">{selectedCampaigns.length}/3 selecionadas</span>
              {selectedCampaigns.length >= 2 && (
                <button onClick={() => onCompareCampaigns(selectedCampaigns)}
                  className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold bg-primary text-primary-foreground transition-all">
                  <GitCompare className="h-3 w-3" /> Comparar
                </button>
              )}
              <button onClick={() => setSelected(new Set())}
                className="text-[10px] text-muted-foreground hover:text-foreground">
                Limpar
              </button>
            </>
          )}
          <span className="text-[10px] text-muted-foreground">{sorted.length} campanhas</span>
        </div>
      </div>

      {/* Tabela */}
      <GlassCard className="!p-0 overflow-hidden">
        <div className="overflow-x-auto">
          <table className="w-full text-xs">
            <thead>
              <tr className="border-b border-border text-muted-foreground">
                <th className="px-4 py-2.5 w-8">
                  <span className="sr-only">Selecionar até 3 campanhas</span>
                </th>
                <th className="text-left px-3 py-2.5 font-medium">Campanha</th>
                <th className="text-right px-3 py-2.5 font-medium"><SortBtn k="sent_at" label="Data" /></th>
                <th className="text-right px-3 py-2.5 font-medium"><SortBtn k="recipients" label="Envios" /></th>
                <th className="text-right px-3 py-2.5 font-medium"><SortBtn k="open_rate" label="Abertura" /></th>
                <th className="text-right px-3 py-2.5 font-medium"><SortBtn k="click_rate" label="Clique" /></th>
                <th className="text-right px-3 py-2.5 font-medium"><SortBtn k="bounce_rate" label="Bounce" /></th>
                <th className="text-right px-3 py-2.5 font-medium">Score</th>
              </tr>
            </thead>
            <tbody>
              {sorted.map(c => {
                const { score, level } = calcDelivScore(c);
                const scoreColor = level === "green" ? GREEN : level === "yellow" ? GOLD : P;
                return (
                  <tr key={c.id}
                    className="border-b border-border/50 hover:bg-muted/20 transition-colors">
                    <td className="px-4 py-2.5" onClick={e => e.stopPropagation()}>
                      <input type="checkbox" className="accent-primary"
                        checked={selected.has(c.id)}
                        onChange={() => toggleSelect(c.id)} disabled={!selected.has(c.id) && selectedCampaigns.length >= 3} aria-label={`Selecionar ${c.name} para comparação`} />
                    </td>
                    <td className="px-3 py-2.5 cursor-pointer" onClick={() => onOpenCampaign(c)}>
                      <div className="flex items-center gap-2">
                        <TypeBadge type={c.type} />
                        <span className="font-medium truncate max-w-[220px] hover:text-primary transition-colors">
                          {c.name}
                        </span>
                        {c.version !== "general" && (
                          <span className="px-1 py-0.5 rounded text-[9px] font-bold bg-gold/15 text-gold">
                            {c.version}
                          </span>
                        )}
                      </div>
                    </td>
                    <td className="text-right px-3 py-2.5 text-muted-foreground">
                      {c.sent_at ? new Date(c.sent_at).toLocaleDateString("pt-BR", { day: "2-digit", month: "short" }) : "—"}
                    </td>
                    <td className="text-right px-3 py-2.5">{fmt(c.recipients)}</td>
                    <td className={cn("text-right px-3 py-2.5 font-semibold",
                      c.open_rate >= 30 ? "text-emerald-400" :
                      c.open_rate >= 20 ? "text-gold" : "text-primary")}>
                      {pct(c.open_rate)}
                    </td>
                    <td className="text-right px-3 py-2.5">{pct(c.click_rate)}</td>
                    <td className={cn("text-right px-3 py-2.5",
                      c.bounce_rate > 2 ? "text-primary" : "text-muted-foreground")}>
                      {pct(c.bounce_rate)}
                    </td>
                    <td className="text-right px-3 py-2.5 font-bold" style={{ color: scoreColor }}>
                      {score}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </GlassCard>

    </div>
  );
}

// ── Componente principal ──────────────────────────────────────────────────────

interface Props {
  from: string;
  to: string;
  period?: "7d" | "15d" | "30d" | "90d" | "custom";
  onPeriodChange?: (value: "7d" | "15d" | "30d" | "90d" | "custom") => void;
  customStart?: string;
  customEnd?: string;
  onCustomStart?: (value: string) => void;
  onCustomEnd?: (value: string) => void;
}

export function EmailMarketingSection({
  from, to, period, onPeriodChange, customStart = "", customEnd = "", onCustomStart, onCustomEnd,
}: Props) {
  const [tab, setTab] = useState<EmailTab>("visao-geral");
  const [kind, setKind] = useState<"all" | "commercial" | "news">("all");
  const [campaignPage, setCampaignPage] = useState<EmailCampaign | null>(null);
  const [comparedCampaigns, setComparedCampaigns] = useState<EmailCampaign[]>([]);
  const { data: campaigns = [], isLoading: loadingCampaigns, isError, error } = useEmailCampaigns(from, to);

  const activeCampaigns = useMemo(() => kind === "all" ? campaigns : campaigns.filter(c => c.type === kind), [campaigns, kind]);
  const tabs = [
    { key: "visao-geral" as EmailTab, label: "Visão geral", Icon: TrendingUp },
    { key: "analise" as EmailTab, label: "Diagnóstico", Icon: BarChart2 },
  ];

  const exportCsv = () => {
    const cols = ["Campanha", "Assunto", "Tipo", "Data", "Destinatarios", "Entregues", "Taxa entrega (%)", "Abertura (%)", "Clique (%)", "Bounce (%)", "Spam (%)", "Descadastro (%)"];
    const quote = (v: unknown) => {
      let raw = String(v ?? "");
      // Previne interpretação de texto de campanhas como fórmulas no Excel.
      if (/^[\s]*[=+\-@]/.test(raw)) raw = "'" + raw;
      return '"' + raw.replace(/"/g, '""') + '"';
    };
    const records = activeCampaigns.map(c => [
      c.name, c.subject ?? "", c.type, c.sent_at ?? "", c.recipients, c.delivered,
      c.delivery_rate, c.open_rate, c.click_rate, c.bounce_rate, c.spam_rate, c.unsubscribe_rate,
    ]);
    const csv = "\ufeff" + [cols, ...records].map(row => row.map(quote).join(";")).join("\r\n");
    const url = URL.createObjectURL(new Blob([csv], { type: "text/csv;charset=utf-8" }));
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = `cs-dash-email-${from}-${to}.csv`;
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };

  // Mantém a navegação e as ações originais de cada campanha.
  if (campaignPage) return <div className="cs-email-exec"><CampaignPage key={campaignPage.id} campaign={campaignPage}
    allCampaigns={campaigns} onBack={() => setCampaignPage(null)} onSelect={setCampaignPage} /></div>;

  return <div className="cs-email-exec">
    <header className="cs-email-exec__header">
      <h1>E-<span className="cs-email-exec__accent">mail</span></h1>
      <p>PAINEL EXECUTIVO · MARKETING E INTELIGÊNCIA DE CAMPANHAS</p>
    </header>

    <section className="cs-email-exec__filterbar" aria-label="Filtros das campanhas de e-mail">
      <div className="cs-email-exec__filtergroup">
        <span>CAMPANHAS MONITORADAS</span>
        <div className="cs-email-exec__filterrow">
          {(["all", "commercial", "news"] as const).map(k => <button
            type="button" key={k} className="cs-email-exec__pill" aria-pressed={kind === k}
            onClick={() => setKind(k)}>{k === "all" ? "Todas as campanhas" : k === "commercial" ? "Comercial" : "CS News"}</button>)}
        </div>
      </div>
      <div className="cs-email-exec__filtergroup">
        <span>JANELA DE ANÁLISE</span>
        <div className="cs-email-exec__filterrow">
          {period && onPeriodChange && <>
            {(["7d", "30d", "90d", "custom"] as const).map(p => <button type="button"
              className="cs-email-exec__pill" key={p} aria-pressed={period === p}
              onClick={() => onPeriodChange(p)}>{p === "custom" ? "Personalizado" : p}</button>)}
          </>}
          {period !== "custom" && <span className="cs-email-exec__dates">{from.split("-").reverse().join("/")} — {to.split("-").reverse().join("/")}</span>}
        </div>
      </div>
      {period === "custom" && onCustomStart && onCustomEnd && <div className="cs-email-exec__custom-strip cs-ig26__filters--v4" aria-label="Período personalizado">
        <div className="cs-email-exec__custom-copy"><strong>INTERVALO PERSONALIZADO</strong><span>Selecione o início e o fim da consulta</span></div>
        <div className="cs-email-exec__custom-fields">
          <div className="cs-email-exec__custom-field"><span>DE</span><InstagramExecutiveDatePicker label="Data inicial" value={customStart || from} max={customEnd || to} onChange={onCustomStart} /></div>
          <div className="cs-email-exec__custom-field"><span>ATÉ</span><InstagramExecutiveDatePicker label="Data final" value={customEnd || to} min={customStart || from} align="end" onChange={onCustomEnd} /></div>
        </div>
        <div className="cs-email-exec__custom-active" aria-live="polite"><span>JANELA ATIVA</span><strong>{from.split("-").reverse().join("/")} — {to.split("-").reverse().join("/")}</strong></div>
        <button type="button" className="cs-email-exec__custom-reset" onClick={() => onPeriodChange?.("30d")}>Voltar a 30 dias</button>
      </div>}
    </section>

    <nav className="cs-email-exec__nav" aria-label="Seções de e-mail">
      <div className="cs-email-exec__tabs" role="tablist">
        {tabs.map(({key,label,Icon}) => <button type="button" key={key} role="tab"
          aria-selected={tab === key} className="cs-email-exec__tab"
          onClick={() => setTab(key)}><Icon size={14} aria-hidden="true"/>{label}</button>)}
      </div>
      <button type="button" className="cs-email-exec__export" onClick={exportCsv}
        disabled={loadingCampaigns || isError || activeCampaigns.length === 0}
        title="Exporta as campanhas filtradas para CSV"><BarChart2 size={14}/> Exportar CSV</button>
    </nav>

    {isError ? <div className="cs-email-exec__error" role="alert">
      <AlertCircle size={18}/><span>Não foi possível consultar as campanhas de e-mail. Os indicadores foram ocultados para evitar resultados incorretos. {error instanceof Error ? error.message : ""}</span>
    </div> : <>
      {tab === "visao-geral" && <EmailExecutiveCS campaigns={campaigns} loading={loadingCampaigns} kind={kind}
        onOpenCampaign={setCampaignPage}
        onCompareCampaigns={setComparedCampaigns}/>}
      {tab === "campanhas" && <div className="cs-email-exec__legacy"><Campanhas campaigns={activeCampaigns}
        loading={loadingCampaigns} onOpenCampaign={setCampaignPage} onCompareCampaigns={setComparedCampaigns}/></div>}
      {tab === "analise" && <EmailStrategicDiagnosis campaigns={activeCampaigns}
        loading={loadingCampaigns} onOpenCampaign={setCampaignPage} onCompareCampaigns={setComparedCampaigns}/> }
    </>}
    {comparedCampaigns.length >= 2 && <EmailCampaignComparator
      items={comparedCampaigns}
      onClose={() => setComparedCampaigns([])}
      onOpenCampaign={setCampaignPage}
    />}
  </div>;
}
