import { basePath } from './base'

// Inside Home Assistant the app is a same-origin frame, so it can follow the
// colours of the Home Assistant theme in use. Home Assistant writes the theme's
// variables on its own <html> element. Anywhere else the app stays light.

/** True in the Home Assistant sidebar or app, where Home Assistant already shows a title and menu. */
export function inHomeAssistant(): boolean {
  return basePath().startsWith('/api/hassio_ingress/')
}

/** Whether a CSS colour is dark, or null when it can't be read. */
export function isDarkColour(value: string): boolean | null {
  const text = value.trim()
  const hex = /^#([0-9a-f]{3}|[0-9a-f]{6})(?:[0-9a-f]{1,2})?$/i.exec(text)?.[1]
  const rgb = hex
    ? (hex.length === 3 ? [...hex].map(c => c + c) : hex.match(/../g)!).map(part => parseInt(part, 16))
    : /^rgba?\(/i.test(text) ? text.match(/[\d.]+/g)?.slice(0, 3).map(Number) : undefined
  if (!rgb || rgb.length < 3) return null
  return (rgb[0] * 299 + rgb[1] * 587 + rgb[2] * 114) / 1000 < 128
}

function parentRoot(): HTMLElement | null {
  try { return window.parent !== window ? window.parent.document.documentElement : null } catch { return null }
}

function homeAssistantIsDark(root: HTMLElement | null): boolean {
  const colour = root ? isDarkColour(getComputedStyle(root).getPropertyValue('--primary-background-color')) : null
  return colour ?? window.matchMedia?.('(prefers-color-scheme: dark)').matches ?? false
}

/** Mark the page as embedded and keep its light or dark theme matched to Home Assistant's. */
export function followHomeAssistant(): () => void {
  if (!inHomeAssistant()) return () => {}
  const page = document.documentElement
  const root = parentRoot()
  const apply = () => { page.dataset.theme = homeAssistantIsDark(root) ? 'dark' : 'light' }
  page.dataset.embed = 'home-assistant'
  apply()
  const system = window.matchMedia?.('(prefers-color-scheme: dark)')
  system?.addEventListener?.('change', apply)
  const observer = root ? new MutationObserver(apply) : null
  observer?.observe(root!, { attributes: true, attributeFilter: ['style', 'class'] })
  return () => { observer?.disconnect(); system?.removeEventListener?.('change', apply) }
}
