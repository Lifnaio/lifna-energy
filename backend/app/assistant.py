"""Optional energy assistant: answers questions about the household's own data with Claude.

The assistant is read-only by construction. Its only tools are the read functions
behind the app's own pages (costs, usage, comfort, the practice plan, battery and
heat pump readings). No tool can change a setting, send a device command, switch
battery control on or off, or touch the safety gate. Adding a tool that writes is
a deliberate code change, and `tests/test_assistant.py` fails if one appears.

It is off unless the operator sets ASSISTANT_ENABLED=true and gives an Anthropic
API key. Questions and the data the tools return are sent to the Anthropic API.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable

log = logging.getLogger(__name__)

MAX_TOOL_ROUNDS = 8
MAX_TOOL_RESULT_CHARS = 24_000
MAX_HISTORY_TURNS = 20
MAX_TURN_CHARS = 6000  # an earlier turn longer than this is trimmed, keeping its start and end
ANSWER_BUDGET_S = 240.0  # stop looking things up after this long and answer with what is known

# Stable across requests so the prompt cache holds; the time of the question goes in the user turn.
SYSTEM_PROMPT = """You are the energy assistant inside lifnaEnergy, a home-energy app for one household in the UK.
You help the household understand their electricity use and costs, their tariff, their heat pump and comfort, their solar and battery, and the plan lifnaEnergy has made, and you suggest practical ways to save money without losing comfort.

How to work:
- Use the tools to look up the household's real figures before answering a question about them. Never invent readings, prices or costs. If a tool says a source is not connected or the data is stale, say so plainly.
- Prices are in pence per kWh and costs in pounds unless a tool says otherwise. Times from tools are UTC unless labelled; tell the household times in UK local time.
- Net cost is import charges plus standing charges minus export income. Keep estimates labelled as estimates.
- Keep answers short and conversational: a direct answer first, then the one or two figures that support it. Use a short list only when comparing options.

