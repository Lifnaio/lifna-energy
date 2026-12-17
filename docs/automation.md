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
3. **Battery first (GivEnergy via GivTCP).** The most reversible control and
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
