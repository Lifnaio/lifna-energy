"""Bundled plugin declarations; capability declarations are intentionally conservative."""
from ..extensions.contracts import EXTENSION_API_VERSION, ExtensionManifest


def bundled_plugin_manifests() -> list[ExtensionManifest]:
    def plugin(id, name, capabilities, devices=(), location="either", secrets=(), permissions=(), docs=None):
        return ExtensionManifest(id=id, name=name, api_version=EXTENSION_API_VERSION, version="0.1.0", trusted=True,
            capabilities=capabilities, supported_devices=devices, execution_location=location, secret_fields=secrets,
            required_permissions=permissions, license="Apache-2.0", documentation=docs)
    return [
        plugin("org.lifnaenergy.weather.open-meteo", "Open-Meteo weather", ("readings", "forecasts"), permissions=("network:open-meteo.com",), docs="docs/plugins/weather-providers.md"),
        plugin("org.lifnaenergy.weather.met-office", "Met Office Weather DataHub", ("readings", "forecasts"), secrets=("api_key",), permissions=("network:datahub.metoffice.gov.uk",), docs="docs/plugins/weather-providers.md"),
        plugin("org.lifnaenergy.octopus-energy", "Octopus Energy", ("readings", "tariffs", "events"), secrets=("account_number", "api_key"), permissions=("network:api.octopus.energy",), docs="docs/plugins/octopus-energy.md"),
        plugin("org.lifnaenergy.givenergy", "GivEnergy (local, via GivTCP)", ("readings",), devices=("GivEnergy hybrid and AC inverters with batteries, read through GivTCP",), location="local_agent", permissions=("network:local",), docs="docs/plugins/givenergy.md"),
        plugin("org.lifnaenergy.vaillant", "Vaillant (myVAILLANT, unofficial)", ("readings",), devices=("Vaillant heat pumps via myVAILLANT",), location="server", secrets=("username", "password"), permissions=("network:identity.vaillant-group.com", "network:api.vaillant-group.com"), docs="docs/plugins/vaillant.md"),
        plugin("org.lifnaenergy.meross", "Meross thermostats (unofficial)", ("readings", "controls"), devices=("Meross MTS200, MTS960 and MTS100/MTS150 thermostats via the Meross cloud",), location="server", secrets=("email", "password"), permissions=("network:iotx-eu.meross.com", "network:iotx-us.meross.com", "network:iotx-ap.meross.com", "network:mqtt-*.meross.com"), docs="docs/plugins/meross.md"),
    ]
