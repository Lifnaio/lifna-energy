# Weather providers

Open-Meteo is bundled and works locally after a household confirms a location. The app sends configured coordinates to Open-Meteo; location search sends the entered postcode/place only to its geocoding endpoint. Current/forecast data is labelled modelled, not observed, and includes source/freshness. Its free API is non-commercial, rate-limited, and CC-BY 4.0; a commercial hosted operator needs an appropriate commercial endpoint/key and attribution. See [Open-Meteo terms](https://open-meteo.com/en/terms) and [pricing](https://open-meteo.com/en/pricing).

Met Office Weather DataHub is optional and not implemented. It requires a subscribed product and `apikey` header, and plan limits can return HTTP 429. See [DataHub getting started](https://datahub.metoffice.gov.uk/docs/getting-started) and [FAQ](https://datahub.metoffice.gov.uk/support/faqs).

Selection is preferred-provider then fresh fallback, never a blind average. Provenance is retained per selected forecast. Confidence stays “Learning forecast accuracy” until held-out observations show an improvement over the preferred baseline.
