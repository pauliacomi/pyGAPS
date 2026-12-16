"""
Test enth_sorp_whittaker module
"""

import numpy as np
import pytest

import pygaps.characterisation.enth_sorp_whittaker as we
import pygaps.modelling as pgm
import pygaps.parsing as pgp
from pygaps.utilities.exceptions import ParameterError

from .conftest import DATA_WHITTAKER

loading = np.linspace(0.1, 20, 100)


@pytest.mark.characterisation
class TestWhittakerEnthalpy:
    def test_copy_preserves_loading_definition(self, basic_pointisotherm):
        basic_pointisotherm.loading_definition = 'excess'
        converted = we.copy_convert_isotherm(basic_pointisotherm)
        assert converted.loading_definition == 'excess'

    @pytest.mark.parametrize('residual_mode', ['absolute', 'relative', 'log'])
    def test_whittaker_uncertainty_loading_units(self, residual_mode, data_whittaker_path):
        results = []
        for unit, target in (('mol', 0.001), ('mmol', 1)):
            source = pgp.isotherm_from_aif(data_whittaker_path / DATA_WHITTAKER['example1']['file'])
            source.convert_pressure(mode_to='absolute', unit_to='Pa')
            source.convert_loading(basis_to='molar', unit_to=unit)
            fitted = pgm.model_iso(source, model='Toth', residual_mode=residual_mode)
            result = we.enthalpy_sorption_whittaker(fitted, loading=[target])
            normalized_rmse = fitted.model.fit_info['rmse'] / np.ptp(fitted.model.loading_range)
            expected = we.stderr_estimate(
                len(fitted.model.params), normalized_rmse, result['enthalpy_sorption'],
            )
            np.testing.assert_allclose(result['std_errs'], expected, rtol=1e-12)
            results.append(result)
        np.testing.assert_allclose(results[0]['enthalpy_sorption'], results[1]['enthalpy_sorption'], rtol=1e-4)
        np.testing.assert_allclose(results[0]['std_errs'], results[1]['std_errs'], rtol=1e-4)

    @pytest.mark.parametrize('rmse', [None, np.nan, np.inf, -1])
    def test_whittaker_invalid_rmse(self, rmse, data_whittaker_path):
        source = pgp.isotherm_from_aif(data_whittaker_path / DATA_WHITTAKER['example1']['file'])
        source.convert_pressure(mode_to='absolute', unit_to='Pa')
        fitted = pgm.model_iso(source, model='Toth')
        fitted.model.fit_info = {'rmse_residual_mode': 0.1}
        if rmse is not None:
            fitted.model.fit_info['rmse'] = rmse
        with pytest.raises(ParameterError, match='refit the model'):
            we.enthalpy_sorption_whittaker(fitted, loading=[1])

    @pytest.mark.parametrize('loading_range', [(1, 1), (2, 1), (0, np.inf)])
    def test_whittaker_invalid_loading_range(self, loading_range, data_whittaker_path):
        source = pgp.isotherm_from_aif(data_whittaker_path / DATA_WHITTAKER['example1']['file'])
        source.convert_pressure(mode_to='absolute', unit_to='Pa')
        fitted = pgm.model_iso(source, model='Toth')
        fitted.model.loading_range = loading_range
        with pytest.raises(ParameterError, match='positive fitted loading range'):
            we.enthalpy_sorption_whittaker(fitted, loading=[1])

    @pytest.mark.parametrize('testdata', DATA_WHITTAKER.values())
    def test_whittaker_point(self, testdata, data_whittaker_path):
        """Whittaker method with PointIsotherm"""
        isotherm = pgp.isotherm_from_aif(data_whittaker_path / testdata['file'])
        local_loading = [1]
        res = we.enthalpy_sorption_whittaker(isotherm, model="Toth", loading=local_loading)
        res_enth = res['enthalpy_sorption']
        ref_enth = testdata['ref_enth']
        assert np.isclose(res_enth, ref_enth, rtol=0.1, atol=0.01)

    @pytest.mark.parametrize('testdata', DATA_WHITTAKER.values())
    def test_whittaker_model(self, testdata, data_whittaker_path):
        """Whittaker method with ModelIsotherm."""
        isotherm = pgp.isotherm_from_aif(data_whittaker_path / testdata['file'])
        isotherm.convert_pressure(mode_to="absolute", unit_to="Pa")
        model_isotherm = pgm.model_iso(
            isotherm,
            branch='ads',
            model='Toth',
            verbose=True,
        )
        local_loading = [1]
        res = we.enthalpy_sorption_whittaker(model_isotherm, loading=local_loading)
        res_enth = res['enthalpy_sorption']
        ref_enth = testdata['ref_enth']
        assert np.isclose(res_enth, ref_enth, rtol=0.1, atol=0.01)

    @pytest.mark.parametrize('testdata', DATA_WHITTAKER.values())
    def test_whittaker_fullrange(self, testdata, data_whittaker_path):
        """Whittaker method over a full loading range."""
        isotherm = pgp.isotherm_from_aif(data_whittaker_path / testdata['file'])
        isotherm.convert_pressure(mode_to="absolute", unit_to="Pa")

        model_isotherms = {}
        for model in pgm._WHITTAKER_MODELS:
            model_isotherm = pgm.model_iso(
                isotherm,
                branch='ads',
                model=model,
                verbose=True,
            )
            model_isotherms[model] = model_isotherm

        with pytest.raises(KeyError):
            we.enthalpy_sorption_whittaker(isotherm=model_isotherms['Henry'], loading=loading)

        for model in pgm._WHITTAKER_MODELS:
            we.enthalpy_sorption_whittaker(isotherm=model_isotherms[model], loading=loading)
