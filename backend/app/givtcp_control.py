"""Write battery commands to GivTCP on the home network, then read them back.

Runs only in the Home Assistant add-on (or a self-hosted install on the same
network as GivTCP). Uses GivTCP's REST service, the same address the GivEnergy
plugin reads ``/getCache`` from, and its optional REST API key.

GivTCP REST calls used (POST, JSON body):

* ``/enableChargeSchedule`` ``{"state": "enable"}``
* ``/setChargeSlot1`` ``{"start": "23:30", "finish": "05:30", "chargeToPercent": "100"}``
* ``/enableChargeTarget`` ``{"state": "enable"}`` and ``/setChargeTarget`` ``{"chargeToPercent": "100"}``
* ``/forceExport`` ``{"duration": "60"}``

Before the first write the current charge settings are saved as a snapshot and
sent to the cloud, so the household can restore them with one tap. Values are
checked again here, whatever the cloud sent: times on the half-hour, charge
4–100%, export at most six hours.
"""
from __future__ import annotations

import json
import re
import time
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from lifna_energy.plugins.givenergy import check_local_url

TIMEOUT = 15
HHMM = re.compile(r"^([01]\d|2[0-3]):[03]0$")


class CommandError(Exception):
    pass


def http_post(url: str, payload: dict, api_key: str | None) -> Any:
    headers = {"Content-Type": "application/json", "Accept": "application/json", "User-Agent": "lifnaEnergy"}
    if api_key:
        headers["X-API-Key"] = api_key
    request = Request(url, data=json.dumps(payload).encode(), method="POST", headers=headers)
    try:
        with urlopen(request, timeout=TIMEOUT) as response:  # noqa: S310 -- checked local URL
            body = response.read()
    except HTTPError as error:
        if error.code in (401, 403):
            raise CommandError("GivTCP refused the command. If GivTCP has a REST API key, enter it in the GivEnergy settings.") from None
        raise CommandError(f"GivTCP answered HTTP {error.code}.") from None
    except (URLError, OSError) as error:
        raise CommandError(f"Could not reach GivTCP: {getattr(error, 'reason', error)}.") from None
    try:
        return json.loads(body or b"{}")
    except ValueError:
        return {"result": body.decode(errors="replace")[:200]}


def http_get(url: str, api_key: str | None) -> Any:
    request = Request(url, headers={"Accept": "application/json", "User-Agent": "lifnaEnergy"})
    try:
        with urlopen(request, timeout=TIMEOUT) as response:  # noqa: S310 -- checked local URL
            return json.load(response)
    except (HTTPError, URLError, OSError, ValueError) as error:
        raise CommandError(f"Could not read GivTCP settings back: {getattr(error, 'reason', error)}.") from None


def _find(cache: Any, *names: str) -> Any:
    """First value for any of these keys anywhere in GivTCP's nested cache, case-insensitively."""
    wanted = {n.lower() for n in names}
    stack = [cache]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            for key, value in item.items():
                if str(key).lower() in wanted and not isinstance(value, (dict, list)):
                    return value
                if isinstance(value, (dict, list)):
                    stack.append(value)
        elif isinstance(item, list):
            stack.extend(item)
    return None


def _hm(value: Any) -> str | None:
    """'23:30:00', '2330' or '1900-01-01 23:30:00' as '23:30'."""
    text = str(value or "")
    match = re.search(r"(\d{1,2}):?(\d{2})(?::\d{2})?$", text.strip())
    if not match:
        return None
    return f"{int(match.group(1)):02d}:{match.group(2)}"


def _int(value: Any) -> int | None:
    try:
        return int(round(float(value)))
    except (TypeError, ValueError):
        return None


def current_settings(cache: Any) -> dict:
    """The charge settings lifnaEnergy may change, as GivTCP reports them."""
    return {
        "start": _hm(_find(cache, "Charge_start_time_slot_1")),
        "finish": _hm(_find(cache, "Charge_end_time_slot_1")),
        "target_pct": _int(_find(cache, "Target_SOC", "Charge_Target_SOC_1", "Charge_Target_SOC")),
        "schedule_enabled": str(_find(cache, "Enable_Charge_Schedule") or "").lower() in ("enable", "enabled", "true", "1", "on"),
        "reserve_pct": _int(_find(cache, "Battery_Power_Reserve", "Battery_Reserve")),
        "mode": _find(cache, "Mode"),
    }


