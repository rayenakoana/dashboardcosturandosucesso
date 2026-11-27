import { useQuery } from "@tanstack/react-query";
import { supabase } from "@/integrations/supabase/client";

type Origem = {
  deal_id: string | null;
  utm_source: string | null;
  utm_medium: string | null;
  utm_campaign: string | null;
  convertido_em: string | null;
};
type CRM = { deal_id: string | null; rating: number | string | null; created_at: string | null; deletado: boolean | null };
type Proposta = { deal_id: string | null; data: string | null };
export type MetaAdsCrmRastreado = {
  formularios: number;
  encontradosCrm: number;
  mql: number;
  propostas: number;
};

const TAMANHO_PAGINA = 700;
const LIMITE_SEGURO = 20000;
const POR_LOTE = 80;
const db = supabase as any;

function proximoDia(dia: string): string {
  const data = new Date(`${dia}T12:00:00Z`);
  if (Number.isNaN(data.getTime())) throw new Error("Data inválida no filtro Meta Ads.");
  data.setUTCDate(data.getUTCDate() + 1);
  return data.toISOString().slice(0, 10);
}

// Busca integral, com contagem exata. Nunca oferece totais de páginas incompletas.
async function buscarTudo<T>(montarConsulta: () => any): Promise<T[]> {
  const resultado: T[] = [];
  let esperado: number | null = null;
  for (let offset = 0; offset <= LIMITE_SEGURO; offset += TAMANHO_PAGINA) {
    const { data, error, count } = await montarConsulta().range(offset, offset + TAMANHO_PAGINA - 1);
    if (error) throw new Error(`Consulta CRM Meta Ads: ${error.message}`);
    if (!Number.isSafeInteger(count) || count < 0) throw new Error("CRM não devolveu contagem exata.");
    if (esperado === null) {
      esperado = count;
      if (esperado > LIMITE_SEGURO) throw new Error("CRM excedeu limite seguro; nenhum parcial será exibido.");
    } else if (esperado !== count) {
      throw new Error("Fonte CRM mudou durante a leitura; recarregue para evitar contagens inconsistentes.");
    }
    const lote = (data ?? []) as T[];
    if (offset < esperado && !lote.length) throw new Error("Leitura CRM interrompida; nenhum parcial será exibido.");
    resultado.push(...lote);
    if (resultado.length === esperado) return resultado;
    if (resultado.length > esperado) throw new Error("CRM retornou mais linhas que a contagem exata.");
  }
  throw new Error("Limite de páginas CRM atingido; nenhum parcial será exibido.");
}

function lotes<T>(valores: T[], tamanho = POR_LOTE): T[][] {
  const resultado: T[][] = [];
  for (let i = 0; i < valores.length; i += tamanho) resultado.push(valores.slice(i, i + tamanho));
  return resultado;
}

async function carregarResumo(inicio: string, fim: string): Promise<MetaAdsCrmRastreado> {
  const primeiroInstante = `${inicio}T00:00:00-03:00`;
  const diaSeguinte = proximoDia(fim);
  const limiteExclusivo = `${diaSeguinte}T00:00:00-03:00`;
  const inicioMs = Date.parse(primeiroInstante);
  const fimMs = Date.parse(limiteExclusivo);

  // Mesma origem auditada: formulário com utm_source facebook/meta-ads e paid_social.
  const eventos = await buscarTudo<Origem>(() => db.from("csdash_origens_marketing")
    .select("deal_id,utm_source,utm_medium,utm_campaign,convertido_em", { count: "exact" })
    .gte("convertido_em", primeiroInstante)
    .lt("convertido_em", limiteExclusivo)
    .order("convertido_em", { ascending: false })
    .order("deal_id", { ascending: true }));

  const idsUnicos = new Set<string>();
  for (const e of eventos) {
    if (!e.deal_id) continue;
    const fonte = (e.utm_source ?? "").trim().toLowerCase();
    const midia = (e.utm_medium ?? "").trim().toLowerCase();
    if ((fonte === "facebook" || fonte === "meta-ads") && midia === "paid_social") {
      idsUnicos.add(e.deal_id);
    }
  }
  const ids = [...idsUnicos];
  if (ids.length === 0) return { formularios: 0, encontradosCrm: 0, mql: 0, propostas: 0 };

  const registrosCRM: CRM[] = [];
  const registrosPropostas: Proposta[] = [];
  for (const grupo of lotes(ids)) {
    const [crm, propostas] = await Promise.all([
      buscarTudo<CRM>(() => db.from("leads_geografia")
        .select("deal_id,rating,created_at,deletado", { count: "exact" })
        .in("deal_id", grupo)
        .order("deal_id", { ascending: true })
        .order("created_at", { ascending: true })),
      buscarTudo<Proposta>(() => db.from("propostas_crm")
        .select("deal_id,data", { count: "exact" })
        .in("deal_id", grupo)
        .gte("data", inicio)
        .lt("data", diaSeguinte)
        .order("deal_id", { ascending: true })
        .order("data", { ascending: true })),
    ]);
    registrosCRM.push(...crm);
    registrosPropostas.push(...propostas);
  }

  const encontrados = new Set<string>();
  const mql = new Set<string>();
  for (const r of registrosCRM) {
    if (!r.deal_id || !idsUnicos.has(r.deal_id)) continue;
    encontrados.add(r.deal_id);
    const criadoEm = r.created_at ? Date.parse(r.created_at) : NaN;
    if (r.deletado === false && [3, 4, 5].includes(Number(r.rating))
      && Number.isFinite(criadoEm) && criadoEm >= inicioMs && criadoEm < fimMs) {
      mql.add(r.deal_id);
    }
  }
  const propostas = new Set<string>();
  for (const p of registrosPropostas) {
    if (p.deal_id && idsUnicos.has(p.deal_id) && p.data
      && p.data.slice(0, 10) >= inicio && p.data.slice(0, 10) <= fim) propostas.add(p.deal_id);
  }
  return { formularios: ids.length, encontradosCrm: encontrados.size, mql: mql.size, propostas: propostas.size };
}

export function useMetaAdsCrmRastreado(inicio: string, fim: string) {
  const valido = /^\d{4}-\d{2}-\d{2}$/.test(inicio) && /^\d{4}-\d{2}-\d{2}$/.test(fim) && inicio <= fim;
  return useQuery({
    queryKey: ["meta_ads_crm_formularios_rastreados_v1", inicio, fim],
    enabled: valido,
    queryFn: () => carregarResumo(inicio, fim),
    staleTime: 1000 * 60 * 3,
    retry: 1,
  });
}
