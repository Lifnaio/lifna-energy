import type { ReactNode } from 'react'
import {
  BatteryCharging, Bell, CalendarClock, Car, ChartColumn, CircleAlert, CircleCheck, CircleX, Cloud, CloudSun, Flame, House, Info, Lightbulb, Plug, Settings, ShowerHead,
  Snowflake, Sparkles, Star, Sun, Thermometer, TriangleAlert, Upload, Wrench, Zap, type LucideIcon,
} from 'lucide-react'

// React versions of the Lifna UI components this app uses (the originals are Blade
// templates in @lifnaio/ui). Same names, tones and Lucide icons; styles in lifna.css.

const ICONS = {
  alert: CircleAlert, battery: BatteryCharging, bell: Bell, car: Car, check: CircleCheck, cloud: Cloud, comfort: Thermometer, cooling: Snowflake, costs: ChartColumn, error: CircleX, export: Upload,
  heating: Flame, home: House, hot_water: ShowerHead, info: Info, octopus: Star, plan: CalendarClock, plug: Plug, settings: Settings, solar: Sun, sparkles: Sparkles,
  tip: Lightbulb, tools: Wrench, usage: Zap, warning: TriangleAlert, weather: CloudSun,
} satisfies Record<string, LucideIcon>
export type IconName = keyof typeof ICONS

export function Icon({ name }: { name: IconName }) {
  const Glyph = ICONS[name]
  return <Glyph className="icon" aria-hidden="true" strokeWidth={2} />
}
/** An icon for a name that comes from the server, such as a suggestion's category. */
export function iconFor(name: string): IconName { return name in ICONS ? name as IconName : 'tip' }

export type Tone = 'neutral' | 'success' | 'warning' | 'danger' | 'info' | 'purple'
export function Badge({ tone = 'neutral', icon, children }: { tone?: Tone; icon?: IconName; children: ReactNode }) {
  return <span className={`badge ${tone}`}>{icon && <Icon name={icon} />}{children}</span>
}

export function Card({ children, className = '' }: { children: ReactNode; className?: string }) {
  return <section className={`card ${className}`.trim()}>{children}</section>
}

export function PageHeader({ title, subtitle, actions }: { title: string; subtitle?: ReactNode; actions?: ReactNode }) {
  return <header className="page-header"><div><h2>{title}</h2>{subtitle && <p>{subtitle}</p>}</div>{actions && <div className="page-actions">{actions}</div>}</header>
}

const ALERT_ICON = { warning: 'warning', danger: 'error', success: 'check', info: 'info', neutral: 'info' } as const
export function Alert({ tone = 'warning', title, actions, children }: { tone?: keyof typeof ALERT_ICON; title?: string; actions?: ReactNode; children?: ReactNode }) {
  return <div className={`alert ${tone}`} role={tone === 'warning' || tone === 'danger' ? 'alert' : 'status'}><Icon name={ALERT_ICON[tone]} />
    <div>{title && <b>{title}</b>}{children}{actions && <div className="alert-actions">{actions}</div>}</div></div>
}

export function EmptyState({ icon, title, children, action }: { icon: IconName; title: string; children?: ReactNode; action?: ReactNode }) {
  return <div className="empty-state"><span className="empty-icon"><Icon name={icon} /></span><h3>{title}</h3>{children && <p>{children}</p>}{action}</div>
}
