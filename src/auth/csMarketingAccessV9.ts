// V9: permissões de navegação. Não substitui RLS ou autorização das APIs.
export const MARKETING_V9 = ["/marketing?tab=meta", "/marketing?tab=instagram", "/marketing?tab=email"] as const;
export function expandPagesV9(pages: readonly string[]): string[] {
  return [...new Set(pages.flatMap(p => p === "/marketing" ? [...MARKETING_V9] : [p]))];
}
export function canOpenPageV9(access: {ativo:boolean;admin:boolean;paginas:string[]} | null, path: string): boolean {
  if (!access?.ativo) return false;
  const split = path.indexOf("?");
  const base = split < 0 ? path : path.slice(0, split);
  if (base !== "/marketing") return access.admin || access.paginas.includes(base);
  const tabs = new URLSearchParams(split < 0 ? "" : path.slice(split+1)).getAll("tab");
  if (tabs.length > 1) return false;
  // O dashboard redireciona a antiga aba wpp para Meta, sem montar WhatsApp.
  const tab = !tabs[0] || tabs[0] === "wpp" ? "meta" : tabs[0];
  const key = MARKETING_V9.find(p => p === "/marketing?tab=" + tab);
  return !!key && (access.admin || expandPagesV9(access.paginas).includes(key));
}
