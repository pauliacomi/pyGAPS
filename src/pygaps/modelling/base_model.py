"""Base class for all isotherm models."""

import abc
from copy import copy

import numpy
from numpy.typing import ArrayLike
from scipy import constants
from scipy import optimize

from pygaps import logger
from pygaps.modelling._model_math import _fit_pressure_bounds
from pygaps.modelling._model_math import _fit_quality_diagnostics
from pygaps.modelling._model_math import _fit_residual
from pygaps.modelling._model_math import _fit_statistics
from pygaps.modelling._model_math import _validate_fit_residual
from pygaps.modelling._model_math import _warn_fit_quality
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
    supports_iast: bool = False
    guess_priority: int | None = None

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
        self.fit_info = dict(params.pop('fit_info', None) or {})
        # TODO Deprecate in a latter version of pygaps
        if 'rmse' in params:
            legacy_rmse = params.pop('rmse')
            logger.warning(
                "The top-level model 'rmse' parameter is deprecated; use fit_info['rmse']. "
                "The legacy value has been migrated and will not be written back."
            )
            self.fit_info.setdefault('rmse', float(legacy_rmse))
        self.fit_info.setdefault('rmse', numpy.nan)
        self.fit_info.setdefault('rmse_residual_mode', numpy.nan)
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
        ret_string = f"{self.name} isotherm model.\nRMSE = {self.fit_info['rmse']:.4g}\nModel parameters:\n"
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
            'parameters': self.params,
            'pressure_range': self.pressure_range,
            'loading_range': self.loading_range,
        }
        if self.requires_temperature and self.temperature is not None:
            model_dict['temperature'] = self.temperature
        if self.fit_info is not None:
            model_dict['fit_info'] = self.fit_info.copy()
        return model_dict

    @abc.abstractmethod
    def loading(self, pressure: float | ArrayLike) -> float | numpy.ndarray:
        """
        Calculate loading at specified pressure.

        Parameters
        ----------
        pressure : float or ndarray
            The pressure at which to calculate the loading.

        Returns
        -------
        float or ndarray
            Loading at specified pressure.
        """

    @abc.abstractmethod
    def pressure(self, loading: float | ArrayLike) -> float | numpy.ndarray:
        """
        Calculate pressure at specified loading.

        Parameters
        ----------
        loading : float or ndarray
            The loading at which to calculate the pressure.

        Returns
        -------
        float or ndarray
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
        Estimate capacity and affinity independently of observation order.

        Capacity is 1.1 times the largest positive loading. A through-origin
        slope from up to five lowest distinct positive pressures estimates the
        Henry coefficient; dividing by capacity gives a Langmuir affinity.
        Repeated pressures are averaged before selecting the low-pressure set.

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
        loading = numpy.atleast_1d(numpy.asarray(loading, dtype=float))
        pressure = numpy.atleast_1d(numpy.asarray(pressure, dtype=float))
        if pressure.ndim != 1 or loading.ndim != 1 or pressure.shape != loading.shape:
            raise ParameterError("Initial guesses require matching one-dimensional pressure and loading arrays.")
        valid = numpy.isfinite(pressure) & numpy.isfinite(loading) & (pressure > 0) & (loading > 0)
        if not numpy.any(valid):
            raise CalculationError(f"Cannot estimate {self.name} parameters without finite positive pressure/loading pairs.")
        pressure, loading = pressure[valid], loading[valid]
        saturation_loading = 1.1 * numpy.max(loading)
        unique = numpy.unique(pressure)[:5]
        means = numpy.array([numpy.mean(numpy.sort(loading[pressure == value])) for value in unique])
        scaled_pressure = unique / unique[-1]
        slope = numpy.dot(scaled_pressure, means) / numpy.dot(scaled_pressure, scaled_pressure) / unique[-1]
        langmuir_k = slope / saturation_loading

        return saturation_loading, langmuir_k

    def initial_guess_bounds(self, guess, bounds=None):
        """Move automatic guesses strictly inside feasible parameter bounds.

        Parameters
        ----------
        guess : dict
            Automatic guesses, modified in place.
        bounds : dict, optional
            Effective bounds; defaults to the model's stored bounds.

        Returns
        -------
        dict
            Guesses with a scale-aware interior margin.

        Raises
        ------
        ParameterError
            If no finite, strictly interior value is representable.
        """
        bounds = self.param_bounds if bounds is None else bounds
        for param, val in guess.items():
            lower, upper = bounds[param]
            if not lower < upper or not numpy.isfinite(val):
                raise ParameterError(f"Cannot construct an interior initial guess for {self.name} parameter {param}.")
            if lower < val < upper:
                continue
            midpoint = lower / 2 + upper / 2 if numpy.isfinite(lower) and numpy.isfinite(upper) else None
            if val <= lower:
                margin = 1e-6 * (abs(lower) or min(abs(val), 1.0) or 1.0)
                value = max(numpy.nextafter(lower, numpy.inf), lower + margin)
                if midpoint is not None:
                    value = min(value, midpoint)
            else:
                margin = 1e-6 * (abs(upper) or min(abs(val), 1.0) or 1.0)
                value = min(numpy.nextafter(upper, -numpy.inf), upper - margin)
                if midpoint is not None:
                    value = max(value, midpoint)
            if not numpy.isfinite(value) or not lower < value < upper:
                raise ParameterError(f"No representable interior initial guess for {self.name} parameter {param}.")
            guess[param] = value
        return guess

    def initial_guess_candidates(self, pressure, loading):
        """Return deterministic automatic starts; ordinary models use one."""
        return [self.initial_guess(pressure, loading)]

    def fit(
        self,
        pressure: ArrayLike,
        loading: ArrayLike,
        param_guess: dict[str, float],
        optimization_params: dict | None = None,
        initial_guesses: list[dict[str, float]] | None = None,
        residual_mode: str | None = None,
        verbose: bool = False,
    ) -> None:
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
        param_guess : dict
            The initial guess for the fitting function.
        optimization_params : dict
            Custom parameters to pass to SciPy.optimize.least_squares.
        initial_guesses : list of dict, optional
            Automatic starting candidates. The successful result with lowest
            optimizer cost is retained. An explicit optimizer x0 takes precedence.
        residual_mode : {'absolute', 'relative', 'log'}, optional
            Residual in the model's native response. Defaults to absolute.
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

        pressure = numpy.asarray(pressure, dtype=float)
        loading = numpy.asarray(loading, dtype=float)
        if pressure.ndim != 1 or pressure.shape != loading.shape:
            raise ParameterError("Fitting requires matching one-dimensional pressure and loading arrays.")

        param_names = list(self.params)
        guess = numpy.array([param_guess[p] for p in param_names])
        effective_bounds = _fit_pressure_bounds(self, pressure)
        bounds = [[effective_bounds[p][0] for p in param_names], [effective_bounds[p][1] for p in param_names]]
        trial_model = copy(self)
        trial_model.params = self.params.copy()

        # Choose the native response before applying the requested error model.
        if self.calculates == "loading":
            observed = numpy.asarray(loading, dtype=float)
            predict = lambda pr, ld: trial_model.loading(pr)
        elif self.calculates == "pressure":
            observed = numpy.asarray(pressure, dtype=float)
            predict = lambda pr, ld: trial_model.pressure(ld)

        residual_mode = 'absolute' if residual_mode is None else residual_mode
        _validate_fit_residual(observed, residual_mode)

        def fit_func(x, pressure, loading):
            for i, _ in enumerate(param_names):
                trial_model.params[param_names[i]] = x[i]
            return _fit_residual(predict(pressure, loading), observed, residual_mode)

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
        candidates = [param_guess] if initial_guesses is None or 'x0' in (optimization_params or {}) else initial_guesses
        if initial_guesses is not None and 'x0' not in (optimization_params or {}):
            solver_bounds = fit_args['bounds']
            lower, upper = (
                (solver_bounds.lb, solver_bounds.ub)
                if isinstance(solver_bounds, optimize.Bounds)
                else solver_bounds
            )
            try:
                lower = numpy.broadcast_to(numpy.asarray(lower, dtype=float), (len(param_names),))
                upper = numpy.broadcast_to(numpy.asarray(upper, dtype=float), (len(param_names),))
            except ValueError as err:
                raise ParameterError("Optimizer bounds must match the model parameters.") from err
            candidate_bounds = dict(zip(param_names, zip(lower, upper)))
            candidates = [self.initial_guess_bounds(dict(candidate), candidate_bounds) for candidate in candidates]
        results = []
        failures = []
        seen = set()
        for candidate in candidates:
            values = tuple(candidate[p] for p in param_names)
            if values in seen:
                continue
            seen.add(values)
            candidate_args = dict(fit_args)
            if 'x0' not in (optimization_params or {}):
                candidate_args['x0'] = numpy.array(values)
            try:
                results.append(self.fit_leastsq(candidate_args))
            except CalculationError as err:
                if len(candidates) == 1:
                    raise
                failures.append(str(err))
                logger.warning(f"{self.name} automatic fit starting at {candidate} failed: {err}")
        if not results:
            raise CalculationError(f"All automatic starts for {self.name} failed:\n" + "\n".join(failures))
        opt_res = min(results, key=lambda result: result.cost)

        # The last attempted start need not be the winner; re-evaluate the winning parameters.
        trial_model.params.update(zip(param_names, opt_res.x))
        predicted = predict(pressure, loading)
        residuals = _fit_residual(predicted, observed, residual_mode)
        fit_info = _fit_statistics(
            predicted, observed, residuals, residual_mode, opt_res.cost,
        )
        fit_info.update(_fit_quality_diagnostics(
            getattr(opt_res, 'jac', None),
            param_names,
            opt_res.cost,
            len(observed),
            active_mask=getattr(opt_res, 'active_mask', None),
            message=getattr(opt_res, 'message', None),
        ))
        _warn_fit_quality(self.name, fit_info)

        # Publish parameters and both metrics together, only after successful evaluation.
        for i, _ in enumerate(param_names):
            self.params[param_names[i]] = opt_res.x[i]

        self.fit_info = fit_info

        if verbose:
            logger.info(
                f"Model {self.name} success, native-response RMSE is {self.fit_info['rmse']:.3g}; "
                f"residual-mode RMSE is {self.fit_info['rmse_residual_mode']:.3g}"
            )

    def fit_leastsq(self, leastsq_args: dict):
        """Try fitting parameters using least squares."""
        if isinstance(leastsq_args.get('bounds'), optimize.Bounds):
            bounds = leastsq_args['bounds']
            leastsq_args = {**leastsq_args, 'bounds': (bounds.lb, bounds.ub)}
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
