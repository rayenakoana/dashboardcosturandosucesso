import { useMemo } from "react";
import type {
  InstagramPostInsight,
  InstagramAccountDaily,
  InstagramProfileDaily,
} from "@/hooks/useInstagramInsights";

export type InstagramKpiMetricV7 = "followers" | "reach" | "engagement" | "clicks" | "posts";
type Account = "all" | "eduardocristianoriginal" | "costurandosucesso";

type Props = {
  metric: InstagramKpiMetricV7;
  account: Account;
  from: string;
  to: string;
  posts: InstagramPostInsight[];
  daily: InstagramAccountDaily[];
  profiles: InstagramProfileDaily[];
};

const DAYS = ["eduardocristianoriginal", "costurandosucesso"] as const;
const CAPTION: Record<InstagramKpiMetricV7, string> = {
  followers: "Snapshots diários",
  reach: "Por data de publicação",
  engagement: "Por data de publicação",
  clicks: "Cliques por dia registrado",
  posts: "Publicações por dia",
};

function datesInPeriod(from: string, to: string) {
  const start = Date.parse(from + "T00:00:00Z");
  const end = Date.parse(to + "T00:00:00Z");
  if (!Number.isFinite(start) || !Number.isFinite(end) || start > end) return [];
  const list: string[] = [];
  for (let t = start; t <= end && list.length < 400; t += 86400000) {
    list.push(new Date(t).toISOString().slice(0, 10));
  }
  return list;
}

export function InstagramKpiSparklineV7({metric,account,from,to,posts,daily,profiles}: Props) {
  const series = useMemo(() => {
    const dates = datesInPeriod(from,to);
    if (!dates.length) return [];

    if (metric === "followers") {
      const required = account === "all" ? [...DAYS] : [account];
      const snapshot = new Map<string, Map<string,number>>();
      for (const row of daily) {
        const date = row.date.slice(0,10);
        if (!snapshot.has(date)) snapshot.set(date,new Map());
        snapshot.get(date)!.set(row.username,Number(row.followers_count)||0);
      }
      // Para visao consolidada, nao somar uma conta ausente como zero.
      return dates.flatMap(date => {
        const rows = snapshot.get(date);
        if (!rows || !required.every(a => rows.has(a))) return [];
        return [required.reduce((s,a)=>s+(rows.get(a)??0),0)];
      });
    }

    if (metric === "clicks") {
      const perDate = new Map<string,number>();
      for (const row of profiles) {
        const date = row.date.slice(0,10);
        perDate.set(date,(perDate.get(date)??0)+(Number(row.website_clicks)||0));
      }
      // Apenas datas efetivamente registradas na tabela de perfil.
      return dates.filter(date=>perDate.has(date)).map(date=>perDate.get(date)!);
    }

    const perDate = new Map<string,number>();
    for (const post of posts) {
      const date = post.posted_at.slice(0,10);
      if (date < from || date > to) continue;
      const value = metric === "posts" ? 1 : metric === "reach" ? Number(post.reach)||0 :
        (Number(post.like_count)||0)+(Number(post.comments_count)||0)+
        (Number(post.shares)||0)+(Number(post.saved)||0);
      perDate.set(date,(perDate.get(date)??0)+value);
    }
    // Zero significa que nao houve publicacoes na data; nao sao dados inventados.
    return dates.map(date=>perDate.get(date)??0);
  },[metric,account,from,to,posts,daily,profiles]);

  if (series.length < 2) {
    return <div className="cs-ig26__spark-v7 cs-ig26__spark-v7--empty">
      <span>Sem série diária</span><small>{CAPTION[metric]}</small>
    </div>;
  }

  const min = Math.min(...series);
  const max = Math.max(...series);
  const range = Math.max(1,max-min);
  const bottom = metric === "followers" ? min-range*.15 : 0;
  const top = max+range*.12;
  const height = Math.max(1,top-bottom);
  const points = series.map((v,i)=>({
    x: 3+154*i/(series.length-1),
    y: 54-46*(v-bottom)/height,
  }));
  const f = (n:number)=>n.toFixed(2);
  let line = `M ${f(points[0].x)} ${f(points[0].y)}`;
  for (let i=1;i<points.length;i++) {
    const a=points[i-1],b=points[i],mid=(a.x+b.x)/2;
    line+=` C ${f(mid)} ${f(a.y)}, ${f(mid)} ${f(b.y)}, ${f(b.x)} ${f(b.y)}`;
  }
  const area = line+` L ${f(points[points.length-1].x)} 58 L ${f(points[0].x)} 58 Z`;

  return <div className="cs-ig26__spark-v7" title={CAPTION[metric]}>
    <svg viewBox="0 0 160 60" preserveAspectRatio="none" role="img"
      aria-label={`Tendência real: ${CAPTION[metric].toLowerCase()}, ${series.length} registros`}>
      <path d={area} fill="currentColor" opacity="0.12"/>
      <path d={line} fill="none" stroke="currentColor" strokeWidth="1.9"
        strokeLinecap="round" strokeLinejoin="round" vectorEffect="non-scaling-stroke"/>
    </svg>
    <small>{CAPTION[metric]}</small>
  </div>;
}

