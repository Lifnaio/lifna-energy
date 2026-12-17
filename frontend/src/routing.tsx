import { useSyncExternalStore, type AnchorHTMLAttributes } from 'react'
import { stripBase, withBase } from './base'

export function safeDestination(value: string | null): string {
  if (!value || !value.startsWith('/') || /[\\\s]/.test(value) || value.startsWith('//')) return '/home'
  const url = new URL(value, 'https://local.invalid')
  if (url.origin !== 'https://local.invalid' || ['/login', '/register'].includes(url.pathname)) return '/home'
  return url.pathname + url.search
}
export function navigate(url: string, replace = false) {
  history[replace ? 'replaceState' : 'pushState'](null, '', withBase(safeDestination(url)))
  window.dispatchEvent(new PopStateEvent('popstate'))
}
const subscribe = (notify: () => void) => { window.addEventListener('popstate', notify); return () => window.removeEventListener('popstate', notify) }
export function useRoute() {
  const value = useSyncExternalStore(subscribe, () => stripBase(location.pathname) + location.search)
  return new URL(value, location.origin)
}
export function routePage(path: string) {
  if (path === '/' || path === '/home') return 'Home'
  if (path === '/usage') return 'Usage'
  if (path === '/costs') return 'Costs'
  if (path === '/ev-charging') return 'EV Charging'
  if (path === '/heating') return 'Heating'
  if (path === '/settings' || path === '/settings/integrations' || /^\/settings\/integrations\/[^/]+$/.test(path)) return 'Admin'
  return 'Not Found'
}
export function setFilter(key: string, value: string) {
  const url = new URL(location.href); value ? url.searchParams.set(key, value) : url.searchParams.delete(key)
  navigate(stripBase(url.pathname) + url.search)
}
export function RouteLink({ href = '/home', children, ...props }: AnchorHTMLAttributes<HTMLAnchorElement>) {
  return <a {...props} href={withBase(href)} onClick={event => {
    if (event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
    event.preventDefault(); navigate(href)
  }}>{children}</a>
}

// Only GET requests are shared. Mutations are never retried or replayed.
const pending = new Map<string, Promise<any>>()
export function readData(path: string): Promise<any> {
  if (pending.has(path)) return pending.get(path)!
  const request = fetch(path).then(async response => {
    if (response.status === 401) window.dispatchEvent(new Event('session-expired'))
    if (!response.ok) throw new Error('Could not load data. Check your connection and try again.')
    return response.json()
  }).finally(() => pending.delete(path))
  pending.set(path, request); return request
}
