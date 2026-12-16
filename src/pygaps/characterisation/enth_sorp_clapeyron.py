"""Module calculating the isosteric enthalpy for isotherms at different temperatures."""

import numpy
from scipy import constants
from scipy import stats

from pygaps.core.modelisotherm import ModelIsotherm
from pygaps.core.pointisotherm import PointIsotherm
from pygaps.utilities.exceptions import ParameterError


def enthalpy_sorption_clapeyron(
    isotherms: "list[PointIsotherm | ModelIsotherm]",
    loading_points: list = None,
    branch: str = 'ads',
    verbose: bool = False,
):
    r"""
    Calculate the isosteric enthalpy of adsorption (in kJ/mol) using the Clausius-Clapeyron equation.

    The equation is applied to several isotherms recorded at distinct
    temperatures on the same material and with the same adsorbate.

    Parameters
    ----------
    isotherms : list[PointIsotherms | ModelIsotherm]
        The isotherms to use in calculation of the isosteric enthalpy. They should all
        be measured on the same material and adsorbate, at distinct temperatures.
        Relative pressures are converted to absolute pressures using each
        isotherm's adsorbate and temperature.
    loading_points : list[float], optional
        The loading points at which the isosteric enthalpy should be calculated.
        Default will be 50 equally spaced points in the common loading range,
        inset by one percent of the range width at each end.
        The points must be within the range of loading of all passed isotherms, or
        else the calculation cannot complete.
    branch : str
        The branch of the isotherms to take, defaults to adsorption branch.
    verbose : bool
        Whether to print out extra information and generate a graph.

    Returns
    -------
    result_dict : dict
        A dictionary with the isosteric enthalpies per loading, with the form:

        - ``isosteric_enthalpy`` (array) : the isosteric enthalpy of adsorption in kJ/mol
        - ``loading`` (array) : loading in the first isotherm's loading and material units/bases
        - ``slopes`` (array) : the exact log(p) vs 1/T slope for each point
        - ``correlation`` (array) : correlation coefficient for each point
        - ``std_errs`` (array) : estimated standard errors for each point

    Raises
    ------
    ParameterError
        When something is wrong with the function parameters.

    Notes
    -----
    *Description*

    The isosteric enthalpies are calculated from experimental data using the Clausius-Clapeyron
    equation as the starting point:

    .. math::

        \Big( \frac{\partial \ln P}{\partial T} \Big)_{n_a} = -\frac{\Delta H_{ads}}{R T^2}

    Where :math:`\Delta H_{ads}` is the enthalpy of adsorption. In order to approximate the
    partial differential, two or more isotherms are measured at different temperatures. The
    assumption made is that the enthalpy of adsorption does not vary in the temperature range
    chosen. Therefore, the isosteric enthalpy of adsorption can be calculated by using the pressures
    at which the loading is identical using the following equation for each point:

    .. math::

        \Delta H_{ads} = - R \frac{\partial \ln P}{\partial 1 / T}

    and plotting the values of :math:`\ln P` against :math:`1 / T` we should obtain a straight
    line with a slope of :math:`- \Delta H_{ads} / R.`

    *Limitations*

    The isosteric enthalpy is sensitive to the differences in pressure between
    the two isotherms. If the isotherms measured are too close together, the
    error margin will increase.

    The method also assumes that enthalpy of adsorption does not vary with
    temperature. If the variation is large for the system in question, the
    isosteric enthalpy calculation will give unrealistic values.

    Even with carefully measured experimental data, there are two assumptions
    used in deriving the Clausius-Clapeyron equation: an ideal bulk gas phase
    and a negligible adsorbed phase molar volume. These have a significant
    effect on the calculated isosteric enthalpies of adsorption, especially at
    high relative pressures and for heavy adsorbates.

    TODO The caller must ensure that all loadings have the same adsorption
    definition (absolute, excess, or net) and compatible sample states.
    pyGAPS does not yet provide a canonical loading-definition flag or
    conversion mechanism, so these conditions are not checked here.

    See Also
    --------
    pygaps.characterisation.enth_sorp_clapeyron.isosteric_enthalpy_raw : low level method

    """
    # Check more than one isotherm
    if len(isotherms) < 2:
        raise ParameterError('Pass at least two isotherms.')

    # Check same material
    if not all(x.material == isotherms[0].material for x in isotherms):
        raise ParameterError('Isotherms passed are not measured on the same material.')

    if not all(x.adsorbate == isotherms[0].adsorbate for x in isotherms):
        raise ParameterError('Isotherms passed do not have the same adsorbate.')

    # Check same basis
    if len(set(x.loading_basis for x in isotherms)) > 1:
        raise ParameterError('Isotherm passed are in a different loading basis.')
    if len(set(x.material_basis for x in isotherms)) > 1:
        raise ParameterError('Isotherm passed are in a different material basis.')

    # Get temperatures
    temperatures = _validate_temperatures([x.temperature for x in isotherms])

    if branch not in ('ads', 'des'):
        raise ParameterError("Branch must be 'ads' or 'des'.")

    # Loading
    load_args = {
        'branch': branch,
        'loading_unit': isotherms[0].loading_unit,
        'material_unit': isotherms[0].material_unit,
    }
    # Get a minimum and maximum loading common for all isotherms
    bounds = []
    for isotherm in isotherms:
        values = numpy.asarray(isotherm.loading(**load_args), dtype=float)
        if values.ndim != 1 or values.size == 0 or not numpy.all(numpy.isfinite(values)):
            raise ParameterError(f"Each isotherm must have finite loading data on the '{branch}' branch.")
        bounds.append((values.min(), values.max()))
    min_loading = max(bound[0] for bound in bounds)
    max_loading = min(bound[1] for bound in bounds)
    if min_loading > max_loading:
        raise ParameterError('Isotherms have no common loading range on the selected branch.')

    if loading_points is None:
        if min_loading == max_loading:
            raise ParameterError('The common loading range must have positive width for automatic loading points.')
        inset = 0.01 * (max_loading - min_loading)
        loading = numpy.linspace(min_loading + inset, max_loading - inset, 50)
    else:
        try:
            loading = numpy.asarray(loading_points, dtype=float)
        except (TypeError, ValueError) as err:
            raise ParameterError('Loading points must be a nonempty one-dimensional array of finite numbers.') from err
        if loading.ndim != 1 or loading.size == 0 or not numpy.all(numpy.isfinite(loading)):
            raise ParameterError('Loading points must be a nonempty one-dimensional array of finite numbers.')
        if numpy.any((loading < min_loading) | (loading > max_loading)):
            raise ParameterError('Loading points must lie within the common loading range of all isotherms.')

    # Get pressure point for each isotherm at loading
    pressures = numpy.array([
        iso.pressure_at(loading, pressure_mode='absolute', pressure_unit='Pa', **load_args)
        for iso in isotherms
    ]).T

    (
        iso_enthalpy,
        slopes,
        correlation,
        std_errs,
    ) = isosteric_enthalpy_raw(
        pressures,
        temperatures,
    )

    if verbose:
        from pygaps.graphing.calc_graphs import isosteric_enthalpy_plot

        isosteric_enthalpy_plot(
            loading,
            iso_enthalpy,
            std_errs,
            isotherms[0].units,
        )

    return {
        'loading': loading,
        'isosteric_enthalpy': iso_enthalpy,
        'slopes': slopes,
        'correlation': correlation,
        'std_errs': std_errs,
    }


