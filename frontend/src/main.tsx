import '@fontsource-variable/inter/index.css'
import '@lifnaio/ui/css/lifna-ui.css'
import './theme.css'
import './shell.css'
import './styles.css'
import './brand.css'
import './mockup.css'
import './routing.css'
import './costs-mockup.css'
import { StrictMode, useEffect, useState, type FormEvent } from 'react'
import { createRoot } from 'react-dom/client'
import { installFetchBase } from './base'
import { navigate, readData, RouteLink, routePage, safeDestination, useRoute } from './routing'
import { followHomeAssistant } from './theme'
import { TopNav } from './Nav'
import { Alert, Card, EmptyState, Icon, PageHeader } from './ui'
import { OctopusCosts, OctopusHome } from './Octopus'
import { EnergyNow } from './SolarBattery'
import { EvCharging } from './EvCharging'
import { UsageScreen } from './Usage'
import { ImportBanner } from './ImportBanner'
import { EnergyForecast } from './EnergyForecast'
import { CloudPairSetup } from './HomeSync'
import { HeatPumpPanel } from './Heating'
import { ComfortSummary } from './ComfortSummary'
import { ComfortPlanner } from './Plan'
import { Disclosure } from './Disclosure'
import { Assistant } from './Assistant'
import { HouseholdQuestions, saveHouseholdAnswers, useHouseholdAnswers } from './HouseholdQuestions'
import { SettingsScreen } from './Settings'
import './lifna.css'

function WeatherCard({ weather }: { weather: any }) {
  if (!weather?.connected || typeof weather.temperature_c !== 'number') return null
  const tomorrow = typeof weather.tomorrow_low_c === 'number' && typeof weather.tomorrow_high_c === 'number'
  return <Card className="weather-overview"><span className="section-label"><Icon name="weather" />Weather</span><strong>{weather.temperature_c.toFixed(1)}°C now</strong><p>{tomorrow ? `Tomorrow ${weather.tomorrow_low_c.toFixed(0)}–${weather.tomorrow_high_c.toFixed(0)}°C` : 'Tomorrow’s range is not available yet.'}</p></Card>
}
/** One short list of what still needs connecting, instead of a card per missing provider. */
function SetupGaps({ live }: { live: any }) {
  const gaps: [string, string][] = []
  if (!live?.weather?.connected) gaps.push(['Set your location for the weather forecast', '/settings/integrations'])
  if (!live?.tariff?.connected && !live?.tariff?.tariff_code) gaps.push(['Connect Octopus for prices and costs', '/settings/integrations/octopus'])
  if (!gaps.length) return null
  return <Card className="setup-gaps"><span className="section-label"><Icon name="tools" />Finish setup for better suggestions</span><div className="home-setup-links">{gaps.map(([text, href]) => <RouteLink key={href} href={href}>{text} →</RouteLink>)}</div></Card>
}
/** Home is the only page that needs the dashboard and today's readings, so only it waits for them. */
function HomeScreen() {
  const [data, setData] = useState<{ home?: { octopus?: any } } | null>(null)
  const [live, setLive] = useState<any>(null)
  const [failed, setFailed] = useState(false)
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    let active = true
    setFailed(false)
    const failure = () => { if (active) setFailed(true) }
    readData('/api/v1/dashboard').then(value => { if (active) setData(value) }).catch(failure)
    readData('/api/v1/today').then(value => { if (active) setLive(value) }).catch(failure)
    return () => { active = false }
  }, [attempt])
  const hour = new Date().getHours()
  return <main className="live-home"><PageHeader title={hour < 12 ? 'Good morning' : hour < 18 ? 'Good afternoon' : 'Good evening'} />
    {failed && <Alert title="Some readings could not be loaded" actions={<button className="secondary-button" onClick={() => setAttempt(value => value + 1)}>Retry</button>}>Check your connection. Anything shown below is still correct.</Alert>}
    <ComfortSummary/>
    <EnergyNow historical={data?.home?.octopus}/>
    {live && <><WeatherCard weather={live.weather}/><SetupGaps live={live}/></>}
    <div className="home-detail"><Disclosure title="More from Octopus" hint="Tariff rates, EV charging plan and usage patterns"><OctopusHome/></Disclosure></div>
  </main>
}

