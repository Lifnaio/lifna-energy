import { useEffect, useState } from 'react'
import { RouteLink } from './routing'

type Job = { state: string; completed_batches: number; total_batches: number; requested_start?: string; imported_start?: string | null }
const ACTIVE = ['running', 'retrying', 'paused']
const LABEL: Record<string, string> = { running: 'Importing Octopus history', retrying: 'Importing Octopus history · retrying a batch', paused: 'Octopus history import paused' }
const date = (value?: string | null) => value ? new Date(value).toLocaleDateString('en-GB', { timeZone: 'Europe/London', day: 'numeric', month: 'short', year: 'numeric' }) : null

/** App-wide progress for a running history import. Hidden when nothing is importing. */
export function ImportBanner({ interval = 15000 }: { interval?: number }) {
  const [job, setJob] = useState<Job | null>(null)
  useEffect(() => {
    let active = true, timer: ReturnType<typeof setTimeout> | undefined
    const poll = async () => {
      let next = interval * 4
      try {
        const response = await fetch('/api/v1/integrations/octopus/history')
        if (response.ok) {
          const value: Job = await response.json()
          if (active) setJob(value)
          // Poll quickly only while an import is running.
          if (value.state === 'running' || value.state === 'retrying') next = interval
        }
      } catch { /* keep the last known state */ }
      if (active) timer = setTimeout(poll, next)
    }
    void poll()
    return () => { active = false; clearTimeout(timer) }
  }, [interval])
  if (!job || !ACTIVE.includes(job.state) || !job.total_batches) return null
  const percent = Math.round(job.completed_batches / job.total_batches * 100)
  const reached = date(job.imported_start)
  return <RouteLink href="/settings/integrations/octopus" className={`import-banner ${job.state}`} aria-label={`${LABEL[job.state]}: ${percent}% complete. Open Octopus settings.`}>
    <span className="import-banner-text"><b>{LABEL[job.state]}</b><small>{job.completed_batches} of {job.total_batches} weeks{reached ? ` · back to ${reached}` : ''}{job.requested_start ? ` · target ${date(job.requested_start)}` : ''}</small></span>
    <span className="import-banner-bar" aria-hidden="true"><i style={{ width: `${percent}%` }} /></span>
    <span className="import-banner-percent">{percent}%</span>
  </RouteLink>
}
