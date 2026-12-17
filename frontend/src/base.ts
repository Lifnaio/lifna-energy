// lifnaEnergy can be served under a path prefix, such as Home Assistant's ingress
// (/api/hassio_ingress/<token>). The server writes that prefix into the page as
// window.__LIFNA_BASE__; app paths stay written as "/costs" or "/api/v1/..." and
// these helpers add or remove the prefix. With no prefix they change nothing.
declare global { interface Window { __LIFNA_BASE__?: string } }

export function basePath(): string {
  const value = typeof window === 'undefined' ? '' : window.__LIFNA_BASE__ ?? ''
  return /^\/[A-Za-z0-9/_-]*$/.test(value) ? value.replace(/\/+$/, '') : ''
}
export function withBase(path: string): string {
  return path.startsWith('/') && !path.startsWith('//') ? basePath() + path : path
}
export function stripBase(path: string): string {
  const base = basePath()
  return base && (path === base || path.startsWith(base + '/')) ? path.slice(base.length) || '/' : path
}
// Send same-origin API calls written as "/api/..." to the prefixed address.
export function installFetchBase() {
  if (!basePath() || (window.fetch as any).__lifnaBase) return
  const original = window.fetch.bind(window)
  const wrapped = ((input: RequestInfo | URL, init?: RequestInit) => original(typeof input === 'string' ? withBase(input) : input, init)) as typeof fetch
  ;(wrapped as any).__lifnaBase = true
  window.fetch = wrapped
}
