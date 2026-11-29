"""Check model equations against historical references and quantify synthetic fits."""

import logging

import numpy
import pytest
from scipy.constants import gas_constant
from scipy.integrate import quad
from scipy.special import expit

import pygaps
import pygaps.modelling as models
import pygaps.parsing as parsing
import pygaps.utilities.exceptions as pgEx

from .conftest import ANALYTICAL_INVERSE_CASES
from .conftest import FIT_DOMAINS
from .conftest import FIT_PARAMETER_OVERRIDES
from .conftest import MODEL_CONTEXT
from .conftest import MODEL_DATA

FIT_RTOL = 1e-4
FIT_ATOL = 1e-10
ANALYTICAL_INVERSES = ['Henry', 'Langmuir', 'DSLangmuir', 'BET', 'GAB', 'Freundlich', 'DA', 'DR', 'Quadratic', 'Toth']
SPREADING_PRESSURE_MODELS = [name for name in MODEL_DATA if name not in ('Virial', 'FHVST')]
ANALYTICAL_SPREADING_PRESSURES = [
    'Henry', 'Langmuir', 'DSLangmuir', 'TSLangmuir', 'BET', 'GAB', 'Freundlich', 'Quadratic', 'TemkinApprox',
    'DR', 'DA', 'Toth', 'DSToth', 'ChemiPhysisorption', 'Virial', 'FHVST', 'WVST',
    'Unilan', 'Sips', 'FowlerGuggenheim', 'DubininSerpinsky',
]
SPREADING_PRESSURE_CASES = [
    pytest.param(name, {}, id=name) for name in SPREADING_PRESSURE_MODELS
] + [
    pytest.param('Virial', {}, id='Virial'),
    pytest.param('Virial', {'A': -0.01, 'B': 0, 'C': 0}, id='Virial-turning-branch'),
    pytest.param('FHVST', {}, id='FHVST'),
    pytest.param('FHVST', {'a1v': -0.9}, id='FHVST-negative-interaction'),
    pytest.param('FHVST', {'a1v': 0}, id='FHVST-Langmuir-limit'),
    pytest.param('TemkinApprox', {'tht': -0.5}, id='TemkinApprox-attractive'),
    pytest.param('TemkinApprox', {'tht': 0.0}, id='TemkinApprox-Langmuir-limit'),
    pytest.param('TemkinApprox', {'K': 0.0}, id='TemkinApprox-zero-affinity'),
]


def make_fit_case(name):
    parameters = dict(MODEL_DATA[name]['test_parameters'])
    parameters.update(FIT_PARAMETER_OVERRIDES.get(name, {}))
    reference = models.get_isotherm_model(name, parameters=parameters, **MODEL_CONTEXT.get(name, {}))
    native_input = numpy.geomspace(*FIT_DOMAINS[name], 64)
    held_input = numpy.sqrt(native_input[:-1] * native_input[1:])
    response = getattr(reference, reference.calculates)(native_input)
    assert numpy.isfinite(response).all() and (response > 0).all()
    pressure, loading = (native_input, response) if reference.calculates == 'loading' else (response, native_input)
    return reference, pressure, loading, held_input


def make_fitting_model(reference, pressure, loading):
    model = models.get_isotherm_model(
        reference.name,
        pressure_range=(min(pressure), max(pressure)),
        loading_range=(min(loading), max(loading)),
        temperature=reference.temperature,
    )
    # A deterministic non-exact guess exercises recovery, not just solver execution.
    guess = {key: value * (1.2 if index % 2 == 0 else 0.8) for index, (key, value) in enumerate(reference.params.items())}
    if reference.name in ('DSLangmuir', 'TSLangmuir', 'DSToth'):
        sites = range(1, 4 if reference.name == 'TSLangmuir' else 3)
        keys = ('K', 'n_m', 't') if reference.name == 'DSToth' else ('K', 'n_m')
        site_guesses = [tuple(guess[f'{key}{site}'] for key in keys) for site in sites]
        # Deliberately reverse site labels to exercise permutation-equivalent recovery.
        for site, values in zip(sites, reversed(site_guesses)):
            guess.update({f'{key}{site}': value for key, value in zip(keys, values)})
    return model, guess


def recoverable_parameters(model):
    if model.name in ('DSLangmuir', 'TSLangmuir', 'DSToth'):
        sites = range(1, 4 if model.name == 'TSLangmuir' else 3)
        keys = ('K', 'n_m', 't') if model.name == 'DSToth' else ('K', 'n_m')
        return numpy.array(sorted(tuple(model.params[f'{key}{site}'] for key in keys) for site in sites))
    if model.name == 'ChemiPhysisorption':
        # A single temperature identifies only the Arrhenius-weighted capacity.
        return numpy.array(
            [model.params[key] for key in ('n_m1', 'K1', 't1', 'K2')] + [model.params['n_m2'] * numpy.exp(-model.params['Ea'] / model.rt)]
        )
    return numpy.array([model.params[key] for key in model.param_names])


def calculate_rmse_residual_mode(model, pressure, loading):
    if model.calculates == 'loading':
        observed = loading
        predicted = model.loading(pressure)
    else:
        observed = pressure
        predicted = model.pressure(loading)
    residual_mode = model.fit_info['residual_mode']
    if residual_mode == 'log':
        residual = numpy.log(predicted / observed)
    elif residual_mode == 'relative':
        residual = (predicted - observed) / observed
    else:
        residual = predicted - observed
    return numpy.sqrt(numpy.mean(residual**2))


