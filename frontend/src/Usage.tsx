import { useEffect, useState } from 'react'
import { readData, RouteLink, setFilter, useRoute } from './routing'
import { EnergyForecast } from './EnergyForecast'
import './usage.css'
import { PageHeader } from './ui'

export type Period = 'day' | 'week' | 'month' | 'year'
export type Band = 'peak' | 'off_peak' | 'standard' | 'unpriced'
type BandTotal = { kwh: string; gbp: string | null; rate_pence?: string | null }
export type Bucket = {
  key: string; label: string; start?: string; kwh: string | null; gbp?: string | null; rate_pence?: string | null
  band?: Band | null; bands?: Partial<Record<Band, { kwh: string; gbp: string | null }>>; ev_kwh?: string | null; standing_gbp?: string; export_gbp?: string | null; net_gbp?: string | null
}
export type Usage = {
  period: Period; direction: 'import' | 'export'; date: string; previous_date: string; next_date: string | null
  granularity: 'half_hour' | 'day' | 'month'; meter_available: boolean; available: boolean; message?: string
  buckets: Bucket[]; totals: Partial<Record<Band, BandTotal>>; kwh: string | null; energy_gbp: string | null
  standing_gbp: string | null; total_gbp: string | null; complete: boolean; received_intervals: number; expected_intervals: number
  band_basis: { kind: 'clock_window' | 'price'; off_peak_start?: string; off_peak_end?: string; message?: string }
  export_meter?: boolean; export_gbp?: string | null; net_gbp?: string | null; net_per_day_gbp?: string | null; net_days?: number
  net_daily?: NetDay[]
  ev?: { kwh: string; gbp: string | null; home_kwh: string; home_gbp: string | null; charger_kw: string; message: string }
}
type Scope = 'all' | 'home' | 'ev'
type NetDay = { date: string; import_gbp: string | null; standing_gbp: string | null; export_gbp: string | null; net_gbp: string | null; awaiting_export: boolean }
type Unit = 'kwh' | 'gbp'

export const BAND_LABEL: Record<Band, string> = { peak: 'Peak', off_peak: 'Off-peak', standard: 'Standard rate', unpriced: 'No price yet' }
const PERIODS: Period[] = ['day', 'week', 'month', 'year']
const money = (value: number) => new Intl.NumberFormat('en-GB', { style: 'currency', currency: 'GBP' }).format(value)
const kwh = (value: number) => `${value.toFixed(value >= 100 ? 0 : 2)} kWh`
const num = (value: string | null | undefined) => value == null ? null : Number(value)

