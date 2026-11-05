"""Base class for all isotherm models."""

import abc
from copy import copy

import numpy
from scipy import constants
from scipy import optimize

from pygaps import logger
from pygaps.modelling._model_math import _fit_pressure_bounds
from pygaps.utilities.exceptions import CalculationError
from pygaps.utilities.exceptions import ParameterError


class IsothermBaseModel(abc.ABC):
    """Base class for all isotherm models."""

    #
    # Class specific
    name: str = None
    formula: str = None  # formula for the model
    calculates: str = None  # loading/pressure
    param_names: "tuple[str]" = ()
    param_default_bounds: "tuple[tuple[float,float]]" = ()
    requires_temperature = False
    requires_relative_pressure = False
    singularity_pressure_parameter = None

    #
    # Instance specific
    # Dictionary of model parameters
    params: "dict[str,float]" = None
    # Dictionary of bounds for the parameters, if any
    param_bounds: "dict[str, tuple[float, float]]" = None
    # The pressure range on which the model was built.
    pressure_range: "tuple[float,float]" = None
    # The loading range on which the model was built.
    loading_range: "tuple[float,float]" = None
    # Model fit on the provided data
    rmse: float = None

    def __init__(self, **params):
        """Populate instance-specific parameters."""
        # Model parameters
        parameters = params.pop('parameters', None)
        if parameters:
            self.params = {}
            for param in self.param_names:
                try:
                    self.params[param] = parameters[param]
                except KeyError as err:
                    raise KeyError(f"""The isotherm model is missing parameter '{param}'.""") from err
        else:
            self.params = {param: numpy.nan for param in self.param_names}

        # Bounds for the parameters
        parameter_bounds = params.pop('param_bounds', None)
        self.param_bounds = dict(zip(self.param_names, self.param_default_bounds))
        if parameter_bounds:
            for param, bound in parameter_bounds.items():
                if param not in self.param_names:
                    raise ParameterError(f"'{param}' is not a valid parameter in the '{self.name}' model.")
                self.param_bounds[param] = bound

        # Others
        self.pressure_range = params.pop('pressure_range', (numpy.nan, numpy.nan))
        self.loading_range = params.pop('loading_range', (numpy.nan, numpy.nan))
        self.rmse = params.pop('rmse', numpy.nan)
        self.temperature = None
        if self.requires_temperature:
            self.__init_parameters__(params)

    def __init_parameters__(self, params):
        """Initialize temperature-dependent model context, with temperature in Kelvin."""
        if self.requires_temperature and params.get('temperature') is not None:
            try:
                temperature = float(params['temperature'])
            except (TypeError, ValueError) as err:
                raise ParameterError(f"{self.name} requires a finite positive temperature in Kelvin.") from err
            if not numpy.isfinite(temperature) or temperature <= 0:
                raise ParameterError(f"{self.name} requires a finite positive temperature in Kelvin.")
            self.temperature = temperature

    @property
    def rt(self):
        """Return RT in J/mol, requiring an explicit Kelvin temperature."""
        if self.temperature is None:
            raise ParameterError(f"{self.name} requires a temperature in Kelvin before evaluation or fitting.")
        return constants.gas_constant * self.temperature

    def __repr__(self):
        """Print model name."""
        return f"<pyGAPS Isotherm Model, '{self.name}' type>"

    def __str__(self):
        """Print model name and parameters."""
        ret_string = f"{self.name} isotherm model.\nRMSE = {self.rmse:.4g}\nModel parameters:\n"
        for param, val in self.params.items():
            ret_string += f"\t{param} = {val:.4g}\n"
        ret_string += (
            "Model applicable range:\n" + f"\tPressure range: {self.pressure_range[0]:.3g} - {self.pressure_range[1]:.3g}\n"
            f"\tLoading range: {self.loading_range[0]:.3g} - {self.loading_range[1]:.3g}\n"
        )

        return ret_string

    def to_dict(self):
        """Convert model to a dictionary."""
        model_dict = {
            'name': self.name,
            'rmse': self.rmse,
            'parameters': self.params,
            'pressure_range': self.pressure_range,
            'loading_range': self.loading_range,
        }
        if self.requires_temperature and self.temperature is not None:
            model_dict['temperature'] = self.temperature
        return model_dict

    @abc.abstractmethod
    def loading(self, pressure: float) -> float:
        """
        Calculate loading at specified pressure.

        Parameters
        ----------
        pressure : float
            The pressure at which to calculate the loading.

        Returns
        -------
        float
            Loading at specified pressure.
        """

    @abc.abstractmethod
    def pressure(self, loading: float) -> float:
        """
        Calculate pressure at specified loading.

        Parameters
        ----------
        loading : float
            The loading at which to calculate the pressure.

        Returns
        -------
        float
            Pressure at specified loading.
        """

    @abc.abstractmethod
    def spreading_pressure(self, pressure: float) -> float:
        """
        Calculate spreading pressure at specified gas pressure.

        Parameters
        ----------
        pressure : float
            The pressure at which to calculate the spreading pressure.

        Returns
        -------
        float
            Spreading pressure at specified pressure.
        """
        raise NotImplementedError("""This model does not implement spreading pressure.""")

    def toth_correction(self, pressure: float) -> float:
        r"""Calculate the Toth correction to the Polanyi adsorption potential.

        .. math::
            \varepsilon_{ads} = RT \ln\left(\frac{\Psi P_{sat}}{P}\right)

        .. math::
            \Psi = \frac{n}{P} \frac{\mathrm{d}P}{\mathrm{d}n} - 1

        Model parameters must be derived from isotherm with pressure in Pa.

        Parameters
        ----------
        pressure : float
            The pressure at which to calculate the Toth correction.

        Returns
        -------
        float
            The Toth correction, :math:`\Psi`.
        """
        raise NotImplementedError("""This model does not implement T\'oth correction.""")

    def _pressure_from_loading(self, loading, calculate, capacity=numpy.inf, saturation_pressure=numpy.inf):
        """Evaluate a pressure inverse with the shared domain policy.

        Parameters
        ----------
        loading : float or ndarray
            Requested loadings.
        calculate : callable
            Inverse accepting an array of strictly interior loadings.
        capacity : float, optional
            Maximum attainable loading; infinity for an unbounded model.
        saturation_pressure : float, optional
            Pressure returned at a positive finite capacity.

        Returns
        -------
        float or ndarray
            Pressure with the input shape. Invalid elements are NaN with a
            logger warning; zero loading maps to zero pressure.
        """
        return self._inverse_values(loading, calculate, capacity, saturation_pressure, 'pressure')

    def _inverse_values(self, values, calculate, maximum, endpoint, quantity):
        """Apply the shared inverse domain policy to scalar or array inputs.

        Parameters
        ----------
        values : float or ndarray
            Requested finite, nonnegative input values.
        calculate : callable
            Inverse accepting an array of strictly positive interior inputs.
        maximum : float
            Upper input limit, possibly infinity.
        endpoint : float
            Result at a positive finite upper input limit.
        quantity : str
            Calculated quantity used in warning messages.

        Returns
        -------
        float or ndarray
            Inverse values with the input shape. Zero maps to zero. Invalid
            inputs and nonpositive or non-finite interior results become NaN
            with one logger warning per call.
        """
        values = numpy.asarray(values, dtype=float)
        valid = numpy.isfinite(values) & (values >= 0) & (values <= maximum)
        result = numpy.full(values.shape, numpy.nan)
        result[valid & (values == 0)] = 0.0
        saturated = valid & (values > 0) & (values == maximum)
        result[saturated] = endpoint
        interior = valid & (values > 0) & (values < maximum)

        if numpy.any(interior):
            with numpy.errstate(divide='ignore', invalid='ignore', over='ignore', under='ignore'):
                result[interior] = calculate(values[interior])
        failed = interior & (~numpy.isfinite(result) | (result <= 0))
        result[failed] = numpy.nan
        if numpy.any(~valid | failed):
            logger.warning(
                f"{self.name} {quantity} cannot be calculated for invalid input values "
                "or values without a finite positive inverse; returning NaN for those elements."
            )
        return result.item() if result.ndim == 0 else result

    @staticmethod
    def _bracketed_root(residual, values, lower, upper, brackets=None):
        """Find independent roots of increasing, model-specific residuals.

        Parameters
        ----------
        residual : callable
            Function of search coordinate and target value. Must increase
            through zero on the selected physical branch.
        values : ndarray
            Target values, validated by the calling domain wrapper.
        lower, upper : float
            Finite search-coordinate limits.
        brackets : tuple of ndarray, optional
            Model-derived lower and upper starting coordinates with the target
            shape. Clipped to search limits and expanded if needed.

        Returns
        -------
        ndarray
            Search coordinates with the target shape. Unbracketed or
            nonconvergent elements remain NaN; the calling domain wrapper
            emits the warning after transforming coordinates to inverse values.

        Notes
        -----
        Brackets initially expand by four coordinate units, doubling the step
        at each expansion. Brent's method uses ``xtol=1e-12``, ``rtol=1e-14``
        and at most 200 iterations. Models supply logarithmic or logit
        coordinates to avoid unit-dependent absolute tolerances.
        """
        result = numpy.full(values.shape, numpy.nan)
        for index, value in numpy.ndenumerate(values):

            def function(coordinate):
                return residual(coordinate, value)

            low = min(max(0.0 if brackets is None else brackets[0][index], lower), upper)
            high = low if brackets is None else min(max(brackets[1][index], lower), upper)
            f_low = function(low)
            f_high = f_low if high == low else function(high)
            step = 4.0
            while f_low > 0 and low > lower:
                low = max(low - step, lower)
                f_low = function(low)
                step *= 2
            step = 4.0
            while f_high < 0 and high < upper:
                high = min(high + step, upper)
                f_high = function(high)
                step *= 2
            if numpy.isnan(f_low) or numpy.isnan(f_high) or f_low > 0 or f_high < 0:
                continue
            if f_low == 0:
                result[index] = low
            elif f_high == 0:
                result[index] = high
            else:
                try:
                    root, info = optimize.brentq(function, low, high, xtol=1e-12, rtol=1e-14, maxiter=200, full_output=True, disp=False)
                except ValueError:
                    # The shared domain wrapper reports a nonfinite forward evaluation as NaN.
                    continue
                if info.converged:
                    result[index] = root
        return result

    @staticmethod
    def _positive_quadratic_root(loading, a, b):
        """Solve a*p**2 + b*p - loading = 0 without cancellation, including a=0."""
        scale = numpy.maximum(numpy.maximum(numpy.abs(a), numpy.abs(b)), loading)
        a = a / scale
        b = b / scale
        loading = loading / scale
        discriminant = numpy.sqrt(b**2 + 4 * a * loading)
        return numpy.where(
            b >= 0,
            2 * loading / (b + discriminant),
            (discriminant - b) / (2 * a),
        )

    def initial_guess(self, pressure: "list[float]", loading: "list[float]"):
        """
        Return initial guess for fitting.

        Parameters
        ----------
        pressure : array
            Pressure data.
        loading : array
            Loading data.

        Returns
        -------
        saturation_loading : float
            Loading at the saturation plateau.
        langmuir_k : float
            Langmuir calculated constant.

        """
        # ensure arrays of at least 1 dimension
        loading = numpy.atleast_1d(loading)
        pressure = numpy.atleast_1d(pressure)

        # remove invalid values in function
        zero_values = ~numpy.logical_and(pressure > 0, loading > 0)
        if any(zero_values):
            pressure = pressure[~zero_values]
            loading = loading[~zero_values]

        # guess saturation loading to 10% more than highest loading
        saturation_loading = 1.1 * max(loading)
        # guess langmuir constant from the starting point
        langmuir_k = loading[0] / pressure[0] / (saturation_loading - loading[0])

        return saturation_loading, langmuir_k

    def initial_guess_bounds(self, guess):
        """Trim initial guess to the bounds."""
        for param, val in guess.items():
            bounds = self.param_bounds[param]
            if val < bounds[0]:
                guess[param] = bounds[0]
            if val > bounds[1]:
                guess[param] = bounds[1]
        return guess

    def fit(
        self,
        pressure: "list[float]",
        loading: "list[float]",
        param_guess: "list[float]",
        optimization_params: dict = None,
        verbose: bool = False,
    ):
        """
        Fit model to data using nonlinear optimization with least squares loss function.

        Trial parameters are evaluated on an isolated model copy. Resulting
        parameters and RMSE are assigned to self only after optimization succeeds.

        Parameters
        ----------
        pressure : ndarray
            The pressures of each point.
        loading : ndarray
            The loading for each point.
        param_guess : ndarray
            The initial guess for the fitting function.
        optimization_params : dict
            Custom parameters to pass to SciPy.optimize.least_squares.
        verbose : bool, optional
            Prints out extra information about steps taken.

        Raises
        ------
        ParameterError
            If pressures or bounds violate a declared pressure domain, or an
            explicit singularity-pressure parameter guess lies outside the
            effective bounds.
        CalculationError
            If the least-squares optimizer fails.
        """
        if verbose:
            logger.info(f"Attempting to model using {self.name}.")

        param_names = list(self.params)
        guess = numpy.array([param_guess[p] for p in param_names])
        effective_bounds = _fit_pressure_bounds(self, pressure)
        bounds = [[effective_bounds[p][0] for p in param_names], [effective_bounds[p][1] for p in param_names]]
        trial_model = copy(self)
        trial_model.params = self.params.copy()

        if self.calculates == "loading":
            fit_func_base = lambda pr, ld: trial_model.loading(pr) - ld
            model_range = self.loading_range[1] - self.loading_range[0]
        elif self.calculates == "pressure":
            fit_func_base = lambda pr, ld: trial_model.pressure(ld) - pr
            model_range = self.pressure_range[1] - self.pressure_range[0]

        def fit_func(x, pressure, loading):
            for i, _ in enumerate(param_names):
                trial_model.params[param_names[i]] = x[i]
            return fit_func_base(pressure, loading)

        fit_args = {
            "fun": fit_func,  # fitting function
            "x0": guess,  # initial guess
            "bounds": bounds,  # supply the bounds of the parameters
            "args": (pressure, loading),  # extra arguments to the fit function
            "x_scale": "jac",  # scale the problem using the jacobian
        }
        if optimization_params:
            if self.singularity_pressure_parameter is not None and 'bounds' in optimization_params:
                raise ParameterError("Use param_bounds, not optimization_params['bounds'], for pressure-limited models.")
            fit_args.update(optimization_params)

        if self.singularity_pressure_parameter is not None:
            index = param_names.index(self.singularity_pressure_parameter)
            value = fit_args['x0'][index]
            if not numpy.isfinite(value) or not bounds[0][index] <= value <= bounds[1][index]:
                raise ParameterError(
                    f"{self.name} initial guess for {self.singularity_pressure_parameter} is outside "
                    "the fitting bounds required by the singularity pressure."
                )
        opt_res = self.fit_leastsq(fit_args)
        rmse = numpy.sqrt(numpy.sum((opt_res.fun) ** 2) / len(loading)) / model_range

        # assign params
        for i, _ in enumerate(param_names):
            self.params[param_names[i]] = opt_res.x[i]

        # calculate RMSE
        self.rmse = rmse

        if verbose:
            logger.info(f"Model {self.name} success, RMSE is {self.rmse:.3g}")

    def fit_leastsq(self, leastsq_args: dict):
        """Try fitting parameters using least squares."""
        try:
            opt_res = optimize.least_squares(**leastsq_args)
        except ValueError as err:
            raise CalculationError(f"Fitting routine for {self.name} failed with error:\n\t{err}") from err
        if not opt_res.success:
            raise CalculationError(
                f"Fitting routine for {self.name} failed with error:"
                f"\n\t{opt_res.message}"
                f"\nTry a different starting point in the nonlinear optimization"
                f"\nby passing a dictionary of parameter guesses, param_guess, to the constructor."
                f"\nDefault starting guess for parameters:"
                f"\n{leastsq_args['x0']}\n"
            )
        return opt_res