@pytest.mark.modelling
class TestIsothermModels:
    """Test the isotherm models."""

    @pytest.mark.parametrize('m_name', ['BET', 'GAB'])
    def test_models_singularity_pressure_bounds(self, m_name, caplog):
        parameters = dict(MODEL_DATA[m_name]['test_parameters'])
        parameter = 'N' if m_name == 'BET' else 'K'
        parameters[parameter] = 0.0005
        reference = models.get_isotherm_model(m_name, parameters=parameters)
        pressure = numpy.geomspace(0.01, 1000, 64)
        loading = reference.loading(pressure)
        model = models.get_isotherm_model(
            m_name, pressure_range=(pressure.min(), pressure.max()),
            loading_range=(loading.min(), loading.max()), param_bounds={parameter: (0, 1)},
        )
        guess = model.initial_guess(pressure, loading)
        assert guess[parameter] * pressure.max() < 1
        guess.update(parameters)
        model.fit(pressure, loading, guess)
        assert model.params[parameter] * pressure.max() < 1
        assert any('tightened' in record.message for record in caplog.records)
        assert model.param_bounds[parameter] == (0, 1)
        guess[parameter] = 0.1
        with pytest.raises(pgEx.ParameterError, match='singularity pressure'):
            model.fit(pressure, loading, guess)
        with pytest.raises(pgEx.ParameterError, match='param_bounds'):
            model.fit(pressure, loading, parameters, optimization_params={'bounds': (0, numpy.inf)})
        model.param_bounds[parameter] = (0.1, 1)
        with pytest.raises(pgEx.ParameterError, match='singularity pressure'):
            model.fit(pressure, loading, guess)

    @pytest.mark.parametrize('m_name', ['Langmuir', 'FHVST', 'Virial'])
    def test_models_failed_fit_preserves_state(self, m_name):
        reference, pressure, loading, held = make_fit_case(m_name)
        model, guess = make_fitting_model(reference, pressure, loading)
        model.params = dict(reference.params)
        model.fit_info['rmse'] = 0.123
        original_parameters = model.params
        before = model.to_dict()

        def jacobian(parameters, *args):
            assert model.to_dict() == before
            raise ValueError('failure during trial evaluation')

        for options in ({'max_nfev': 2}, {'jac': jacobian}):
            with pytest.raises(pgEx.CalculationError):
                model.fit(pressure, loading, guess, optimization_params=options)
            assert model.params is original_parameters
            assert model.to_dict() == before

        model.fit(pressure, loading, guess, optimization_params={'max_nfev': 2000})
        assert model.params is original_parameters
        assert model.fit_info['rmse_residual_mode'] < FIT_RTOL
        numpy.testing.assert_allclose(
            getattr(model, model.calculates)(held), getattr(reference, reference.calculates)(held),
            rtol=FIT_RTOL, atol=FIT_ATOL,
        )

    @pytest.mark.parametrize('m_name', MODEL_CONTEXT)
    @pytest.mark.parametrize('temperature', [77.35, 298.15])
    def test_models_temperature_round_trip(self, m_name, temperature):
        parameters = MODEL_DATA[m_name]['test_parameters']
        model = models.get_isotherm_model(m_name, parameters=parameters, temperature=temperature)
        assert model.temperature == temperature
        assert model.rt == pytest.approx(gas_constant * temperature, rel=1e-14)
        assert model.to_dict()['temperature'] == temperature
        restored = models.model_from_dict(model.to_dict())
        assert restored.temperature == temperature
        pressure = numpy.array([0.1, 0.3, 0.8])
        numpy.testing.assert_allclose(restored.loading(pressure), model.loading(pressure), rtol=1e-14)
        reference = models.get_isotherm_model(m_name, parameters=parameters)
        reference.__init_parameters__({'temperature': temperature})
        numpy.testing.assert_allclose(model.loading(pressure), reference.loading(pressure), rtol=1e-14)
        guess = model.initial_guess(pressure, model.loading(pressure))
        energy_parameter, factor = ('Ea', numpy.exp(1)) if m_name == 'ChemiPhysisorption' else ('e', 1)
        assert guess[energy_parameter] == pytest.approx(gas_constant * temperature * factor)

    @pytest.mark.parametrize('m_name', MODEL_CONTEXT)
    @pytest.mark.parametrize('method, args', [
        ('loading', (0.5,)),
        ('pressure', (1.0,)),
        ('spreading_pressure', (0.5,)),
        ('initial_guess', (numpy.array([0.1, 0.5]), numpy.array([1.0, 2.0]))),
    ])
    def test_models_missing_temperature(self, m_name, method, args):
        model = models.get_isotherm_model(m_name, parameters=MODEL_DATA[m_name]['test_parameters'])
        with pytest.raises(pgEx.ParameterError, match='temperature'):
            getattr(model, method)(*args)

    @pytest.mark.parametrize('m_name', MODEL_CONTEXT)
    @pytest.mark.parametrize('temperature', [0, -1, numpy.nan, numpy.inf, 'invalid'])
    def test_models_invalid_temperature(self, m_name, temperature):
        with pytest.raises(pgEx.ParameterError, match='temperature'):
            models.get_isotherm_model(m_name, temperature=temperature)

    @pytest.mark.parametrize('m_name, overrides', [
        ('TemkinApprox', {'tht': -0.8}),
        ('DA', {'m': 4.0}),
    ])
    def test_models_fit_extended_physical_regime(self, m_name, overrides):
        parameters = {**MODEL_DATA[m_name]['test_parameters'], **overrides}
        context = MODEL_CONTEXT.get(m_name, {})
        reference = models.get_isotherm_model(m_name, parameters=parameters, **context)
        pressure = numpy.geomspace(*FIT_DOMAINS[m_name], 64)
        loading = reference.loading(pressure)
        model = models.get_isotherm_model(
            m_name, pressure_range=(min(pressure), max(pressure)),
            loading_range=(min(loading), max(loading)), **context,
        )
        guess = model.initial_guess(pressure, loading)
        for parameter in overrides:
            lower, upper = model.param_bounds[parameter]
            assert lower < guess[parameter] < upper
        model.fit(pressure, loading, guess, optimization_params={'max_nfev': 2000})
        held_pressure = numpy.sqrt(pressure[:-1] * pressure[1:])
        numpy.testing.assert_allclose(model.loading(held_pressure), reference.loading(held_pressure), rtol=FIT_RTOL, atol=FIT_ATOL)
        for parameter in overrides:
            assert model.params[parameter] == pytest.approx(parameters[parameter], rel=FIT_RTOL)

    @pytest.mark.parametrize('m_name', ['WVST', 'JensenSeaton', 'Virial'])
    def test_models_inverse_round_trip(self, m_name, caplog):
        model = models.get_isotherm_model(
            m_name, parameters=MODEL_DATA[m_name]['test_parameters'], **MODEL_CONTEXT.get(m_name, {}),
        )
        native = numpy.geomspace(*FIT_DOMAINS[m_name], 32).reshape(4, 8)
        if model.calculates == 'loading':
            response, inverse = model.loading, model.pressure
        else:
            response, inverse = model.pressure, model.loading
        actual = inverse(response(native))
        assert actual.shape == native.shape
        numpy.testing.assert_allclose(actual, native, rtol=1e-8)
        assert inverse(0.0) == 0.0
        scalar = inverse(float(response(native[1, 2])))
        assert numpy.isscalar(scalar)
        assert scalar == pytest.approx(native[1, 2], rel=1e-8)
        assert not caplog.records
        mixed = inverse(numpy.array([float(response(native[0, 0])), -1.0, numpy.nan]))
        assert mixed[0] == pytest.approx(native[0, 0], rel=1e-8)
        assert numpy.isnan(mixed[1:]).all()
        assert caplog.records

    def test_temkin_cubic_limits(self, caplog):
        for tht in (-1.0, -1e-12, 0.0, 1e-12, 0.8, 3.0):
            model = models.get_isotherm_model('TemkinApprox', parameters={'n_m': 5.0, 'K': 3.0, 'tht': tht})
            loading = 5 * numpy.array([1e-12, 0.05, 1 / 9, 0.5, 0.999999])
            pressure = model.pressure(loading)
            assert numpy.isfinite(pressure).all() and (pressure > 0).all()
            numpy.testing.assert_allclose(model.loading(pressure), loading, rtol=1e-10)
            assert model.pressure(5.0) == numpy.inf
        assert not caplog.records

    @pytest.mark.parametrize('m_name', ['DSToth', 'ChemiPhysisorption', 'TSLangmuir'])
    def test_models_stable_site_inverses(self, m_name, caplog):
        parameters = {'n_m1': 2.0, 'K1': 1.0, 'n_m2': 1.0, 'K2': 0.01}
        if m_name == 'DSToth':
            parameters.update(t1=1000.0, t2=1000.0)
        elif m_name == 'ChemiPhysisorption':
            parameters.update(t1=1000.0, Ea=0.0)
        else:
            parameters.update(K1=1e200, n_m3=0.0, K3=0.0)
        model = models.get_isotherm_model(m_name, parameters=parameters, **MODEL_CONTEXT.get(m_name, {}))
        assert model.loading(1e200) == 3.0
        assert model.loading(0.0) == 0.0
        near_capacity = numpy.nextafter(3.0, 0.0)
        loading = numpy.array([2.5, near_capacity])
        exponent = 1000.0 if m_name == 'DSToth' else 1.0
        # Here the first site is saturated to machine precision. Invert the
        # remaining site's coverage independently, including its tiny vacancy.
        log_coverage = numpy.log1p(-(3.0 - loading))
        expected = numpy.exp(log_coverage - numpy.log(-numpy.expm1(exponent * log_coverage)) / exponent) / 0.01
        numpy.testing.assert_allclose(model.pressure(loading), expected, rtol=1e-10)
        assert model.pressure(3.0) == numpy.inf
        assert not caplog.records

    def test_models_stable_log_pressure_residuals(self, caplog):
        pressure = numpy.array([1e-300, 1.0, 1e300])
        for name, parameters in (
            ('FHVST', {'n_m': 1.0, 'K': 1.0, 'a1v': 0.0}),
            ('WVST', {'n_m': 1.0, 'K': 1.0, 'L1v': 1.0, 'Lv1': 1.0}),
        ):
            model = models.get_isotherm_model(name, parameters=parameters)
            numpy.testing.assert_allclose(model.loading(pressure), [1e-300, 0.5, 1.0], rtol=1e-10)
            assert model.loading(0.0) == 0.0
            model.params['K'] = numpy.exp(500.0)
            if name == 'FHVST':
                model.params['a1v'] = 1000.0
                log_pressure = -500.0 + 500000.0 / 501.0
            else:
                model.params['Lv1'] = 1000.0
                log_pressure = -500.0 + numpy.log(500.5) + 999000.0 / 1001.0
            assert model.loading(numpy.exp(log_pressure)) == pytest.approx(0.5, rel=1e-10)

        model = models.get_isotherm_model('JensenSeaton', parameters={'K': 1.0, 'n_m': 1.0, 'k': 1.0, 't': 1000.0})
        numpy.testing.assert_allclose(model.loading(pressure), pressure, rtol=1e-3)
        numpy.testing.assert_allclose(model.pressure(model.loading(pressure)), pressure, rtol=1e-10)
        assert model.loading(0.0) == 0.0
        model.params.update(n_m=2.0, k=0.0, t=1.0)
        near_capacity = numpy.nextafter(2.0, 0.0)
        expected = 2.0 * near_capacity / (2.0 - near_capacity)
        assert model.pressure(near_capacity) == pytest.approx(expected, rel=1e-10)
        model.params['K'] = 0.0
        assert model.pressure(0.0) == 0.0
        assert numpy.isnan(model.pressure(2.0))
        assert caplog.records
        caplog.clear()

        model = models.get_isotherm_model('Virial', parameters={'K': 1.0, 'A': 1.0, 'B': 0.0, 'C': 0.0})
        loading = model.loading(pressure)
        numpy.testing.assert_allclose(numpy.log(loading) + loading, numpy.log(pressure), rtol=1e-10, atol=1e-12)
        assert not caplog.records

    def test_virial_inverse_increasing_branch(self, caplog):
        model = models.get_isotherm_model('Virial', parameters={'K': 1.0, 'A': -1.0, 'B': 0.0, 'C': 0.0})
        pressure = numpy.array([1e-12, 0.1, 1 / numpy.e, 0.5])
        loading = model.loading(pressure)
        numpy.testing.assert_allclose(loading[:3], [1e-12, 0.11183255915896297, 1.0], rtol=1e-10)
        assert numpy.isnan(loading[3])
        assert caplog.records
        model.params.update(A=-2.0, B=0.5)
        numpy.testing.assert_allclose(model.loading(model.pressure(numpy.array([0.1, 2.0]))), [0.1, 2.0], rtol=1e-9)

    def test_fit_quality_diagnostics_reported(self, caplog):
        """Bound-pinned and ill-conditioned fits must be reported as such."""
        # Bound pinning: data generated with m=4 against an upper bound of 3.
        pressure = numpy.geomspace(0.001, 0.99, 40)
        truth = models.get_isotherm_model('DA', parameters={'n_m': 5.0, 'e': 8000.0, 'm': 4.0}, temperature=300)
        loading = truth.loading(pressure)
        pinned = models.get_isotherm_model(
            'DA', parameters={'n_m': 5.0, 'e': 8000.0, 'm': 3.0}, temperature=300,
            param_bounds={'m': (1, 3)},
        )
        with caplog.at_level(logging.WARNING, logger='pygaps'):
            pinned.fit(pressure, loading, pinned.initial_guess(pressure, loading))
        assert pinned.fit_info['active_bounds'] == ['m']
        assert any('pinned parameter' in record.message and "'m'" in record.message for record in caplog.records)
        assert pinned.fit_info['parameter_stderr'] is not None
        assert pinned.fit_info['optimizer_message']

        # Rank deficiency: ChemiPhysisorption at one temperature is degenerate in
        # n_m2 and Ea. The curve fits perfectly, but the split between the two
        # parameters is arbitrary and the condition number flags it.
        degenerate = models.get_isotherm_model('ChemiPhysisorption', temperature=300)
        reference = models.get_isotherm_model(
            'ChemiPhysisorption',
            parameters={'K1': 0.5, 'n_m1': 3.0, 't1': 0.8, 'K2': 0.1, 'n_m2': 2.0, 'Ea': 1000},
            temperature=300,
        )
        chemi_loading = reference.loading(pressure)
        caplog.clear()
        with caplog.at_level(logging.WARNING, logger='pygaps'):
            degenerate.fit(
                pressure, chemi_loading, degenerate.initial_guess(pressure, chemi_loading),
                optimization_params={'max_nfev': 5000},
            )
        assert degenerate.fit_info['jacobian_condition'] > 1e8
        assert any('individually identifiable' in record.message for record in caplog.records)
        # The curve still fits essentially perfectly: diagnostics flag the parameters, not the curve.
        assert degenerate.fit_info['rmse'] < 1e-8
        # Any reported stderr is meaningless here; the identifiable amplitude must match.
        amplitude_fitted = degenerate.params['n_m2'] * numpy.exp(
            -degenerate.params['Ea'] / (gas_constant * 300)
        )
        amplitude_true = 2.0 * numpy.exp(-1000 / (gas_constant * 300))
        assert amplitude_fitted == pytest.approx(amplitude_true, rel=1e-4)

    def test_fit_quality_diagnostics_well_conditioned(self):
        """A clean fit reports finite stderr, no active bounds, low condition."""
        reference, pressure, loading, _ = make_fit_case('Langmuir')
        model, guess = make_fitting_model(reference, pressure, loading)
        model.fit(pressure, loading, guess)
        info = model.fit_info
        assert info['active_bounds'] == []
        assert info['jacobian_condition'] < 1e6
        stderr = info['parameter_stderr']
        assert stderr is not None
        assert set(stderr) == set(model.param_names)
        assert all(numpy.isfinite(value) and value >= 0 for value in stderr.values())

    def test_check_functions(self):
        assert models.is_model("Henry")
        assert models.is_model("henry")
        assert models.is_model("henRY")
        assert models.is_model("dslangmuir")
        assert models.is_model_guess("dslangmuir")
        assert models.is_model_iast("dslangmuir")
        assert not models.is_model("horny")
        assert not models.is_model_guess("FHVST")
        assert not models.is_model_iast("DR")
        for name in ('DA', 'GAB', 'Freundlich', 'Virial', 'FHVST', 'WVST', 'Sips', 'DubininSerpinsky'):
            assert not models.is_model_iast(name)
        assert models.is_model_iast('DSToth')
        assert models.is_model_iast('chemiphysisorption')
        assert not models.is_model_iast('unknown')
        assert not models.is_model_guess('unknown')

    def test_model_eligibility_declarations(self):
        expected_guess = [
            'Henry', 'Langmuir', 'DSLangmuir', 'DR', 'Freundlich', 'Quadratic',
            'BET', 'TemkinApprox', 'Toth', 'JensenSeaton',
        ]
        expected_iast = {
            'Henry', 'Langmuir', 'DSLangmuir', 'TSLangmuir', 'Quadratic', 'BET',
            'TemkinApprox', 'Toth', 'JensenSeaton', 'DSToth', 'ChemiPhysisorption',
            'Unilan', 'FowlerGuggenheim',
        }
        assert models._GUESS_MODELS == expected_guess
        assert set(models._IAST_MODELS) == expected_iast
        priorities = []
        for name in models._MODELS:
            model = models.get_isotherm_model(name)
            assert models.is_model_iast(name.swapcase()) == model.supports_iast
            assert models.is_model_guess(name.swapcase()) == (model.guess_priority is not None)
            if model.guess_priority is not None:
                priorities.append(model.guess_priority)
        assert len(priorities) == len(set(priorities))
        assert not models.IsothermBaseModel.supports_iast
        assert models.IsothermBaseModel.guess_priority is None

    @pytest.mark.parametrize('name', models._IAST_MODELS)
    def test_iast_model_integral_contract(self, name):
        model = models.get_isotherm_model(
            name, parameters=MODEL_DATA[name]['test_parameters'], **MODEL_CONTEXT.get(name, {}),
        )
        assert model.spreading_pressure(0.0) == 0
        pressure = numpy.geomspace(*FIT_DOMAINS[name], 8)
        step = 1e-5
        for p in pressure:
            integral = model.spreading_pressure(float(p))
            assert numpy.isfinite(integral) and integral > 0
            derivative = (
                model.spreading_pressure(float(p * numpy.exp(step)))
                - model.spreading_pressure(float(p * numpy.exp(-step)))
            ) / (2 * step)
            assert derivative == pytest.approx(model.loading(p), rel=1e-7, abs=1e-12)
        ratio = model.loading(numpy.array([1e-12, 2e-12])) / numpy.array([1e-12, 2e-12])
        assert numpy.isfinite(ratio).all() and (ratio > 0).all()
        assert ratio[0] == pytest.approx(ratio[1], rel=1e-6)

    def test_get_model(self):
        """Test model getter function."""
        for model_name in MODEL_DATA:
            model = models.get_isotherm_model(model_name)
            assert model.name == model_name

        with pytest.raises(pgEx.ParameterError):
            models.get_isotherm_model('bad_model')

    @pytest.mark.parametrize("m_name", MODEL_DATA.keys())
    def test_models_default_guess(self, m_name):
        """Test each model's default guess function."""

        model = models.get_isotherm_model(m_name, **MODEL_CONTEXT.get(m_name, {}))
        exp_guess = MODEL_DATA[m_name]['initial_guess']
        def_guess = model.initial_guess(1, 1)
        for param in def_guess:
            assert numpy.isclose(exp_guess[param], def_guess[param], 0.01)
        pressure = numpy.geomspace(0.001, 0.9, 12)
        loading = 3 * pressure / (1 + 2 * pressure)
        guess = model.initial_guess(pressure, loading)
        permutation = numpy.array([8, 2, 0, 7, 5, 11, 3, 1, 10, 4, 9, 6])
        assert model.initial_guess(pressure[::-1], loading[::-1]) == guess
        assert model.initial_guess(pressure[permutation], loading[permutation]) == guess
        for param, value in guess.items():
            lower, upper = model.param_bounds[param]
            assert lower < value < upper

    def test_initial_guess_low_pressure_estimate(self):
        model = models.get_isotherm_model('Langmuir')
        pressure = numpy.array([0.01, 0.02, 0.03, 0.04, 0.05, 0.1, 1.0, 0.01])
        loading = numpy.array([0.02, 0.04, 0.06, 0.08, 0.1, 0.3, 1.0, 0.02])
        guess = model.initial_guess(pressure, loading)
        assert guess == pytest.approx({'n_m': 1.1, 'K': 2 / 1.1})
        assert model.initial_guess(pressure[::-1], loading[::-1]) == guess
        with pytest.raises(pgEx.CalculationError, match='finite positive'):
            model.initial_guess([0, numpy.nan], [1, 0])
        with pytest.raises(pgEx.ParameterError, match='matching'):
            model.initial_guess([1, 2], [1])
        for bounds, value in (((0, 1), 0), ((0, 1), 2), ((0, numpy.inf), 1e-12)):
            adjusted = model.initial_guess_bounds({'K': value}, {'K': bounds})['K']
            assert bounds[0] < adjusted < bounds[1]
            if value == 1e-12:
                assert adjusted == value
        with pytest.raises(pgEx.ParameterError, match='interior'):
            model.initial_guess_bounds({'K': 0}, {'K': (0, 0)})
        for value in (1e-12, 1.0, 10.0):
            assert model.initial_guess_bounds({'K': value}, {'K': (0, 1e12)})['K'] == value
        reference, pressure, loading, _ = make_fit_case('Langmuir')
        bounded = models.get_isotherm_model(
            'Langmuir', param_bounds={'K': (0, 1e12)},
            pressure_range=(min(pressure), max(pressure)),
            loading_range=(min(loading), max(loading)),
        )
        bounded.fit(pressure, loading, bounded.initial_guess(pressure, loading), {'max_nfev': 10})
        numpy.testing.assert_allclose(bounded.loading(pressure), reference.loading(pressure), rtol=1e-7)

    def test_initial_guess_site_and_quadratic_limits(self):
        pressure = numpy.geomspace(0.001, 1, 32)
        loading = 5 * 3 * pressure / (1 + 3 * pressure)
        single = models.get_isotherm_model('Langmuir').initial_guess(pressure, loading)
        capacity, affinity = single['n_m'], single['K']
        for name in ('DSLangmuir', 'TSLangmuir', 'DSToth', 'ChemiPhysisorption'):
            model = models.get_isotherm_model(name, **MODEL_CONTEXT.get(name, {}))
            guess = model.initial_guess(pressure, loading)
            sites = (1, 2, 3) if name == 'TSLangmuir' else (1, 2)
            affinities = [guess[f'K{i}'] for i in sites]
            assert len(set(affinities)) == len(sites)
            capacities = [guess[f'n_m{i}'] for i in sites]
            if name == 'ChemiPhysisorption':
                capacities[1] *= numpy.exp(-guess['Ea'] / model.rt)
            assert sum(capacities) == pytest.approx(capacity)
            assert sum(c * k for c, k in zip(capacities, affinities)) == pytest.approx(capacity * affinity)
        model = models.get_isotherm_model('Quadratic')
        model.params = model.initial_guess(pressure, loading)
        expected = capacity * affinity * pressure / (1 + affinity * pressure)
        numpy.testing.assert_allclose(model.loading(pressure), expected, rtol=1e-14)

    def test_candidate_fit_failures_and_selection(self, monkeypatch, caplog):
        reference, pressure, loading, _ = make_fit_case('Langmuir')
        model, _ = make_fitting_model(reference, pressure, loading)
        guess = model.initial_guess(pressure, loading)
        alternative = dict(guess, K=guess['K'] * 10)
        original = model.fit_leastsq
        results = []
        calls = []

        def capture(args):
            calls.append(args['x0'].copy())
            if len(calls) == 1:
                raise pgEx.CalculationError('deliberate candidate failure')
            result = original(args)
            results.append(result)
            return result

        monkeypatch.setattr(model, 'fit_leastsq', capture)
        model.fit(pressure, loading, guess, initial_guesses=[guess, guess, alternative])
        assert len(calls) == 2
        assert 'deliberate candidate failure' in caplog.text
        numpy.testing.assert_allclose(list(model.params.values()), results[0].x)
        saved = model.params.copy(), model.fit_info.copy()
        with pytest.raises(pgEx.CalculationError, match='All automatic starts'):
            model.fit(
                pressure, loading, guess, {'max_nfev': 1},
                initial_guesses=[guess, alternative],
            )
        assert (model.params, model.fit_info) == saved
        results.clear()
        model.fit(
            pressure, loading, guess, {'loss': 'soft_l1'},
            initial_guesses=[guess, alternative],
            residual_mode='relative',
        )
        assert len(results) == 2
        best = min(results, key=lambda result: result.cost)
        numpy.testing.assert_allclose(list(model.params.values()), best.x)
        assert model.fit_info['cost'] == best.cost
        assert model.fit_info['residual_mode'] == 'relative'

    @pytest.mark.parametrize('mode', ['absolute', 'relative', 'log'])
    def test_fit_residual_objectives(self, mode):
        pressure = numpy.array([0.1, 0.3, 1, 3, 10])
        loading = numpy.array([0.23, 0.54, 2.2, 5.7, 21])
        model = models.get_isotherm_model(
            'Henry', pressure_range=(min(pressure), max(pressure)),
            loading_range=(min(loading), max(loading)),
        )
        if mode == 'log':
            expected = numpy.exp(numpy.mean(numpy.log(loading / pressure)))
        else:
            scale = loading if mode == 'relative' else numpy.ones_like(loading)
            expected = numpy.sum(pressure * loading / scale**2) / numpy.sum(pressure**2 / scale**2)
        model.fit(pressure, loading, {'K': 1}, residual_mode=mode)
        assert model.params['K'] == pytest.approx(expected, rel=1e-6)
        predicted = model.loading(pressure)
        residual = numpy.log(predicted / loading) if mode == 'log' else (predicted - loading) / scale
        assert model.fit_info['residual_mode'] == mode
        assert 'weighted' not in model.fit_info
        assert 'response' not in model.fit_info
        assert model.calculates == 'loading'
        assert 'prediction_rmse' not in model.fit_info
        raw_rmse = numpy.sqrt(numpy.mean((predicted - loading)**2))
        assert model.fit_info['rmse'] == pytest.approx(raw_rmse)
        assert model.fit_info['rmse_residual_mode'] == pytest.approx(numpy.sqrt(numpy.mean(residual**2)))
        assert model.fit_info['cost'] == pytest.approx(numpy.sum(residual**2) / 2)

    def test_fit_residual_validation_and_failure_state(self):
        model = models.get_isotherm_model('Henry', pressure_range=(0.1, 1), loading_range=(0.2, 2))
        model.fit([0.1, 1], [0.2, 2], {'K': 1}, residual_mode='log')
        saved = model.params.copy(), model.fit_info.copy()
        with pytest.raises(pgEx.ParameterError):
            model.fit([0.1, 1], [0.2, 2], {'K': 1}, residual_mode='unknown')
        for mode in ('relative', 'log'):
            with pytest.raises(pgEx.ParameterError, match='positive observed'):
                model.fit([0.1, 1], [0, 2], {'K': 1}, residual_mode=mode)
        with pytest.raises(pgEx.CalculationError, match='positive predicted'):
            model.fit([0.1, 1], [0.2, 2], {'K': 0}, residual_mode='log', optimization_params={'method': 'dogbox'})
        assert (model.params, model.fit_info) == saved

    def test_virial_residual_objectives(self):
        from scipy.optimize import least_squares

        loading = numpy.geomspace(0.001, 2, 32)
        design = numpy.column_stack((numpy.ones_like(loading), loading, loading**2, loading**3))
        coefficients = numpy.array([-numpy.log(2), 0.1, 0.01, 0.001])
        pressure = loading * numpy.exp(design @ coefficients)
        pressure *= 1 + 0.005 * numpy.sin(numpy.arange(len(loading)))
        for mode in (None, 'log', 'relative', 'absolute'):
            model = models.get_isotherm_model('Virial')
            model.fit(pressure, loading, {'K': 2, 'A': 0.1, 'B': 0.01, 'C': 0.001}, residual_mode=mode)
            if mode in (None, 'log'):
                expected = numpy.linalg.lstsq(design, numpy.log(pressure / loading), rcond=None)[0]
            else:
                scale = pressure if mode == 'relative' else numpy.ones_like(pressure)
                expected = least_squares(
                    lambda c: (loading * numpy.exp(design @ c) - pressure) / scale, coefficients,
                    xtol=1e-12, ftol=1e-12, gtol=1e-12,
                ).x
            actual = numpy.array([-numpy.log(model.params['K']), model.params['A'], model.params['B'], model.params['C']])
            numpy.testing.assert_allclose(design @ actual, design @ expected, atol=1e-6)
            assert model.fit_info['residual_mode'] == ('log' if mode is None else mode)
            assert 'response' not in model.fit_info
            assert model.calculates == 'pressure'
            predicted = model.pressure(loading)
            residual = (
                numpy.log(predicted / pressure) if mode in (None, 'log')
                else (predicted - pressure) / (pressure if mode == 'relative' else 1)
            )
            assert 'prediction_rmse' not in model.fit_info
            assert model.fit_info['rmse_residual_mode'] == pytest.approx(numpy.sqrt(numpy.mean(residual**2)))
            assert model.fit_info['rmse'] == pytest.approx(
                numpy.sqrt(numpy.mean((predicted - pressure)**2)),
            )
            if mode == 'absolute':
                filtered = models.get_isotherm_model('Virial')
                filtered.fit(
                    numpy.r_[0, pressure], numpy.r_[0, loading],
                    {'K': 2, 'A': 0.1, 'B': 0.01, 'C': 0.001},
                    residual_mode='absolute',
                )
                numpy.testing.assert_allclose(filtered.pressure(loading), model.pressure(loading))
                assert filtered.fit_info['n_points'] == len(loading)

    def test_virial_linear_solve_matches_nonlinear(self):
        """The default log fit must equal the iterative solution it replaces."""
        loading = numpy.geomspace(0.001, 2, 48)
        design = numpy.column_stack((numpy.ones_like(loading), loading, loading**2, loading**3))
        coefficients = numpy.array([-numpy.log(2), 0.1, 0.01, 0.001])
        pressure = loading * numpy.exp(design @ coefficients)
        pressure *= 1 + 0.005 * numpy.sin(numpy.arange(len(loading)))

        linear = models.get_isotherm_model('Virial')
        linear.fit(pressure, loading, {'K': 2, 'A': 0.1, 'B': 0.01, 'C': 0.001})

        # Any optimizer option must select the nonlinear path.
        nonlinear = models.get_isotherm_model('Virial')
        nonlinear.fit(
            pressure, loading, {'K': 2, 'A': 0.1, 'B': 0.01, 'C': 0.001},
            optimization_params={'max_nfev': 5000},
        )

        for key in ('K', 'A', 'B', 'C'):
            assert linear.params[key] == pytest.approx(nonlinear.params[key], rel=1e-6, abs=1e-9)
        assert linear.fit_info['rmse_residual_mode'] == pytest.approx(
            nonlinear.fit_info['rmse_residual_mode'], rel=1e-6,
        )
        # K stays positive by construction rather than by a bound.
        assert linear.params['K'] > 0

    def test_virial_linear_solve_requires_log_residual(self):
        """Non-log objectives are not the linear system's minimizer."""
        loading = numpy.geomspace(0.001, 2, 32)
        design = numpy.column_stack((numpy.ones_like(loading), loading, loading**2, loading**3))
        coefficients = numpy.array([-numpy.log(2), 0.1, 0.01, 0.001])
        pressure = loading * numpy.exp(design @ coefficients)
        for mode in ('absolute', 'relative'):
            model = models.get_isotherm_model('Virial')
            model.fit(pressure, loading, {'K': 2, 'A': 0.1, 'B': 0.01, 'C': 0.001}, residual_mode=mode)
            assert model.fit_info['residual_mode'] == mode

    @pytest.mark.parametrize('name', ['FHVST', 'WVST'])
    def test_pressure_native_residuals(self, name):
        reference, pressure, loading, _ = make_fit_case(name)
        pressure = pressure * (1 + 0.002 * numpy.sin(numpy.arange(len(pressure))))
        for mode in ('absolute', 'relative', 'log'):
            model, guess = make_fitting_model(reference, pressure, loading)
            model.fit(pressure, loading, guess, residual_mode=mode)
            predicted = model.pressure(loading)
            residual = (
                numpy.log(predicted / pressure) if mode == 'log'
                else (predicted - pressure) / (pressure if mode == 'relative' else 1)
            )
            assert 'response' not in model.fit_info
            assert model.calculates == 'pressure'
            assert model.fit_info['cost'] == pytest.approx(numpy.sum(residual**2) / 2)
            assert 'prediction_rmse' not in model.fit_info
            assert model.fit_info['rmse_residual_mode'] == pytest.approx(numpy.sqrt(numpy.mean(residual**2)))
            assert model.fit_info['rmse'] == pytest.approx(
                numpy.sqrt(numpy.mean((predicted - pressure)**2)),
            )

    @pytest.mark.parametrize("m_name", MODEL_DATA.keys())
    def test_models_loading(self, m_name):
        """Test each model's loading function."""

        model = models.get_isotherm_model(m_name, **MODEL_CONTEXT.get(m_name, {}))
        model.params = MODEL_DATA[m_name]['test_parameters']
        test_values = MODEL_DATA[m_name]['test_values']

        for i, p in enumerate(test_values['pressure']):
            assert numpy.isclose(model.loading(p), test_values['loading'][i], 0.001)

    @pytest.mark.parametrize("m_name", [key for key in MODEL_DATA])
    def test_models_pressure(self, m_name):
        """Test each model's pressure function."""

        model = models.get_isotherm_model(m_name, **MODEL_CONTEXT.get(m_name, {}))
        model.params = MODEL_DATA[m_name]['test_parameters']
        test_values = MODEL_DATA[m_name]['test_values']

        for i, load in enumerate(test_values['loading']):
            assert numpy.isclose(model.pressure(load), test_values['pressure'][i], 0.01)

    @pytest.mark.parametrize("m_name", SPREADING_PRESSURE_MODELS)
    def test_models_s_pressure(self, m_name):
        """Test each model's spreading pressure function."""

        model = models.get_isotherm_model(m_name, **MODEL_CONTEXT.get(m_name, {}))
        model.params = MODEL_DATA[m_name]['test_parameters']
        test_values = MODEL_DATA[m_name]['test_values']

        for i, p in enumerate(test_values['pressure']):
            assert numpy.isclose(model.spreading_pressure(p), test_values['spreading_pressure'][i], 0.001)

    @pytest.mark.parametrize('m_name, overrides', SPREADING_PRESSURE_CASES)
    def test_models_s_pressure_integral(self, m_name, overrides):
        parameters = {**MODEL_DATA[m_name]['test_parameters'], **overrides}
        model = models.get_isotherm_model(m_name, parameters=parameters, **MODEL_CONTEXT.get(m_name, {}))
        pressure = numpy.geomspace(*FIT_DOMAINS[m_name], 12)

        for p in pressure:
            expected = quad(lambda x: model.loading(x) / x, 0, p, epsabs=1e-12, epsrel=1e-12)[0]
            actual = model.spreading_pressure(float(p))
            assert numpy.isscalar(actual)
            assert actual == pytest.approx(expected, rel=1e-8, abs=1e-12)

    @pytest.mark.parametrize('m_name, overrides', SPREADING_PRESSURE_CASES)
    def test_models_s_pressure_derivative(self, m_name, overrides):
        parameters = {**MODEL_DATA[m_name]['test_parameters'], **overrides}
        model = models.get_isotherm_model(m_name, parameters=parameters, **MODEL_CONTEXT.get(m_name, {}))
        pressure = numpy.geomspace(*FIT_DOMAINS[m_name], 12)
        step = 1e-5

        for p in pressure:
            derivative = (
                model.spreading_pressure(float(p * numpy.exp(step)))
                - model.spreading_pressure(float(p * numpy.exp(-step)))
            ) / (2 * step)
            # The finite difference divides a small spreading-pressure difference
            # by a small step; models whose pi depends on a numerical loading
            # inverse inherit its ~1e-12 root tolerance, amplified here.
            assert derivative == pytest.approx(model.loading(p), rel=1e-6, abs=1e-12)

    @pytest.mark.parametrize('m_name', ANALYTICAL_SPREADING_PRESSURES)
    def test_models_s_pressure_array_and_origin(self, m_name):
        model = models.get_isotherm_model(
            m_name, parameters=MODEL_DATA[m_name]['test_parameters'], **MODEL_CONTEXT.get(m_name, {}),
        )
        pressure = numpy.concatenate(([0.0], numpy.geomspace(*FIT_DOMAINS[m_name], 12)))
        expected = numpy.array([model.spreading_pressure(float(p)) for p in pressure])
        actual = model.spreading_pressure(pressure)

        assert model.spreading_pressure(0.0) == 0.0
        assert actual.shape == pressure.shape
        numpy.testing.assert_allclose(actual, expected, rtol=1e-12, atol=0)

        matrix = pressure.reshape(1, -1)
        numpy.testing.assert_allclose(model.spreading_pressure(matrix), actual.reshape(1, -1))
        assert model.spreading_pressure(numpy.empty((2, 0))).shape == (2, 0)

    @pytest.mark.parametrize('t', [1e-6, 0.001, 0.01, 0.1, 0.6, 0.99, 1, 1.01, 2, 10, 1e6])
    @pytest.mark.parametrize('log_activity', [-700, -10, 0, 10, 700])
    def test_toth_s_pressure_extremes(self, t, log_activity):
        model = models.get_isotherm_model('Toth', parameters={'n_m': 5, 'K': 1, 't': t})

        def log_coverage(coordinate):
            return min(coordinate, 0) - numpy.logaddexp(0, -t * abs(coordinate)) / t

        peak = log_coverage(log_activity)
        if numpy.exp(peak) == 0:
            expected = 0
        else:
            # Normalize the log-coordinate integral to retain tiny, finite values.
            integrand = lambda s: numpy.exp(log_coverage(log_activity - s) - peak)
            split = max(log_activity, 0)
            integral = quad(integrand, 0, split, epsabs=1e-11, epsrel=1e-11)[0] if split else 0
            integral += quad(integrand, split, numpy.inf, epsabs=1e-11, epsrel=1e-11)[0]
            expected = 5 * numpy.exp(peak) * integral
        actual = model.spreading_pressure(numpy.exp(log_activity))
        assert numpy.isfinite(actual) and actual >= 0
        assert actual == pytest.approx(expected, rel=1e-8, abs=1e-310)

    @pytest.mark.parametrize('K, pressure', [(1e200, 1e200), (1e-200, 1e-200)])
    def test_toth_s_pressure_affinity_product_extremes(self, K, pressure):
        model = models.get_isotherm_model('Toth', parameters={'n_m': 5, 'K': K, 't': 2})
        log_activity = numpy.log(K) + numpy.log(pressure)
        expected = 5 * numpy.logaddexp(log_activity, numpy.logaddexp(0, 2 * log_activity) / 2)
        assert model.spreading_pressure(pressure) == pytest.approx(expected, rel=1e-12, abs=0)

    def test_toth_s_pressure_large_hypergeometric_parameters(self):
        t, log_activity = 0.0032584970659588703, 1068.0858908133332
        model = models.get_isotherm_model(
            'Toth', parameters={'n_m': 1, 'K': numpy.exp(log_activity / 2), 't': t},
        )
        expected = quad(
            lambda s: numpy.exp(log_activity - s - numpy.logaddexp(0, t * (log_activity - s)) / t),
            0, numpy.inf, epsabs=1e-12, epsrel=1e-12,
        )[0]
        assert model.spreading_pressure(numpy.exp(log_activity / 2)) == pytest.approx(expected, rel=1e-10)

    @pytest.mark.parametrize('overrides', [{'n_m': 0}, {'K': 0}])
    def test_toth_s_pressure_inactive(self, overrides):
        model = models.get_isotherm_model('Toth', parameters={'n_m': 5, 'K': 3, 't': 0.6, **overrides})
        assert model.spreading_pressure(0) == model.spreading_pressure(1e300) == 0
        numpy.testing.assert_array_equal(model.spreading_pressure(numpy.array([0, 1e300])), [0, 0])

    @pytest.mark.parametrize('m', [1, 2, 3, 6])
    @pytest.mark.parametrize('temperature', [100, 300, 1000])
    def test_da_s_pressure_temperature_and_saturation(self, m, temperature):
        model = models.get_isotherm_model(
            'DA', parameters={'n_m': 5, 'e': 3000, 'm': m}, temperature=temperature,
        )
        a = 3000 / (gas_constant * temperature)
        expected = quad(lambda u: 5 * a * numpy.exp(-u**m), 0, numpy.inf)[0]
        assert model.spreading_pressure(1) == pytest.approx(expected, rel=1e-10)
        if m == 2:
            dr = models.get_isotherm_model('DR', parameters={'n_m': 5, 'e': 3000}, temperature=temperature)
            pressure = numpy.array([0, 1e-300, 0.001, 0.5, 1])
            numpy.testing.assert_allclose(model.spreading_pressure(pressure), dr.spreading_pressure(pressure))

    @pytest.mark.parametrize('temperature', [100, 300, 1000])
    def test_chemi_s_pressure_site_sum(self, temperature):
        parameters = {'n_m1': 5, 'K1': 3, 't1': 0.6, 'n_m2': 2, 'K2': 4, 'Ea': 1000}
        model = models.get_isotherm_model('ChemiPhysisorption', parameters=parameters, temperature=temperature)
        toth = models.get_isotherm_model('Toth', parameters={'n_m': 5, 'K': 3, 't': 0.6})
        langmuir = models.get_isotherm_model('Langmuir', parameters={'n_m': 2, 'K': 4})
        pressure = numpy.array([0, 0.001, 1, 100])
        expected = toth.spreading_pressure(pressure) + numpy.exp(-1000 / model.rt) * langmuir.spreading_pressure(pressure)
        numpy.testing.assert_allclose(model.spreading_pressure(pressure), expected, rtol=1e-12)

    @pytest.mark.parametrize('a', [-0.9, 0, 1, 10])
    def test_fhvst_s_pressure_rounded_saturation(self, a):
        model = models.get_isotherm_model('FHVST', parameters={'n_m': 1, 'K': 3, 'a1v': a})
        pressure = 1e300
        assert model.loading(pressure) == 1
        expected = numpy.log(pressure) + numpy.log(3) + numpy.log1p(a) - a
        assert model.spreading_pressure(pressure) == pytest.approx(expected, rel=1e-12)
        step = 1e-4
        derivative = (
            model.spreading_pressure(pressure * numpy.exp(step))
            - model.spreading_pressure(pressure * numpy.exp(-step))
        ) / (2 * step)
        assert derivative == pytest.approx(1, rel=1e-8)

    @pytest.mark.parametrize('m_name', ['Virial', 'FHVST'])
    def test_loading_native_s_pressure_invalid(self, m_name, caplog):
        model = models.get_isotherm_model(m_name, parameters=MODEL_DATA[m_name]['test_parameters'])
        with caplog.at_level(logging.WARNING, logger='pygaps'):
            actual = model.spreading_pressure(numpy.array([0, 0.1, -1, numpy.inf, numpy.nan]))
        assert actual[0] == 0 and numpy.isfinite(actual[1])
        assert numpy.isnan(actual[2:]).all()
        assert caplog.records

    def test_fhvst_s_pressure_small_interaction_cancellation(self):
        a = 1e100
        model = models.get_isotherm_model('FHVST', parameters={'n_m': 1, 'K': 1, 'a1v': a})
        pressure = 0.1
        cov = model.loading(pressure)
        expected = cov * quad(
            lambda u: 1 / (1 - cov * u) + a * a * cov * u / (1 + a * cov * u)**2,
            0, 1, epsabs=1e-12, epsrel=1e-12,
        )[0]
        assert model.spreading_pressure(pressure) == pytest.approx(expected, rel=1e-12, abs=0)

    def test_virial_s_pressure_turning_point(self, caplog):
        model = models.get_isotherm_model('Virial', parameters={'K': 1, 'A': -1, 'B': 0, 'C': 0})
        maximum_pressure = 1 / numpy.e
        with caplog.at_level(logging.WARNING, logger='pygaps'):
            result = model.spreading_pressure(numpy.array([maximum_pressure, maximum_pressure * 1.01]))
        assert result[0] == pytest.approx(0.5, rel=1e-12)
        assert numpy.isnan(result[1])
        assert caplog.records

    @pytest.mark.parametrize("m_name", [key for key in MODEL_DATA])
    def test_models_fit_function(self, m_name):
        """Recover a known curve on points not used in the fit."""
        reference, pressure, loading, held_input = make_fit_case(m_name)
        model, guess = make_fitting_model(reference, pressure, loading)
        options = {'max_nfev': 2000}
        model.fit(pressure, loading, guess, optimization_params=options)
        assert options == {'max_nfev': 2000}

        prediction = getattr(model, model.calculates)(held_input)
        expected = getattr(reference, reference.calculates)(held_input)
        assert prediction.shape == held_input.shape
        assert numpy.isfinite(prediction).all()
        assert numpy.isfinite(expected).all()
        numpy.testing.assert_allclose(prediction, expected, rtol=FIT_RTOL, atol=FIT_ATOL)
        assert numpy.isfinite(list(model.params.values())).all()
        assert numpy.isfinite(model.fit_info['rmse']) and model.fit_info['rmse'] >= 0
        assert numpy.isfinite(model.fit_info['rmse_residual_mode']) and model.fit_info['rmse_residual_mode'] >= 0
        observed = loading if model.calculates == 'loading' else pressure
        native_prediction = model.loading(pressure) if model.calculates == 'loading' else model.pressure(loading)
        numpy.testing.assert_allclose(
            model.fit_info['rmse'],
            numpy.sqrt(numpy.mean((native_prediction - observed)**2)),
            rtol=1e-6, atol=1e-14,
        )
        numpy.testing.assert_allclose(
            model.fit_info['rmse_residual_mode'], calculate_rmse_residual_mode(model, pressure, loading),
            rtol=1e-6, atol=1e-14,
        )
        numpy.testing.assert_allclose(recoverable_parameters(model), recoverable_parameters(reference), rtol=FIT_RTOL, atol=1e-8)

    @pytest.mark.parametrize('m_name', MODEL_DATA)
    def test_models_array_guess(self, m_name):
        reference, pressure, loading, _ = make_fit_case(m_name)
        model, _ = make_fitting_model(reference, pressure, loading)
        guess = model.initial_guess(pressure, loading)

        assert set(guess) == set(model.param_names)
        assert numpy.isfinite(list(guess.values())).all()
        for key, value in guess.items():
            lower, upper = model.param_bounds[key]
            assert lower <= value <= upper

    @pytest.mark.parametrize('m_name', ['Henry', 'Langmuir', 'Virial'])
    def test_models_fit_rmse_with_residual(self, m_name):
        """Verify reported RMSE with a nonzero, independently recomputed residual."""
        reference, pressure, loading, _ = make_fit_case(m_name)
        noise = 1 + 0.005 * numpy.sin(numpy.arange(len(pressure)))
        if reference.calculates == 'loading':
            loading = loading * noise
        else:
            pressure = pressure * noise
        model, guess = make_fitting_model(reference, pressure, loading)
        model.fit(pressure, loading, guess, optimization_params={'max_nfev': 2000})

        expected_rmse = calculate_rmse_residual_mode(model, pressure, loading)
        assert numpy.isfinite(expected_rmse) and expected_rmse > 1e-5
        numpy.testing.assert_allclose(model.fit_info['rmse_residual_mode'], expected_rmse, rtol=1e-6, atol=1e-14)

    @pytest.mark.parametrize('m_name', ANALYTICAL_INVERSES)
    def test_models_fit_analytical_inverse(self, m_name):
        reference, pressure, loading, held_input = make_fit_case(m_name)
        model, guess = make_fitting_model(reference, pressure, loading)
        model.fit(pressure, loading, guess, optimization_params={'max_nfev': 2000})
        predicted_loading = model.loading(held_input)

        inverse = model.pressure(predicted_loading)
        assert inverse.shape == held_input.shape
        numpy.testing.assert_allclose(inverse, held_input, rtol=FIT_RTOL, atol=FIT_ATOL)
        scalar_inverse = model.pressure(float(predicted_loading[len(held_input) // 2]))
        assert numpy.isscalar(scalar_inverse)
        numpy.testing.assert_allclose(scalar_inverse, held_input[len(held_input) // 2], rtol=FIT_RTOL, atol=FIT_ATOL)

    @pytest.mark.parametrize('m_name, overrides, capacity, saturation_pressure', ANALYTICAL_INVERSE_CASES)
    def test_models_analytical_inverse_round_trip(self, m_name, overrides, capacity, saturation_pressure, caplog):
        parameters = {**MODEL_DATA[m_name]['test_parameters'], **overrides}
        model = models.get_isotherm_model(m_name, parameters=parameters, **MODEL_CONTEXT.get(m_name, {}))
        assert model.pressure(0.0) == 0.0
        if capacity == 0:
            numpy.testing.assert_array_equal(model.pressure(numpy.zeros((2, 3))), numpy.zeros((2, 3)))
        else:
            maximum = 0.999 * capacity if numpy.isfinite(capacity) else 1000
            loading = numpy.geomspace(maximum * 1e-12, maximum, 24).reshape(4, 6)
            pressure = model.pressure(loading)

            assert pressure.shape == loading.shape
            assert numpy.isfinite(pressure).all() and (pressure > 0).all()
            numpy.testing.assert_allclose(model.loading(pressure), loading, rtol=1e-10, atol=0)
            scalar = model.pressure(float(loading[2, 3]))
            assert numpy.isscalar(scalar)
            assert scalar == pytest.approx(pressure[2, 3], rel=1e-12)
            assert model.pressure(numpy.array(loading[2, 3])) == pytest.approx(scalar, rel=1e-12)

        if numpy.isfinite(capacity):
            assert model.pressure(float(capacity)) == saturation_pressure
            numpy.testing.assert_array_equal(model.pressure([0.0, capacity]), [0.0, saturation_pressure])
        assert model.pressure(numpy.empty((0, 2))).shape == (0, 2)
        assert not caplog.records

    @pytest.mark.parametrize('m_name, overrides, capacity, saturation_pressure', ANALYTICAL_INVERSE_CASES)
    def test_models_analytical_inverse_invalid_loading(self, m_name, overrides, capacity, saturation_pressure, caplog):
        parameters = {**MODEL_DATA[m_name]['test_parameters'], **overrides}
        model = models.get_isotherm_model(m_name, parameters=parameters, **MODEL_CONTEXT.get(m_name, {}))
        invalid = [-1.0, numpy.nan, numpy.inf, -numpy.inf]
        if numpy.isfinite(capacity):
            invalid.append(capacity + max(1.0, capacity))
        with caplog.at_level(logging.WARNING, logger='pygaps'):
            for value in invalid:
                caplog.clear()
                assert numpy.isnan(model.pressure(value))
                assert len(caplog.records) == 1
                assert model.name in caplog.records[0].message and 'NaN' in caplog.records[0].message

            caplog.clear()
            valid = 0.5 * min(capacity, 1.0)
            expected = model.pressure(valid)
            loading = numpy.array([[0.0, invalid[0]], [valid, invalid[-1]]])
            actual = model.pressure(loading)
            assert actual.shape == loading.shape
            numpy.testing.assert_allclose(actual[:, 0], [0.0, expected], rtol=1e-12, atol=0)
            assert numpy.isnan(actual[:, 1]).all()
            assert len(caplog.records) == 1

    @pytest.mark.parametrize('m_name', ['Henry', 'Virial'])
    def test_models_fit_exhausted_budget(self, m_name):
        reference, pressure, loading, _ = make_fit_case(m_name)
        model, guess = make_fitting_model(reference, pressure, loading)
        with pytest.raises(pgEx.CalculationError, match='maximum number of function evaluations'):
            model.fit(pressure, loading, guess, optimization_params={'max_nfev': 1})

    @pytest.mark.parametrize('add_point', [True, False])
    def test_virial_fit_ignores_retired_option(self, add_point, caplog):
        reference, pressure, loading, _ = make_fit_case('Virial')
        model, guess = make_fitting_model(reference, pressure, loading)
        options = {'add_point': add_point, 'max_nfev': 2000}
        model.fit(pressure, loading, guess, optimization_params=options)
        assert options == {'add_point': add_point, 'max_nfev': 2000}
        assert any('add_point' in record.message and 'deprecated and ignored' in record.message for record in caplog.records)
        assert model.fit_info['rmse_residual_mode'] == pytest.approx(
            calculate_rmse_residual_mode(model, pressure, loading), abs=1e-14,
        )
        numpy.testing.assert_allclose(model.pressure(loading), pressure, rtol=FIT_RTOL)

    @pytest.mark.parametrize('scale', [1.0, 1e-3, 1e3])
    @pytest.mark.parametrize('add_point', [None, True, False])
    def test_virial_fit_insufficient_low_loading(self, scale, add_point, caplog):
        loading = scale * numpy.array([1.0, 1.5, 2.0])
        parameters = MODEL_DATA['Virial']['test_parameters']
        scaled_parameters = {
            'K': parameters['K'] * scale,
            'A': parameters['A'] / scale,
            'B': parameters['B'] / scale**2,
            'C': parameters['C'] / scale**3,
        }
        reference = models.get_isotherm_model('Virial', parameters=scaled_parameters)
        pressure = reference.pressure(loading)
        model, guess = make_fitting_model(reference, pressure, loading)
        options = {} if add_point is None else {'add_point': add_point}
        with pytest.raises(pgEx.CalculationError, match='very few points below 0.5'):
            model.fit(pressure, loading, guess, optimization_params=options)
        assert options == ({} if add_point is None else {'add_point': add_point})
        if add_point is not None:
            assert any('deprecated and ignored' in record.message for record in caplog.records)


NEW_MODELS = ('Unilan', 'Sips', 'FowlerGuggenheim', 'DubininSerpinsky')


@pytest.mark.modelling
class TestAdditionalModels:
    @pytest.mark.parametrize('name, parameters', [
        ('Unilan', {'n_m': 5, 'K': 2, 's': -1}),
        ('Unilan', {'n_m': 5, 'K': 2, 's': numpy.inf}),
        ('Sips', {'n_m': 5, 'K': 2, 't': 0}),
        ('Sips', {'n_m': 5, 'K': -2, 't': 1}),
        ('FowlerGuggenheim', {'n_m': 0, 'K': 2, 'g': 0}),
        ('DubininSerpinsky', {'n_0': 2, 'c': -1}),
    ])
    @pytest.mark.parametrize('method', ['loading', 'pressure', 'spreading_pressure'])
    def test_invalid_parameters_fail_explicitly(self, name, parameters, method):
        model = models.get_isotherm_model(name, parameters=parameters)
        with pytest.raises(pgEx.ParameterError):
            getattr(model, method)(0.1)

    @pytest.mark.parametrize('name, parameters', [('Unilan', {'s': 1}), ('Sips', {'t': 0.5})])
    @pytest.mark.parametrize('inactive', ['n_m', 'K'])
    def test_inactive_sites(self, name, parameters, inactive):
        model = models.get_isotherm_model(name, parameters={'n_m': 5, 'K': 2, **parameters, inactive: 0})
        for method in ('loading', 'spreading_pressure'):
            actual = getattr(model, method)(1.0)
            assert numpy.isscalar(actual) and actual == 0
            numpy.testing.assert_array_equal(getattr(model, method)(numpy.array([[0, 1]])), [[0, 0]])

    @pytest.mark.parametrize('s', [0, 1e-10, 0.000999, 0.001, 0.01, 1, 10, 100, 1000])
    @pytest.mark.parametrize('z', [-700, -10, 0, 10, 700])
    def test_unilan_uniform_energy_integral(self, s, z):
        model = models.get_isotherm_model('Unilan', parameters={'n_m': 5, 'K': 1, 's': s})
        # Normalize the dilute integral so quadrature does not discard tiny values.
        peak = -numpy.logaddexp(0, -(z + s))
        intervals = [-1, 1]
        if s > 0 and -s < z < s:
            intervals.insert(1, -z / s)
        coverage = sum(
            quad(
                lambda u: numpy.exp(-numpy.logaddexp(0, -(z + s * u)) - peak),
                low, high, epsabs=1e-11, epsrel=1e-11,
            )[0] for low, high in zip(intervals[:-1], intervals[1:])
        ) * numpy.exp(peak) / 2
        integral = sum(
            quad(
                lambda u: numpy.logaddexp(0, z + s * u) / numpy.exp(peak),
                low, high, epsabs=1e-11, epsrel=1e-11,
            )[0] for low, high in zip(intervals[:-1], intervals[1:])
        ) * numpy.exp(peak) / 2
        pressure = numpy.exp(z)
        assert model.loading(pressure) == pytest.approx(5 * coverage, rel=1e-8, abs=1e-310)
        assert model.spreading_pressure(pressure) == pytest.approx(5 * integral, rel=1e-8, abs=1e-310)

    @pytest.mark.parametrize('s', [0, 1e-300, 1e-10, 0.001, 1, 10, 100])
    def test_unilan_analytical_inverse(self, s):
        model = models.get_isotherm_model('Unilan', parameters={'n_m': 5, 'K': 3, 's': s})
        coverage = numpy.array([1e-12, 0.01, 0.5, 0.99, 1 - 1e-12])
        pressure = model.pressure(5 * coverage)
        numpy.testing.assert_allclose(model.loading(pressure), 5 * coverage, rtol=1e-9, atol=1e-14)
        # Independent uniform average evaluated at the inverted pressures.
        for theta, p in zip(coverage[1:-1], pressure[1:-1]):
            z = numpy.log(3) + numpy.log(p)
            expected = quad(lambda u: expit(z + s * u), -1, 1, epsabs=1e-12)[0] / 2
            assert expected == pytest.approx(theta, rel=1e-10)

    @pytest.mark.parametrize('name, parameters', [
        ('Unilan', {'s': 0}),
        ('Sips', {'t': 1}),
        ('FowlerGuggenheim', {'g': 0}),
    ])
    def test_langmuir_limits(self, name, parameters):
        model = models.get_isotherm_model(name, parameters={'n_m': 5, 'K': 3, **parameters})
        pressure = numpy.geomspace(1e-100, 1e100, 50)
        z = numpy.log(3) + numpy.log(pressure)
        numpy.testing.assert_allclose(model.loading(pressure), 5 * expit(z), rtol=1e-10)
        numpy.testing.assert_allclose(model.spreading_pressure(pressure), 5 * numpy.logaddexp(0, z), rtol=1e-10)

    @pytest.mark.parametrize('name, parameters', [
        ('Unilan', {'s': 1}),
        ('Sips', {'t': 0.6}),
    ])
    def test_affinity_product_overflow(self, name, parameters):
        model = models.get_isotherm_model(name, parameters={'n_m': 5, 'K': 1e200, **parameters})
        pressure = numpy.array([0, 1e-200, 1, 1e200])
        assert numpy.isfinite(model.loading(pressure)).all()
        assert numpy.isfinite(model.spreading_pressure(pressure)).all()
        assert model.spreading_pressure(1e200) == pytest.approx(5 * 400 * numpy.log(10), rel=1e-12)

    @pytest.mark.parametrize('t', [1e-6, 0.1, 0.5, 1, 2, 100])
    def test_sips_coverage_and_inverse(self, t):
        model = models.get_isotherm_model('Sips', parameters={'n_m': 5, 'K': 2, 't': t})
        coverage = numpy.array([0.2, 0.5, 0.8]) if t >= 0.1 else numpy.array([0.4999, 0.5, 0.5001])
        pressure = model.pressure(5 * coverage)
        numpy.testing.assert_allclose(model.loading(pressure), 5 * coverage, rtol=1e-12)
        numpy.testing.assert_allclose(model.spreading_pressure(pressure), -5 / t * numpy.log1p(-coverage), rtol=1e-12)

    @pytest.mark.parametrize('g', [-100, -1, 0, 1, 3, 3.999999])
    def test_fowler_unique_equilibrium(self, g):
        model = models.get_isotherm_model('FowlerGuggenheim', parameters={'n_m': 5, 'K': 2, 'g': g})
        theta = numpy.array([1e-12, 0.01, 0.49, 0.5, 0.51, 0.99, 1 - 1e-12])
        pressure = theta / (2 * (1 - theta)) * numpy.exp(-g * theta)
        assert numpy.all(numpy.diff(pressure) > 0)
        numpy.testing.assert_allclose(model.loading(pressure), 5 * theta, rtol=1e-8, atol=1e-12)
        expected = 5 * (-numpy.log1p(-theta) - g * theta**2 / 2)
        numpy.testing.assert_allclose(model.spreading_pressure(pressure), expected, rtol=1e-9)

    @pytest.mark.parametrize('g', [-100, 0, 3.9])
    def test_fowler_saturation_vacancy(self, g):
        model = models.get_isotherm_model('FowlerGuggenheim', parameters={'n_m': 1, 'K': 2, 'g': g})
        assert model.loading(1e300) == 1
        expected = numpy.log(1e300) + numpy.log(2) + g / 2
        assert model.spreading_pressure(1e300) == pytest.approx(expected, rel=1e-12)

    @pytest.mark.parametrize('g', [4, 10, numpy.nan, numpy.inf])
    @pytest.mark.parametrize('method', ['loading', 'pressure', 'spreading_pressure'])
    def test_fowler_rejects_multiphase_interaction(self, g, method):
        model = models.get_isotherm_model('FowlerGuggenheim', parameters={'n_m': 5, 'K': 2, 'g': g})
        with pytest.raises(pgEx.ParameterError, match='g < 4'):
            getattr(model, method)(0.1)

    def test_fowler_fit_bounds_and_failure_isolation(self):
        reference = models.get_isotherm_model('FowlerGuggenheim', parameters={'n_m': 5, 'K': 2, 'g': 2})
        loading = numpy.linspace(0.1, 4.8, 40)
        pressure = reference.pressure(loading)
        model = models.get_isotherm_model(
            'FowlerGuggenheim', parameters=reference.params, param_bounds={'g': (-10, 10)},
        )
        original = model.to_dict()
        bounds = model.param_bounds.copy()
        guess = {'n_m': 6, 'K': 1.5, 'g': 1}
        with pytest.raises(pgEx.CalculationError):
            model.fit(pressure, loading, guess, optimization_params={'max_nfev': 1})
        assert model.to_dict() == original
        assert model.param_bounds == bounds
        model.fit(pressure, loading, guess)
        assert model.params['n_m'] > loading.max()
        assert model.params['g'] < 4
        numpy.testing.assert_allclose(model.pressure(loading), pressure, rtol=1e-7)
        assert model.param_bounds == bounds
        with pytest.raises(pgEx.ParameterError, match='param_bounds'):
            model.fit(pressure, loading, guess, optimization_params={'bounds': (0, numpy.inf)})
        model.param_bounds['n_m'] = (0, 4)
        with pytest.raises(pgEx.ParameterError, match='physical fitting domain'):
            model.fit(pressure, loading, guess)

    @pytest.mark.parametrize('c', [0.5, 1, 2])
    def test_dubinin_relative_domain(self, c, isotherm_parameters, caplog):
        model = models.get_isotherm_model('DubininSerpinsky', parameters={'n_0': 2, 'c': c})
        with pytest.raises(pgEx.ParameterError, match='relative pressure'):
            pygaps.ModelIsotherm(model=model, **isotherm_parameters)
        properties = {**isotherm_parameters, 'pressure_mode': 'relative', 'pressure_unit': None}
        isotherm = pygaps.ModelIsotherm(model=model, **properties)
        with caplog.at_level(logging.WARNING, logger='pygaps'):
            loading = isotherm.loading_at(numpy.array([0, 0.1, 1 / c, 1.01, -1, numpy.inf]))
            integral = isotherm.spreading_pressure_at(numpy.array([0, 0.1, 1 / c, 1.01, -1, numpy.inf]))
        assert loading[0] == integral[0] == 0
        assert numpy.isfinite(loading[1]) and numpy.isfinite(integral[1])
        assert numpy.isnan(loading[2:]).all() and numpy.isnan(integral[2:]).all()
        assert caplog.records

    def test_dubinin_fit_keeps_pole_outside_data(self):
        reference = models.get_isotherm_model('DubininSerpinsky', parameters={'n_0': 2, 'c': 1.5})
        pressure = numpy.linspace(0.01, 0.6, 40)
        loading = reference.loading(pressure)
        model = models.get_isotherm_model('DubininSerpinsky', param_bounds={'c': (0, 10)})
        model.fit(pressure, loading, model.initial_guess(pressure, loading))
        assert model.params['c'] * pressure.max() < 1
        assert model.param_bounds['c'] == (0, 10)
        numpy.testing.assert_allclose(model.loading(pressure), loading, rtol=1e-7)
        with pytest.raises(pgEx.ParameterError, match='relative pressures'):
            model.fit([0.1, 1.1], [1, 2], {'n_0': 2, 'c': 0.1})

    @pytest.mark.parametrize('name', NEW_MODELS)
    @pytest.mark.parametrize('mode', ['absolute', 'relative', 'log'])
    def test_public_fit_and_serialization(self, name, mode, isotherm_parameters):
        parameters = MODEL_DATA[name]['test_parameters']
        reference = models.get_isotherm_model(name, parameters=parameters)
        pressure = numpy.geomspace(0.001, 0.9 if name == 'DubininSerpinsky' else 10, 48)
        loading = reference.loading(pressure)
        properties = dict(isotherm_parameters)
        if name == 'DubininSerpinsky':
            properties.update(pressure_mode='relative', pressure_unit=None)
        point = pygaps.PointIsotherm(pressure=pressure, loading=loading, **properties)
        fitted = models.model_iso(point, model=name, residual_mode=mode)
        numpy.testing.assert_allclose(fitted.loading_at(pressure), loading, rtol=1e-5)
        assert fitted.model.fit_info['residual_mode'] == mode
        restored = parsing.isotherm_from_json(parsing.isotherm_to_json(fitted))
        assert restored.model.name == fitted.model.name
        assert restored.model.params == fitted.model.params
        assert restored.model.fit_info == fitted.model.fit_info
        numpy.testing.assert_array_equal(restored.model.pressure_range, fitted.model.pressure_range)
        numpy.testing.assert_array_equal(restored.model.loading_range, fitted.model.loading_range)
        numpy.testing.assert_allclose(restored.loading_at(pressure), loading, rtol=1e-5)
        assert not models.is_model_guess(name)
