"""Compatibility re-export: the contract now lives in the public plugin SDK.

Plugin authors import from :mod:`lifna_energy.sdk`; core code may keep using this
module.
"""
from lifna_energy.sdk.contracts import *  # noqa: F401,F403
from lifna_energy.sdk.contracts import __all__  # noqa: F401
