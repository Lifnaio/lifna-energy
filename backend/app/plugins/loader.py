"""Find plugins through the ``lifna_energy.plugins`` entry point group.

Only entry points whose name the operator listed in ENABLED_PLUGINS are imported,
so installing a package never runs its code on its own. Plugins loaded here run in
the worker process with the same trust as core code: the operator decides which
packages to install. Households choose among loaded plugins and cannot add code.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from importlib import metadata
from typing import Iterable

from lifna_energy.sdk import ENTRY_POINT_GROUP, EXTENSION_API_VERSION, ExtensionManifest, Plugin

logger = logging.getLogger(__name__)

# First-party plugins that ship inside this repository. They are offered through
# the same entry-point path (and ENABLED_PLUGINS gate) as installed packages, so
# they work whether or not lifnaEnergy itself was pip-installed.
BUILTIN_PLUGINS = {
    "org.lifnaenergy.vaillant": "lifna_energy.plugins.vaillant:VaillantPlugin",
    "org.lifnaenergy.meross": "lifna_energy.plugins.meross:MerossPlugin",
    "org.lifnaenergy.givenergy": "lifna_energy.plugins.givenergy:GivEnergyPlugin",
}


def builtin_entry_points() -> list[metadata.EntryPoint]:
    return [metadata.EntryPoint(name=name, value=value, group=ENTRY_POINT_GROUP) for name, value in BUILTIN_PLUGINS.items()]


@dataclass(frozen=True)
class LoadedPlugin:
    plugin: Plugin
    distribution: str | None
    distribution_version: str | None

    @property
    def manifest(self) -> ExtensionManifest:
        return self.plugin.manifest


@dataclass(frozen=True)
class PluginLoadError:
    entry_point: str
    distribution: str | None
    reason: str
    # True when ENABLED_PLUGINS names an id that this server's code and packages do not provide.
    missing: bool = False


def parse_enabled(value: str) -> set[str] | None:
    """None means every installed plugin ("*"); an empty set means none."""
    names = {name.strip() for name in value.split(",") if name.strip()}
    return None if "*" in names else names


class PluginRegistry:
    def __init__(self) -> None:
        self._plugins: dict[str, LoadedPlugin] = {}
        self.errors: list[PluginLoadError] = []
        # Entry point names found on this server, loaded or not (names only; nothing is imported).
        self.available: set[str] = set()

    def load(self, enabled: str, entry_points: Iterable[metadata.EntryPoint] | None = None) -> "PluginRegistry":
        wanted = parse_enabled(enabled)
        if entry_points is None:
            installed = list(metadata.entry_points(group=ENTRY_POINT_GROUP))
            names = {point.name for point in installed}
            points = installed + [point for point in builtin_entry_points() if point.name not in names]
        else:
            points = list(entry_points)
        self.available = {point.name for point in points}
        for point in points:
            if wanted is not None and point.name not in wanted:
                continue
            distribution = point.dist.name if getattr(point, "dist", None) else None
            version = point.dist.version if getattr(point, "dist", None) else None
            try:
                plugin = self._instantiate(point)
            except Exception as error:  # A broken plugin must not stop the app.
                logger.exception("Plugin %s could not be loaded", point.name)
                self.errors.append(PluginLoadError(point.name, distribution, str(error) or type(error).__name__))
                continue
            self._plugins[plugin.manifest.id] = LoadedPlugin(plugin, distribution, version)
        if wanted:
            for missing in sorted(wanted - {point.name for point in points}):
                self.errors.append(PluginLoadError(missing, None, "Listed in ENABLED_PLUGINS but no installed package provides it",
                                                   missing=True))
        return self

    def _instantiate(self, point: metadata.EntryPoint) -> Plugin:
        target = point.load()
        if not (isinstance(target, type) and issubclass(target, Plugin)):
            raise TypeError("Entry point must name a lifna_energy.sdk.Plugin subclass")
        manifest = getattr(target, "manifest", None)
        if not isinstance(manifest, ExtensionManifest):
            raise TypeError("Plugin class must define an ExtensionManifest as `manifest`")
        if manifest.id != point.name:
            raise ValueError(f"Entry point name {point.name!r} must equal the manifest id {manifest.id!r}")
        if not manifest.supports(EXTENSION_API_VERSION):
            raise ValueError(f"Plugin does not support {EXTENSION_API_VERSION}")
        if manifest.id in self._plugins:
            raise ValueError(f"Duplicate plugin id {manifest.id!r}")
        return target()

    def get(self, plugin_id: str) -> LoadedPlugin | None:
        return self._plugins.get(plugin_id)

    def all(self) -> list[LoadedPlugin]:
        return list(self._plugins.values())
