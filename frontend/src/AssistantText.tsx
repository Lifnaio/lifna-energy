import type { ReactNode } from 'react'

/**
 * Renders the small amount of Markdown the assistant writes: paragraphs, bullet and numbered
 * lists, headings, **bold**, *italic* and `code`. Builds React elements only (never HTML), so
 * nothing in a reply can inject markup.
 */
export function AssistantText({ text }: { text: string }) {
  const blocks: ReactNode[] = []
  let list: { ordered: boolean; items: string[] } | null = null
  let paragraph: string[] = []
  const flushParagraph = () => {
    if (paragraph.length) blocks.push(<p key={blocks.length}>{inline(paragraph.join('\n'))}</p>)
    paragraph = []
  }
  const flushList = () => {
    if (list) {
      const items = list.items.map((item, i) => <li key={i}>{inline(item)}</li>)
      blocks.push(list.ordered ? <ol key={blocks.length}>{items}</ol> : <ul key={blocks.length}>{items}</ul>)
    }
    list = null
  }
  for (const raw of text.replace(/\r\n/g, '\n').split('\n')) {
    const line = raw.trimEnd()
    const bullet = /^\s*(?:[-*•])\s+(.*)$/.exec(line)
    const numbered = /^\s*\d+[.)]\s+(.*)$/.exec(line)
    const heading = /^\s*#{1,6}\s+(.*)$/.exec(line)
    if (!line.trim()) { flushParagraph(); flushList(); continue }
    if (heading) { flushParagraph(); flushList(); blocks.push(<p key={blocks.length} className="assistant-heading"><strong>{inline(heading[1])}</strong></p>); continue }
    if (bullet || numbered) {
      flushParagraph()
      const ordered = Boolean(numbered)
      if (list && list.ordered !== ordered) flushList()
      if (!list) list = { ordered, items: [] }
      list.items.push((bullet ?? numbered)![1])
      continue
    }
    if (list && /^\s{2,}\S/.test(raw)) { list.items[list.items.length - 1] += ' ' + line.trim(); continue }
    flushList()
    paragraph.push(line)
  }
  flushParagraph(); flushList()
  return <>{blocks}</>
}

function inline(text: string): ReactNode[] {
  const out: ReactNode[] = []
  const pattern = /(\*\*|__)(.+?)\1|`([^`]+)`|(?<![\w*])\*(?!\s)([^*\n]+?)\*(?!\w)/g
  let last = 0
  for (const match of text.matchAll(pattern)) {
    if (match.index! > last) out.push(text.slice(last, match.index))
    const key = out.length
    if (match[2] !== undefined) out.push(<strong key={key}>{inline(match[2])}</strong>)
    else if (match[3] !== undefined) out.push(<code key={key}>{match[3]}</code>)
    else out.push(<em key={key}>{match[4]}</em>)
    last = match.index! + match[0].length
  }
  if (last < text.length) out.push(text.slice(last))
  return out
}
