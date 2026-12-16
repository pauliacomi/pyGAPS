"""Predict isotherms at different temperatures given a measured isotherm and isosteric heats of adsorption."""

import copy
import warnings

import numpy as np
import pandas as pd
from scipy import constants

from pygaps import logger
from pygaps.core.pointisotherm import PointIsotherm
from pygaps.graphing import prediction_graphs
from pygaps.units.converter_mode import c_loading
from pygaps.units.converter_mode import c_material
from pygaps.utilities.exceptions import ParameterError

R = constants.gas_constant


def predict_isotherm_from_enthalpy_clapeyron(
    isotherm: PointIsotherm,
    temperature_prediction: float,
    isosteric_enthalpy_dictionary: dict = None,
    branch: str = 'ads',
    verbose: bool = False,
    dographs: bool = True,
    *,
    loading_units: str = 'mol/kg',
) -> PointIsotherm:
    r"""
    Predict an isotherm at a given temperature from isosteric heats of adsorption.

    Predicts isotherm at a given temperature :math:`T_p`, from isosteric
    heats of adsorption :math:`\Delta H_{st}`, and pressure :math:`P_e` and
    temperature :math:`T_e` of original experimental isotherm. Uses the
    Clausius-Clapeyron relationship to calculate the predicted pressures;

    .. math::
        \ln{P_p} = \left[ \Delta H_{st} \frac{T_p - T_e}{R T_p T_e} + \ln{P_e} \right ]_n

    Isosteric enthalpy, :math:`\Delta H_{st}`, can be input in two ways. The order
    of preference is as below;

    1. Defined in the ``enthalpy`` column of the isotherm's other data.
    2. As a dictionary passed through ``isosteric_enthalpy_dictionary``.

    With option 1, it is important to ensure that the enthalpies
    actually correspond to loading points.

    Parameters
    ----------
    isotherm: PointIsotherm
        The experimental isotherm that has been measured.
        If it has an 'enthalpy' key in other_data, this will be used as the
        isosteric enthalpies with which to perform the calculation. Please
        ensure that these actually correspond to the loadings in the isotherm.
    temperature_prediction: float
        The temperature at which to predict the isotherm. Units are K.
    isosteric_enthalpy_dictionary: dict, optional
        Requires ``loading`` in mol/kg by default, and
        ``isosteric_enthalpy`` in kJ/mol. To use the output of
        :func:`~pygaps.characterisation.enth_sorp_clapeyron.enthalpy_sorption_clapeyron`
        in the input isotherm's units, set ``loading_units='isotherm'``.
        The existing ``enthalpy_sorption`` key is also accepted. If both keys
        are present their values must agree. Only used if the isotherm has no
        ``enthalpy`` column; that column must also be in kJ/mol.
    branch: {'ads', 'des', None}, optional
        Branch of the isotherm with which enthalpy is associated. Defaults to
        adsorption.
    verbose: bool, optional
        Whether to be verbose. Defaults to False.
    dographs: bool, optional
        Whether to plot when ``verbose`` is enabled.
    loading_units: {'mol/kg', 'isotherm'}, optional
        Units of dictionary loadings. Defaults to mol/kg for compatibility.
        Set to ``'isotherm'`` to use the input isotherm's loading/material
        units and bases. Does not affect an embedded ``enthalpy`` column.

    Returns
    -------
    predicted_isotherm: PointIsotherm
        The isotherm predicted from the above parameters. Pressure in Pa,
        loading in mol/kg.
    """
    if loading_units not in ('mol/kg', 'isotherm'):
        raise ParameterError("loading_units must be 'mol/kg' or 'isotherm'.")

    if isosteric_enthalpy_dictionary is None and 'enthalpy' not in isotherm.other_keys:
        raise ParameterError(
            '''
            There is no enthalpy specified. This can be specified by passing
            a dictionary of 'loading' and 'isosteric_enthalpy', or by passing
            an isotherm with enthalpy in its 'other_keys'
            '''
        )

    isotherm_local = copy.copy(isotherm)  # avoid mutating the original isotherm
    isotherm_local.convert(
        pressure_unit='Pa',
        pressure_mode='absolute',
        loading_unit='mol',
        loading_basis='molar',
        material_unit='kg',
        material_basis='mass',
    )
    isotherm_local.convert_temperature(unit_to='K')
    temperature_isotherm = isotherm_local.temperature

    if 'enthalpy' in isotherm_local.other_keys:
        enthalpy = isotherm_local.other_data(key='enthalpy', branch=branch)
        loading = isotherm_local.loading(branch=branch)
        if verbose:
            logger.info("Enthalpy retrieved from original_isotherm.other_keys.")

    elif isosteric_enthalpy_dictionary is not None:
        enthalpy_keys = [key for key in ('isosteric_enthalpy', 'enthalpy_sorption') if key in isosteric_enthalpy_dictionary]
        if 'loading' not in isosteric_enthalpy_dictionary or not enthalpy_keys:
            raise ParameterError(
                "The enthalpy dictionary requires 'loading' and either 'isosteric_enthalpy' or 'enthalpy_sorption' (kJ/mol)."
            )

        enthalpy = np.asarray(isosteric_enthalpy_dictionary[enthalpy_keys[0]])
        if len(enthalpy_keys) == 2 and not np.array_equal(enthalpy, isosteric_enthalpy_dictionary[enthalpy_keys[1]]):
            raise ParameterError("The dictionary contains conflicting enthalpy values.")
        loading = np.asarray(isosteric_enthalpy_dictionary['loading'])
        if loading_units == 'isotherm':
            loading = c_loading(
                loading,
                basis_from=isotherm.loading_basis,
                basis_to='molar',
                unit_from=isotherm.loading_unit,
                unit_to='mol',
                adsorbate=isotherm.adsorbate,
                temp=temperature_isotherm,
                basis_material=isotherm.material_basis,
                unit_material=isotherm.material_unit,
            )
            loading = c_material(
                loading,
                basis_from=isotherm.material_basis,
                basis_to='mass',
                unit_from=isotherm.material_unit,
                unit_to='kg',
                material=isotherm.material,
            )

        if verbose:
            logger.info(
                '''
                Using enthalpy from isosteric_enthalpy_dictionary.
                '''
            )

    pressure_current = isotherm_local.pressure_at(
        loading,
        branch=branch,
        pressure_unit='Pa',
        interp_fill='extrapolate',
    )

    if not (len(loading) == len(pressure_current) == len(enthalpy)):
        raise ParameterError(
            f'''
            Loading, P_experiment, and enthalpies are different lengths.
            Check your data.
            Have you used the right branch ({branch})?
            '''
        )

    pressure_prediction = predict_pressure_raw(enthalpy, temperature_prediction, temperature_isotherm, pressure_current)

    isotherm_prediction = PointIsotherm(
        pressure=pressure_prediction,
        loading=loading,
        material=isotherm_local.material,
        adsorbate=str(isotherm_local.adsorbate),
        temperature=temperature_prediction,
        pressure_mode='absolute',
        pressure_unit='Pa',
        loading_basis='molar',
        loading_unit='mol',
        loading_definition=isotherm_local.loading_definition,
        material_basis='mass',
        material_unit='kg',
        temperature_unit='K',
        branch=branch if branch is not None else 'guess',
        apparatus='predicted from pygaps',
    )

    if verbose and dographs:
        prediction_graphs.plot_predict_isotherm_from_enthalpy(
            isotherm_local,
            isotherm_prediction,
            loading,
            enthalpy,
            branch=branch,
        )

    return isotherm_prediction


