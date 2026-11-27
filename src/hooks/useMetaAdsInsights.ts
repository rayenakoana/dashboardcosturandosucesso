import { useQuery } from "@tanstack/react-query";
import { supabaseWpp } from "@/integrations/supabase/wppClient";

export interface MetaAdsInsight {
  id: string;
  campaign_id: string;
  campaign_name: string;
  date_start: string;
  date_stop: string;
  impressions: number;
  clicks: number;
  spend: number;
  leads: number;
  purchases: number;
  purchase_value: number;
  cpl: number;
  roas: number;
  reach: number | null;
  synced_at: string;
}

const PAGE_SIZE = 900;
const MAX_ROWS = 100_000; // Guarda operacional, nunca truncar silenciosamente.
const MAX_PAGES = 250;

export function useMetaAdsInsights(from: string, to: string) {
  return useQuery({
    queryKey: ["meta_ads_insights_integral_v7", from, to],
    queryFn: async () => {
      if (!/^\d{4}-\d{2}-\d{2}$/.test(from) || !/^\d{4}-\d{2}-\d{2}$/.test(to) || from > to) {
        throw new Error("Período inválido para consulta Meta Ads.");
      }

      const resultado: MetaAdsInsight[] = [];
      const ids = new Set<string>();
      let esperado: number | null = null;
      let offset = 0;
      let paginas = 0;

      while (paginas < MAX_PAGES) {
        // Filtro, ordenação estável e count exato idênticos em todas as páginas.
        // Offset avança pelo número REAL recebido, respeitando o limite do servidor.
        const { data, error, count } = await supabaseWpp
          .from("meta_ads_insights")
          .select("*", { count: "exact" })
          .gte("date_start", from)
          .lte("date_start", to)
          .order("date_start", { ascending: true })
          .order("id", { ascending: true })
          .range(offset, offset + PAGE_SIZE - 1);

        if (error) throw new Error(`Falha ao carregar página ${paginas + 1} de Meta Ads: ${error.message}`);
        if (count === null || !Number.isSafeInteger(count) || count < 0) {
          throw new Error("A fonte Meta Ads não retornou uma contagem exata. Totais não podem ser validados.");
        }
        if (esperado === null) {
          esperado = count;
          if (esperado > MAX_ROWS) {
            throw new Error(`O período possui ${esperado} linhas; excede o limite de segurança de ${MAX_ROWS}. Nenhum total parcial será exibido.`);
          }
        } else if (count !== esperado) {
          throw new Error("A quantidade de registros Meta Ads mudou durante a paginação. Recarregue para obter uma leitura consistente.");
        }

        const lote = (data ?? []) as MetaAdsInsight[];
        if (offset < esperado && lote.length === 0) {
          throw new Error(`A consulta interrompeu na linha ${offset} de ${esperado}. Nenhum total parcial será exibido.`);
        }
        for (const linha of lote) {
          if (!linha.id || ids.has(linha.id)) {
            throw new Error("Registros repetidos ou sem ID detectados na paginação Meta Ads. Leitura incompleta.");
          }
          if (linha.date_start < from || linha.date_start > to) {
            throw new Error("A fonte devolveu dados fora do período solicitado.");
          }
          ids.add(linha.id);
          resultado.push(linha);
        }
        offset += lote.length;
        paginas++;
        if (offset > esperado) throw new Error("A paginação retornou mais registros do que a contagem esperada.");

        if (offset === esperado) {
          // Reconta depois de todas as páginas para detectar sincronização concorrente.
          const { count: finalCount, error: checkError } = await supabaseWpp
            .from("meta_ads_insights")
            .select("id", { count: "exact", head: true })
            .gte("date_start", from)
            .lte("date_start", to);
          if (checkError || finalCount !== esperado) {
            throw new Error("A base Meta Ads mudou ou falhou na verificação final. Refaça a consulta.");
          }
          console.info("[CS Meta Ads] Paginação validada", {
            periodo: `${from} a ${to}`, registros: resultado.length, paginas,
          });
          return resultado;
        }
      }
      throw new Error("Limite de páginas Meta Ads atingido. Nenhum total parcial será exibido.");
    },
    staleTime: 1000 * 60 * 10,
    retry: 1,
  });
}
