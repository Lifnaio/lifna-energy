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