def predict_isosurface_from_enthalpy_clapeyron(
    isotherm: PointIsotherm,
    temperatures_prediction: list[float] = None,
    pressures_prediction: list[float] = None,
    isosteric_enthalpy_dictionary: dict = None,
    num: int = None,
    temperature_range: tuple[float, float] = None,
    branch: str = 'ads',
    verbose: bool = True,
    *,
    loading_units: str = 'mol/kg',
):
    r"""
    Predict loading as a function of pressure and temperature.

    Predicts loading as a function of pressure and temperature, from a single
    isotherm and a heat of adsorption. Uses `predict_isotherm` function which
    relies on the Clausius Clapeyron equation;

    .. math::
        \ln{P_p} = \left[ \Delta H_{st} \frac{T_p - T_e}{R T_p T_e} + \ln{P_e} \right ]_n

    Parameters
    ----------
    isotherm: PointIsotherm
        The experimental isotherm that has been measured.
        If it has an 'enthalpy' key in other_data, this will be used as the
        isosteric enthalpies with which to perform the calculation. Please
        ensure that these actually correspond to the loadings in the isotherm.
    temperatures_prediction: list[float], optional
        The temperatures (x-axis) of the resultant grid. If None, will use an
        array +/- 50 K from the temperature of `isotherm`. Number of
        steps defaults to be that of `pressures` array.
    pressures_prediction: list[float], optional
        The pressures (y-axis) of the resultant grid. If None, will use
        pressures in range of original isotherm, distributed linearly. Number
        of steps is determined by `num` parameter.
    isosteric_enthalpy_dictionary: dict, optional
        As for :func:`predict_isotherm_from_enthalpy_clapeyron`: ``loading``
        defaults to mol/kg, and ``isosteric_enthalpy`` (or
        ``enthalpy_sorption``) is in kJ/mol. Set ``loading_units='isotherm'``
        to use the input isotherm's units and bases. An embedded ``enthalpy``
        column takes precedence.
    num: int, optional
        The number of steps to use when generating the grid.
    temperature_range: tuple[float, float], optional
        Minimum and maximum prediction temperatures in K, used when
        ``temperatures_prediction`` is not supplied.
    branch: {'ads', 'des', None}, optional
        Branch of the isotherm with which enthalpy is associated. Defaults to
        adsorption.
    verbose: bool, optional
        Whether to be verbose. Defaults to False.
    loading_units: {'mol/kg', 'isotherm'}, optional
        Units of dictionary loadings, as for
        :func:`predict_isotherm_from_enthalpy_clapeyron`. Defaults to mol/kg.
        Does not affect an embedded ``enthalpy`` column.

    Returns
    -------
    grid: pandas DataFrame
        Predicted loadings in mol/kg, indexed by temperature in K and with
        pressure columns in Pa. Values outside each predicted isotherm's
        pressure range are missing.
    """
    if loading_units not in ('mol/kg', 'isotherm'):
        raise ParameterError("loading_units must be 'mol/kg' or 'isotherm'.")

    isotherm_local = copy.copy(isotherm)  # avoid mutating the original isotherm
    isotherm_local.convert(
        pressure_unit='Pa',
        pressure_mode='absolute',
    )
    isotherm_local.convert_temperature(unit_to='K')
    temperature_current = isotherm_local.temperature

    if branch is None:
        raise ParameterError(
            """
            Functionality for both branches not completed yet. Please use 'ads'
            or 'des'.
            """
        )

    if num is None:
        num = 100

    if pressures_prediction is None:
        pressures_prediction = np.linspace(
            min(isotherm_local.pressure(branch=branch)),
            max(isotherm_local.pressure(branch=branch)),
            num=num,
        )

    if temperatures_prediction is None:
        if temperature_range is None:
            temperature_range = [temperature_current - 50, temperature_current + 50]
        if temperature_range[0] < 0:
            temperature_range[0] = 0
        temperatures_prediction = np.linspace(
            temperature_range[0],
            temperature_range[1],
            num=len(pressures_prediction),
        )

    data = []
    for T in temperatures_prediction:
        isotherm_predicted = predict_isotherm_from_enthalpy_clapeyron(
            temperature_prediction=T,
            isotherm=isotherm_local,
            isosteric_enthalpy_dictionary=isosteric_enthalpy_dictionary,
            branch=branch,
            verbose=False,
            loading_units=loading_units,
        )
        lims = [min(isotherm_predicted.pressure()), max(isotherm_predicted.pressure())]

        loadings = [float(isotherm_predicted.loading_at(p, branch=branch)) if lims[0] < p < lims[1] else None for p in pressures_prediction]
        data.append(loadings)

    grid = pd.DataFrame(
        data=data,
        index=temperatures_prediction,
        columns=pressures_prediction,
    )

    if verbose:
        import matplotlib.pyplot as plt

        prediction_graphs.plot_predict_isosurface_from_enthalpy(
            grid,
            original_temperature=isotherm_local.temperature,
            units={
                'temperature': 'K',
                'loading': 'mol',
                'material': 'kg',
            },
        )
        plt.show()

    return grid


