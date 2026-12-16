"""Tests relating to isosteric enthalpy calculations.

All functions in /calculations/isosteric_enthalpy.py are tested here.
The purposes are:

    - testing the user-facing API function (isosteric_enthalpy)
    - testing individual low level functions against known results.

Functions are tested against pre-calculated values on real isotherms.
All pre-calculated data for characterisation can be found in the
/.conftest file together with the other isotherm parameters.
"""

import numpy as np
import pytest
from numpy import average
from numpy import isclose
from scipy import constants

import pygaps
import pygaps.characterisation.enth_sorp_clapeyron as ie
import pygaps.parsing as pgp
import pygaps.utilities.exceptions as pgEx

from ..test_utils import mpl_cleanup
from .conftest import DATA_ISOSTERIC


def synthetic_isotherms(loadings=(1, 2, 3)):
    """Construct linear isotherms with a known, constant isosteric heat."""
    return [
        pygaps.PointIsotherm(
            pressure=np.asarray(loadings) * 0.01 * np.exp(
                25000 / constants.gas_constant * (1 / 280 - 1 / temperature)
            ),
            loading=loadings,
            branch='ads',
            material='enthalpy-test',
            adsorbate='carbon dioxide',
            temperature=temperature,
            pressure_mode='absolute',
            pressure_unit='bar',
            loading_basis='molar',
            loading_unit='mmol',
            material_basis='mass',
            material_unit='g',
        )
        for temperature in (280, 290, 300)
    ]


@pytest.mark.characterisation
class TestEnthalpySorptionClapeyron:
    """Tests isosteric enthalpy calculations."""

    def test_iso_enthalpy_checks(self, use_material, data_isosteric_path):
        """Checks for built-in safeguards."""
        isotherms = []

        # load test data
        for sample in DATA_ISOSTERIC.values():
            filepath = data_isosteric_path / sample['file']
            isotherm = pgp.isotherm_from_json(filepath)
            isotherms.append(isotherm)

        # Will raise a "requires more than one isotherm error"
        with pytest.raises(pgEx.ParameterError):
            ie.enthalpy_sorption_clapeyron([isotherms[0]])

        # Will raise a "requires isotherms on the same material error"
        isotherms[0].material = 'Test'
        with pytest.raises(pgEx.ParameterError):
            ie.enthalpy_sorption_clapeyron(isotherms)
        isotherms[0].material = isotherms[1].material

        # Will raise a "requires isotherm on the same basis error"
        isotherms[0].convert_material(basis_to='volume', unit_to='cm3')
        with pytest.raises(pgEx.ParameterError):
            ie.enthalpy_sorption_clapeyron(isotherms)

    def test_iso_enthalpy(self, data_isosteric_path):
        """Test calculation with several model isotherms."""
        isotherms = []

        for sample in DATA_ISOSTERIC.values():
            filepath = data_isosteric_path / sample['file']
            isotherm = pgp.isotherm_from_json(filepath)
            isotherms.append(isotherm)

        result_dict = ie.enthalpy_sorption_clapeyron(isotherms)

        assert isclose(average(result_dict['isosteric_enthalpy']), 29, 0.5)

    @mpl_cleanup
    def test_iso_enthalpy_output(self, data_isosteric_path):
        """Test verbosity."""
        isotherms = []

        for sample in DATA_ISOSTERIC.values():
            filepath = data_isosteric_path / sample['file']
            isotherm = pgp.isotherm_from_json(filepath)
            isotherms.append(isotherm)

        ie.enthalpy_sorption_clapeyron(isotherms, verbose=True)

    @pytest.mark.parametrize('model', [False, True])
    @pytest.mark.parametrize('mode', ['relative', 'relative%'])
    def test_pressure_units_and_relative_pressure(self, model, mode):
        isotherms = synthetic_isotherms()
        isotherms[1].convert_pressure(unit_to='Pa')
        isotherms[2].convert_pressure(mode_to=mode)
        if model:
            isotherms = [pygaps.ModelIsotherm.from_pointisotherm(iso, model='Henry') for iso in isotherms]

        result = ie.enthalpy_sorption_clapeyron(isotherms, loading_points=[1.5, 2.0, 2.5])
        np.testing.assert_allclose(result['isosteric_enthalpy'], 25, rtol=1e-6)

    def test_loading_and_material_unit_conversion(self):
        isotherms = synthetic_isotherms()
        isotherms[1].convert_loading(unit_to='mol')
        isotherms[2].convert_material(unit_to='kg')
        result = ie.enthalpy_sorption_clapeyron(isotherms, loading_points=[1, 2, 3])
        np.testing.assert_allclose(result['isosteric_enthalpy'], 25)

    def test_relative_pressure_without_saturation_pressure_fails(self):
        isotherms = synthetic_isotherms()
        isotherms[2].temperature = 350
        isotherms[2].pressure_mode = 'relative'
        isotherms[2].pressure_unit = None
        with pytest.raises(pgEx.CalculationError):
            ie.enthalpy_sorption_clapeyron(isotherms, loading_points=[2])

    def test_adsorbate_identity(self):
        isotherms = synthetic_isotherms()
        isotherms[1].adsorbate = 'CO2'
        np.testing.assert_allclose(
            ie.enthalpy_sorption_clapeyron(isotherms, loading_points=[2])['isosteric_enthalpy'], [25]
        )
        isotherms[1].adsorbate = 'nitrogen'
        with pytest.raises(pgEx.ParameterError, match='same adsorbate'):
            ie.enthalpy_sorption_clapeyron(isotherms)

    def test_narrow_overlap_is_inset_by_width(self):
        isotherms = synthetic_isotherms((2, 2.005, 2.01))
        result = ie.enthalpy_sorption_clapeyron(isotherms)
        assert result['loading'][0] == pytest.approx(2.0001)
        assert result['loading'][-1] == pytest.approx(2.0099)
        np.testing.assert_allclose(result['isosteric_enthalpy'], 25)

    def test_single_point_overlap_requires_explicit_loading(self):
        first = synthetic_isotherms((1, 2, 3))[0]
        second = synthetic_isotherms((3, 4, 5))[2]
        with pytest.raises(pgEx.ParameterError, match='positive width'):
            ie.enthalpy_sorption_clapeyron([first, second])
        result = ie.enthalpy_sorption_clapeyron([first, second], loading_points=[3])
        np.testing.assert_allclose(result['isosteric_enthalpy'], 25)

    @pytest.mark.parametrize('model', [False, True])
    def test_rejects_nonoverlap_and_explicit_extrapolation(self, model):
        isotherms = synthetic_isotherms()
        if model:
            isotherms = [pygaps.ModelIsotherm.from_pointisotherm(iso, model='Henry') for iso in isotherms]
        with pytest.raises(pgEx.ParameterError, match='common loading range'):
            ie.enthalpy_sorption_clapeyron(isotherms, loading_points=[0.5])

        other = synthetic_isotherms((4, 5, 6))[0]
        other.temperature = 300
        if model:
            other = pygaps.ModelIsotherm.from_pointisotherm(other, model='Henry')
        with pytest.raises(pgEx.ParameterError, match='no common loading range'):
            ie.enthalpy_sorption_clapeyron([isotherms[0], other])

    @pytest.mark.parametrize('loading', [[], [np.nan], [np.inf], [[1, 2]], ['invalid']])
    def test_rejects_invalid_loading_points(self, loading):
        with pytest.raises(pgEx.ParameterError, match='Loading points'):
            ie.enthalpy_sorption_clapeyron(synthetic_isotherms(), loading_points=loading)

    def test_rejects_missing_branch_and_nonpositive_pressure(self):
        isotherms = synthetic_isotherms()
        with pytest.raises(pgEx.ParameterError, match='branch'):
            ie.enthalpy_sorption_clapeyron(isotherms, branch='des')

        isotherms[0].data_raw.loc[0, 'pressure'] = 0
        with pytest.raises(pgEx.ParameterError, match='finite positive'):
            ie.enthalpy_sorption_clapeyron(isotherms, loading_points=[1])

    def test_rejects_repeated_temperatures_including_replicates(self):
        isotherms = synthetic_isotherms()
        isotherms[2].temperature = isotherms[1].temperature
        with pytest.raises(pgEx.ParameterError, match='repeated temperatures'):
            ie.enthalpy_sorption_clapeyron(isotherms)


