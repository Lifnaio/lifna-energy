"""Registry for bundled adapters and declarative local extensions.

Manifests are inspected before an extension is started.  User extensions are never
loaded into the FastAPI process: a local agent may launch their declared entrypoint
as a separate process with an allow-listed configuration payload.
"""
from __future__ import annotations

import json
from pathlib import Path
from .contracts import ExtensionManifest, ProviderExtension


class ExtensionRegistry:
    def __init__(self, extension_dir: Path | None = None):
        self.extension_dir = extension_dir
        self._bundled: dict[str, ProviderExtension] = {}

    def register_bundled(self, extension: ProviderExtension) -> None:
        if extension.manifest.id in self._bundled:
            raise ValueError(f"Duplicate extension id: {extension.manifest.id}")
        self._bundled[extension.manifest.id] = extension

    def manifests(self) -> list[ExtensionManifest]:
        manifests = [extension.manifest for extension in self._bundled.values()]
        if not self.extension_dir or not self.extension_dir.exists():
            return manifests
        for manifest_path in sorted(self.extension_dir.glob("*/manifest.json")):
            try:
                manifests.append(ExtensionManifest.from_mapping(json.loads(manifest_path.read_text()), trusted=False))
            except (OSError, ValueError, KeyError, json.JSONDecodeError):
                # An invalid manifest is intentionally not executed; diagnostics belong in local logs.
                continue
        return manifests

    def bundled(self) -> list[ProviderExtension]:
        return list(self._bundled.values())
