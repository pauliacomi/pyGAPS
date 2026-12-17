"""Test CoolProp interaction."""

import subprocess
import sys
import textwrap

import pytest

import pygaps
import pygaps.utilities.exceptions as pgEx


@pytest.mark.utilities
class TestCoolProp:
    """Test CoolProp interaction."""

    def test_lazy_import(self):
        """Check import order in a fresh interpreter, independent of other tests."""
        code = textwrap.dedent("""
            import sys
            import pygaps

            nitrogen = pygaps.Adsorbate.find("nitrogen")
            assert "CoolProp" not in sys.modules
            assert nitrogen.backend.T_critical() > 0
            assert "CoolProp" in sys.modules
        """)
        subprocess.run([sys.executable, "-c", code], check=True, timeout=120)

    def test_backend_change(self):
        """Test if backend can change."""
        previous_backend = pygaps.thermodynamic_backend()
        pygaps.backend_use_refprop()
        assert previous_backend != pygaps.thermodynamic_backend()
        pygaps.backend_use_coolprop()
        assert previous_backend == pygaps.thermodynamic_backend()

    def test_backend_names_coolprop(self):
        """Test if CoolProp can be called for database adsorbates."""
        for adsorbate in pygaps.ADSORBATE_LIST:
            try:
                adsorbate.backend.molar_mass()
            except pgEx.ParameterError:
                pass

    def test_backend_names_refprop(self):
        """Test if RERFPROP can be called for database adsorbates."""
        import CoolProp

        version = CoolProp.CoolProp.get_global_param_string("REFPROP_version")
        if version == 'n/a':
            pass
        else:
            pygaps.backend_use_refprop()
            for adsorbate in pygaps.ADSORBATE_LIST:
                try:
                    adsorbate.backend.molar_mass()
                except pgEx.ParameterError:
                    pass
                except ValueError:
                    pass
            pygaps.backend_use_coolprop()
