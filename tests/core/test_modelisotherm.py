"""Tests relating to the ModelIsotherm class."""

from inspect import signature

import numpy
import pandas
import pytest
from pandas.testing import assert_series_equal
from scipy import optimize
from scipy.optimize import Bounds

import pygaps
import pygaps.modelling as pgm
import pygaps.parsing as pgp
import pygaps.utilities.exceptions as pgEx
from pygaps.modelling._model_math import _model_selection_score

from ..characterisation.conftest import DATA
from ..modelling.conftest import MODEL_CONTEXT
from ..modelling.conftest import MODEL_DATA
from ..test_utils import mpl_cleanup
from .conftest import LOADING_AT_PARAM
from .conftest import LOADING_PARAM
from .conftest import PRESSURE_AT_PARAM
from .conftest import PRESSURE_PARAM


@pytest.fixture
def langmuir_pointisotherm():
    pressure = numpy.geomspace(0.001, 10, 64)
    loading = 5 * 3 * pressure / (1 + 3 * pressure)
    return pygaps.PointIsotherm(
        pressure=pressure,
        loading=loading,
        material='carbon',
        adsorbate='nitrogen',
        temperature=77,
        pressure_mode='absolute',
        pressure_unit='bar',
        loading_basis='molar',
        loading_unit='mmol',
        material_basis='mass',
        material_unit='g',
    )


@pytest.mark.core
class TestModelConvenience:
    """Test the convenience model function."""

    def test_model_isotherm(self, basic_pointisotherm):
        pgm.model_iso(basic_pointisotherm, model="Henry")

    def test_fitting_interfaces_have_no_sigma(self):
        for fitting_function in (
            pgm.model_iso,
            pygaps.ModelIsotherm,
            pygaps.ModelIsotherm.from_isotherm,
            pygaps.ModelIsotherm.from_pointisotherm,
            pygaps.ModelIsotherm.guess,
            pgm.IsothermBaseModel.fit,
            pgm.get_isotherm_model('Virial').fit,
        ):
            assert 'sigma' not in signature(fitting_function).parameters