function HeatingScreen() {
  const notConnected = <Card><EmptyState icon="heating" title="Connect your heat pump" action={<RouteLink className="primary-button" href="/settings/integrations">Connect heat pump</RouteLink>}>Link your Vaillant heat pump to see room temperatures, hot water and how efficiently it’s running.</EmptyState></Card>
  return <main className="live-heating"><PageHeader title="Comfort at home"/><ComfortPlanner/><HeatPumpPanel fallback={notConnected}/><EnergyForecast only="heating"/></main>
}

function AuthGate({onAuthenticated}:{onAuthenticated:()=>void}) {
 const [mode,setMode]=useState<'login'|'register'>('login');const [email,setEmail]=useState('');const [password,setPassword]=useState('');const [error,setError]=useState('');const [busy,setBusy]=useState(false)
 const submit=async(event:FormEvent)=>{event.preventDefault();if(busy)return;setBusy(true);setError('');try{const response=await fetch('/api/v1/auth/'+mode,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({email,password})});const result=await response.json();if(!response.ok){setError(typeof result.detail==='string'?result.detail:'Check your email and password.');return}setPassword('');onAuthenticated()}catch{setError('The server could not be reached. Your entries are retained; please try again.')}finally{setBusy(false)}}
 return <main className="auth-shell"><div className="auth-brand"><img src="ui/brand/lifnaEnergy-logo.svg?v=lifna-ui" alt="lifnaEnergy"/><p>A comfortable home. Smarter energy.</p></div><Card className="account-panel"><h2>{mode==='login'?'Welcome back':'Create your local account'}</h2><p>Sign in to continue to your requested page.</p><div className="account-tabs"><button onClick={()=>setMode('login')} aria-pressed={mode==='login'}>Log in</button><button onClick={()=>setMode('register')} aria-pressed={mode==='register'}>Create account</button></div><form onSubmit={submit}><label>Email<input type="email" autoComplete="email" value={email} onChange={event=>setEmail(event.target.value)} required/></label><label>Password<input type="password" autoComplete={mode==='login'?'current-password':'new-password'} value={password} onChange={event=>setPassword(event.target.value)} minLength={12} required aria-describedby={error?'auth-error':undefined}/></label>{error&&<p id="auth-error" role="alert">{error}</p>}<button className="primary-button" disabled={busy}>{busy?'Signing in…':mode==='login'?'Log in':'Create account'}</button></form></Card></main>
}

