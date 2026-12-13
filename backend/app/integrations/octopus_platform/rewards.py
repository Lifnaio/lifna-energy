"""No guessed campaign slug or automatic enrolment. Independent capability."""
def summary():
    return {'state':'unsupported','pending_gbp':None,'confirmed_gbp':None,'events':[],
            'message':'Campaign discovery and event-linked awards are not verified for this account. Manage events and rewards in Octopus. No automatic enrolment.',
            'manage_url':'https://octopus.energy/dashboard/'}