@pytest.mark.characterisation
@pytest.mark.parametrize(
    'pressures, temperatures',
    [
        ([], [280, 300]),
        ([[]], [280, 300]),
        ([1, 2], [280, 300]),
        ([[1, 2], [1]], [280, 300]),
        ([[1, 2, 3]], [280, 300]),
        ([[0, 1]], [280, 300]),
        ([[-1, 1]], [280, 300]),
        ([[np.nan, 1]], [280, 300]),
        ([[np.inf, 1]], [280, 300]),
        ([[1, 2]], []),
        ([[1, 2]], [280]),
        ([[1, 2]], [280, 280]),
        ([[1, 2, 3]], [280, 300, 300]),
        ([[1, 2]], [0, 300]),
        ([[1, 2]], [280, np.nan]),
        ([[1, 2]], [280, np.inf]),
        ([[1, 2]], [[280, 300]]),
        ([[1, 2]], [np.nextafter(0, 1), 300]),
    ],
)
def test_raw_rejects_invalid_inputs(pressures, temperatures):
    with pytest.raises(pgEx.ParameterError):
        ie.isosteric_enthalpy_raw(pressures, temperatures)


@pytest.mark.characterisation
def test_raw_exact_heat():
    temperatures = np.array([280, 290, 300])
    pressures = np.array([0.01, 0.02])[:, np.newaxis] * np.exp(
        25000 / constants.gas_constant * (1 / 280 - 1 / temperatures)
    )
    heat, slopes, correlation, _ = ie.isosteric_enthalpy_raw(pressures, temperatures)
    np.testing.assert_allclose(heat, 25)
    np.testing.assert_allclose(slopes, -25000 / constants.gas_constant)
    np.testing.assert_allclose(correlation, -1)
