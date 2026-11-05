"""Verify temperature-dependent model predictions survive every supported round trip."""

import shutil

import numpy
import pytest

import pygaps
import pygaps.modelling as models
import pygaps.parsing as parsing
from pygaps.parsing import sqlite as pgsql

from ..modelling.conftest import MODEL_CONTEXT
from ..modelling.conftest import MODEL_DATA


@pytest.mark.parsing
@pytest.mark.parametrize('m_name', MODEL_CONTEXT)
@pytest.mark.parametrize('temperature, unit', [(77.35, 'K'), (-195.8, '°C')])
@pytest.mark.parametrize('fmt', ['json', 'csv', 'xl', 'aif', 'sqlite'])
def test_model_temperature_round_trip(m_name, temperature, unit, fmt, tmp_path):
    model = models.get_isotherm_model(
        m_name, parameters=MODEL_DATA[m_name]['test_parameters'],
        pressure_range=(0.05, 0.9), loading_range=(0.0, 10.0), rmse=0.0,
    )
    model.__init_parameters__({'temperature': 77.35})
    original = pygaps.ModelIsotherm(
        model=model, material='temperature-roundtrip', adsorbate='nitrogen',
        temperature=temperature, temperature_unit=unit, pressure_unit='bar',
        pressure_mode='relative' if model.requires_relative_pressure else 'absolute',
        loading_basis='molar', loading_unit='mmol', material_basis='mass', material_unit='g',
    )
    pressure = numpy.array([0.1, 0.3, 0.8])
    expected = original.loading_at(pressure)
    if fmt == 'sqlite':
        path = tmp_path / 'temperature.db'
        shutil.copyfile(pygaps.DATABASE, path)
        pgsql.isotherm_to_db(original, db_path=path, verbose=False)
        restored, = pgsql.isotherms_from_db(
            criteria={'material': 'temperature-roundtrip'}, db_path=path, verbose=False,
        )
    else:
        path = tmp_path / ('temperature.xlsx' if fmt == 'xl' else f'temperature.{fmt}')
        getattr(parsing, f'isotherm_to_{fmt}')(original, path=path)
        restored = getattr(parsing, f'isotherm_from_{fmt}')(path)

    assert restored.temperature == pytest.approx(77.35)
    assert restored.model.temperature == pytest.approx(77.35)
    assert restored.model.params == original.model.params
    numpy.testing.assert_allclose(restored.loading_at(pressure), expected, rtol=1e-12)
    numpy.testing.assert_allclose(restored.pressure_at(expected), pressure, rtol=1e-7)
    assert restored.spreading_pressure_at(0.5) == pytest.approx(original.spreading_pressure_at(0.5), rel=1e-12)
