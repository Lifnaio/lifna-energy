import { useEffect, useState } from 'react'
import { navigate, readData, RouteLink, useRoute } from './routing'
import { Alert, Badge, Card, EmptyState, PageHeader } from './ui'
import { Disclosure } from './Disclosure'
import { OctopusSettings } from './Octopus'
import { MetOfficeSettings } from './MetOffice'
import { PluginSettings, pluginState, type LoadedPlugin } from './Plugins'
import { MoveFromCloud, MoveToHome, type MoveStatus } from './HomeMove'
import { HomeSyncPanel, homeSyncState, type HomeSyncStatus } from './HomeSync'
import './settings.css'

type Provider = { id: string; name: string; category: string; capabilities: string[]; required_permissions: string[] }
type ProviderStatus = { connected?: boolean; label?: string; message?: string }

const OCTOPUS = 'org.lifnaenergy.octopus-energy'
const HOME_ASSISTANT = 'org.lifnaenergy.home-assistant'
const OPEN_METEO = 'org.lifnaenergy.weather.open-meteo'
const MET_OFFICE = 'org.lifnaenergy.weather.met-office'
const providerSlug = (id: string) => id === OCTOPUS ? 'octopus' : id.replaceAll('.', '-')

function StatusBadge({ status }: { status?: ProviderStatus }) {
  if (!status) return <Badge>Checking</Badge>
  if (status.connected) return <Badge tone="success">Connected</Badge>
  return <Badge tone={status.label === 'Needs attention' ? 'warning' : 'neutral'}>{status.label || 'Not connected'}</Badge>
}

/** Every integration on one line each, connected ones first. */
export function IntegrationList({ providers, statuses }: { providers: Provider[]; statuses: Record<string, ProviderStatus> }) {
  const rank = (id: string) => statuses[id]?.label === 'Needs attention' ? 0 : statuses[id]?.connected ? 1 : 2
  return <ul className="setting-rows">{[...providers].sort((a, b) => rank(a.id) - rank(b.id)).map(provider => <li key={provider.id}>
    <RouteLink className="setting-row" href={'/settings/integrations/' + providerSlug(provider.id)}>
      <span className="setting-text"><b>{provider.name}</b><small>{provider.category}{statuses[provider.id]?.label === 'Needs attention' && statuses[provider.id].message ? ` · ${statuses[provider.id].message}` : ''}</small></span>
      <StatusBadge status={statuses[provider.id]} />
      <span className="setting-chevron" aria-hidden="true" />
    </RouteLink></li>)}</ul>
}

export function AccountRow() {
  const [account, setAccount] = useState<{ email: string; home_assistant?: boolean } | null>(null)
  useEffect(() => { readData('/api/v1/auth/me').then(setAccount).catch(() => undefined) }, [])
  if (!account) return null
  const logOut = async () => { await fetch('/api/v1/auth/logout', { method: 'POST' }); window.dispatchEvent(new Event('session-expired')) }
  // Home Assistant signs its users in, so logging out there would only sign them straight back in.
  return <div className="setting-row"><span className="setting-text"><b>Signed in{account.home_assistant ? ' through Home Assistant' : ''}</b><small>{account.email}</small></span>
    {!account.home_assistant && <button className="secondary-button" onClick={logOut}>Log out</button>}</div>
}

/** The cloud panels, folded away unless this home is using one of them. */
export function CloudSection() {
  const [sync, setSync] = useState<HomeSyncStatus | null>(null)
  const [move, setMove] = useState<MoveStatus | null>(null)
  const [ready, setReady] = useState(false)
  useEffect(() => {
    let active = true
    void Promise.all([
      readData('/api/v1/home-sync').then(value => { if (active) setSync(value) }).catch(() => undefined),
      readData('/api/v1/home-sync/move').then(value => { if (active) setMove(value) }).catch(() => undefined),
    ]).then(() => { if (active) setReady(true) })
    return () => { active = false }
  }, [])
  if (!ready) return null
  if (sync?.role !== 'home') return <><HomeSyncPanel /><MoveToHome /></>
  const moved = move?.role === 'home' && move.state === 'done'
  const inUse = sync.connected || (move?.role === 'home' && (move.state === 'running' || move.state === 'failed'))
  const panels = <><MoveFromCloud /><HomeSyncPanel /></>
  if (inUse) return panels
  return <Disclosure title={moved ? 'Cloud account' : 'Move from the cloud'} hint={moved ? 'What was copied, and sending readings to a cloud account' : 'Only if you already use lifnaEnergy in the cloud'}>{panels}</Disclosure>
}

export function SettingsScreen() {
  const [paired, setPaired] = useState<boolean | null>(null)
  useEffect(() => { readData('/api/v1/home-sync').then(status => setPaired(status?.role === 'home' && !!status.view_cloud)).catch(() => setPaired(false)) }, [])
  if (paired === null) return <div className="app-state" role="status">Loading settings…</div>
  if (paired) return <main className="settings-page"><PageHeader title="Settings" subtitle="This Home Assistant app shows your cloud lifnaEnergy account and sends it your GivEnergy readings." />
    <HomeSyncPanel /><MoveFromCloud />
    <Card><h3>Everything else</h3><p>Providers, tariffs, your heat pump and household setup are managed in your cloud lifnaEnergy, and the changes show here automatically.</p></Card></main>
  return <FullSettings />
}

