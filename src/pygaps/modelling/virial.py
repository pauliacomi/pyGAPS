"""Virial isotherm model."""

from copy import copy

import numpy
from numpy.typing import ArrayLike

from pygaps import logger
from pygaps.modelling._model_math import _fit_quality_diagnostics
from pygaps.modelling._model_math import _fit_residual
from pygaps.modelling._model_math import _fit_statistics
from pygaps.modelling._model_math import _validate_fit_residual
from pygaps.modelling._model_math import _warn_fit_quality
from pygaps.modelling.base_model import IsothermBaseModel
from pygaps.utilities.exceptions import CalculationError
from pygaps.utilities.exceptions import ParameterError


class _LinearFitResult:
    """Minimal result container matching the linear Virial solve.

    Parameters
    ----------
    x : ndarray
        Solved coefficients in the model's parameter order.
    cost : float
        Half the sum of squared log residuals, matching SciPy's convention.
    design : ndarray, optional
        Least-squares design matrix, exposed as ``jac`` for fit diagnostics.
    """

    def __init__(self, x, cost, design=None):
        self.x = x
        self.cost = cost
        self.jac = design
        self.message = 'linear least-squares Virial solve'


def _linear_virial_coefficients(loading, observed_log_ratio):
    """Solve the linear Virial system by least squares.

    The residual ``A n + B n^2 + C n^3 - ln K - ln(p/n)`` is linear in
    ``(-ln K, A, B, C)``, so the minimizer is a single dense solve.

    Parameters
    ----------
    loading : ndarray
        Observed loadings, all strictly positive.
    observed_log_ratio : ndarray
        Observed ``ln(p/n)`` values.

    Returns
    -------
    ndarray
        Coefficients ordered as ``(-ln K, A, B, C)``.

    Raises
    ------
    CalculationError
        If the design matrix is rank deficient and no unique solution exists.
    """
    design = numpy.column_stack(
        (numpy.ones_like(loading), loading, loading**2, loading**3)
    )
    coefficients, _, rank, _ = numpy.linalg.lstsq(design, observed_log_ratio, rcond=None)
    if rank < design.shape[1]:
        raise CalculationError(
            "The virial polynomial is rank deficient at the observed loadings; "
            "the linear solve has no unique solution."
        )
    return coefficients


def _linear_solve_applies(optimization_params, residual_mode, bounds):
    """Decide whether the linear Virial solve reproduces the requested fit.

    The closed form minimizes the logarithmic residual only. Any option that
    changes the objective, the loss, the parameter domain or the solver
    requires the nonlinear path so the requested behavior is preserved.

    Parameters
    ----------
    optimization_params : dict
        User-supplied optimizer options; empty when none were given.
    residual_mode : str
        Validated residual definition.
    bounds : list
        Parameter bounds in the model's parameter order.

    Returns
    -------
    bool
        True when the linear solve is equivalent to the requested fit.
    """
    if optimization_params:
        return False
    if residual_mode != 'log':
        return False
    # The linear solve is unconstrained; only the default infinite A/B/C bounds
    # and a positive lower bound on K are reproduced exactly.
    lower, upper = bounds
    return lower[0] > 0 and all(
        low == -numpy.inf and high == numpy.inf for low, high in zip(lower[1:], upper[1:])
    )


