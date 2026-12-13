"""The process-wide plugin registry, loaded once from ENABLED_PLUGINS."""
from functools import lru_cache

from ..config import get_settings
from .loader import PluginRegistry


@lru_cache
def plugin_registry() -> PluginRegistry:
    return PluginRegistry().load(get_settings().enabled_plugins)
