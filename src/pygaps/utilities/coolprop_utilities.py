"""Utilities for interacting with the CoolProp backend."""

from functools import cached_property
from importlib.util import find_spec

from pygaps import logger


class _LazyCoolProp:
    """Defer CoolProp's fluid database initialization until first use."""

    @cached_property
    def _module(self):
        import CoolProp

        logger.debug(f"CoolProp version is '{CoolProp.__version__}'")
        return CoolProp

    def __getattr__(self, name):
        return getattr(self._module, name)


CP = _LazyCoolProp() if find_spec("CoolProp") is not None else None

#: The backend which CoolProp uses, normally either HEOS or REFPROP.
COOLPROP_BACKEND = 'HEOS'


def thermodynamic_backend():
    """Return the equation of state backend currently used by CoolProp."""
    return COOLPROP_BACKEND


def backend_use_refprop():
    """Switch the equation of state used to REFPROP. User should have REFPROP installed."""
    global COOLPROP_BACKEND
    COOLPROP_BACKEND = 'REFPROP'
    logger.info("Switched to CoolProp REFPROP backend.")


def backend_use_coolprop():
    """Switch the equation of state used to HEOS (CoolProp)."""
    global COOLPROP_BACKEND
    COOLPROP_BACKEND = 'HEOS'
    logger.info("Switched to CoolProp HEOS backend.")
