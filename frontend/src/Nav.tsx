import { RouteLink } from './routing'
import { Icon, type IconName } from './ui'

const PAGES: { page: string; path: string; label: string; short?: string; icon: IconName }[] = [
  { page: 'Home', path: '/home', label: 'Home', icon: 'home' },
  { page: 'Usage', path: '/usage', label: 'Usage', icon: 'usage' },
  { page: 'Costs', path: '/costs', label: 'Costs', icon: 'costs' },
  { page: 'EV Charging', path: '/ev-charging', label: 'EV charging', short: 'EV', icon: 'car' },
  { page: 'Heating', path: '/heating', label: 'Comfort', icon: 'comfort' },
  { page: 'Admin', path: '/settings', label: 'Settings', icon: 'settings' },
]

/** `page` is routePage()'s name for the open page. */
export function TopNav({ page }: { page: string }) {
  return <nav className="top-nav" aria-label="Primary navigation">{PAGES.map(item => <RouteLink key={item.path} href={item.path} className={item.page === page ? 'active' : ''} aria-current={item.page === page ? 'page' : undefined}>
    <Icon name={item.icon} /><span className="nav-label">{item.short ? <><span className="nav-long">{item.label}</span><span className="nav-short">{item.short}</span></> : item.label}</span>
  </RouteLink>)}</nav>
}
