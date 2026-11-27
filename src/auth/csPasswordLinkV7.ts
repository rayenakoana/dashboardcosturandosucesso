// Importar primeiro no entrypoint: antes de qualquer cliente de autenticação.
export type PasswordLink = { kind: 'invite' | 'recovery'; access: string };
export type LinkState = { status: 'ready'; link: PasswordLink } | { status: 'missing' | 'invalid' | 'expired' | 'unsupported' };
export function parsePasswordLink(path: string, search: string, hash: string): LinkState {
  if (path !== '/reset-password') return { status: 'missing' };
  const q = new URLSearchParams(search), h = new URLSearchParams(hash.replace(/^#/, ''));
  if (q.has('error') || q.has('error_code') || h.has('error') || h.has('error_code')) {
    return { status: /expired/i.test(q.get('error_code') || h.get('error_code') || '') ? 'expired' : 'invalid' };
  }
  if (q.has('code') || q.has('token_hash')) return { status: 'unsupported' };
  const kind = h.get('type'), access = h.get('access_token'), refresh = h.get('refresh_token');
  if (!kind && !access && !refresh) return { status: 'missing' };
  if ((kind !== 'invite' && kind !== 'recovery') || !access || !refresh || h.getAll('access_token').length !== 1 || h.getAll('refresh_token').length !== 1 || h.getAll('type').length !== 1) return { status: 'invalid' };
  try {
    const part = access.split('.')[1];
    const claims = JSON.parse(atob(part.replace(/-/g,'+').replace(/_/g,'/')));
    if (typeof claims.exp !== 'number') return { status: 'invalid' };
    if (claims.exp * 1000 <= Date.now()) return { status: 'expired' };
  } catch { return { status: 'invalid' }; }
  return { status: 'ready', link: { kind, access } };
}
let initial: LinkState = { status: 'missing' };
if (typeof window !== 'undefined' && window.location.pathname === '/reset-password') {
  initial = parsePasswordLink(window.location.pathname, window.location.search, window.location.hash);
  // Não deixar a sessão principal consumir o link nem persistir seus tokens.
  if (window.location.search || window.location.hash) {
    window.history.replaceState(window.history.state, '', window.location.pathname);
  }
}
export function takePasswordLink(): LinkState {
  const result = initial;
  initial = { status: 'missing' };
  return result;
}