function FirstRun({ editing, onComplete }: { editing: boolean; onComplete: (paired: boolean) => void }) { const [mode, setMode] = useState<'checking' | 'pair' | 'local'>(editing ? 'local' : 'checking'); useEffect(() => { if (editing) return; fetch('/api/v1/home-sync').then(response => response.ok ? response.json() : null).then(status => setMode(status?.role === 'home' ? 'pair' : 'local')).catch(() => setMode('local')) }, [editing]); if (mode === 'checking') return <div className="app-state" role="status">Loading setup…</div>; if (mode === 'pair') return <CloudPairSetup onComplete={() => onComplete(true)} onLocal={() => setMode('local')} />; return <Onboarding onComplete={() => onComplete(false)} /> }
function Onboarding({ onComplete }: { onComplete: () => void }) { const [plugins, setPlugins] = useState<any[]>([]); const [weather, setWeather] = useState<string[]>(['org.lifnaenergy.weather.open-meteo']); const [energy, setEnergy] = useState(''); const [postcode, setPostcode] = useState(''); const [locations, setLocations] = useState<any[]>([]); const [location, setLocation] = useState<any>(null); const [accountNumber, setAccountNumber] = useState(''); const [apiKey, setApiKey] = useState(''); const [setupError, setSetupError] = useState(''); const [saving, setSaving] = useState(false); const [answers, setAnswers] = useHouseholdAnswers(); const [answersTouched, setAnswersTouched] = useState(false); const [answersSkipped, setAnswersSkipped] = useState(false); const octopusSelected = energy === 'org.lifnaenergy.octopus-energy'; useEffect(() => { fetch('/api/v1/extensions').then(response => response.json()).then(setPlugins).catch(() => setPlugins([])) }, []); const byCategory = (category: string) => plugins.filter(plugin => plugin.category === category); const toggleWeather = (id: string) => setWeather(values => values.includes(id) ? values.filter(value => value !== id) : [...values, id]); const lookup = async () => { setSetupError(''); const response = await fetch(`/api/v1/weather/location?query=${encodeURIComponent(postcode)}`); const result = await response.json(); setLocations(result.results ?? []); setLocation(null) }; const finish = async () => { setSaving(true); setSetupError(''); if (octopusSelected) { const credentials = await fetch('/api/v1/integrations/octopus/credentials', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ account_number: accountNumber, api_key: apiKey }) }); const result = await credentials.json(); if (!credentials.ok || !result.connected) { setSetupError(result.detail || result.message || 'We could not verify the Octopus connection. Check the details and try again.'); setSaving(false); return } setAccountNumber(''); setApiKey('') } if (answersTouched && !answersSkipped && !(await saveHouseholdAnswers(answers).catch(() => false))) { setSetupError('We could not save your answers about your home. Check them, or skip that step, and try again.'); setSaving(false); return } const response = await fetch('/api/v1/onboarding', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ weather_plugin_ids: weather, energy_plugin_id: energy || null, location }) }); if (response.ok) onComplete(); else { setSetupError('We could not save your setup. Please try again.'); setSaving(false) } }; const options = (items: any[], value: string, choose: (id: string) => void) => <div className="plugin-options">{items.map(plugin => <button type="button" className={`plugin-option ${value === plugin.id ? 'selected' : ''}`} key={plugin.id} onClick={() => { choose(plugin.id); setSetupError('') }}><span className="plugin-tag">{plugin.category}</span><b>{plugin.name}</b><small>{plugin.capabilities.join(', ')} · {plugin.execution_location.replace('_', ' ')}</small></button>)}</div>; return <main className="onboarding"><div className="auth-brand"><img src="ui/brand/lifnaEnergy-logo.svg?v=lifna-ui" alt="lifnaEnergy" /><p>Let’s set up your home</p></div><Card><span className="section-label">Step 1 of 3</span><h2>Weather</h2><p>Select one or more sources for fallback and comparison, then enter your postcode. It is sent only to the selected weather provider to resolve a location; you confirm the result before it is saved.</p><div className="plugin-options">{byCategory('Weather').map(plugin => <button type="button" className={`plugin-option ${weather.includes(plugin.id) ? 'selected' : ''}`} key={plugin.id} onClick={() => toggleWeather(plugin.id)} aria-pressed={weather.includes(plugin.id)}><span className="plugin-tag">{plugin.category}</span><b>{plugin.name}</b><small>{weather.includes(plugin.id) ? 'Selected · ' : ''}{plugin.capabilities.join(', ')} · {plugin.execution_location.replace('_', ' ')}</small></button>)}</div><div className="postcode-row"><label>Postcode or town<input value={postcode} onChange={event => setPostcode(event.target.value)} placeholder="e.g. SW1A 1AA" /></label><button className="primary-button" type="button" onClick={lookup} disabled={!postcode.trim() || weather.length === 0}>Find location</button></div>{locations.length > 0 && <div className="location-options">{locations.map((item, index) => <button type="button" key={`${item.name}-${index}`} className={location === item ? 'selected' : ''} onClick={() => setLocation(item)}>{item.name}{item.admin1 ? `, ${item.admin1}` : ''} · {item.timezone}</button>)}</div>}{location && <p className="location-confirmed">Using {location.name}{location.admin1 ? `, ${location.admin1}` : ''}. Weather data will refresh automatically.</p>}</Card><Card><span className="section-label">Step 2 of 3</span><h2>Energy provider</h2><p>Choose one now, or skip it and connect later. Connecting a plugin never authorises device control.</p>{options(byCategory('Energy supplier'), energy, setEnergy)}{octopusSelected && <div className="setup-credentials"><p>Enter your Octopus details to finish setup. They are encrypted locally and never shown again.</p><label>Octopus account number<input value={accountNumber} onChange={event => setAccountNumber(event.target.value)} autoComplete="off" required /></label><label>Octopus API key<input type="password" value={apiKey} onChange={event => setApiKey(event.target.value)} autoComplete="new-password" required /></label></div>}<button className="text-button" onClick={() => { setEnergy(''); setSetupError('') }}>Skip for now</button></Card><HouseholdQuestions step="Step 3 of 3" answers={answers} onChange={value => { setAnswers(value); setAnswersTouched(true); setSetupError('') }} skipped={answersSkipped} onSkip={value => { setAnswersSkipped(value); setSetupError('') }} />{setupError && <p className="form-error" role="alert">{setupError}</p>}<button className="primary-button onboarding-next" onClick={finish} disabled={saving || !location || weather.length === 0 || (octopusSelected && (!accountNumber.trim() || !apiKey.trim()))}>{saving ? 'Saving and testing setup…' : 'Continue to dashboard'}</button></main> }
function App() {
 const route=useRoute(); const page=routePage(route.pathname)
 const [auth,setAuth]=useState<'checking'|'signed-in'|'signed-out'>('checking')
 const [setup,setSetup]=useState<'checking'|'required'|'complete'>('checking')
 const [error,setError]=useState('');const [attempt,setAttempt]=useState(0)
 useEffect(()=>{const expired=()=>{setAuth('signed-out');setSetup('checking')};window.addEventListener('session-expired',expired);readData('/api/v1/auth/me').then(()=>setAuth('signed-in')).catch(()=>setAuth('signed-out'));return()=>window.removeEventListener('session-expired',expired)},[])
 useEffect(()=>{if(auth!=='signed-in')return;let active=true;setError('');readData('/api/v1/onboarding').then(result=>{if(active)setSetup(result.complete?'complete':'required')}).catch(()=>{if(active)setError('Could not load saved setup. Please retry.')});return()=>{active=false}},[auth,attempt])
 useEffect(()=>{if(route.pathname==='/')navigate('/home'+route.search,true);else if(auth==='signed-in'&&['/login','/register'].includes(route.pathname))navigate(safeDestination(route.searchParams.get('returnTo')),true)},[route.pathname,auth])
 if(auth==='checking'||(auth==='signed-in'&&setup==='checking'&&!error))return <div className="app-state" role="status">Loading your session and saved setup…</div>
 if(auth==='signed-out')return <AuthGate onAuthenticated={()=>{setSetup('checking');setAuth('signed-in');if(['/login','/register'].includes(route.pathname))navigate(safeDestination(route.searchParams.get('returnTo')),true)}}/>
 if(setup==='required'||route.pathname==='/settings/setup')return <FirstRun editing={route.pathname==='/settings/setup'} onComplete={(paired)=>{setSetup('complete');setAttempt(value=>value+1);if(paired||route.pathname==='/settings/setup')navigate('/settings')}}/>
 if(error)return <main className="app-state"><Alert tone="danger" title="Could not load lifnaEnergy" actions={<button className="secondary-button" onClick={()=>setAttempt(value=>value+1)}>Retry</button>}>{error}</Alert></main>
 return <div className="app-shell"><header className="app-header"><div className="brand-lockup"><img src="ui/brand/lifnaEnergy-logo.svg?v=lifna-ui" alt="lifnaEnergy"/><p>A comfortable home. Smarter energy.</p></div><TopNav page={page}/></header>
 <ImportBanner/>
 {page==='Not Found'?<main><Card><EmptyState icon="info" title="Page not found" action={<RouteLink className="secondary-button" href="/home">Go to Home</RouteLink>}>This address does not match a lifnaEnergy page.</EmptyState></Card></main>:page==='Admin'?<SettingsScreen/>:page==='Home'?<HomeScreen/>:page==='Usage'?<UsageScreen/>:page==='Costs'?<OctopusCosts/>:page==='EV Charging'?<EvCharging/>:<HeatingScreen/>}<Assistant/></div>
}

installFetchBase()
followHomeAssistant()
createRoot(document.getElementById('root')!).render(<StrictMode><App /></StrictMode>)
