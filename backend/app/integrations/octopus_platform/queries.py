"""Minimal documents reviewed against the official schema on 2026-10-15."""
TOKEN = '''mutation LifnaToken($input: ObtainJSONWebTokenInput!) {
  obtainKrakenToken(input: $input) { token refreshToken refreshExpiresIn }
}'''
DEVICES = '''query LifnaDevices($account: String!) {
  devices(accountNumber: $account) { id name deviceType }
}'''
DISPATCHES = '''query LifnaDispatches($device: String!) {
  flexPlannedDispatches(deviceId: $device) { start end energyAddedKwh type }
}'''
# Past smart-charge slots Octopus actually ran. Best effort: an account without
# Intelligent Octopus returns an error or null, which is never treated as "no charging".
COMPLETED_DISPATCHES = '''query LifnaCompletedDispatches($account: String!) {
  completedDispatches(accountNumber: $account) { start end delta }
}'''
# Octoplus events the account has joined: Saving Sessions and Power Downs (TURN_DOWN) and
# Happy Hours (TURN_UP, WEEKEND_HAPPY_HOUR). Best effort: accounts not in Octoplus return an error.
SAVING_SESSIONS = '''query LifnaSavingSessions($account: String!) {
  savingSessions {
    account(accountNumber: $account) {
      hasJoinedCampaign
      joinedEvents { eventId startAt endAt eventType }
    }
  }
}'''
