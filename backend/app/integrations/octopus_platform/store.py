import json
import time
import uuid
from sqlalchemy import select, update, delete, exists
from sqlalchemy.orm import aliased
from ...db import SessionLocal, ProviderRecord, ProviderJob

class Store:
    def __init__(self, household, sessions=SessionLocal):
        self.household, self.sessions = household, sessions

    def get(self, kind, key='current', default=None):
        with self.sessions() as db:
            row = db.get(ProviderRecord, (self.household, kind, key))
            return json.loads(row.value) if row else default

    def rows(self, kind):
        with self.sessions() as db:
            return [json.loads(row.value) for row in db.scalars(select(ProviderRecord).where(ProviderRecord.household_id==self.household, ProviderRecord.kind==kind))]

    def put(self, kind, value, key='current'):
        self.put_many(kind, [(key, value)])

    def put_many(self, kind, values):
        with self.sessions() as db:
            for key, value in values:
                row = db.get(ProviderRecord, (self.household, kind, key))
                payload = json.dumps(value, default=str)
                if row: row.value = payload
                else: db.add(ProviderRecord(household_id=self.household, kind=kind, key=key, value=payload))
            db.commit()

    def schedule(self, kind='meter', immediate=False):
        health=self.get('health',default={})
        if immediate and health.get('last_success'):
            from .policy import instant
            if time.time()-instant(health['last_success']).timestamp()<60:
                return
        with self.sessions() as db:
            row = db.get(ProviderJob,(self.household,kind))
            if row is None:
                db.add(ProviderJob(household_id=self.household,kind=kind,due=0,lease_until=0,owner='',failures=0))
            elif immediate and row.lease_until <= time.time() and not row.failures:
                # Manual refresh cannot bypass rate/backoff restrictions.
                row.due = max(int(time.time()), row.due - 3600) if kind=='meter' else row.due
            db.commit()

    def claim(self, kind, now=None):
        now = int(time.time() if now is None else now)
        owner = uuid.uuid4().hex
        with self.sessions() as db:
            other = aliased(ProviderJob)
            occupied = exists(select(other.household_id).where(other.household_id==self.household,other.lease_until>now))
            result = db.execute(update(ProviderJob).where(ProviderJob.household_id==self.household,ProviderJob.kind==kind,ProviderJob.due<=now,ProviderJob.lease_until<=now,~occupied).values(owner=owner,lease_until=now+120))
            db.commit()
            return owner if result.rowcount else None

    def heartbeat(self, kind, owner):
        with self.sessions() as db:
            result=db.execute(update(ProviderJob).where(ProviderJob.household_id==self.household,ProviderJob.kind==kind,ProviderJob.owner==owner).values(lease_until=int(time.time())+120))
            db.commit()
            if not result.rowcount: raise RuntimeError('Job lease lost')

    def finish(self, kind, owner, delay, failed=False):
        with self.sessions() as db:
            row=db.get(ProviderJob,(self.household,kind))
            if row and row.owner==owner:
                row.due=int(time.time())+delay
                row.failures=row.failures+1 if failed else 0
                row.lease_until=0
                row.owner=''
                db.commit()

    def jobs(self):
        with self.sessions() as db:
            return [{'kind':row.kind,'next_attempt':row.due,'running':row.lease_until>time.time(),'failures':row.failures} for row in db.scalars(select(ProviderJob).where(ProviderJob.household_id==self.household))]

    def clear(self):
        with self.sessions() as db:
            db.execute(delete(ProviderRecord).where(ProviderRecord.household_id==self.household))
            db.execute(delete(ProviderJob).where(ProviderJob.household_id==self.household,ProviderJob.kind!='configuration'))
            db.commit()