export function heading(data: Usage) {
  const day = new Date(data.date + 'T12:00:00')
  const fmt = (d: Date, o: Intl.DateTimeFormatOptions) => d.toLocaleDateString('en-GB', { timeZone: 'Europe/London', ...o })
  if (data.period === 'day') return fmt(day, { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' })
  if (data.period === 'year') return fmt(day, { year: 'numeric' })
  if (data.period === 'month') return fmt(day, { month: 'long', year: 'numeric' })
  const first = data.buckets[0]?.key, last = data.buckets[data.buckets.length - 1]?.key
  return first && last ? `${fmt(new Date(first + 'T12:00:00'), { day: 'numeric', month: 'long' })} – ${fmt(new Date(last + 'T12:00:00'), { day: 'numeric', month: 'long', year: 'numeric' })}` : ''
}

/** Value of one bar segment for the chosen scope and unit. EV share is priced pro rata. */
export function segments(bucket: Bucket, scope: Scope, unit: Unit): { band: Band | 'ev'; value: number }[] {
  const ev = num(bucket.ev_kwh) ?? 0
  const parts: { band: Band; kwh: number; gbp: number | null }[] = bucket.bands
    ? (Object.entries(bucket.bands) as [Band, { kwh: string; gbp: string | null }][]).map(([band, v]) => ({ band, kwh: Number(v.kwh), gbp: num(v.gbp) }))
    : bucket.band && bucket.kwh != null ? [{ band: bucket.band, kwh: Number(bucket.kwh), gbp: num(bucket.gbp) }] : []
  const total = parts.reduce((sum, p) => sum + p.kwh, 0)
  const share = total > 0 ? Math.min(1, ev / total) : 0
  if (scope === 'ev') {
    const value = unit === 'kwh' ? ev : parts.reduce((sum, p) => sum + (p.gbp ?? 0) * share, 0)
    return value > 0 ? [{ band: 'ev', value }] : []
  }
  const order: Band[] = ['off_peak', 'standard', 'peak', 'unpriced']
  return order.flatMap(band => parts.filter(p => p.band === band)).map(p => {
    const keep = scope === 'home' ? 1 - share : 1
    const value = unit === 'kwh' ? p.kwh * keep : (p.gbp ?? 0) * keep
    return { band: p.band, value }
  }).filter(s => s.value !== 0)
}

/** Width of an element in CSS pixels, so the chart draws at true size and its labels stay small. */
export function useWidth<T extends HTMLElement>(fallback = 640): [(node: T | null) => void, number] {
  const [node, setNode] = useState<T | null>(null)
  const [width, setWidth] = useState(fallback)
  useEffect(() => {
    if (!node || typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(([entry]) => setWidth(Math.max(280, Math.round(entry.contentRect.width))))
    observer.observe(node)
    return () => observer.disconnect()
  }, [node])
  return [setNode, width]
}

const londonToday = () => new Date().toLocaleDateString('sv-SE', { timeZone: 'Europe/London' })
/** The bar for today (or this month) is still filling up. */
export function isPartial(bucket: Bucket, granularity: Usage['granularity'], today = londonToday()) {
  return granularity === 'day' ? bucket.key === today : granularity === 'month' ? bucket.key === today.slice(0, 7) : false
}

function UsageChart({ data, scope, unit }: { data: Usage; scope: Scope; unit: Unit }) {
  const [hover, setHover] = useState<number | null>(null)
  const [ref, width] = useWidth<HTMLDivElement>()
  const bars = data.buckets.map(bucket => ({ bucket, parts: segments(bucket, scope, unit), partial: isPartial(bucket, data.granularity) }))
  const max = Math.max(...bars.map(b => b.parts.reduce((sum, p) => sum + Math.max(0, p.value), 0)), unit === 'kwh' ? 0.5 : 0.1)
  const scale = niceMax(max)
  const height = width < 500 ? 190 : 230, left = 40, right = 4, top = 10, bottom = 26, plot = height - top - bottom
  const step = (width - left - right) / Math.max(1, bars.length)
  // Slim bars with clear gaps: about half the slot, never wider than 34px.
  const barWidth = Math.max(2, Math.min(34, step * (bars.length > 24 ? .7 : .5)))
  const radius = Math.min(6, barWidth / 2)
  // Pick 4 or 5 gridlines, whichever gives round steps (10 → 2s, 8 → 2s, 5 → 1s).
  const decimalsOf = (v: number) => { for (let d = 0; d < 4; d++) if (Math.abs(v * 10 ** d - Math.round(v * 10 ** d)) < 1e-9) return d; return 4 }
  const divisions = decimalsOf(scale / 4) <= decimalsOf(scale / 5) ? 4 : 5
  const tickStep = scale / divisions
  const decimals = decimalsOf(tickStep)
  const fmt = (v: number) => unit === 'kwh' ? v.toFixed(decimals) : `£${v.toFixed(decimals ? Math.max(2, decimals) : 0)}`
  const exact = (v: number) => unit === 'kwh' ? `${v.toFixed(2)} kWh` : money(v)
  const ticks = Array.from({ length: divisions + 1 }, (_, i) => i * tickStep)
  const maxLabels = Math.max(2, Math.floor((width - left) / 44))
  const labelEvery = data.granularity === 'half_hour' ? Math.max(6, Math.ceil(bars.length / maxLabels / 6) * 6) : Math.max(1, Math.ceil(bars.length / maxLabels))
  const shown = hover != null ? bars[hover] : null
  const barX = (i: number) => left + i * step + (step - barWidth) / 2
  const total = (parts: { value: number }[]) => parts.reduce((sum, p) => sum + Math.max(0, p.value), 0)
  return <div className="usage-chart" ref={ref}>
    <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`} role="img" aria-label={`${unit === 'kwh' ? 'Consumption' : 'Cost'} by ${data.granularity.replace('_', '-')}`} onMouseLeave={() => setHover(null)}>
      <defs><pattern id="usage-partial" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><rect width="6" height="6" fill="#fff" fillOpacity=".0" /><line x1="0" y1="0" x2="0" y2="6" stroke="#fff" strokeWidth="2.5" strokeOpacity=".55" /></pattern></defs>
      {ticks.map(t => { const y = top + plot - (t / scale) * plot; return <g key={t}><line className={t === 0 ? 'baseline' : 'grid'} x1={left} x2={width - right} y1={y} y2={y} /><text className="tick" x={left - 8} y={y + 4} textAnchor="end">{fmt(t)}</text></g> })}
      {bars.map(({ bucket, parts, partial }, i) => {
        const x = barX(i), h = total(parts) / scale * plot
        let y = top + plot
        return <g key={bucket.key} className={`bar${hover === i ? ' active' : ''}${hover != null && hover !== i ? ' dim' : ''}${partial ? ' partial' : ''}`} onMouseEnter={() => setHover(i)} onFocus={() => setHover(i)} onBlur={() => setHover(null)} onClick={() => setHover(hover === i ? null : i)} tabIndex={0}
          aria-label={`${bucket.label}${partial ? ' (so far)' : ''}: ${parts.map(p => `${p.band === 'ev' ? 'EV' : BAND_LABEL[p.band]} ${exact(p.value)}`).join(', ') || 'no reading'}`}>
          <rect className="hit" x={left + i * step} y={top} width={step} height={plot} rx="8" />
          <clipPath id={`bar-${bucket.key}`}><rect x={x} y={top + plot - h} width={barWidth} height={h + radius} rx={radius} /></clipPath>
          <g clipPath={`url(#bar-${bucket.key})`}>
            {parts.map(part => {
              const sh = Math.max(0, part.value) / scale * plot
              y -= sh
              return <rect key={part.band} className={`seg seg-${part.band}`} x={x} y={y} width={barWidth} height={sh} />
            })}
            {partial && h > 0 && <rect x={x} y={top + plot - h} width={barWidth} height={h} fill="url(#usage-partial)" />}
          </g>
          {i % labelEvery === 0 && <text className={`tick x-tick${partial ? ' partial-label' : ''}`} x={x + barWidth / 2} y={height - 8} textAnchor="middle">{shortLabel(bucket, data.granularity, bars.length)}</text>}
        </g>
      })}
    </svg>
    {shown && <div className="usage-tooltip" role="status" style={{ left: Math.min(Math.max(barX(hover!) + barWidth / 2, 90), width - 90), top: Math.max(0, top + plot - total(shown.parts) / scale * plot - 12) }}>
      <b>{shown.bucket.label}{shown.partial ? ' · so far' : ''}</b>
      {shown.parts.length ? shown.parts.map(p => <span key={p.band}><i className={`swatch seg-${p.band}`} />{p.band === 'ev' ? 'EV' : BAND_LABEL[p.band]}<em>{exact(p.value)}</em></span>) : <span>No reading yet</span>}
      {shown.parts.length > 1 && <span className="tooltip-total">Total<em>{exact(total(shown.parts))}</em></span>}
      {shown.bucket.rate_pence && <span>Unit rate<em>{Number(shown.bucket.rate_pence).toFixed(2)}p</em></span>}
      {scope === 'all' && shown.bucket.net_gbp != null && <span className="usage-net">Net after export<em>{money(Number(shown.bucket.net_gbp))}</em></span>}
    </div>}
  </div>
}

/** Separate strip for the unit rate: never a second y-axis on the consumption chart. */
function RateStrip({ data }: { data: Usage }) {
  const rates = data.buckets.map(b => num(b.rate_pence))
  const known = rates.filter((r): r is number => r != null)
  const [ref, width] = useWidth<HTMLElement>()
  if (!known.length) return null
  const low = Math.min(0, ...known), high = Math.max(...known, 1)
  const height = 64, left = 40, plot = 46
  const step = (width - left) / rates.length
  const y = (r: number) => 8 + plot - ((r - low) / (high - low)) * plot
  let d = ''
  rates.forEach((r, i) => { if (r == null) return; const x0 = left + i * step; d += `${d && rates[i - 1] != null ? 'L' : 'M'}${x0},${y(r)}L${x0 + step},${y(r)}` })
  return <figure className="rate-strip" ref={ref}><figcaption>Unit rate (p/kWh)</figcaption><svg width={width} height={height} viewBox={`0 0 ${width} ${height}`} role="img" aria-label={`Unit rate from ${Math.min(...known).toFixed(2)} to ${Math.max(...known).toFixed(2)} pence per kWh`}>
    {[low, high].map(v => <g key={v}><line className="grid" x1={left} x2={width} y1={y(v)} y2={y(v)} /><text className="tick" x={left - 8} y={y(v) + 4} textAnchor="end">{v.toFixed(1)}</text></g>)}
    <path className="rate-line" d={d} />
  </svg></figure>
}

function niceMax(value: number) {
  const power = 10 ** Math.floor(Math.log10(value))
  return [1, 2, 2.5, 5, 10].map(m => m * power).find(m => m >= value) ?? value
}
function shortLabel(bucket: Bucket, granularity: Usage['granularity'], count: number) {
  if (granularity === 'half_hour') return bucket.label.slice(0, 5)
  if (granularity === 'month') return bucket.label.slice(0, 3)
  return count <= 7 ? bucket.label.slice(0, 3) : String(Number(bucket.key.slice(8)))
}

function Summary({ data, scope }: { data: Usage; scope: Scope }) {
  const peak = data.totals.peak, off = data.totals.off_peak, standard = data.totals.standard
  const isImport = data.direction === 'import'
  const total = scope === 'ev' ? num(data.ev?.gbp) : scope === 'home' ? num(data.ev?.home_gbp) : num(data.total_gbp)
  const energy = scope === 'ev' ? num(data.ev?.kwh) : scope === 'home' ? num(data.ev?.home_kwh) : num(data.kwh)
  const band = (label: string, value?: BandTotal) => value && <div><dt>{label}</dt><dd>{kwh(Number(value.kwh))}{value.gbp != null && ` (${money(Number(value.gbp))})`}{value.rate_pence && <small>avg {Number(value.rate_pence).toFixed(2)}p/kWh</small>}</dd></div>
  return <dl className="usage-summary">
    <div><dt>{isImport ? (scope === 'ev' ? 'EV charging cost' : 'Total cost (incl. standing charge)') : 'Export earnings'}</dt><dd className="hero">{total != null ? money(total) : 'Not available'}</dd></div>
    <div><dt>{isImport ? 'Total consumption' : 'Total exported'}</dt><dd className="hero">{energy != null ? kwh(energy) : '—'}</dd></div>
    {scope === 'all' && band(isImport ? 'Peak' : 'Day', peak)}
    {scope === 'all' && band(isImport ? 'Off-peak' : 'Night', off)}
    {scope === 'all' && band('Standard rate', standard)}
    {scope === 'all' && isImport && data.standing_gbp && <div><dt>Standing charge</dt><dd>{money(Number(data.standing_gbp))}</dd></div>}
    {scope === 'all' && isImport && data.export_meter && <div><dt>Export earnings</dt><dd>{data.export_gbp != null ? `−${money(Number(data.export_gbp))}` : 'Awaiting readings'}</dd></div>}
    {scope === 'all' && isImport && data.net_daily?.length ? <div className="usage-net-total"><dt>Net cost after export</dt><dd>{data.net_gbp != null ? money(Number(data.net_gbp)) : 'Not available yet'}{data.net_per_day_gbp != null && <small>{money(Number(data.net_per_day_gbp))} per day{data.net_days && data.net_days < (data.net_daily?.length ?? 0) ? ` (average of ${data.net_days} complete days)` : ''}</small>}</dd></div> : null}
  </dl>
}

/** Import + standing charge − export income, one row per day. */
function NetTable({ data }: { data: Usage }) {
  const days = data.net_daily ?? []
  if (data.direction !== 'import' || days.length < 2) return null
  const cell = (v: string | null, minus = false) => v == null ? '—' : `${minus && Number(v) ? '−' : ''}${money(Number(v))}`
  const label = (d: string) => new Date(d + 'T12:00:00Z').toLocaleDateString('en-GB', { timeZone: 'UTC', weekday: 'short', day: 'numeric', month: 'short' })
  return <details className="usage-table" open><summary>Net cost per day (after export)</summary><table><thead><tr><th>Day</th><th>Import</th><th>Standing</th><th>Export</th><th>Net</th></tr></thead><tbody>
    {days.map(d => <tr key={d.date}><th>{label(d.date)}</th><td>{cell(d.import_gbp)}</td><td>{cell(d.standing_gbp)}</td><td>{d.awaiting_export ? 'Awaiting' : cell(d.export_gbp, true)}</td><td><b>{d.net_gbp != null ? money(Number(d.net_gbp)) : '—'}</b></td></tr>)}
  </tbody></table></details>
}

function RateTable({ data }: { data: Usage }) {
  const rows = data.buckets.filter(b => b.kwh != null)
  if (data.granularity !== 'half_hour' || !rows.length) return null
  return <details className="usage-table"><summary>Half-hourly table</summary><table><thead><tr><th>Period</th><th>Band</th><th>Unit rate</th><th>Consumption</th><th>Cost</th></tr></thead><tbody>
    {rows.map(b => <tr key={b.key}><th>{b.label}</th><td>{b.band ? BAND_LABEL[b.band] : '—'}</td><td>{b.rate_pence ? `${Number(b.rate_pence).toFixed(2)}p` : '—'}</td><td>{Number(b.kwh).toFixed(3)} kWh</td><td>{b.gbp != null ? money(Number(b.gbp)) : '—'}</td></tr>)}
  </tbody></table></details>
}

export function UsageScreen() {
  const route = useRoute()
  const raw = route.searchParams.get('period') as Period
  const period: Period = PERIODS.includes(raw) ? raw : 'week'
  const direction = route.searchParams.get('direction') === 'export' ? 'export' : 'import'
  const date = route.searchParams.get('date') || ''
  const [unit, setUnit] = useState<Unit>('gbp')
  const [scope, setScope] = useState<Scope>('all')
  const [data, setData] = useState<Usage | null>(null)
  const [error, setError] = useState('')
  const path = '/api/v1/energy/usage?' + new URLSearchParams({ period, direction, ...(date ? { date } : {}) })
  const load = () => { setError(''); readData(path).then(setData).catch(() => setError('Could not load your usage. Check your connection and retry.')) }
  useEffect(() => { let active = true; setError(''); readData(path).then(result => { if (active) setData(result) }).catch(() => { if (active) setError('Could not load your usage. Check your connection and retry.') }); return () => { active = false } }, [path])
  const activeScope: Scope = direction === 'export' ? 'all' : scope
  const legend = activeScope === 'ev' ? ['ev'] : Array.from(new Set(data?.buckets.flatMap(b => segments(b, activeScope, 'kwh').map(s => s.band)) ?? []))
  const legendLabel = (band: string) => band === 'ev' ? 'EV (estimated)' : direction === 'export' && band === 'peak' ? 'Day' : direction === 'export' && band === 'off_peak' ? 'Night' : BAND_LABEL[band as Band]
  return <main className="usage-page">
    <PageHeader title="Usage" subtitle="Your Octopus smart meter readings, split into peak and off-peak, with costs at your tariff’s rates." />
    <div className="usage-controls">
      <div className="segmented" role="tablist" aria-label="Period">{PERIODS.map(p => <button key={p} role="tab" aria-selected={period === p} className={period === p ? 'selected' : ''} onClick={() => setFilter('period', p)}>{p[0].toUpperCase() + p.slice(1)}</button>)}</div>
      <div className="usage-nav">
        <button className="secondary-button" aria-label="Previous period" disabled={!data} onClick={() => data && setFilter('date', data.previous_date)}>‹</button>
        <label className="sr-only" htmlFor="usage-date">Choose a date</label><input id="usage-date" type="date" value={date || data?.date || ''} max={new Date().toISOString().slice(0, 10)} onChange={e => setFilter('date', e.target.value)} />
        <button className="secondary-button" aria-label="Next period" disabled={!data?.next_date} onClick={() => data?.next_date && setFilter('date', data.next_date)}>›</button>
      </div>
    </div>
    <section className="card usage-card">
      <div className="usage-card-head">
        <div className="segmented small" role="radiogroup" aria-label="Meter">{(['import', 'export'] as const).map(d => <button key={d} role="radio" aria-checked={direction === d} className={direction === d ? 'selected' : ''} onClick={() => setFilter('direction', d === 'import' ? '' : d)}>{d === 'import' ? 'Electricity used' : 'Electricity exported'}</button>)}</div>
        <div className="segmented small" role="radiogroup" aria-label="Units">{(['kwh', 'gbp'] as const).map(u => <button key={u} role="radio" aria-checked={unit === u} className={unit === u ? 'selected' : ''} onClick={() => setUnit(u)}>{u === 'kwh' ? 'kWh' : '£'}</button>)}</div>
      </div>
      {direction === 'import' && <div className="segmented small scope" role="radiogroup" aria-label="Show">{([['all', 'Home & EV'], ['home', 'Home'], ['ev', 'EV']] as const).map(([value, text]) => <button key={value} role="radio" aria-checked={scope === value} className={scope === value ? 'selected' : ''} onClick={() => setScope(value)}>{text}</button>)}</div>}
      {error && <p role="alert">{error} <button onClick={load}>Retry</button></p>}
      {!data && !error && <p role="status">Loading your readings…</p>}
      {data && <>
        <h3>{heading(data)}</h3>
        {!data.meter_available ? <p>{data.message} <RouteLink href="/settings/integrations/octopus">Check Octopus settings →</RouteLink></p> : <>
          <Summary data={data} scope={activeScope} />
          {data.message && <p className="usage-note" role="status">{data.message}</p>}
          <UsageChart data={data} scope={activeScope} unit={unit} />
          {legend.length > 0 && <ul className="usage-legend">{legend.map(band => <li key={band}><i className={`swatch seg-${band}`} />{legendLabel(band)}</li>)}</ul>}
          {data.granularity === 'half_hour' && <RateStrip data={data} />}
          {activeScope === 'all' && <NetTable data={data} />}
          <RateTable data={data} />
          <p className="usage-basis">{data.band_basis.kind === 'clock_window' ? `Off-peak is ${data.band_basis.off_peak_start}–${data.band_basis.off_peak_end} (UK time) on your tariff.` : data.band_basis.message}{' '}
            {!data.complete && data.received_intervals > 0 && `${data.received_intervals} of ${data.expected_intervals} half-hours received so far.`}</p>
          {data.ev && activeScope !== 'all' && <p className="usage-basis">{data.ev.message} Charger power: {data.ev.charger_kw} kW (change in Settings).</p>}
        </>}
      </>}
    </section>
    <EnergyForecast />
  </main>
}
