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
        pressure_range=(0.05, 0.9), loading_range=(0.0, 10.0),
    )
    model.__init_parameters__({'temperature': 77.35})
    model.fit_info = {
        'residual_mode': 'relative',
        'n_points': 20, 'rmse': 0.04, 'rmse_residual_mode': 0.02, 'cost': 0.004,
    }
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
    assert restored.model.fit_info == original.model.fit_info
    assert not hasattr(restored.model, 'rmse')
    assert 'rmse' not in restored.model.to_dict()
    numpy.testing.assert_allclose(restored.loading_at(pressure), expected, rtol=1e-12)
    numpy.testing.assert_allclose(restored.pressure_at(expected), pressure, rtol=1e-7)
    assert restored.spreading_pressure_at(0.5) == pytest.approx(original.spreading_pressure_at(0.5), rel=1e-12)


@pytest.mark.parsing
@pytest.mark.parametrize('nested_rmse', [None, 0.25])
def test_legacy_rmse_migration(nested_rmse, caplog):
    fit_info = {'rmse_residual_mode': 0.2}
    if nested_rmse is not None:
        fit_info['rmse'] = nested_rmse
    old_record = {
        'name': 'Henry', 'parameters': {'K': 2}, 'rmse': '0.125', 'fit_info': fit_info,
    }
    model = models.model_from_dict(old_record)
    assert model.fit_info['rmse'] == (0.125 if nested_rmse is None else nested_rmse)
    assert model.fit_info['rmse_residual_mode'] == 0.2
    assert 'deprecated' in caplog.text
    assert not hasattr(model, 'rmse')
    assert 'rmse' not in model.to_dict()
    assert old_record['rmse'] == '0.125'
    assert fit_info == old_record['fit_info']
    assert ('rmse' in fit_info) == (nested_rmse is not None)
    caplog.clear()
    restored = models.model_from_dict(model.to_dict())
    assert restored.fit_info == model.fit_info
    assert 'deprecated' not in caplog.text


@pytest.mark.parsing
@pytest.mark.parametrize('fmt', ['json', 'csv', 'xl', 'aif', 'sqlite'])
def test_legacy_rmse_format_migration(fmt, basic_modelisotherm, tmp_path, monkeypatch, caplog):
    """Read each old format and verify the next write drops the top-level metric."""
    original = basic_modelisotherm
    legacy = original.model.to_dict()
    legacy.pop('fit_info')
    legacy['rmse'] = 0.125
    if fmt in ('json', 'sqlite'):
        monkeypatch.setattr(original.model, 'to_dict', lambda: legacy)
    if fmt == 'sqlite':
        path = tmp_path / 'legacy.db'
        shutil.copyfile(pygaps.DATABASE, path)
        pgsql.isotherm_to_db(original, db_path=path, verbose=False)
        restored, = pgsql.isotherms_from_db(db_path=path, verbose=False)
    elif fmt == 'xl':
        from openpyxl import load_workbook

        path = tmp_path / 'legacy.xlsx'
        parsing.isotherm_to_xl(original, path=path)
        workbook = load_workbook(path)
        for sheet in workbook:
            for row in sheet:
                if row[0].value == 'fit_info':
                    row[0].value = 'RMSE'
                    row[1].value = 0.125
        workbook.save(path)
        workbook.close()
        restored = parsing.isotherm_from_xl(path)
    else:
        text = getattr(parsing, f'isotherm_to_{fmt}')(original)
        if fmt == 'csv':
            text = '\n'.join(line for line in text.splitlines() if not line.startswith('fit_info,'))
            text = text.replace('pressure range,', 'rmse,0.125\npressure range,', 1)
        elif fmt == 'aif':
            from gemmi import cif

            document = cif.read_string(text)
            block = document.sole_block()
            block.find_pair_item('_pygaps_model_fit_info').erase()
            block.set_pair('_pygaps_model_rmse', '0.125')
            text = document.as_string()
        restored = getattr(parsing, f'isotherm_from_{fmt}')(text)
    assert restored.model.fit_info['rmse'] == 0.125
    assert 'deprecated' in caplog.text
    assert not hasattr(restored.model, 'rmse')
    assert 'rmse' not in restored.model.to_dict()
    if fmt in ('json', 'csv', 'aif'):
        updated = getattr(parsing, f'isotherm_to_{fmt}')(restored)
        assert 'rmse,0.125' not in updated
        assert '_pygaps_model_rmse' not in updated
        assert getattr(parsing, f'isotherm_from_{fmt}')(updated).model.fit_info['rmse'] == 0.125
