# Plugin architecture

First-party and third-party plugins share one public contract. Bundled code is trusted and shipped with the release; custom code is local-only, separate-process code owned by the future local agent. The hosted backend must never execute uploaded plugins. Current bundled catalog entries describe intended integrations conservatively: Open-Meteo is functional when location is configured; all other vendor adapters are manifest-only/not live-verified.

Octopus remains authoritative for intelligent EV scheduling. GivEnergy, Vaillant, and Meross have no direct control implementation here. Vaillant and many Meross paths are community/unofficial and must remain labelled as such when implemented. Sync Energy is unsupported pending model/interface identification.
