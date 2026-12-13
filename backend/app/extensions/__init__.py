"""Versioned, provider-neutral extension API for local lifnaEnergy installs."""

from .contracts import EXTENSION_API_VERSION, ExtensionManifest, ProviderExtension
from .registry import ExtensionRegistry

__all__ = ["EXTENSION_API_VERSION", "ExtensionManifest", "ExtensionRegistry", "ProviderExtension"]