@pytest.mark.core
class TestModelIsotherm:
    """Test the ModelIsotherm class."""

    def test_selection_score_formulae(self):
        pressure = numpy.array([0.1, 0.3, 0.6, 1, 2, 4])
        loading = numpy.array([0.3, 0.7, 1.4, 2.2, 4.1, 8.3])
        model = pgm.get_isotherm_model(
            'Henry', parameters={'K': 2}, fit_info={'rmse_residual_mode': 123},
        )
        errors = model.loading(pressure) - loading
        rmse = _model_selection_score(model, pressure, loading, 'rmse')
        assert rmse == pytest.approx(numpy.sqrt(numpy.mean(errors**2)))
        assert _model_selection_score(model, pressure, loading, 'legacy') == 123
        # One curve parameter plus the estimated Gaussian variance.
        n, k = len(loading), 2
        expected = n * numpy.log(numpy.mean(errors**2)) + 2 * k + 2 * k * (k + 1) / (n - k - 1)
        assert _model_selection_score(model, pressure, loading, 'aicc') == pytest.approx(expected)
        with pytest.raises(pgEx.CalculationError, match='more than 3'):
            _model_selection_score(model, pressure[:3], loading[:3], 'aicc')
        with pytest.raises(pgEx.ParameterError, match='zero residual variance'):
            _model_selection_score(model, pressure, model.loading(pressure), 'aicc')
        huge = _model_selection_score(model, pressure * 1e150, loading * 1e150, 'aicc')
        assert huge == pytest.approx(expected + n * 2 * numpy.log(1e150))

    def test_selection_common_loading_and_legacy(self, isotherm_parameters, monkeypatch, caplog):
        pressure = numpy.geomspace(0.01, 10, 32)
        reference = pgm.get_isotherm_model('FHVST', parameters={'n_m': 5, 'K': 3, 'a1v': 0.5})
        loading = reference.loading(pressure)
        original = pgm.IsothermBaseModel.fit

        def capture(model, *args, **kwargs):
            original(model, *args, **kwargs)
            # Deliberately misleading fit-objective metrics must not affect common scoring.
            model.fit_info['rmse_residual_mode'] = 0 if model.name == 'Henry' else 100

        monkeypatch.setattr(pgm.IsothermBaseModel, 'fit', capture)
        monkeypatch.setattr('pygaps.graphing.model_graphs.plot_model_guesses', lambda *args: None)
        for criterion in ('rmse', 'legacy', 'aicc'):
            caplog.clear()
            fitted = pygaps.ModelIsotherm.guess(
                pressure=pressure, loading=loading, models=['Henry', 'FHVST'],
                selection_criterion=criterion, verbose=True, **isotherm_parameters,
            )
            assert fitted.model.name == ('Henry' if criterion == 'legacy' else 'FHVST')
            basis = 'fit-residual' if criterion == 'legacy' else 'loading'
            assert f"Model selection ({criterion}, score-basis={basis})" in caplog.text
            assert 'selection' not in fitted.model.fit_info
            assert 'selection' not in fitted.model.to_dict()['fit_info']
            assert 'selection_criterion' not in fitted.properties
            if criterion == 'rmse':
                for name in ('Henry', 'FHVST'):
                    model = fitted.model if name == 'FHVST' else pgm.get_isotherm_model(
                        'Henry', parameters={'K': numpy.dot(pressure, loading) / numpy.dot(pressure, pressure)},
                    )
                    expected = numpy.sqrt(numpy.mean((model.loading(pressure) - loading)**2))
                    line = next(record.message for record in caplog.records if record.message.startswith(f"  {name}: score="))
                    score = float(line.split('score=')[1].split(',')[0])
                    assert score == pytest.approx(expected, abs=1e-8)
                    assert 'observations=32' in line
            if criterion == 'aicc':
                assert 'FHVST loading-based AICc is approximate' in caplog.text
                assert 'Henry loading-based AICc is approximate' not in caplog.text

    def test_selection_aicc_near_ties_and_caveats(self, isotherm_parameters, monkeypatch, caplog):
        pressure = numpy.linspace(0.1, 1, 20)
        loading = 2 * pressure
        n = len(loading)
        penalty = lambda k: 2 * k + 2 * k * (k + 1) / (n - k - 1)
        ratio = numpy.exp((-1 - penalty(3) + penalty(2)) / (2 * n))

        def fit(model, *args, **kwargs):
            model.params = {key: 1 for key in model.param_names}
            model.fit_info = {'rmse': 1, 'residual_mode': kwargs.get('residual_mode') or 'absolute'}

        monkeypatch.setattr(pgm.IsothermBaseModel, 'fit', fit)
        monkeypatch.setattr('pygaps.graphing.model_graphs.plot_model_guesses', lambda *args: None)
        monkeypatch.setattr(type(pgm.get_isotherm_model('Henry')), 'loading', lambda self, p: 2 * p + 0.01)
        monkeypatch.setattr(type(pgm.get_isotherm_model('Langmuir')), 'loading', lambda self, p: 2 * p + 0.01 * ratio)
        for mode, loss, approximate in ((None, 'linear', False), ('relative', 'linear', True), (None, 'soft_l1', True)):
            caplog.clear()
            fitted = pygaps.ModelIsotherm.guess(
                pressure=pressure, loading=loading, models=['Henry', 'Langmuir'],
                residual_mode=mode, optimization_params={'loss': loss},
                selection_criterion='aicc', verbose=True, **isotherm_parameters,
            )
            assert fitted.model.name == 'Langmuir'
            assert 'AICc near-ties (delta < 2) with Langmuir: Henry.' in caplog.text
            for name, expected_delta in (('Henry', 1), ('Langmuir', 0)):
                line = next(record.message for record in caplog.records if record.message.startswith(f"  {name}: score="))
                assert float(line.split('delta=')[1]) == pytest.approx(expected_delta)
            assert ('fitting objective' in caplog.text) == approximate

    def test_selection_failure_isolation_and_validation(self, isotherm_parameters, monkeypatch, caplog):
        pressure = numpy.linspace(0.1, 1, 8)
        loading = 2 * pressure

        def fit(model, *args, **kwargs):
            if model.name == 'Toth':
                raise pgEx.ParameterError('candidate-specific invalid bounds')
            model.params = {key: 1 for key in model.param_names}
            model.fit_info = {'rmse': 0.1, 'residual_mode': 'absolute'}

        monkeypatch.setattr(pgm.IsothermBaseModel, 'fit', fit)
        monkeypatch.setattr(
            type(pgm.get_isotherm_model('Langmuir')), 'loading',
            lambda self, p: numpy.full_like(p, numpy.nan),
        )
        options = dict(pressure=pressure, loading=loading, **isotherm_parameters)
        fitted = pygaps.ModelIsotherm.guess(models=['Toth', 'Langmuir', 'DR', 'Henry'], **options)
        assert fitted.model.name == 'Henry'
        assert 'selection' not in fitted.model.fit_info
        assert 'Modelling using Toth failed: candidate-specific invalid bounds' in caplog.text
        assert 'Cannot score Langmuir:' in caplog.text
        assert 'Skipping DR:' in caplog.text
        assert 'Model selection (' not in caplog.text

        monkeypatch.setattr('pygaps.graphing.model_graphs.plot_model_guesses', lambda *args: None)
        pygaps.ModelIsotherm.guess(models=['Toth', 'Langmuir', 'DR', 'Henry'], verbose=True, **options)
        for status in ('Toth: failed:', 'Langmuir: unscorable:', 'DR: skipped:', 'Henry: score='):
            assert f"  {status}" in caplog.text
        with pytest.raises(pgEx.CalculationError, match='candidate-specific invalid bounds'):
            pygaps.ModelIsotherm.guess(models=['Toth', 'Langmuir'], **options)
        with pytest.raises(pgEx.ParameterError, match='zero residual variance'):
            pygaps.ModelIsotherm.guess(
                pressure=pressure, loading=pressure, models=['Henry', 'Langmuir'],
                selection_criterion='aicc', **isotherm_parameters,
            )
        for overrides in (
            {'selection_criterion': 'invalid'}, {'residual_mode': ''},
            {'optimization_params': {'typo': 1}},
        ):
            with pytest.raises(pgEx.ParameterError):
                pygaps.ModelIsotherm.guess(models=['Henry'], **options, **overrides)

    def test_selection_entrypoints_and_branch_alignment(
        self, langmuir_pointisotherm, isotherm_parameters, monkeypatch, caplog,
    ):
        source = langmuir_pointisotherm
        monkeypatch.setattr('pygaps.graphing.model_graphs.plot_model_guesses', lambda *args: None)
        for fit in (
            pgm.model_iso(source, model=['Henry', 'Langmuir'], selection_criterion='aicc', verbose=True),
            pygaps.ModelIsotherm.from_pointisotherm(
                source, model=['Henry', 'Langmuir'], selection_criterion='legacy', verbose=True,
            ),
        ):
            assert 'selection' not in fit.model.fit_info
        assert 'Model selection (aicc, score-basis=loading)' in caplog.text
        assert 'Model selection (legacy, score-basis=fit-residual)' in caplog.text
        single = pgm.model_iso(source, model='Henry', selection_criterion='aicc')
        assert 'selection_criterion' not in single.properties
        assert 'selection' not in single.model.fit_info

        data = pandas.DataFrame(
            {'p': [0.2, 1, 0.4, 0.8], 'n': [0.5, 2.2, 0.9, 1.5], 'branch': [0, 0, 1, 1]},
            index=[9, 3, 9, 2],
        )
        caplog.clear()
        fitted = pygaps.ModelIsotherm.guess(
            isotherm_data=data, pressure=[100], loading=[100], pressure_key='p', loading_key='n',
            branch='des', models=['Henry'], verbose=True, **isotherm_parameters,
        )
        p, n = numpy.array([0.4, 0.8]), numpy.array([0.9, 1.5])
        expected_k = numpy.dot(p, n) / numpy.dot(p, p)
        assert fitted.model.params['K'] == pytest.approx(expected_k)
        line = next(record.message for record in caplog.records if record.message.startswith("  Henry: score="))
        assert 'observations=2' in line
        assert float(line.split('score=')[1].split(',')[0]) == pytest.approx(
            numpy.sqrt(numpy.mean((fitted.model.loading(p) - n)**2)),
        )

    def test_selection_rejects_partial_virial_inverse(self, isotherm_parameters, caplog):
        pressure = numpy.geomspace(0.01, 10, 40)
        loading = pressure * (
            1 + 0.2 * numpy.sin(numpy.log10(pressure))
            + 0.05 * numpy.random.default_rng(0).normal(size=40)
        )
        for names in (['Henry', 'Virial'], ['Virial', 'Henry']):
            caplog.clear()
            fitted = pygaps.ModelIsotherm.guess(
                pressure=pressure, loading=loading, models=names, **isotherm_parameters,
            )
            assert fitted.model.name == 'Henry'
            assert 'Cannot score Virial:' in caplog.text
            assert 'every observed pressure' in caplog.text
            assert fitted.model.fit_info['n_points'] == len(loading)
        caplog.clear()
        legacy = pygaps.ModelIsotherm.guess(
            pressure=pressure, loading=loading, models=['Henry', 'Virial'],
            selection_criterion='legacy', **isotherm_parameters,
        )
        assert legacy.model.name in ('Henry', 'Virial')
        assert 'Cannot score' not in caplog.text
        assert 'selection' not in legacy.model.fit_info

    def test_residual_options_entrypoints(self, langmuir_pointisotherm):
        source = langmuir_pointisotherm
        data = source.data(branch='ads')
        pressure = data[source.pressure_key].to_numpy()
        loading = data[source.loading_key].to_numpy()
        options = {'model': 'Henry', 'residual_mode': 'relative'}
        expected = numpy.sum(pressure / loading) / numpy.sum((pressure / loading)**2)
        fitted = [
            pgm.model_iso(source, **options),
            pygaps.ModelIsotherm.from_pointisotherm(source, **options),
            pygaps.ModelIsotherm.from_isotherm(source, pressure=pressure, loading=loading, **options),
            pygaps.ModelIsotherm(pressure=pressure, loading=loading, **source.to_dict(), **options),
            pygaps.ModelIsotherm.guess(pressure=pressure, loading=loading, models=['Henry'],
                                      residual_mode='relative', **source.to_dict()),
            pgm.model_iso(source, model=['Henry'], residual_mode='relative'),
        ]
        for isotherm in fitted:
            assert isotherm.model.params['K'] == pytest.approx(expected)
            assert isotherm.model.fit_info['residual_mode'] == 'relative'
        with pytest.raises(pgEx.ParameterError, match='require observations'):
            pygaps.ModelIsotherm(model=fitted[0].model, residual_mode='log', **source.to_dict())

    def test_residual_branch_alignment(self, isotherm_parameters):
        data = pandas.DataFrame(
            {'pressure': [0.2, 1, 0.4, 0.8], 'loading': [0.5, 2.2, 0.9, 1.5], 'branch': [0, 0, 1, 1]},
            index=[9, 3, 9, 2],
        )
        for branch, mask in (('ads', [True, True, False, False]), ('des', [False, False, True, True])):
            fitted = pygaps.ModelIsotherm(
                isotherm_data=data, pressure_key='pressure', loading_key='loading',
                branch=branch, model='Henry', residual_mode='relative', **isotherm_parameters,
            )
            p, n = data['pressure'].to_numpy()[mask], data['loading'].to_numpy()[mask]
            expected = numpy.sum(p / n) / numpy.sum((p / n)**2)
            assert fitted.model.params['K'] == pytest.approx(expected)
            assert fitted.model.fit_info['n_points'] == 2

    def test_automatic_candidates_optimizer_bounds(self, isotherm_parameters, monkeypatch):
        reference = pgm.get_isotherm_model('FHVST', parameters={'n_m': 30, 'K': 2, 'a1v': 0})
        loading = numpy.geomspace(0.001, 24, 64)
        pressure = reference.pressure(loading)
        original = pgm.IsothermBaseModel.fit_leastsq
        least_squares = optimize.least_squares
        starts = []

        def legacy_least_squares(**kwargs):
            assert not isinstance(kwargs['bounds'], Bounds)
            return least_squares(**kwargs)

        def capture(model, args):
            starts.append(args['x0'].copy())
            return original(model, args)

        monkeypatch.setattr(pgm.IsothermBaseModel, 'fit_leastsq', capture)
        monkeypatch.setattr(optimize, 'least_squares', legacy_least_squares)
        lower, upper = [0, 0, -0.1], [numpy.inf, numpy.inf, 0.1]
        for bounds in ((lower, upper), Bounds(lower, upper)):
            starts.clear()
            fitted = pygaps.ModelIsotherm(
                pressure=pressure, loading=loading, model='FHVST',
                optimization_params={'bounds': bounds, 'max_nfev': 3000}, **isotherm_parameters,
            )
            assert len(starts) == 2
            assert all(-0.1 < start[2] < 0.1 for start in starts)
            numpy.testing.assert_allclose(fitted.model.pressure(loading), pressure, rtol=1e-5)
        starts.clear()
        positive = pgm.get_isotherm_model('FHVST', parameters={'n_m': 30, 'K': 2, 'a1v': 0.3})
        pygaps.ModelIsotherm(
            pressure=positive.pressure(loading), loading=loading, model='FHVST',
            optimization_params={'bounds': ([0, 0, 0.2], [numpy.inf, numpy.inf, 0.4])},
            **isotherm_parameters,
        )
        assert len(starts) == 2
        assert all(0.2 < start[2] < 0.4 for start in starts)
        starts.clear()
        pgm.get_isotherm_model(
            'FHVST', pressure_range=(min(pressure), max(pressure)),
            loading_range=(min(loading), max(loading)),
        ).fit(
            pressure, loading, {'n_m': 30, 'K': 2, 'a1v': 0},
            {'bounds': (lower, upper)},
            initial_guesses=[
                {'n_m': 30, 'K': 2, 'a1v': 1},
                {'n_m': 30, 'K': 2, 'a1v': 2},
            ],
        )
        assert len(starts) == 1
        starts.clear()
        pygaps.ModelIsotherm(
            pressure=pressure, loading=loading, model='FHVST',
            optimization_params={'bounds': (lower, upper), 'x0': [30, 2, 0]}, **isotherm_parameters,
        )
        assert len(starts) == 1
        numpy.testing.assert_array_equal(starts[0], [30, 2, 0])

    @pytest.mark.parametrize('name', ['Quadratic', 'ChemiPhysisorption', 'FHVST'])
    def test_automatic_start_candidates(self, name, isotherm_parameters, monkeypatch):
        parameters = dict(MODEL_DATA[name]['test_parameters'])
        if name == 'ChemiPhysisorption':
            parameters.update(K1=0.2, K2=5, Ea=1000)
        context = MODEL_CONTEXT.get(name, {})
        cases = {
            'Quadratic': ({}, {'Ka': 3, 'Kb': 0.2}),
            'ChemiPhysisorption': ({}, {'K1': 5, 'K2': 0.2}),
            'FHVST': ({}, {'a1v': -0.5}),
        }
        for overrides in cases[name]:
            reference = pgm.get_isotherm_model(name, parameters={**parameters, **overrides}, **context)
            native = numpy.geomspace(0.001, 24 if name == 'FHVST' else 100, 64)
            response = getattr(reference, reference.calculates)(native)
            pressure, loading = (native, response) if reference.calculates == 'loading' else (response, native)
            metadata = dict(isotherm_parameters)
            if context:
                metadata.update(temperature=context['temperature'], temperature_unit='K')
            for noisy in (False, True):
                observed = response.copy()
                if noisy:
                    observed *= 1 + numpy.random.default_rng(942).normal(0, 0.001, len(native))
                p, n = (native, observed) if reference.calculates == 'loading' else (observed, native)
                fitted = pygaps.ModelIsotherm(pressure=p[::-1], loading=n[::-1], model=name, **metadata)
                predicted = getattr(fitted.model, reference.calculates)(native)
                assert numpy.max(numpy.abs(predicted - response)) / numpy.ptp(response) < (0.005 if noisy else 1e-5)

        reference = pgm.get_isotherm_model(name, parameters=parameters, **context)
        calls = []
        original = pgm.IsothermBaseModel.fit_leastsq

        def capture(model, args):
            calls.append(args['x0'])
            return original(model, args)

        monkeypatch.setattr(pgm.IsothermBaseModel, 'fit_leastsq', capture)
        for options in (
            {'param_guess': parameters},
            {'param_guess': {next(iter(parameters)): next(iter(parameters.values()))}},
            {'optimization_params': {'x0': [parameters[key] for key in reference.param_names]}},
        ):
            calls.clear()
            pygaps.ModelIsotherm(pressure=pressure, loading=loading, model=name, **metadata, **options)
            assert len(calls) == 1

    @pytest.mark.parametrize('m_name', ['DR', 'DA', 'BET', 'GAB'])
    def test_models_pressure_domains(self, m_name, isotherm_parameters, caplog):
        model = pgm.get_isotherm_model(
            m_name, parameters=MODEL_DATA[m_name]['test_parameters'], **MODEL_CONTEXT.get(m_name, {}),
        )
        metadata = dict(isotherm_parameters)
        if model.requires_relative_pressure:
            metadata.update(pressure_mode='relative', pressure_unit=None)
        isotherm = pygaps.ModelIsotherm(model=model, **metadata)
        maximum = 1.0 if model.requires_relative_pressure else 1 / model.params[model.singularity_pressure_parameter]
        for method in (isotherm.loading_at, isotherm.spreading_pressure_at):
            valid = method(maximum / 2)
            caplog.clear()
            result = method(numpy.array([[0.0, maximum / 2], [-1.0, maximum * 2]]))
            assert result.shape == (2, 2)
            numpy.testing.assert_allclose(result[0], [0.0, valid])
            assert numpy.isnan(result[1]).all()
            assert len(caplog.records) == 1
            assert numpy.isnan(method(numpy.inf))
            assert numpy.isnan(method(numpy.nan))
            if model.requires_relative_pressure:
                assert numpy.isfinite(method(maximum))
                converted = method(numpy.array([50.0, 110.0]), pressure_mode='relative%')
                assert converted[0] == pytest.approx(valid)
                assert numpy.isnan(converted[1])
            else:
                assert numpy.isnan(method(maximum))
                converted = method(
                    numpy.array([maximum / 2, maximum * 2]) * 1e5,
                    pressure_mode='absolute', pressure_unit='Pa',
                )
                assert converted[0] == pytest.approx(valid)
                assert numpy.isnan(converted[1])
        if model.requires_relative_pressure:
            with pytest.raises(pgEx.ParameterError, match='between zero and one'):
                model.fit(numpy.array([0.1, 2.0]), numpy.array([1.0, 2.0]), model.params)

    def test_relative_model_domains(self, isotherm_parameters, caplog):
        pressure = numpy.geomspace(0.01, 0.9, 32)
        for name in ('DR', 'DA'):
            model = pgm.get_isotherm_model(
                name, parameters=MODEL_DATA[name]['test_parameters'], temperature=77.35,
            )
            for mode in ('absolute', 'relative%'):
                with pytest.raises(pgEx.ParameterError, match='normalized relative'):
                    pygaps.ModelIsotherm(model=model, **{**isotherm_parameters, 'pressure_mode': mode})
            metadata = {**isotherm_parameters, 'pressure_mode': 'relative', 'pressure_unit': None}
            attached = pygaps.ModelIsotherm(model=model, **metadata)
            assert numpy.isnan(attached.loading_at(1.1))
            fitted = pygaps.ModelIsotherm(
                pressure=pressure, loading=model.loading(pressure), model=name,
                param_guess=model.params, **metadata,
            )
            assert fitted.model.fit_info['rmse'] < 1e-8
            with pytest.raises(pgEx.ParameterError, match='between zero and one'):
                pygaps.ModelIsotherm(
                    pressure=pressure * 2, loading=model.loading(pressure), model=name, **metadata,
                )
        selected = pygaps.ModelIsotherm.guess(
            pressure=pressure, loading=2 * pressure, models=['DR', 'DA', 'Henry'], **isotherm_parameters,
        )
        assert selected.model.name == 'Henry'
        assert any('Skipping DR' in record.message for record in caplog.records)

    @pytest.mark.parametrize('m_name', MODEL_CONTEXT)
    @pytest.mark.parametrize('temperature, unit', [(77.35, 'K'), (-195.8, '°C')])
    @pytest.mark.parametrize('construction', ['fit', 'instance', 'legacy'])
    def test_models_temperature_context(self, m_name, temperature, unit, construction, isotherm_parameters):
        parameters = MODEL_DATA[m_name]['test_parameters']
        reference = pgm.get_isotherm_model(m_name, parameters=parameters)
        reference.__init_parameters__({'temperature': 77.35})
        pressure = numpy.geomspace(0.05, 0.9, 64)
        loading = reference.loading(pressure)
        metadata = {**isotherm_parameters, 'temperature': temperature, 'temperature_unit': unit}
        if reference.requires_relative_pressure:
            metadata.update(pressure_mode='relative', pressure_unit=None)
        if construction == 'fit':
            isotherm = pygaps.ModelIsotherm(
                pressure=pressure, loading=loading, model=m_name,
                param_guess=parameters, **metadata,
            )
        else:
            model_dict = reference.to_dict()
            if construction == 'legacy':
                model_dict.pop('temperature', None)
            isotherm = pygaps.ModelIsotherm(model=pgm.model_from_dict(model_dict), **metadata)
        numpy.testing.assert_allclose(isotherm.loading_at(pressure), loading, rtol=1e-8)
        assert isotherm.model.temperature == pytest.approx(77.35)
        isotherm.convert_temperature('K')
        numpy.testing.assert_allclose(isotherm.loading_at(pressure), loading, rtol=1e-8)

    @pytest.mark.parametrize('m_name', MODEL_CONTEXT)
    def test_models_temperature_conflict(self, m_name, isotherm_parameters, caplog):
        model = pgm.get_isotherm_model(m_name, parameters=MODEL_DATA[m_name]['test_parameters'])
        model.__init_parameters__({'temperature': 300.0})
        metadata = {**isotherm_parameters, 'temperature': 77.35}
        if model.requires_relative_pressure:
            metadata.update(pressure_mode='relative', pressure_unit=None)
        isotherm = pygaps.ModelIsotherm(model=model, **metadata)
        assert isotherm.model.temperature == pytest.approx(77.35)
        assert any('temperature' in record.message and m_name in record.message for record in caplog.records)
        assert model.temperature == 300.0
        assert isotherm.model is not model

    @pytest.mark.parametrize('m_name', MODEL_CONTEXT)
    def test_models_temperature_reused_instance(self, m_name, isotherm_parameters):
        model = pgm.get_isotherm_model(m_name, parameters=MODEL_DATA[m_name]['test_parameters'])
        metadata = dict(isotherm_parameters)
        if model.requires_relative_pressure:
            metadata.update(pressure_mode='relative', pressure_unit=None)
        first = pygaps.ModelIsotherm(model=model, **{**metadata, 'temperature': 77.35})
        expected = first.loading_at(0.5)
        second = pygaps.ModelIsotherm(model=model, **{**metadata, 'temperature': 300.0})
        assert model.temperature is None
        assert first.model.temperature == 77.35
        assert second.model.temperature == 300.0
        assert first.loading_at(0.5) == expected

    @pytest.mark.parametrize('index', [None, [10, 20, 30], ['same', 'same', 'other']])
    def test_descending_dataframe_branches(self, index, isotherm_parameters):
        data = pandas.DataFrame({'pressure': [3, 2, 1], 'loading': [6, 4, 2]}, index=index)
        original = data.copy(deep=True)
        arguments = dict(
            pressure_key='pressure',
            loading_key='loading',
            model='Henry',
            **isotherm_parameters,
        )
        with pytest.raises(pgEx.ParameterError, match='required isotherm branch does not contain any points'):
            pygaps.ModelIsotherm(isotherm_data=data, branch='ads', **arguments)
        isotherm = pygaps.ModelIsotherm(isotherm_data=data, branch='des', **arguments)
        assert isotherm.branch == 'des'
        numpy.testing.assert_allclose(isotherm.loading_at([1, 2, 3]), [2, 4, 6], rtol=1e-8)
        pandas.testing.assert_frame_equal(data, original)

        data['branch'] = 0
        explicit = pygaps.ModelIsotherm(isotherm_data=data, branch='ads', **arguments)
        assert explicit.branch == 'ads'
        numpy.testing.assert_allclose(explicit.loading_at([1, 2, 3]), [2, 4, 6], rtol=1e-8)

    def test_isotherm_create(self):
        """Check isotherm can be created from basic data."""
        isotherm_param = {
            'loading_key': 'loading',
            'pressure_key': 'pressure',
            'material': 'carbon',
            'adsorbate': 'nitrogen',
            'temperature': 77,
        }

        pressure = [1, 2, 3, 4, 5, 3, 2]
        loading = [1, 2, 3, 4, 5, 3, 2]

        isotherm_data = pandas.DataFrame({'pressure': pressure, 'loading': loading})

        # regular creation
        pygaps.ModelIsotherm(pressure=pressure, loading=loading, model='Henry', **isotherm_param)

        # regular creation, DataFrame
        pygaps.ModelIsotherm(isotherm_data=isotherm_data, model='Henry', **isotherm_param)

        # regular creation, desorption
        pygaps.ModelIsotherm(isotherm_data=isotherm_data, model='Henry', branch='des', **isotherm_param)

        # regular creation, guessed parameters
        pygaps.ModelIsotherm(isotherm_data=isotherm_data, model='Henry', param_guess={'K': 1.0}, **isotherm_param)

        # regular creation, with bounds
        pygaps.ModelIsotherm(
            isotherm_data=isotherm_data, model='Henry', param_guess={'K': 1.0}, param_bounds={'K': [0, 100]}, **isotherm_param
        )

        # Missing pressure/loading
        with pytest.raises(pgEx.ParameterError):
            pygaps.ModelIsotherm(pressure=pressure, loading=None, **isotherm_param)

        # Missing model
        with pytest.raises(pgEx.ParameterError):
            pygaps.ModelIsotherm(isotherm_data=isotherm_data, **isotherm_param)

        # Wrong model
        with pytest.raises(pgEx.ParameterError):
            pygaps.ModelIsotherm(isotherm_data=isotherm_data, model='Wrong', **isotherm_param)

        # Wrong branch
        with pytest.raises(pgEx.ParameterError):
            pygaps.ModelIsotherm(
                isotherm_data=isotherm_data,
                model='Henry',
                branch='random',
            )

        # Wrong parameters
        with pytest.raises(pgEx.ParameterError):
            pygaps.ModelIsotherm(isotherm_data=isotherm_data, model='Henry', param_guess={'K9': 'woof'}, **isotherm_param)

    def test_isotherm_create_from_model(self, basic_isotherm):
        """Check isotherm can be created from a model."""
        model = pygaps.modelling.get_isotherm_model('Henry')
        pygaps.ModelIsotherm(model=model, material='Test', temperature=303, adsorbate='nitrogen')

    def test_isotherm_create_from_isotherm(self, basic_isotherm):
        """Check isotherm can be created from Isotherm."""
        pygaps.ModelIsotherm.from_isotherm(
            basic_isotherm,
            isotherm_data=pandas.DataFrame({'pressure': [1, 2, 3, 4, 5, 3, 2], 'loading': [1, 2, 3, 4, 5, 3, 2]}),
            pressure_key='pressure',
            loading_key='loading',
            model='Henry',
        )

    def test_isotherm_create_from_pointisotherm(self, basic_pointisotherm):
        """Check isotherm can be created from PointIsotherm."""
        with pytest.raises(pgEx.ParameterError):
            pygaps.ModelIsotherm.from_pointisotherm(basic_pointisotherm)
        pygaps.ModelIsotherm.from_pointisotherm(
            basic_pointisotherm,
            model='Henry',
        )

    @pytest.mark.parametrize(
        'model',
        [
            pytest.param('Langmuir', id='single-model'),
            pytest.param(['Henry', 'Langmuir'], id='select-best'),
        ],
    )
    def test_isotherm_fit_known_langmuir(self, langmuir_pointisotherm, model):
        source = langmuir_pointisotherm
        before_data = source.data_raw.copy(deep=True)
        before_units = source.units.copy()
        options = {'param_guess': {'K': 2.4, 'n_m': 6}} if isinstance(model, str) else {}
        fitted = pygaps.ModelIsotherm.from_pointisotherm(source, model=model, optimization_params={'max_nfev': 2000}, **options)
        pressure = source.pressure()
        held_pressure = numpy.sqrt(pressure[:-1] * pressure[1:])
        expected_loading = 5 * 3 * held_pressure / (1 + 3 * held_pressure)

        assert fitted.model.name == 'Langmuir'
        assert numpy.isfinite(fitted.model.fit_info['rmse']) and fitted.model.fit_info['rmse'] < 1e-4
        numpy.testing.assert_allclose(fitted.loading_at(held_pressure), expected_loading, rtol=1e-4, atol=1e-10)
        numpy.testing.assert_allclose([fitted.model.params['K'], fitted.model.params['n_m']], [3, 5], rtol=1e-4)
        assert fitted.material == source.material
        assert fitted.adsorbate == source.adsorbate
        assert fitted.temperature == source.temperature
        assert fitted.units == before_units
        assert fitted.branch == 'ads'
        pandas.testing.assert_frame_equal(source.data_raw, before_data)
        assert source.units == before_units

    def test_isotherm_guess_all_candidates_fail(self, langmuir_pointisotherm):
        with pytest.raises(pgEx.CalculationError, match='No model could be reliably fit'):
            pygaps.ModelIsotherm.from_pointisotherm(
                langmuir_pointisotherm, model=['Henry', 'Langmuir'], optimization_params={'max_nfev': 1}
            )

    @pytest.mark.parametrize('entrypoint', ['constructor', 'point', 'guess', 'wrapper'])
    def test_isotherm_fit_enforces_bounds(self, isotherm_parameters, entrypoint):
        point = pygaps.PointIsotherm(
            pressure=[1, 2, 3], loading=[2, 4, 6], branch='ads', **isotherm_parameters
        )
        options = {'param_bounds': {'K': [0.1, 0.2]}}
        if entrypoint == 'constructor':
            fitted = pygaps.ModelIsotherm(pressure=[1, 2, 3], loading=[2, 4, 6], model='Henry', **options, **isotherm_parameters)
        elif entrypoint == 'point':
            fitted = pygaps.ModelIsotherm.from_pointisotherm(point, model=['Henry'], **options)
        elif entrypoint == 'guess':
            fitted = pygaps.ModelIsotherm.guess(pressure=[1, 2, 3], loading=[2, 4, 6], models=['Henry'], **options, **isotherm_parameters)
        else:
            fitted = pgm.model_iso(point, model=['Henry'], **options)

        assert fitted.model.params['K'] == pytest.approx(0.2)
        assert fitted.model.param_bounds['K'] == [0.1, 0.2]

    @pytest.mark.parametrize('model', ['Langmuir', ['Henry', 'Langmuir']])
    def test_isotherm_fit_partial_bounds(self, langmuir_pointisotherm, model):
        fitted = pgm.model_iso(langmuir_pointisotherm, model=model, param_bounds={'K': [0.1, 1]})

        assert fitted.model.name == 'Langmuir'
        assert fitted.model.params['K'] == pytest.approx(1)
        assert fitted.model.param_bounds['n_m'] == (0, numpy.inf)

    @pytest.mark.parametrize('entrypoint, models', [
        ('point', 'Langmuir'),
        ('point', ['Henry', 'Langmuir']),
        ('point', 'guess'),
        ('guess', ['Henry', 'Langmuir']),
        ('wrapper', 'guess'),
    ])
    def test_isotherm_selection_parameter_guesses(self, monkeypatch, langmuir_pointisotherm, entrypoint, models):
        guesses = {}
        original_fit = pgm.IsothermBaseModel.fit
        monkeypatch.setattr('pygaps.core.modelisotherm._GUESS_MODELS', ['Henry', 'Langmuir'])

        def capture_fit(model, pressure, loading, param_guess, *args, **kwargs):
            guesses[model.name] = param_guess.copy()
            return original_fit(model, pressure, loading, param_guess, *args, **kwargs)

        monkeypatch.setattr(pgm.IsothermBaseModel, 'fit', capture_fit)
        options = {'param_guess': {'n_m': 6}, 'param_bounds': {'K': [0.1, 10]}}
        point = langmuir_pointisotherm
        if entrypoint == 'point':
            fitted = pygaps.ModelIsotherm.from_pointisotherm(point, model=models, **options)
        elif entrypoint == 'guess':
            fitted = pygaps.ModelIsotherm.guess(
                pressure=point.pressure(), loading=point.loading(),
                models=['Langmuir'] if models == 'Langmuir' else models,
                **point.to_dict(), **options,
            )
        else:
            fitted = pgm.model_iso(point, model=models, **options)

        if models != 'Langmuir':
            assert set(guesses['Henry']) == {'K'}
        assert set(guesses['Langmuir']) == {'K', 'n_m'}
        assert guesses['Langmuir']['n_m'] == 6
        assert fitted.model.name == 'Langmuir'
        assert options == {'param_guess': {'n_m': 6}, 'param_bounds': {'K': [0.1, 10]}}

    @pytest.mark.parametrize('option', ['param_guess', 'param_bounds'])
    def test_isotherm_selection_unknown_parameter(self, basic_pointisotherm, option):
        with pytest.raises(pgEx.ParameterError, match='not a valid parameter'):
            pgm.model_iso(basic_pointisotherm, model=['Henry', 'Langmuir'], **{option: {'typo': 1}})

    @pytest.mark.parametrize('model_names', [['Henry', 'Virial'], ['Virial', 'Henry']])
    def test_isotherm_selection_preserves_solver_options(self, langmuir_pointisotherm, model_names):
        options = {'max_nfev': 2000}
        fitted = pgm.model_iso(langmuir_pointisotherm, model=model_names, optimization_params=options)
        assert fitted.model.name in model_names
        assert numpy.isfinite(fitted.model.fit_info['rmse'])
        assert options == {'max_nfev': 2000}

    @mpl_cleanup
    @pytest.mark.parametrize('file', [data['file'] for data in DATA.values()])
    def test_isotherm_create_guess(self, file, data_char_path):
        """Check isotherm can be guessed from PointIsotherm."""

        filepath = data_char_path / file
        isotherm = pgp.isotherm_from_json(filepath)

        pygaps.ModelIsotherm.from_pointisotherm(isotherm, model='guess', verbose=True)

        pygaps.ModelIsotherm.from_pointisotherm(isotherm, model=['Henry', 'Langmuir'], verbose=True)

        with pytest.raises(pgEx.ParameterError):
            pygaps.ModelIsotherm.from_pointisotherm(isotherm, model=['Henry', 'DummyModel'], verbose=True)

    ##########################

    @pytest.mark.parametrize(
        'expected, parameters',
        PRESSURE_PARAM,
    )
    def test_isotherm_ret_pressure(
        self,
        use_adsorbate,
        basic_modelisotherm,
        expected,
        parameters,
    ):
        """Check that all the functions in ModelIsotherm return their specified parameter."""
        assert basic_modelisotherm.pressure(
            6,
            **parameters,
        )[0] == pytest.approx(expected, 1e-5)

    def test_isotherm_ret_pressure_indexed(
        self,
        basic_modelisotherm,
    ):
        """Indexed option specified."""
        assert basic_modelisotherm.pressure(5, indexed=True).equals(pandas.Series([1.0, 2.25, 3.5, 4.75, 6.0], name='loading'))

    @pytest.mark.parametrize(
        'expected, parameters',
        LOADING_PARAM,
    )
    def test_isotherm_ret_loading(
        self,
        use_material,
        use_adsorbate,
        basic_modelisotherm,
        expected,
        parameters,
    ):
        """Check that all the functions in ModelIsotherm return their specified parameter."""
        assert basic_modelisotherm.loading(
            6,
            **parameters,
        )[0] == pytest.approx(expected, 1e-5)

    def test_isotherm_ret_loading_indexed(
        self,
        basic_modelisotherm,
    ):
        """Indexed option specified."""
        assert_series_equal(basic_modelisotherm.loading(5, indexed=True), pandas.Series([1.0, 2.25, 3.5, 4.75, 6.0]))

    ##########################

    @pytest.mark.parametrize(
        'inp, expected, parameters',
        PRESSURE_AT_PARAM,
    )
    def test_isotherm_ret_pressure_at(
        self,
        use_material,
        use_adsorbate,
        basic_modelisotherm,
        inp,
        parameters,
        expected,
    ):
        """Check the ModelIsotherm pressure_at(loading) function."""
        assert basic_modelisotherm.pressure_at(
            inp,
            **parameters,
        ) == pytest.approx(expected, 1e-5)

    @pytest.mark.parametrize(
        'inp, expected, parameters',
        LOADING_AT_PARAM,
    )
    def test_isotherm_ret_loading_at(
        self,
        use_material,
        use_adsorbate,
        basic_modelisotherm,
        inp,
        parameters,
        expected,
    ):
        """Check the ModelIsotherm loading_at(pressure) function."""
        assert basic_modelisotherm.loading_at(
            inp,
            **parameters,
        ) == pytest.approx(expected, 1e-5)

    def test_fractional_loading_conversion_paths(self, fractional_conversion_parameters):
        parameters = fractional_conversion_parameters
        model = pygaps.ModelIsotherm(
            pressure=[1, 2, 3],
            loading=[2, 4, 6],
            model='Henry',
            **parameters,
        )
        conversion = {
            'loading_basis': 'fraction',
            'material_basis': 'volume',
            'material_unit': 'cm3',
        }

        assert model.loading_at(2, **conversion) == pytest.approx(0.16)
        assert model.loading(points=3, **conversion)[1] == pytest.approx(0.16)
        assert model.pressure_at(0.16, loading_unit='cm3', **conversion) == pytest.approx(2)

        fractional_parameters = {**parameters, 'loading_basis': 'fraction', 'loading_unit': None}
        fractional_model = pygaps.ModelIsotherm(
            pressure=[1, 2, 3],
            loading=[0.01, 0.02, 0.03],
            model='Henry',
            **fractional_parameters,
        )
        material_conversion = {'material_basis': 'volume', 'material_unit': 'cm3'}

        assert fractional_model.loading_at(1, **material_conversion) == pytest.approx(0.04)
        assert fractional_model.loading(points=3, **material_conversion)[0] == pytest.approx(0.04)
        assert fractional_model.loading(loading_basis='percent', **material_conversion)[0] == pytest.approx(4)
        assert fractional_model.pressure_at(
            0.04,
            loading_basis='fraction',
            loading_unit='cm3',
            **material_conversion,
        ) == pytest.approx(1)

    @pytest.mark.parametrize(
        'inp, expected, parameters',
        [
            (1, 1, dict()),
            (100000, 1, dict(pressure_unit='Pa')),
            (0.5, 3.89137, dict(pressure_mode='relative')),
        ],
    )
    def test_isotherm_spreading_pressure_at(
        self,
        use_adsorbate,
        basic_modelisotherm,
        inp,
        parameters,
        expected,
    ):
        """Check the ModelIsotherm spreading pressure calculation."""
        assert basic_modelisotherm.spreading_pressure_at(inp, **parameters) == pytest.approx(expected, 1e-5)

    @pytest.mark.parametrize('method', ['pressure', 'loading', 'pressure_at', 'loading_at', 'spreading_pressure_at'])
    def test_isotherm_wrong_branch(self, basic_modelisotherm, method):
        with pytest.raises(pgEx.ParameterError, match="based on an 'ads' branch .* supplied was 'des'"):
            getattr(basic_modelisotherm, method)(1, branch='des')

    @mpl_cleanup
    def test_isotherm_print_parameters(self, basic_modelisotherm):
        """Checks isotherm can print its own info."""

        print(basic_modelisotherm)
        basic_modelisotherm.plot()
        basic_modelisotherm.print_info()
