import unittest
from unittest.mock import Mock
from app.integrations.octopus_platform.ev import summary
from app.integrations.octopus_platform.policy import instant
class EvTests(unittest.TestCase):
    def setUp(self):
        self.values={'config':{'device_id':'fixture'},'devices':[{'id':'fixture','name':'Test charger','type':'ELECTRIC_VEHICLES'}],'dispatch':{'device_id':'fixture','updated_at':'2026-10-15T12:00Z','state':'available','slots':[{'start':'2026-10-15T23:00Z','end':'2026-10-16T01:00Z','planned_kwh':'14','quality':'planned'}]}}
        self.store=Mock();self.store.get.side_effect=lambda k,default=None:self.values.get(k,default)
    def test_plans_never_become_costs_or_sessions(self):
        period={'from':'2026-10-01','to':'2026-10-15'}
        result=summary(self.store,period,period,instant('2026-10-15T12:01Z'),True)
        self.assertEqual(result['next_charge']['planned_kwh'],'14')
        self.assertIsNone(result['current']['kwh']);self.assertIsNone(result['monthly']['cost_gbp'])
        self.assertEqual(result['sessions'],[]);self.assertEqual(result['current']['from'],period['from'])
    def test_stale_changed_device_and_disconnected_hide_plan(self):
        for now,connected in [('2026-10-15T12:11Z',True),('2026-10-15T12:01Z',False)]:
            self.assertIsNone(summary(self.store,{}, {},instant(now),connected)['next_charge'])
        self.values['config']['device_id']='other'
        self.assertEqual(summary(self.store,{}, {},instant('2026-10-15T12:01Z'),True)['slots'],[])
