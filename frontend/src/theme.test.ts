// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { followHomeAssistant, isDarkColour } from './theme'

const page = document.documentElement
let stop = () => {}
afterEach(() => { stop(); stop = () => {}; history.replaceState(null, '', '/'); delete window.__LIFNA_BASE__; delete page.dataset.embed; delete page.dataset.theme; page.removeAttribute('style'); vi.restoreAllMocks() })

it('reads the colours Home Assistant themes use', () => {
  expect(isDarkColour('#111111')).toBe(true)
  expect(isDarkColour(' #fafafa')).toBe(false)
  expect(isDarkColour('#fff')).toBe(false)
  expect(isDarkColour('rgb(17, 17, 17)')).toBe(true)
  expect(isDarkColour('rgba(250,250,250,1)')).toBe(false)
  expect(isDarkColour('')).toBeNull()
  expect(isDarkColour('var(--other)')).toBeNull()
})

it('leaves the app alone outside Home Assistant', () => {
  stop = followHomeAssistant()
  expect(page.dataset.embed).toBeUndefined()
  expect(page.dataset.theme).toBeUndefined()
})

it('follows the Home Assistant theme, including when it changes', async () => {
  window.__LIFNA_BASE__ = '/api/hassio_ingress/token'
  const parent = document.implementation.createHTMLDocument()
  vi.spyOn(window, 'parent', 'get').mockReturnValue({ document: parent } as unknown as Window)
  vi.spyOn(window, 'getComputedStyle').mockImplementation(node => (node as HTMLElement).style)
  parent.documentElement.style.setProperty('--primary-background-color', '#111111')
  stop = followHomeAssistant()
  expect(page.dataset.embed).toBe('home-assistant')
  expect(page.dataset.theme).toBe('dark')
  parent.documentElement.style.setProperty('--primary-background-color', '#fafafa')
  await vi.waitFor(() => expect(page.dataset.theme).toBe('light'))
})