def predict_pressure_raw(
    isosteric_enthalpy: list[float] = None,
    temperature_prediction: float = None,
    temperature_current: float = None,
    pressure_current: list[float] = None,
) -> list[float]:
    r"""
    Predict pressures at a given temperature from isosteric heats of adsorption.

    Utility function for predicting pressures at a given temperature :math:`T_p`,
    :math:`P_p` from isosteric heats of adsorption :math:`\Delta H_{st}`, and
    pressure :math:`P_e` and temperature :math:`T_e` of original experimental
    isotherm. Uses the Clausius-Clapeyron relationship;

    .. math::
        \ln{P_p} = \left[ \Delta H_{st} \frac{T_p - T_e}{R T_p T_e} + \ln{P_e} \right ]_n

    Parameters
    ----------
    isosteric_enthalpy: list[float]
        Molar isosteric enthalpies of adsorption. Units must be kJ/mol.
    temperature_prediction: float
        Temperature at which to predict an isotherm. Units must be K.
    temperature_current: float
        Temperature of measured isotherm. Units must be K.
    pressure_current: list[float]
        Pressures associated with isosteric enthalpies of adsorption. Units
        should be Pa.

    Returns
    -------
    pressure_prediction: list[float]
        Predicted pressures, in Pa if you've done everything else correctly.

    """
    if len(isosteric_enthalpy) != len(pressure_current):
        raise ParameterError('''enthalpy and P_experiment must be same length.''')

    RTT = R * temperature_current * temperature_prediction
    T_difference = temperature_prediction - temperature_current
    if abs(T_difference) > 50:
        warnings.warn(
            UserWarning(
                rf'''
            Difference in experimental and prediction temperatures is more
            than 50 K ({T_difference} K). This method may not be reliable
            for predicting a new isotherm.
            '''
            )
        )

    pressure_prediction = [np.exp(((1e3 * H * T_difference) / RTT) + np.log(P)) for H, P in zip(isosteric_enthalpy, pressure_current)]

    return pressure_prediction