def _validate_temperatures(temperatures):
    """Validate temperatures shared by the high- and low-level calculators."""
    try:
        temperatures = numpy.asarray(temperatures, dtype=float)
    except (TypeError, ValueError) as err:
        raise ParameterError('Temperatures must be a one-dimensional array of finite positive numbers in K.') from err
    if (
        temperatures.ndim != 1 or temperatures.size < 2
        or not numpy.all(numpy.isfinite(temperatures)) or numpy.any(temperatures <= 0)
    ):
        raise ParameterError('Pass at least two finite positive temperatures in a one-dimensional array, in K.')
    if numpy.unique(temperatures).size != temperatures.size:
        raise ParameterError('Temperatures must be distinct; repeated temperatures are not supported.')
    with numpy.errstate(over='ignore'):
        inverse_temperatures = 1 / temperatures
    if not numpy.all(numpy.isfinite(inverse_temperatures)) or numpy.unique(inverse_temperatures).size != temperatures.size:
        raise ParameterError('Temperatures must have finite, distinct inverse temperatures.')
    return temperatures


def isosteric_enthalpy_raw(
    pressures: list,
    temperatures: list,
):
    """Calculate the isosteric enthalpy of adsorption using several isotherms recorded at different temperatures on the same material.

    This is a 'bare-bones' function to calculate isosteric enthalpy which is
    designed as a low-level alternative to the main function.
    Designed for advanced use, its parameters have to be manually specified.

    Parameters
    ----------
    pressures : array of arrays
        A two dimensional array of pressures for each isotherm at same loading point,
        in a common absolute pressure unit. For example, if using two isotherms::

            [
                [p1_iso1, p1_iso2],
                [p2_iso1, p2_iso2],
                [p3_iso1, p3_iso2],
                ...
            ]

    temperatures : array
        Distinct, finite positive temperatures of the isotherms, in Kelvin.

    Returns
    -------
    iso_enth : array
        Calculated isosteric enthalpy.
    slopes : array
        Slopes fitted for each point.
    correlations : array
        The correlation of the straight line of each fit.
    stderrs : array
        Standard errors of the fitted isosteric heats in kJ/mol.

    """
    temperatures = _validate_temperatures(temperatures)
    try:
        pressures = numpy.asarray(pressures, dtype=float)
    except (TypeError, ValueError) as err:
        raise ParameterError('Pressures must be a nonempty rectangular array of finite positive numbers.') from err
    if (
        pressures.ndim != 2 or pressures.shape[0] == 0 or pressures.shape[1] != temperatures.size
        or not numpy.all(numpy.isfinite(pressures)) or numpy.any(pressures <= 0)
    ):
        raise ParameterError(
            'Pressures must be a nonempty rectangular array of finite positive numbers, '
            'with one column per temperature.'
        )

    # Calculate inverse temperatures
    inv_t = 1 / temperatures

    iso_enth = []
    slopes = []
    correlations = []
    stderrs = []
    log_pressures = numpy.log(pressures)

    # Calculate enthalpy for each point by a linear fit
    for log_p in log_pressures:
        slope, intercept, corr_coef, p, std_err = stats.linregress(inv_t, log_p)

        iso_enth.append(-constants.gas_constant * slope / 1000)
        slopes.append(slope)
        correlations.append(corr_coef)
        stderrs.append(constants.gas_constant * std_err / 1000)

    return iso_enth, slopes, correlations, stderrs