class Virial(IsothermBaseModel):
    r"""
    A virial isotherm model with 3 factors.

    .. math::

        p(n) = n \exp{(-\ln{K_H} + An + Bn^2 + Cn^3)}

    Notes
    -----
    A virial isotherm model attempts to fit the measured data to a factorized
    exponent relationship between loading and pressure.

    .. math::

        p = n \exp{(K_1n^0 + K_2n^1 + K_3n^2 + K_4n^3 + ... + K_i n^{i-1})}

    It has been applied with success to describe the behaviour of standard as
    well as supercritical isotherms. The factors are usually empirical,
    although some physical interpretation is possible:
    the Henry constant describes the low-loading adsorbate-surface affinity.
    A and higher coefficients describe loading-dependent nonideality,
    including adsorbate-adsorbate interactions.

    .. math::

        K_1 = -\ln{K_{H,0}}

    In practice, besides the first constant, only 2-3 factors are used.

    """

    # Model parameters
    name = 'Virial'
    formula = r"p(n) = n \exp{(-\ln{K_H} + An + Bn^2 + Cn^3)}"
    calculates = 'pressure'
    param_names = ("K", "A", "B", "C")
    param_default_bounds = (
        (1e-12, numpy.inf),
        (-numpy.inf, numpy.inf),
        (-numpy.inf, numpy.inf),
        (-numpy.inf, numpy.inf),
    )

    def loading(self, pressure):
        """
        Calculate loading at specified pressure.

        Invert pressure numerically on the increasing branch connected to
        zero loading, using independent bracketed roots in log-loading
        coordinates with a log-pressure residual, avoiding exponentiation
        of the Virial polynomial.

        Parameters
        ----------
        pressure : float or ndarray
            The pressure at which to calculate the loading.

        Returns
        -------
        float or ndarray
            Loading at specified pressure, preserving the input shape.

        Notes
        -----
        The first local pressure maximum ends the branch; a stationary point
        without a decrease does not. At the maximum, return the turning-point
        loading. Larger pressures, negative or non-finite inputs, and failed
        roots return NaN element-wise with a logger warning. Zero pressure
        returns zero loading.
        """
        A, B, C = (self.params[key] for key in ('A', 'B', 'C'))
        roots = numpy.roots([3 * C, 2 * B, A, 1.0])
        positive = sorted(
            root.real
            for root in roots
            if abs(root.imag) <= 1e-10 * max(1, abs(root.real)) and root.real > 0
        )
        upper = numpy.inf
        for index, root in enumerate(positive):
            after = (root + positive[index + 1]
                     ) / 2 if index + 1 < len(positive) else root + max(1.0, root)
            if 1 + after * (A + after * (2 * B + after * 3 * C)) < 0:
                upper = root
                break

        def log_pressure(log_loading):
            n = numpy.exp(log_loading)
            return log_loading - numpy.log(self.params['K']) + n * (A + n * (B + n * C))

        with numpy.errstate(over='ignore', under='ignore', invalid='ignore', divide='ignore'):
            maximum = numpy.exp(log_pressure(numpy.log(upper))
                                ) if numpy.isfinite(upper) else numpy.inf

        def calculate(values):
            limit = numpy.nextafter(upper, 0.0) if numpy.isfinite(upper) else numpy.finfo(float).max
            roots = self._bracketed_root(
                lambda coordinate, target: log_pressure(coordinate) - target,
                numpy.log(values),
                numpy.log(numpy.nextafter(0.0, 1.0)),
                numpy.log(limit),
            )
            return numpy.minimum(numpy.exp(roots), limit)

        return self._inverse_values(
            pressure,
            calculate,
            maximum if self.params['K'] > 0 else 0,
            upper,
            'loading',
        )

    def pressure(self, loading):
        """
        Calculate pressure at specified loading.

        The Virial model calculates the pressure directly.

        Parameters
        ----------
        loading : float
            The loading at which to calculate the pressure.

        Returns
        -------
        float
            Pressure at specified loading.
        """
        return loading * numpy.exp(
            -numpy.log(self.params['K']) + self.params['A'] * loading +
            self.params['B'] * loading**2 + self.params['C'] * loading**3
        )

    def spreading_pressure(self, pressure):
        r"""
        Calculate spreading pressure at specified gas pressure.

        Function that calculates spreading pressure by solving the
        following integral at each point i.

        .. math::

            \pi(p_i) = \int_{0}^{p_i} \frac{n(p)}{p} \, dp

        The analytic integral is evaluated on the same increasing branch
        connected to zero loading as :meth:`loading`:

        .. math::

            \pi(p) = n + \frac{A n^2}{2} + \frac{2B n^3}{3}
                     + \frac{3C n^4}{4},\qquad n = n(p).

        Parameters
        ----------
        pressure : float or ndarray
            The pressure at which to calculate the spreading pressure.

        Returns
        -------
        float or ndarray
            Spreading pressure, preserving shape and the loading inverse's
            element-wise NaN policy for invalid or unavailable pressures.
        """
        n = self.loading(pressure)
        A, B, C = (self.params[key] for key in ('A', 'B', 'C'))
        return n * (1 + n * (A / 2 + n * (2 * B / 3 + n * 3 * C / 4)))

    def initial_guess(self, pressure, loading):
        """
        Return initial guess for fitting.

        Parameters
        ----------
        pressure : ndarray
            Pressure data.
        loading : ndarray
            Loading data.

        Returns
        -------
        dict
            Dictionary of initial guesses for the parameters.
        """
        saturation_loading, langmuir_k = super().initial_guess(pressure, loading)
        guess = {"K": saturation_loading * langmuir_k, "A": 0, "B": 0, "C": 0}
        guess = self.initial_guess_bounds(guess)
        return guess

    def fit(
        self,
        pressure: ArrayLike,
        loading: ArrayLike,
        param_guess: dict[str, float],
        optimization_params: dict | None = None,
        residual_mode: str | None = None,
        verbose: bool = False,
    ) -> None:
        """
        Fit model to data using nonlinear optimization with least squares loss function.

        Trial parameters are evaluated without changing model state. Resulting
        parameters and RMSE are assigned to self only after optimization succeeds.

        Parameters
        ----------
        pressure : ndarray
            The pressures of each point.
        loading : ndarray
            The loading for each point.
        optimization_params : dict
            Custom parameters to pass to SciPy.optimize.least_squares.
        residual_mode : {'absolute', 'relative', 'log'}, optional
            Pressure residual definition. Defaults to log, preserving the
            conventional ln(p/n) objective at fixed observed loading.
        verbose : bool, optional
            Prints out extra information about steps taken.
        """
        optimization_params = dict(optimization_params or {})
        pressure = numpy.asarray(pressure, dtype=float)
        loading = numpy.asarray(loading, dtype=float)
        if pressure.ndim != 1 or pressure.shape != loading.shape:
            raise ParameterError(
                "Fitting requires matching one-dimensional pressure and loading arrays."
            )

        # Only the historical default may filter nonpositive pressures before log validation.
        default_residual = residual_mode is None
        residual_mode = 'log' if default_residual else residual_mode
        _validate_fit_residual(
            pressure,
            'absolute' if default_residual else residual_mode,
        )

        # TODO: Remove add_point compatibility handling in the next major release.
        if 'add_point' in optimization_params:
            optimization_params.pop('add_point')
            logger.warning(
                "Virial's 'add_point' option is deprecated and ignored. Synthetic observations are no longer added; "
                "provide at least three points below half the maximum observed loading."
            )
        if verbose:
            logger.info(f"Attempting to model using {self.name}")

        # parameter names (cannot rely on order in Dict)
        param_names = list(self.params)
        guess = numpy.array([param_guess[param] for param in param_names])
        bounds = [[self.param_bounds[param][0] for param in param_names],
                  [self.param_bounds[param][1] for param in param_names]]

        # remove invalid values in function
        zero_values = ~numpy.logical_and(pressure > 0, loading > 0)
        if any(zero_values):
            logger.warning('Removed points which are equal to 0.')
            pressure = pressure[~zero_values]
            loading = loading[~zero_values]

        # Validate again after filtering, including the case where no points remain.
        _validate_fit_residual(pressure, residual_mode)

        # define fitting function as polynomial transformed input
        ln_p_over_n = numpy.log(numpy.divide(pressure, loading))

        fractional_loading = loading / max(loading)
        if len(fractional_loading[fractional_loading < 0.5]) < 3:
            raise CalculationError(
                """
                The isotherm recorded has very few points below 0.5
                fractional loading. The resulting virial polynomial will
                likely be unstable in the low loading region.

                Record at least three points below half the maximum observed
                loading before attempting a virial fit.
                """
            )

        def log_residual(x, L, observed_log_ratio):
            parameters = dict(zip(param_names, x))
            log_ratio = parameters['C'] * L**3 + parameters['B'] * L**2 + parameters[
                'A'] * L - numpy.log(parameters['K'])
            return log_ratio - observed_log_ratio

        def fit_func(x, L, ln_p_over_n):
            residual = log_residual(x, L, ln_p_over_n)
            if residual_mode == 'log':
                return residual

            # At fixed loading, exp(log residual) is predicted/observed pressure.
            with numpy.errstate(over='ignore'):
                predicted = numpy.exp(residual) * pressure
            return _fit_residual(predicted, pressure, residual_mode)

        if _linear_solve_applies(optimization_params, residual_mode, bounds):
            coefficients = _linear_virial_coefficients(loading, ln_p_over_n)
            # The solve returns (-ln K, A, B, C); K must stay positive by construction.
            x = numpy.array([numpy.exp(-coefficients[0]), coefficients[1], coefficients[2], coefficients[3]])
            log_ratio = log_residual(x, loading, ln_p_over_n)
            cost = 0.5 * float(numpy.dot(log_ratio, log_ratio))
            opt_res = _LinearFitResult(x, cost, design=numpy.column_stack(
                (numpy.ones_like(loading), loading, loading**2, loading**3)
            ))
        else:
            kwargs = {
                "fun": fit_func,  # fitting function
                "x0": guess,  # initial guess
                "bounds": bounds,  # bounds of the parameters
                "args": (loading, ln_p_over_n),  # extra arguments to the fit function
                # "loss": 'huber',                     # use a loss function against outliers
                # "f_scale": 0.1,                      # scale of outliers
            }
            if optimization_params:
                kwargs.update(optimization_params)

            opt_res = self.fit_leastsq(kwargs)

        # Evaluate final predictions without publishing trial parameters on self.
        trial_model = copy(self)
        trial_model.params = dict(zip(param_names, opt_res.x))
        with numpy.errstate(over='ignore'):
            predicted = trial_model.pressure(loading)

        residuals = fit_func(opt_res.x, loading, ln_p_over_n)
        _fit_residual(predicted, pressure, 'absolute')
        fit_info = _fit_statistics(
            predicted,
            pressure,
            residuals,
            residual_mode,
            opt_res.cost,
        )
        fit_info.update(_fit_quality_diagnostics(
            getattr(opt_res, 'jac', None),
            param_names,
            opt_res.cost,
            len(pressure),
            message=getattr(opt_res, 'message', None),
        ))
        _warn_fit_quality(self.name, fit_info)

        # assign params
        for index, _ in enumerate(param_names):
            self.params[param_names[index]] = opt_res.x[index]

        self.fit_info = fit_info

        if verbose:
            from pygaps.graphing.calc_graphs import virial_plot

            logger.info(
                f"Model {self.name} success, native-response RMSE is {self.fit_info['rmse']:.4g}; "
                f"residual-mode RMSE is {self.fit_info['rmse_residual_mode']:.4g}"
            )
            n_load = numpy.linspace(1e-2, numpy.amax(loading), 100)
            virial_plot(
                loading,
                ln_p_over_n,
                n_load,
                numpy.log(numpy.divide(self.pressure(n_load), n_load)),
                added_point=False,
            )
