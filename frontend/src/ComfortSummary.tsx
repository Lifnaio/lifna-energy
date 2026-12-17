import { useEffect, useState } from 'react'
import { readData, RouteLink } from './routing'
import './comfort.css'

// Top of the Home page: "am I comfortable, and what is it costing me?", then
// advisory suggestions built from the household's own readings and prices.

export type Suggestion = { id: string; category: string; priority: number; title: string; detail: string; when?: string; saving_gbp?: number; url?: string }
type Room = { name: string; temperature_c: number; target_c?: number | null }
export type Advice = {
  comfort: { state: 'comfortable' | 'cool' | 'warm' | 'unknown'; temperature_c?: number; target_c?: number | null; outdoor_c?: number | null; season?: 'heating' | 'cooling'; stale?: boolean; message: string; rooms?: Room[] }
  cost: { available: boolean; net_gbp?: number | null; import_gbp?: number | null; standing_gbp?: number | null; export_gbp?: number | null; import_kwh?: number | null; complete?: boolean; message?: string; source?: 'meter' | 'home_mini' | 'givenergy'; live_kwh?: number }
  price: { current_pence: number; level: 'cheap' | 'standard' | 'peak' | null; cheap_label?: string | null; cheap_pence?: number | null } | null
  suggestions: Suggestion[]
  advisory: string
}

const money = (value?: number | null) => value == null ? '—' : new Intl.NumberFormat('en-GB', { style: 'currency', currency: 'GBP' }).format(value)
const STATE_LABEL = { comfortable: 'Comfortable', cool: 'A little cool', warm: 'Warmer than needed', unknown: 'No room reading' } as const
const PRICE_LABEL = { cheap: 'Cheap rate', standard: 'Standard rate', peak: 'Peak rate' } as const
const ICON: Record<string, string> = { battery: '🔋', heating: '♨', solar: '☀', comfort: '⌂', octopus: '★' }

export function ComfortTile({ comfort }: { comfort: Advice['comfort'] }) {
  const known = typeof comfort.temperature_c === 'number'
  return <RouteLink href="/heating" className={`summary-tile comfort-tile state-${comfort.state}`}>
    <span className="summary-label">{comfort.season === 'cooling' ? 'Cooling' : 'Comfort'}</span>
    {known ? <strong>{comfort.temperature_c!.toFixed(1)}°<small> inside</small></strong> : <strong className="muted-value">—</strong>}
    <span className="summary-status">{STATE_LABEL[comfort.state]}</span>
    <small>{comfort.message}{typeof comfort.outdoor_c === 'number' ? ` ${comfort.outdoor_c.toFixed(0)}° outside.` : ''}{comfort.stale ? ' Last reading over an hour old.' : ''}</small>
  </RouteLink>
}

export function CostTile({ cost }: { cost: Advice['cost'] }) {
  return <RouteLink href="/costs" className="summary-tile cost-tile">
    <span className="summary-label">Today so far</span>
    {cost.available ? <>
      <strong>{money(cost.net_gbp)}</strong>
      <span className="summary-status">{cost.import_kwh != null ? `${cost.import_kwh.toFixed(1)} kWh imported` : 'Estimated from Octopus prices'}</span>
      <small>Electricity {money(cost.import_gbp)} · standing {money(cost.standing_gbp)}{cost.export_gbp ? ` · export −${money(cost.export_gbp)}` : ''}{cost.source === 'home_mini' || cost.source === 'givenergy' ? `. ${(cost.live_kwh ?? 0).toFixed(1)} kWh is live from your ${cost.source === 'home_mini' ? 'Octopus Home Mini' : 'GivEnergy inverter'} until smart meter readings arrive.` : cost.complete ? '' : '. Some half-hours are still to arrive.'}</small>
    </> : <><strong className="muted-value">—</strong><small>{cost.message}</small></>}
  </RouteLink>
}

export function PriceTile({ price }: { price: Advice['price'] }) {
  if (!price) return <RouteLink href="/settings/integrations/octopus" className="summary-tile price-tile"><span className="summary-label">Price now</span><strong className="muted-value">—</strong><small>Octopus prices aren’t available yet. Check the Octopus connection.</small></RouteLink>
  return <RouteLink href="/usage" className={`summary-tile price-tile level-${price.level ?? 'flat'}`}>
    <span className="summary-label">Price now</span>
    <strong>{price.current_pence.toFixed(1)}p<small>/kWh</small></strong>
    <span className="summary-status">{price.level ? PRICE_LABEL[price.level] : 'Same price all day'}</span>
    <small>{price.cheap_label && price.level !== 'cheap' ? `Cheapest ${price.cheap_label} at ${price.cheap_pence?.toFixed(1)}p.` : price.cheap_label ? `Cheap until ${price.cheap_label.split('–')[1]}. Good time for big loads.` : 'No cheaper period today.'}</small>
  </RouteLink>
}

export function Suggestions({ items, advisory }: { items: Suggestion[]; advisory: string }) {
  const [showAll, setShowAll] = useState(false)
  if (!items.length) return null
  const shown = showAll ? items : items.slice(0, 3)
  const total = items.reduce((sum, item) => sum + (item.saving_gbp ?? 0), 0)
  return <section className="card suggestions-card" aria-labelledby="suggestions-heading">
    <div className="suggestions-heading"><h3 id="suggestions-heading">Suggestions</h3>{total > 0 && <span className="saving-pill">Worth about {money(total)} a day</span>}</div>
    <ol className="suggestion-list">{shown.map(item => <li key={item.id} className={`advice-item category-${item.category}`}>
      <span className="suggestion-icon" aria-hidden="true">{ICON[item.category] ?? '•'}</span>
      <div><b>{item.title}</b><p>{item.detail}</p>
        <small>{item.when && <span>{item.when}</span>}{item.saving_gbp ? <span>Saves ~{money(item.saving_gbp)}/day</span> : null}{item.url && <a href={item.url} target="_blank" rel="noreferrer">Learn more ↗</a>}</small></div>
    </li>)}</ol>
    {items.length > 3 && <button className="text-button" onClick={() => setShowAll(value => !value)} aria-expanded={showAll}>{showAll ? 'Show fewer' : `Show ${items.length - 3} more`}</button>}
    <small className="advisory">{advisory}</small>
  </section>
}

export function ComfortSummary() {
  const [advice, setAdvice] = useState<Advice | null>(null)
  const [error, setError] = useState('')
  const load = () => { setError(''); readData('/api/v1/advice').then(setAdvice).catch(() => setError('Could not load comfort and cost. Try again.')) }
  useEffect(() => { load(); const timer = window.setInterval(load, 5 * 60 * 1000); return () => window.clearInterval(timer) }, [])
  if (error && !advice) return <section className="card" role="alert">{error} <button className="text-button" onClick={load}>Retry</button></section>
  if (!advice) return <section className="home-summary" role="status" aria-label="Loading comfort and cost"><div className="summary-tile skeleton" /><div className="summary-tile skeleton" /><div className="summary-tile skeleton" /></section>
  return <>
    <section className="home-summary" aria-label="Comfort and cost">
      <ComfortTile comfort={advice.comfort} />
      <CostTile cost={advice.cost} />
      <PriceTile price={advice.price} />
    </section>
    <Suggestions items={advice.suggestions} advisory={advice.advisory} />
  </>
}
