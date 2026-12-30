# Comfort automation

lifnaEnergy keeps the house at a comfort target for the lowest cost. This page
covers what ships today (the comfort target and the planner in **practice
mode**) and the safe path to letting it change real equipment.

## Comfort target

Set on the Comfort page (`/heating`), stored per household
(`GET/PUT /api/v1/comfort/settings`):

- heating target and comfort band (rooms may drift by the band either side when that saves money);
- season: automatic from the weather, heating, cooling or off; cooling target (at least 1° above heating);
- optional night setback;
- battery size, charge rate and reserve, and daily hot water energy, used by the planner;
- Octopus events the household has joined: Saving Sessions and Power Downs, and weekend Happy Hours.

Once saved, the Home page measures comfort against this target instead of the
Vaillant zone targets (which are set high so the underfloor loops stay open).

## Practice-mode planner

`GET /api/v1/plan` returns a plan for the next 24 hours in half-hours. The
planner (`backend/app/domain/planner.py`) is pure and rules-based so every
decision can be checked, and `backend/app/automation_plan.py` gathers its inputs:

| Input | Source |
| --- | --- |
| Import and export price per half-hour | Octopus rates already stored (the same pricing as Costs) |
| Intelligent Octopus smart-charge slots | Octopus dispatches already stored; the whole house gets the cheap rate |
| Outdoor temperature and sunshine | Open-Meteo hourly forecast (Met Office as backup), else the daily range |
| Room temperatures, hot water | Vaillant (myVAILLANT) readings |
| Battery charge, household use, solar size | GivEnergy readings via GivTCP; array size from Octopus settings if entered |
| Heat use per degree day | Learnt from Vaillant hourly electricity against the weather after 14 days; a typical 2 kWh per degree day until then |

Rules, in order:

- **Battery**: charge in cheap slots, EV smart-charge slots and Happy Hours to the level needed to cover the house until the next cheap slot (net of expected solar), plus the reserve; otherwise run the house from the battery and charge from spare solar. In a Saving Session or Power Down, run the house from the battery and export the rest, after a full charge beforehand.
- **Heating**: pre-heat by the band in cheap slots when the next 12 hours average below 12°, and on spare solar; then coast down by the band on the stored heat (about 80% of the pre-heat time, at most 5 hours). Coast through short peaks and saving events, pre-heating for an hour first.
- **Cooling**: pre-cool by the band on spare solar and in cheap slots; drift up by the band in peaks and saving events.
- **Hot water**: one hour in the cheapest part of the next day (free in a Happy Hour, or spare solar).

Each half-hour carries its reasons. The plan is costed against a baseline that
heats to the target all day with the battery charging only from solar. Plans
are logged every half-hour (`planner_log`, kept 30 days) so they can be compared
with what actually happened.

**Nothing is sent.** `would_send` lists the commands a later version would
issue (GivEnergy charge slot and force export, Vaillant quick veto and hot water
boost). Each passes `validate_command` in Simulate mode, which can only answer
"simulated".

## Optimiser v2 (practice mode)

`GET /api/v1/plan` now uses the v2 optimiser in `backend/app/domain/optimiser/`
(set `engine` to `legacy` in the optimiser settings to go back). It falls back
to the legacy planner if v2 raises. It is still practice mode: every command is
"simulated".

- **Battery** (`battery.py`): one target per reliable cheap window, covering the
  house until the next reliable window using the low solar estimate plus a
  margin. Charging is simulated in 5-minute steps with the inverter limit, the
  taper above 90% and round-trip losses, so a target that can't be reached is
  flagged and the shortfall moved into an earlier window. Short EV dispatch
  slots are used opportunistically, never as the main charge.
- **Heating** (`heating.py`, `thermal.py`): steady by default. A two-node
  house model (air and emitters/fabric) with the weather-compensation curve and
  COP estimates candidate pre-heat and coast plans. A change is only chosen if
  it saves more than `min_saving_gbp` after a cycling penalty (target changes,
  blocks shorter than `min_target_duration_min`, low-load hours, high flow
  temperatures, hot water overlap). Manual quick vetoes are left alone.
- **Hot water** (`hot_water.py`): predicts the cylinder temperature and reheats
  only when it would fall below the minimum, in the latest reliable cheap window
  before the need. Normal heat-pump production by default; boost is not used
  unless `dhw_boost_heat_pump_only` is set, because boost may run the immersion.
  Legionella schedules are avoided and kept.
- **Validation** (`validation.py`): every plan is checked (prices, stale data,
  reserve, energy balance, overlaps, A→B→A heating changes, comfort range,
  cycling risk). A plan with a blocking finding is never dispatched.
