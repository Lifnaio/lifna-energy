// @vitest-environment jsdom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { expect, it, vi } from 'vitest'
import { AssistantText } from './AssistantText'

async function render(text: string) {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  const host = document.createElement('div'), root = createRoot(host)
  await act(async () => root.render(<AssistantText text={text} />))
  const html = host.innerHTML
  await act(async () => root.unmount()); vi.unstubAllGlobals()
  return html
}

it('renders bold, lists and paragraphs instead of raw markdown', async () => {
  const html = await render('No. Your notes are saved.\n\n**What the plan shows:**\n- Heating *steady* at `20.5°C`\n- Battery charges 23:30\n\n1. First\n2. Second')
  expect(html).toContain('<p>No. Your notes are saved.</p>')
  expect(html).toContain('<strong>What the plan shows:</strong>')
  expect(html).toContain('<ul><li>Heating <em>steady</em> at <code>20.5°C</code></li><li>Battery charges 23:30</li></ul>')
  expect(html).toContain('<ol><li>First</li><li>Second</li></ol>')
  expect(html).not.toContain('**')
})

it('never turns reply text into markup', async () => {
  const html = await render('<img src=x onerror=alert(1)> **<b>hi</b>**')
  expect(html).not.toContain('<img')
  expect(html).toContain('&lt;img')
  expect(html).toContain('<strong>&lt;b&gt;hi&lt;/b&gt;</strong>')
})

it('leaves multiplication and lone asterisks alone', async () => {
  expect(await render('2 * 3 = 6')).toBe('<p>2 * 3 = 6</p>')
})
