"""Check the differential identity used in the adsorption-potential reference."""

import numpy
import pytest

from pygaps.modelling import model_from_dict


@pytest.mark.modelling
@pytest.mark.parametrize(
    'name, parameters',
    [
        ('Henry', {'K': 2.0}),
        ('Langmuir', {'K': 0.5, 'n_m': 3.0}),
        ('DSLangmuir', {'K1': 0.5, 'n_m1': 3.0, 'K2': 0.1, 'n_m2': 2.0}),
        ('TSLangmuir', {'K1': 0.5, 'n_m1': 3.0, 'K2': 0.1, 'n_m2': 2.0, 'K3': 0.2, 'n_m3': 1.0}),
        ('Toth', {'K': 0.5, 'n_m': 3.0, 't': 0.8}),
        ('DSToth', {'K1': 0.5, 'n_m1': 3.0, 't1': 0.8, 'K2': 0.1, 'n_m2': 2.0, 't2': 1.2}),
        ('ChemiPhysisorption', {'K1': 0.5, 'n_m1': 3.0, 't1': 0.8, 'K2': 0.1, 'n_m2': 2.0, 'Ea': 1000}),
        ('Freundlich', {'K': 2.0, 'm': 1.5}),
    ],
)
def test_toth_correction_matches_loading_derivative(name, parameters):
    model = model_from_dict({'name': name, 'parameters': parameters, 'temperature': 300.0})
    for pressure in (0.1, 1.0, 5.0):
        step = pressure * 1e-5
        derivative = (model.loading(pressure + step) - model.loading(pressure - step)) / (2 * step)
        expected = model.loading(pressure) / (pressure * derivative) - 1
        numpy.testing.assert_allclose(model.toth_correction(pressure), expected, rtol=1e-6, atol=1e-8)


@pytest.mark.modelling
@pytest.mark.parametrize(
    'name, parameters, constant',
    [
        ('Henry', {'K': 2.0}, 0.0),
        ('Freundlich', {'K': 2.0, 'm': 1.5}, 0.5),
    ],
)
def test_constant_toth_correction_preserves_input_shape(name, parameters, constant):
    """Constant-correction models must not collapse array input to a scalar."""
    model = model_from_dict({'name': name, 'parameters': parameters, 'temperature': 300.0})
    pressure = numpy.array([0.1, 1.0, 5.0])

    array_result = model.toth_correction(pressure)
    assert array_result.shape == pressure.shape
    numpy.testing.assert_allclose(array_result, constant)

    scalar_result = model.toth_correction(1.0)
    assert numpy.ndim(scalar_result) == 0
    assert scalar_result == pytest.approx(constant)