class GivTcpController:
    def __init__(self, base_url: str, api_key: str | None = None, post: Callable = http_post, get: Callable = http_get,
                 settle_seconds: float = 3.0):
        self.base = check_local_url(base_url)
        self.api_key = api_key or None
        self._post, self._get, self.settle = post, get, settle_seconds

    def call(self, command: str, payload: dict) -> Any:
        result = self._post(f"{self.base}/{command}", payload, self.api_key)
        text = json.dumps(result).lower() if result is not None else ""
        if ("not sent" in text or "fail" in text or "error" in text) and "success" not in text:
            raise CommandError(f"GivTCP did not accept {command}: {str(result)[:200]}")
        return result

    def read(self) -> dict:
        return current_settings(self._get(f"{self.base}/getCache", self.api_key))

    def _confirm(self, expect: dict) -> tuple[str, dict]:
        if self.settle:
            time.sleep(self.settle)
        now = self.read()
        known = {k: v for k, v in expect.items() if now.get(k) is not None}
        if not known:
            return "not_confirmed", now
        return ("acknowledged" if all(now[k] == v for k, v in known.items()) else "failed"), now

    def set_charge_slot(self, start: str, finish: str, target_pct: int) -> tuple[str, dict]:
        if not (HHMM.match(start) and HHMM.match(finish)) or not 4 <= int(target_pct) <= 100:
            raise CommandError("Refused a charge slot outside the allowed range.")
        target = str(int(target_pct))
        self.call("enableChargeSchedule", {"state": "enable"})
        self.call("setChargeSlot1", {"start": start, "finish": finish, "chargeToPercent": target})
        self.call("enableChargeTarget", {"state": "enable"})
        self.call("setChargeTarget", {"chargeToPercent": target})
        return self._confirm({"start": start, "finish": finish, "target_pct": int(target_pct)})

    def force_export(self, minutes: int) -> tuple[str, dict]:
        if not 1 <= int(minutes) <= 360:
            raise CommandError("Refused an export longer than six hours.")
        self.call("forceExport", {"duration": str(int(minutes))})
        return "acknowledged", {}

    def restore(self, settings: dict) -> tuple[str, dict]:
        if settings.get("start") and settings.get("finish"):
            target = settings.get("target_pct") or 100
            self.call("setChargeSlot1", {"start": settings["start"], "finish": settings["finish"], "chargeToPercent": str(target)})
            self.call("setChargeTarget", {"chargeToPercent": str(target)})
        self.call("enableChargeSchedule", {"state": "enable" if settings.get("schedule_enabled") else "disable"})
        expect = {k: settings[k] for k in ("start", "finish", "target_pct") if settings.get(k) is not None}
        return self._confirm(expect) if expect else ("not_confirmed", {})


def execute(controller: GivTcpController, command: dict, snapshot_saved: bool) -> dict:
    """Run one command from the cloud. Returns {state, detail, readback, snapshot}."""
    action, params = command.get("action"), command.get("params") or {}
    snapshot = None
    try:
        if not snapshot_saved and action != "restore_snapshot":
            snapshot = controller.read()
        if action == "set_charge_slot":
            expect = params.get("expect_current")
            if expect:
                now = controller.read() if snapshot is None else snapshot
                changed = [k for k in ("start", "finish", "target_pct") if now.get(k) is not None and now[k] != expect.get(k)]
                if changed:
                    return {"state": "manual_change", "readback": now, "snapshot": snapshot,
                            "detail": "Charge settings differ from what lifnaEnergy last set (" + ", ".join(changed) + "); left unchanged."}
            state, readback = controller.set_charge_slot(params["start"], params["finish"], int(params["target_pct"]))
        elif action == "force_export":
            state, readback = controller.force_export(int(params["minutes"]))
        elif action == "restore_snapshot":
            state, readback = controller.restore(params.get("settings") or {})
        else:
            return {"state": "failed", "detail": f"Unknown command {action}.", "readback": None, "snapshot": snapshot}
    except (CommandError, KeyError, TypeError, ValueError) as error:
        return {"state": "failed", "detail": str(error), "readback": None, "snapshot": snapshot}
    detail = {"acknowledged": "Read back from the inverter.", "not_confirmed": "Sent; GivTCP did not report the settings back.",
              "failed": "Sent, but the inverter reports different settings."}.get(state)
    return {"state": state, "detail": detail, "readback": readback, "snapshot": snapshot}