function describe(id: string, status?: ProviderStatus) {
  if (id === HOME_ASSISTANT && !status?.connected && status?.label !== 'Needs attention') return 'Pair with lifnaEnergy in Home Assistant to get readings that only your home network can see, such as GivEnergy.'
  if (id === OCTOPUS && !status?.connected) return 'Enter your Octopus account number and API key below, then save and test the connection.'
  return status?.message || 'Choose this provider to view setup requirements.'
}

function FullSettings() {
  const slug = useRoute().pathname.split('/')[3]
  const [providers, setProviders] = useState<Provider[]>([])
  const [statuses, setStatuses] = useState<Record<string, ProviderStatus>>({})
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [updated, setUpdated] = useState<Date | null>(null)
  const refresh = async () => {
    if (busy) return
    setBusy(true); setError('')
    try {
      const catalogue = readData('/api/v1/extensions')
      catalogue.then(setProviders).catch(() => undefined)
      const [, weather, octopus, loaded, homeSync, metOffice] = await Promise.all([
        catalogue, readData('/api/v1/weather'), readData('/api/v1/integrations/octopus/status'), readData('/api/v1/plugins').catch(() => ({ plugins: [] })),
        readData('/api/v1/home-sync').catch(() => null), readData('/api/v1/integrations/met-office').catch(() => null)])
      const plugins = Object.fromEntries((loaded.plugins as LoadedPlugin[]).map(item => { const state = pluginState(item); return [item.id, { connected: state.connected, label: state.label, message: state.message }] }))
      setStatuses({ ...plugins, [OPEN_METEO]: weather, [OCTOPUS]: octopus, ...(homeSync ? { [HOME_ASSISTANT]: homeSyncState(homeSync) } : {}), ...(metOffice ? { [MET_OFFICE]: metOffice } : {}) })
      setUpdated(new Date())
    } catch { setError('Connection checks failed. Saved configuration has not been changed. Retry when the server is available.') } finally { setBusy(false) }
  }
  useEffect(() => { void refresh() }, [])
  // Once the checks have run, an integration with no status is one nobody has set up.
  const known = (id: string): ProviderStatus | undefined => statuses[id] ?? (updated ? {} : undefined)
  const selected = providers.find(provider => providerSlug(provider.id) === slug)
  const failure = error && <Alert tone="danger" actions={<button className="secondary-button" onClick={refresh}>Retry</button>}>{error}</Alert>
  const actions = <>{updated && <small>Checked {updated.toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' })}</small>}<button className="secondary-button" disabled={busy} onClick={refresh}>{busy ? 'Checking…' : 'Check connections'}</button></>

  if (slug) {
    const status = selected && known(selected.id)
    return <main className="settings-page"><RouteLink className="back-link" href="/settings">← Settings</RouteLink>
      <PageHeader title={selected?.name ?? 'Integration'} subtitle={selected?.category} actions={actions} />
      {failure}
      {!selected ? !providers.length ? !error && <div className="app-state" role="status">Loading integration…</div> : <Card><EmptyState icon="plug" title="Integration not found" action={<RouteLink className="secondary-button" href="/settings">View available integrations</RouteLink>} /></Card>
        : <Card className="provider-card"><div className="provider-heading"><h3>Connection</h3><StatusBadge status={status} /></div>
          {!status?.label && <p>{describe(selected.id, status)}</p>}
          {selected.id === OCTOPUS ? <OctopusSettings /> : selected.id === HOME_ASSISTANT ? <HomeSyncPanel />
            : selected.id === MET_OFFICE ? <MetOfficeSettings onStatus={value => setStatuses(current => ({ ...current, [selected.id]: value }))} />
            : selected.id.includes('.weather.') ? <p>Weather uses the location saved during setup.</p> : <PluginSettings pluginId={selected.id} />}
          <details><summary>Technical details and permissions</summary><p>Capabilities: {selected.capabilities.join(', ')}.</p><p>Permissions: {selected.required_permissions.join(', ') || 'None'}.</p><p>Device control is not authorised by connecting a provider.</p></details>
        </Card>}
    </main>
  }
  return <main className="settings-page"><PageHeader title="Settings" subtitle="Connect your providers and check the data they supply." actions={actions} />
    {failure}
    <Card><h3>Integrations</h3>{providers.length ? <IntegrationList providers={providers} statuses={Object.fromEntries(providers.map(({ id }) => [id, known(id)]).filter(([, status]) => status))} /> : !error && <p role="status">Loading integrations…</p>}</Card>
    <Card><h3>Home and account</h3>
      <div className="setting-rows">
        <div className="setting-row"><span className="setting-text"><b>Household setup</b><small>Your location, weather sources and answers about your home</small></span><button className="secondary-button" onClick={() => navigate('/settings/setup')}>Edit</button></div>
        <AccountRow />
        <div className="setting-row"><span className="setting-text"><b>What lifnaEnergy can control</b><small>Heating and hot water are only monitored. The battery is only controlled if you turn on battery control on the Comfort page.</small></span></div>
      </div>
      <p className="chart-note">Your logins are stored encrypted on this server.</p></Card>
    <CloudSection />
  </main>
}