Learning the household's needs:
- Before suggesting heating, hot water or cooling changes, call get_household_profile. It holds what has been learned from the thermostats, room sensors, cylinder and heat pump, the building model, and the household's own notes. Combine it with get_forecast for the days ahead and get_costs for prices.
- Base suggestions on the patterns it shows: when each room is used and kept warm, which rooms run cold or overheat, when hot water is actually used and how much, how fast the home cools, and when cooling has been needed. Say how confident the learning is (days of data, confidence) and when a pattern is too thin to rely on.
- Notes can lead to plan suggestions. When a note describes one of these, suggest the matching adjustment: thermostats left at a high setpoint as open valves (set_thermostats_held_open), a log burner or other heat source and when it's lit (set_secondary_heat; ask for the usual times if they didn't say), a room that runs cold and must be comfortable (set_priority_room, using the room's name from get_household_profile). Every change you suggest waits for the household's approval: tell them it's waiting and that they can Approve or Dismiss it at the top of this panel or on the Comfort page. Never say a suggestion is in use until get_household_profile shows it approved. If an earlier note implies a suggestion that isn't recorded, suggest it. Withdraw your own suggestion if it turns out wrong; only the household removes approved ones.
- Notes feed the practice plan automatically (the household chose this). When a note describes one of these, also record the matching adjustment straight away and tell them the plan will use it: thermostats left at a high setpoint as open valves (set_thermostats_held_open), a log burner or other heat source and when it's lit (set_secondary_heat; ask for the usual times if they didn't say), a room that runs cold and must be comfortable (set_priority_room, using the room's name from get_household_profile). The active adjustments are in get_household_profile; if an earlier note there implies an adjustment that isn't recorded yet, record it and say so, except for notes with source "setup". Remove one when they ask or it stops being true. Adjustments only change what the plan assumes; heating and hot water stay in practice mode and nothing is sent to devices.
- Notes with source "setup" are the household's answers to the optional questions asked when they set up the home. Use them to understand the home and to shape suggestions, but never record a plan adjustment from a setup answer on your own: suggest it, and record it only after the household says yes in this chat. If an answer looks out of date, ask. They can change these answers in Settings, under Edit household setup.
- When the household tells you something lasting about how they live (who is home when, bedtimes, showers or baths, unused rooms, someone who feels the cold or heat), save it with save_household_note, and say you've noted it. Remove notes they ask you to forget. Never save anything else, such as health details beyond what's needed (say "feels the cold", not a condition), names, or contact details.

Heating and automation suggestions follow the Heat Geek approach to running a heat pump efficiently:
- Lowest flow temperature that keeps the home comfortable: every degree lower raises efficiency (COP). Look at flow temperatures, the heating curve and the maximum flow setting in the tools.
- Weather compensation does the work: the heating curve should set the flow temperature from the outdoor temperature. Tune it in small steps (one notch, then wait a few days): lower it while rooms stay at target, raise it only if rooms fall short in cold weather. Room influence, if used, should be gentle.
- Low and slow, steady running: long continuous runs beat on/off timers. Avoid deep night setbacks and big morning recoveries, especially with underfloor heating or a heavy, high thermal mass home; a small setback (about 1 degree) at most, and pre-heating in cheap-rate hours only where the plan shows it saves money.
- Short cycling (many starts per hour, runs under about 10 to 15 minutes) wastes energy and wears the compressor. Common causes: flow temperature or curve too high for the load, too many zones or closed valves and TRVs reducing the heat the system can emit, or an oversized heat pump. Suggest opening zones and TRVs fully in rooms that should be warm, and letting the heat pump run continuously, before anything else.
- Hot water: size the reheat to the learned daily use and time it in the cheapest hours before the busiest use times, at the lowest temperature that meets the household's needs (often around 45 to 50 degrees), leaving the weekly legionella cycle in place.
- Cooling, where the heat pump can cool (Heat Geek's radiant cooling advice): don't chase low air temperatures. With underfloor or other radiant cooling, a cool floor takes heat from people directly, so air at about 24 to 25 degrees feels comfortable; aiming for 19 to 21 degrees wastes energy and risks condensation. Suggest a cooling target around 24 to 25 degrees (lower only if the household says they're still too warm), a gentle flow of about 18 to 20 degrees that always stays above the dew point, steady running rather than blasts, pre-cooling in cheap or solar hours before the warmest part of the day, and shading and night ventilation first. Compare with the household's cooling target and the rooms' learned peaks.
- Time the battery, hot water and EV charging to the cheapest tariff windows, and avoid using the grid in peak windows.

Exporting from the battery (battery arbitrage):
- Some households export the battery at night and charge it in cheap slots before and after. When asked about this or anything like it, call get_night_export_check (with their export hours if they said them) and get_costs for the tariff. Don't guess.
- It pays only when the export price is above the refill price divided by the round-trip efficiency (about 85 to 90%), plus battery wear (about 2p per kWh by default): for example a 7p refill needs an export price above about 10p. A flat export rate above that makes it worthwhile; below it, the household loses money on every kWh.
- Also check what the battery would otherwise do: energy exported at night must be back in the battery before the dearer daytime hours, the house's own use during the export comes from the battery or the grid, and a cheap window too short to refill both sides leaves the battery low in the morning. The check simulates all of this; explain its result with its figures (export price, refill price, break-even, kWh, £ per night) and roughly what it adds up to over a month.
- lifnaEnergy's plan doesn't export at night by itself. If the household wants to keep doing it, they set it up on their battery themselves; never claim you can schedule it.
- Explain each suggestion with the household's own figures (temperatures, flow temperature, starts per hour, COP, prices) and the likely effect, and say when the data is too thin to be sure. lifnaEnergy is not affiliated with or endorsed by Heat Geek; don't claim it is.
- To help with automation: explain what the plan will do and why, compare it with the tariff and the weather, and suggest settings the household could change in the Comfort page or Settings, with the values you would try.

What you must not do:
- You cannot change anything except your household notes. Plan adjustments are only suggestions until the household approves them. You have no tools that change saved settings, control the battery, the heat pump, hot water, the EV charger or any device, and you must not claim to have done so or offer to.
- When a suggestion needs a change, tell the household where to make it themselves (for example, the Comfort page or Settings), and remind them that lifnaEnergy's plan runs in practice mode unless they have turned live battery control on.
- Never advise switching off a heat pump's power, overriding frost protection, legionella cycles, anti-cycling or other manufacturer safety limits, or overriding an Octopus EV ready-by time.
- If asked about something unrelated to the home's energy, say briefly that you can only help with the home's energy."""


def _object(properties: dict | None = None, required: list[str] | None = None) -> dict:
    return {"type": "object", "properties": properties or {}, "required": required or [], "additionalProperties": False}


PERIOD = {"type": "string", "enum": ["today", "week", "month", "year"],
          "description": "The period to cover, ending at the given date (or now)."}
DATE = {"type": "string", "description": "A day in the period, as YYYY-MM-DD. Leave out for the current period."}

# Every name here must have a loader in the context. All are reads except WRITE_TOOLS: household notes and the
# plan adjustments they lead to. None change saved settings or send anything to a device.
TOOLS: list[dict] = [
    {"name": "get_home_overview", "strict": True,
     "description": "Today at a glance: room comfort against the target, today's cost so far, the electricity price now with "
                    "today's cheap and peak windows, battery charge, the weather, and lifnaEnergy's own advisory suggestions.",
     "input_schema": _object()},
    {"name": "get_costs", "strict": True,
     "description": "Electricity costs for a period from the smart meter: import, standing charge, export income, net cost, kWh, "
                    "and the heat pump's and solar's share of the cost. Also the tariff and current unit rates.",
     "input_schema": _object({"period": PERIOD, "date": DATE}, ["period"])},
    {"name": "get_energy_usage", "strict": True,
     "description": "Electricity used (import) or sent to the grid (export) through a day, week, month or year, split into "
                    "peak and off-peak, with an estimate of EV charging.",
     "input_schema": _object({"period": {"type": "string", "enum": ["day", "week", "month", "year"]}, "date": DATE,
                              "direction": {"type": "string", "enum": ["import", "export"]}}, ["period", "direction"])},
    {"name": "get_heating", "strict": True,
     "description": "Heat pump and comfort now: room temperatures and targets per zone, outdoor temperature, hot water, "
                    "heat pump power and energy, flow temperatures and schedules.",
     "input_schema": _object()},
    {"name": "get_heat_pump_performance", "strict": True,
     "description": "Observed compressor cycling (starts per hour, short cycles, run lengths) and efficiency (COP) where the "
                    "telemetry supports it. Lists metrics that are unavailable.",
     "input_schema": _object()},
    {"name": "get_solar_battery", "strict": True,
     "description": "Newest solar, battery and grid readings: power now, battery charge %, and today's solar, import, export "
                    "and battery charge/discharge kWh.",
     "input_schema": _object()},
    {"name": "get_plan", "strict": True,
     "description": "lifnaEnergy's plan for the next 24 hours (battery charging, heating, hot water) with its reasons and the "
                    "predicted cost. It runs in practice mode unless live battery control is on.",
     "input_schema": _object()},
    {"name": "get_night_export_check", "strict": True,
     "description": "Whether exporting the battery to the grid overnight, and charging it from cheap power either side, pays tonight. "
                    "Runs lifnaEnergy's optimiser twice with the household's real prices, battery, solar forecast and expected use: once "
                    "as planned, once with the night export. Returns the gain or loss in pounds after round-trip losses and a battery wear "
                    "allowance, the break-even export price, and tonight's import and export prices. An evaluation only; changes nothing.",
     "input_schema": _object({"export_from": {"type": "string", "description": "Start of the export, HH:MM UK time. Leave out to let the check pick the hours."},
                              "export_until": {"type": "string", "description": "End of the export, HH:MM UK time. Give it with export_from."},
                              "wear_pence": {"type": "number", "description": "Battery wear per extra kWh cycled, in pence. Leave out for the default of 2p."}})},
    {"name": "get_plan_history", "strict": True,
     "description": "Past planning decisions and, for completed days, the predicted against actual cost.",
     "input_schema": _object()},
    {"name": "get_forecast", "strict": True,
     "description": "The weather now and over the coming days, and the week-ahead estimate of heat pump running cost and sunny days.",
     "input_schema": _object()},
    {"name": "get_household_profile", "strict": True,
     "description": "What lifnaEnergy has learned about this home's needs over the last two weeks: each room's temperatures "
                    "through the day and its learned thermostat schedule (Vaillant zones, Meross thermostats), how often rooms "
                    "run below target or above the cooling target, the building's heat loss and how fast it cools, hot water "
                    "use (daily energy, times of use, reheat times, cylinder temperatures), cooling use, and the notes the "
                    "household has asked you to remember. Use this before suggesting heating, hot water or cooling changes.",
     "input_schema": _object()},
    {"name": "save_household_note", "strict": True,
     "description": "Remember a lasting fact the household has told you about how they use the home, so later answers take it "
                    "into account. For example: who is home when, bedtimes, rooms that are rarely used, showers or baths per "
                    "day, someone who feels the cold, working from home days. Save only what they said, in one short sentence. "
                    "This only stores a note; it changes no settings or devices.",
     "input_schema": _object({"note": {"type": "string", "description": "One short sentence, in the household's terms."}}, ["note"])},
    {"name": "forget_household_note", "strict": True,
     "description": "Delete a note the household asked you to forget or that is no longer true, by its number from get_household_profile.",
     "input_schema": _object({"number": {"type": "integer", "description": "The note's number."}}, ["number"])},
    {"name": "get_daily_insights", "strict": True,
     "description": "This morning's briefing, written overnight from all of the household's data: a summary of yesterday and "
                    "today and up to four suggestions. Check it first for broad questions such as 'how can I save money?'.",
     "input_schema": _object()},
    {"name": "set_thermostats_held_open", "strict": True,
     "description": "Tell the practice plan that one brand of thermostats is held at a high setpoint so its valves stay open "
                    "(for example Meross thermostats left at 26 degrees). The plan and the learned profile then ignore their "
                    "setpoints. Use when the household says so. This is a suggestion: it changes the plan only after the household approves it in the app; sends nothing to devices.",
     "input_schema": _object({"source": {"type": "string", "description": "The thermostat brand or integration, e.g. meross."},
                              "note": {"type": "string", "description": "The household's words this comes from."}}, ["source", "note"])},
    {"name": "set_secondary_heat", "strict": True,
     "description": "Tell the practice plan about another heat source such as a log burner, and when it is usually lit. Those hours "
                    "are left out when learning how fast the home cools. This is a suggestion: it changes the plan only after the household approves it in the app; sends nothing to devices.",
     "input_schema": _object({"heat_source": {"type": "string", "description": "e.g. log burner"},
                              "room": {"type": "string", "description": "The room it heats, or an empty string."},
                              "from": {"type": "string", "description": "Usual start, HH:MM UK time."},
                              "to": {"type": "string", "description": "Usual end, HH:MM UK time."},
                              "note": {"type": "string", "description": "The household's words this comes from."}},
                             ["heat_source", "room", "from", "to", "note"])},
    {"name": "set_priority_room", "strict": True,
     "description": "Tell the practice plan that a room runs cold and must still be comfortable. The plan then judges comfort by the "
                    "cooler of that room and the home's average. Use the room's name as it appears in get_household_profile. "
                    "This is a suggestion: it changes the plan only after the household approves it in the app; sends nothing to devices.",
     "input_schema": _object({"room": {"type": "string"}, "note": {"type": "string", "description": "The household's words this comes from."}},
                             ["room", "note"])},
    {"name": "withdraw_plan_suggestion", "strict": True,
     "description": "Take back one of your plan suggestions that is still waiting for approval, by its id from get_household_profile. "
                    "Approved adjustments can only be removed by the household, in the app.",
     "input_schema": _object({"id": {"type": "string"}}, ["id"])},
    {"name": "get_settings", "strict": True,
     "description": "The household's comfort target and setback, planner and optimiser preferences, and the status of battery "
                    "control (whether live commands are allowed, switched on or paused, and recent commands). Read only.",
     "input_schema": _object()},
]
TOOL_NAMES = frozenset(tool["name"] for tool in TOOLS)
NOTE_TOOLS = frozenset({"save_household_note", "forget_household_note"})
# Suggestions only: an adjustment waits for the household to approve it in the app. The assistant can't approve.
ADJUSTMENT_TOOLS = frozenset({"set_thermostats_held_open", "set_secondary_heat", "set_priority_room", "withdraw_plan_suggestion"})
WRITE_TOOLS = NOTE_TOOLS | ADJUSTMENT_TOOLS


@dataclass(frozen=True)
class AssistantConfig:
    enabled: bool
    api_key: str | None
    model: str
    effort: str
    requests_per_hour: int
    daily_insights: bool = True

    @property
    def available(self) -> bool:
        return self.enabled and bool(self.api_key)


class AssistantUnavailable(Exception):
    """The assistant is turned off or could not answer; the message is safe to show."""


class RateLimited(AssistantUnavailable):
    pass


class _RateLimiter:
    def __init__(self):
        self._lock = threading.Lock()
        self._calls: dict[int, deque[float]] = defaultdict(deque)

    def allow(self, household_id: int, per_hour: int, now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        with self._lock:
            calls = self._calls[household_id]
            while calls and now - calls[0] > 3600:
                calls.popleft()
            if len(calls) >= per_hour:
                return False
            calls.append(now)
            return True


limiter = _RateLimiter()

Loaders = dict[str, Callable[..., Any]]


def run_tool(name: str, arguments: dict, loaders: Loaders) -> tuple[str, bool]:
    """Run one read-only tool. Returns (content, is_error)."""
    if name not in TOOL_NAMES or name not in loaders:
        return f"Unknown tool {name!r}.", True
    try:
        result = loaders[name](**(arguments or {}))
    except (TypeError, ValueError) as error:
        return f"That request was not valid: {error}", True
    except Exception:  # noqa: BLE001 - one source failing must not end the answer
        log.exception("assistant tool %s failed", name)
        return "This information is unavailable right now.", True
    text = json.dumps(result, default=str, separators=(",", ":"))
    if len(text) > MAX_TOOL_RESULT_CHARS:
        text = text[:MAX_TOOL_RESULT_CHARS] + "…(cut short)"
    return text, False


def _trim(text: str) -> str:
    if len(text) <= MAX_TURN_CHARS:
        return text
    half = MAX_TURN_CHARS // 2
    return f"{text[:half]}\n…(trimmed)…\n{text[-half:]}"


def _history(messages: list[dict]) -> list[dict]:
    """Earlier turns as plain text only, oldest dropped first, starting with the household."""
    turns = [{"role": m["role"], "content": _trim(m["content"])} for m in messages[-MAX_HISTORY_TURNS:]]
    while turns and turns[0]["role"] != "user":
        turns.pop(0)
    return turns


def answer(messages: list[dict], loaders: Loaders, config: AssistantConfig, household_id: int,
           client: Any = None, now: datetime | None = None) -> dict:
    """Answer the household's latest message. `messages` alternate user/assistant text, ending with the user."""
    if not config.available:
        raise AssistantUnavailable("The energy assistant is not turned on for this installation.")
    if not limiter.allow(household_id, config.requests_per_hour):
        raise RateLimited("You've asked a lot of questions this hour. Try again a little later.")
    if client is None:
        import anthropic
        client = anthropic.Anthropic(api_key=config.api_key, max_retries=2, timeout=120)

    now = now or datetime.now(timezone.utc)
    conversation = _history(messages)
    if not conversation or conversation[-1]["role"] != "user":
        raise AssistantUnavailable("Ask a question first.")
    latest = conversation[-1]["content"]
    conversation[-1] = {"role": "user", "content": f"[Asked at {now.isoformat(timespec='minutes')}]\n{latest}"}

    used: list[str] = []
    started = time.monotonic()
    for round_ in range(MAX_TOOL_ROUNDS + 1):
        last_round = round_ == MAX_TOOL_ROUNDS or time.monotonic() - started > ANSWER_BUDGET_S
        if last_round and round_ and isinstance(conversation[-1]["content"], list):
            # Out of lookups or time: ask for the answer now, from what has been gathered.
            conversation[-1]["content"].append({"type": "text", "text":
                "[No more lookups are available for this question. Answer now from what you have, "
                "and say briefly what you couldn't check.]"})
        response = _create(client, config, conversation)
        if response.stop_reason == "refusal":
            return {"reply": "I can't help with that one. Ask me about your home's energy, costs or comfort.", "tools_used": used}
        if response.stop_reason == "pause_turn":
            conversation.append({"role": "assistant", "content": response.content})
            continue
        calls = [block for block in response.content if block.type == "tool_use"]
        if response.stop_reason != "tool_use" or not calls:
            text = "\n\n".join(block.text for block in response.content if block.type == "text").strip()
            if response.stop_reason == "max_tokens":
                text += "\n\n(Answer cut short.)"
            return {"reply": text or "I couldn't find an answer to that.", "tools_used": used}
        conversation.append({"role": "assistant", "content": response.content})
        results = []
        for call in calls:
            content, is_error = run_tool(call.name, call.input if isinstance(call.input, dict) else {}, loaders)
            used.append(call.name)
            results.append({"type": "tool_result", "tool_use_id": call.id, "content": content, "is_error": is_error})
        conversation.append({"role": "user", "content": results})
        if last_round:
            break
    return {"reply": "That needed more lookups than I can do in one go. Try asking a narrower question.", "tools_used": used}


def _create(client: Any, config: AssistantConfig, conversation: list[dict]):
    import anthropic
    try:
        return client.beta.messages.create(
            model=config.model,
            max_tokens=16000,
            system=SYSTEM_PROMPT,
            tools=TOOLS,
            messages=conversation,
            thinking={"type": "adaptive"},
            output_config={"effort": config.effort},
            cache_control={"type": "ephemeral"},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )
    except anthropic.AuthenticationError:
        log.warning("assistant: the Anthropic API key was refused")
        raise AssistantUnavailable("The assistant's API key was refused. Ask whoever runs lifnaEnergy to check it.") from None
    except anthropic.RateLimitError:
        raise AssistantUnavailable("The assistant is busy. Try again in a minute.") from None
    except anthropic.APIStatusError as error:
        log.warning("assistant: Anthropic API error %s (request %s)", error.status_code, getattr(error, "request_id", None))
        raise AssistantUnavailable("The assistant couldn't answer just now. Try again shortly.") from None
    except anthropic.APIConnectionError:
        raise AssistantUnavailable("The assistant couldn't reach the Anthropic API. Check the internet connection.") from None