- **Baseline**: steady heating, the same hot water and the battery on
  self-use with no grid charging. The saving includes the value of stored
  battery and thermal energy left at the end of the horizon.
- **Octopus events**: Saving Sessions, Power Downs and Happy Hours the account
  has joined are fetched from the Octopus API every 30 minutes and merged with
  any entered by hand. A change in events or dispatches triggers a replan.

Settings: `GET/PUT /api/v1/optimiser/settings` (also on the Comfort page under
Advanced settings). Heat pump starts, runtime and COP from Vaillant counters:
`GET /api/v1/heat-pump/performance`. Every plan, its checks and its would-be
commands are logged with a plan id: `GET /api/v1/plan/history`.

**Live battery control still uses the legacy plan** unless the hosting
environment sets `OPTIMISER_V2_LIVE=true` (default false), on top of every gate
below. Queued commands from a superseded plan are dropped and never sent.
Heating and hot water commands are never sent by v2.

## Battery control

The first real control. It is off until all of these hold (`backend/app/control.py`):

1. the server allows it: `ALLOW_LIVE_COMMANDS=true` in the hosting environment;
2. the household turns it on in the Battery control card on the Comfort page, ticking a confirmation;
3. it isn't paused, by the household or automatically after a change made outside lifnaEnergy;
4. lifnaEnergy in Home Assistant is paired and checked in within 5 minutes, and the battery reading is under 10 minutes old.

Every half-hour the planner's next grid charge window becomes one command
(GivEnergy charge slot 1 and charge target), and each Octopus saving event you
added becomes a force-export command due at its start. Commands are stored
before they are sent, each with an idempotency key and an expiry, and a newer
charge slot replaces one not yet sent. A charge window that is already running
is left alone.

The cloud never connects into the home. lifnaEnergy in Home Assistant asks
`POST /api/v1/home-sync/commands/next` every minute with its pairing code (the
gate is checked again there), writes each command to GivTCP's REST service on
the home network (`backend/app/givtcp_control.py`), reads the settings back
from `/getCache` and reports `acknowledged`, `not_confirmed` or `failed`.

- **Snapshot**: before the first write the add-on saves the current charge slot, target, schedule and reserve and sends them to the cloud. "Restore the battery settings" puts them back.
- **A manual change wins**: each charge-slot command carries what lifnaEnergy last set. If the inverter shows something else (changed in the GivEnergy app, say), nothing is written and battery control pauses until you resume it.
- **Bounds** are checked again in the add-on: slot times on the half-hour, charge 4–100%, export at most 6 hours. Only local network addresses are used.
- **GivTCP REST API key**: if GivTCP has one set, enter it in the add-on's options (`givtcp_api_key`).
- Pause, turn off and restore are on the same card, with the last commands and their results.

When lifnaEnergy runs only in Home Assistant, with no cloud pairing, the same
commands and checks apply but it writes to GivTCP itself. Check 1 is the **Allow
battery control** option, and check 4 becomes: not paired with a cloud account,
and GivTCP's address is known. See [Home Assistant](home-assistant.md).

Heating and hot water stay in practice mode.

## Safe path to real control

Each step is its own pull request and needs the household's go-ahead in the app.

1. **Prove the plan (two weeks).** Compare logged plans with actual Octopus,
   GivEnergy and Vaillant readings: predicted against actual heat pump use, and
   plan cost against actual cost with comfort kept. Show this on the Comfort page.
2. **Command queue and safety gate.** A `commands` table written before
   sending, with an idempotency key, expiry and read-back. Requires
   `ALLOW_LIVE_COMMANDS=true` on the server **and** a per-device switch in the
   app. A global pause; a manual change in a vendor app wins and pauses that
   device until the command expires. Controls only for the operator's own household.
3. **Battery first (GivEnergy via GivTCP)** (shipped, above). The most reversible control and
   the biggest saving. Needs a command channel in the Home Assistant add-on: the
   add-on polls the cloud for queued commands (outbound only, nothing exposed),
   writes them to GivTCP (charge slot, target SoC, force export, reserve), reads
   them back and reports. Snapshot the inverter settings first, with one-tap restore.
4. **Hot water (Vaillant).** Boost in the cheap slot, within Vaillant's own
   limits. Never touch legionella cycles or frost protection.
5. **Room temperature (Vaillant quick veto).** Bounded 15–23° heating and
   cooling within Vaillant's own cooling limits, every change expiring and at
   most every 30 minutes because of the myVAILLANT quota; the Vaillant schedule
   stays as the fallback. The Meross thermostats stay at high targets so the
   loops stay open.
6. **Auto.** The planner sends commands within the gate. Success is a month
   cheaper than the baseline with comfort kept.
