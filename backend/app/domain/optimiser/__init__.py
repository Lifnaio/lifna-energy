"""Whole-house optimiser (v2), run in practice mode.

The legacy half-hourly planner (``domain.planner``) decides each half-hour on its
own. That produced plans that could not physically happen (a 30-minute slot asked
to charge a battery from 30% to 100%) and heating targets that changed every
half-hour. This package splits the job into small, pure, separately tested parts:

* ``settings``    per-household optimisation preferences, with sources;
* ``tariff``      which half-hours are cheap, whether that is reliable, and whether
                  the rate applies to the whole house or only the EV;
* ``solar``       solar forecast with a conservative (low) estimate;
* ``battery``     time-stepped battery simulation and charge scheduling;
* ``thermal``     two-node building model with weather-compensated heat pump;
* ``heating``     block-based heating targets with stability and cycling penalties;
* ``hot_water``   cylinder model and reheat decision;
* ``compressor``  cycling and COP metrics from whatever telemetry really exists;
* ``learning``    calibrating the building model from history, with confidence;
* ``validation``  deterministic checks; blocking errors stop dispatch;
* ``commands``    device commands with stable idempotency keys;
* ``engine``      runs the above and costs the plan against a like-for-like baseline.

Nothing here performs I/O or reads the clock, and nothing here sends commands.
"""
