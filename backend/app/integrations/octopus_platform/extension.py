"""Normalised provider contract for independent local device planners."""
from datetime import datetime, timezone
from ..base import ReadOnlyIntegration
from ..catalog import bundled_plugin_manifests
from ...extensions.contracts import DeviceReading, TariffInterval, EnergyEvent, HealthStatus
from .store import Store
from .policy import instant
from .service import status, configure, disconnect

class OctopusExtension(ReadOnlyIntegration):
    name = 'Octopus Energy'
    manifest = next(m for m in bundled_plugin_manifests() if m.id=='org.lifnaenergy.octopus-energy')

    def __init__(self, household):
        self.household=household
        self.store=Store(household)

    async def health(self):
        state=status(self.household);now=datetime.now(timezone.utc)
        updated=instant(state['last_success']) if state.get('last_success') else None
        fresh = updated is not None and (now-updated).total_seconds() < state['config'].get('sync_minutes',60)*120
        return HealthStatus('healthy' if state['state']=='ready' and fresh else 'degraded' if state['configured'] else 'not_configured',now,updated,int((now-updated).total_seconds()) if updated else None,None,state['message'])

    async def configure(self, configuration):
        configure(self.household,configuration)

    async def readings(self):
        # Historical interval energy, never instantaneous power or EV telemetry.
        from .discovery import selected_points
        points=selected_points(self.store.get('properties',default=[]),self.store.get('config',default={}))
        selected={p['mpan'] for p in points}
        return [DeviceReading(r['mpan'],'electricity_'+r['direction']+'_kwh',r['kwh'],instant(r['end']),'measured') for r in self.store.rows('reading') if r['mpan'] in selected]

    async def tariffs(self):
        from .discovery import selected_points
        from .policy import agreement_at, rate_at
        config=self.store.get('config',default={})
        points=selected_points(self.store.get('properties',default=[]),config)
        result=[]
        rates=self.store.rows('rate')
        for row in rates:
            if row['kind']!='standard' or not row.get('valid_to'): continue
            for point in points:
                if row.get('mpan') and row['mpan']!=point['mpan']: continue
                start,end=instant(row['valid_from']),instant(row['valid_to'])
                if agreement_at(point,start,end)!=row['tariff']: continue
                resolved=rate_at([r for r in rates if not r.get('mpan') or r['mpan']==point['mpan']],row['tariff'],'standard',start,end,config.get('payment_method'))
                if resolved is None: continue
                value=float(resolved)/100
                interval=TariffInterval(start,end,None if point['is_export'] else value,value if point['is_export'] else None)
                if interval not in result: result.append(interval)
        return result

    async def events(self):
        return [EnergyEvent(str(e['revision']),e['kind'],instant(e['starts_at']),None,'Observation plan invalidated; re-evaluate freshness and authorisation.') for e in self.store.rows('event')]

    async def forecasts(self): return []
    async def control(self, request): return 'blocked'
    async def uninstall(self): disconnect(self.household)
    async def validate(self): return [] if status(self.household)['configured'] else ['API key and account number required.']
    async def start(self):
        self.store.schedule('meter');self.store.schedule('dispatch')
    async def stop(self): pass
    async def upgrade_configuration(self, from_version, configuration): return configuration
