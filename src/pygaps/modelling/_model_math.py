"""Shared numerical mathematics for isotherm models."""

import math

import numpy
from numpy.typing import ArrayLike
from scipy import special

from pygaps import logger
from pygaps.utilities.exceptions import CalculationError
from pygaps.utilities.exceptions import ParameterError


def _validate_fit_residual(
    observed: ArrayLike,
    residual_mode: str,
) -> None:
    """Validate the residual mode and its observed responses."""
    if residual_mode not in ('absolute', 'relative', 'log'):
        raise ParameterError("residual_mode must be 'absolute', 'relative' or 'log'.")

    observed = numpy.asarray(observed, dtype=float)
    if observed.ndim != 1 or observed.size == 0 or not numpy.all(numpy.isfinite(observed)):
        raise ParameterError(
            "Fitting requires a nonempty one-dimensional array of finite observed responses."
        )
    if residual_mode != 'absolute' and numpy.any(observed <= 0):
        raise ParameterError(
            "Relative and logarithmic residuals require strictly positive observed responses."
        )


def _fit_residual(
    predicted: ArrayLike,
    observed: ArrayLike,
    residual_mode: str,
) -> numpy.ndarray:
    """Evaluate the selected residual without silently clipping invalid predictions."""
    if not numpy.all(numpy.isfinite(predicted)):
        raise CalculationError("Fitting produced non-finite predicted responses.")

    # Reject invalid logarithms rather than introduce an arbitrary positive floor.
    if residual_mode == 'log':
        if numpy.any(predicted <= 0):
            raise CalculationError(
                "Logarithmic residuals require strictly positive predicted responses."
            )
        return numpy.log(predicted) - numpy.log(observed)

    residual = predicted - observed
    if residual_mode == 'relative':
        return residual / observed

    return residual


def _fit_statistics(
    predicted: ArrayLike,
    observed: ArrayLike,
    residuals: ArrayLike,
    residual_mode: str,
    cost: float,
) -> dict[str, str | int | float | bool]:
    """Describe native-response prediction error and the optimized residual."""
    # Native-response RMSE keeps the response units; residual RMSE may be dimensionless.
    # Cost comes from SciPy so it also reflects any configured robust loss.
    return {
        'residual_mode': residual_mode,
        'n_points': len(observed),
        'rmse': float(numpy.sqrt(numpy.mean((predicted - observed)**2))),
        'rmse_residual_mode': float(numpy.sqrt(numpy.mean(residuals**2))),
        'cost': float(cost),
    }


def _warn_fit_quality(model_name: str, fit_info: dict) -> None:
    """Log a warning when a successful fit shows a quality problem.

    Parameters
    ----------
    model_name : str
        Model name used in the message.
    fit_info : dict
        Statistics and diagnostics describing the completed fit.
    """
    if fit_info['active_bounds']:
        logger.warning(
            f"{model_name} fit pinned parameter(s) {fit_info['active_bounds']} at a bound; "
            "their values reflect the bound, not the data."
        )
    condition = fit_info.get('jacobian_condition')
    if condition is not None and (not numpy.isfinite(condition) or condition > 1e8):
        logger.warning(
            f"{model_name} fit Jacobian is singular or ill-conditioned "
            f"(condition number {condition:.3g}); the fitted parameters are not "
            "individually identifiable from this data, even though the curve fits well."
        )


def _fit_quality_diagnostics(
    jacobian: ArrayLike | None,
    param_names: list[str],
    cost: float,
    n_points: int,
    active_mask: ArrayLike | None = None,
    message: str | None = None,
) -> dict:
    """Compute fit-quality diagnostics from a least-squares solution.

    Parameters
    ----------
    jacobian : ndarray or None
        Residual Jacobian at the solution, one column per parameter. Column
        norms are used to scale the singular values, so the condition number
        is unit-independent. None disables Jacobian-based diagnostics.
    param_names : list of str
        Parameter names in Jacobian column order.
    cost : float
        Half the sum of squared residuals at the solution.
    n_points : int
        Number of observations.
    active_mask : ndarray of int, optional
        SciPy's active_mask; nonzero entries mark parameters pinned at a
        bound.
    message : str, optional
        Optimizer termination message, or a short description of the
        solution method for closed-form fits.

    Returns
    -------
    dict
        ``active_bounds`` lists parameters pinned at a bound;
        ``jacobian_condition`` is the condition number of the column-normalized
        Jacobian (None when unavailable); ``parameter_stderr`` maps each
        parameter to the nominal standard error from ``s^2 (J^T J)^-1`` (None
        when degrees of freedom are exhausted, the Jacobian is singular or a
        robust loss makes the variance estimate meaningless); and
        ``optimizer_message`` reports how the fit terminated.
    """
    diagnostics: dict = {
        'active_bounds': [],
        'jacobian_condition': None,
        'parameter_stderr': None,
        'optimizer_message': message,
    }
    if active_mask is not None:
        mask = numpy.broadcast_to(numpy.asarray(active_mask), (len(param_names),))
        diagnostics['active_bounds'] = [
            name for name, flag in zip(param_names, mask) if flag
        ]
    if jacobian is None:
        return diagnostics

    jac = numpy.asarray(jacobian, dtype=float)
    with numpy.errstate(divide='ignore', invalid='ignore'):
        norms = numpy.linalg.norm(jac, axis=0)
        usable = numpy.isfinite(norms) & (norms > 0)
        scaled = jac[:, usable] / norms[usable]
        singular_values = numpy.linalg.svd(scaled, compute_uv=False) if scaled.size else numpy.array([])
        if singular_values.size and singular_values[-1] > 0:
            diagnostics['jacobian_condition'] = float(singular_values[0] / singular_values[-1])
        else:
            diagnostics['jacobian_condition'] = float('inf')

    n_params = len(param_names)
    dof = n_points - n_params
    if dof > 0 and numpy.all(usable):
        variance = 2.0 * cost / dof
        normal = jac.T @ jac
        try:
            covariance = numpy.linalg.inv(normal) * variance
        except numpy.linalg.LinAlgError:
            covariance = None
        if covariance is not None and numpy.isfinite(covariance).all():
            variance_diagonal = numpy.diag(covariance)
            # A negative diagonal variance means the covariance is not positive
            # definite: the parameters are not individually identifiable.
            if numpy.all(variance_diagonal >= 0):
                errors = numpy.sqrt(variance_diagonal)
                diagnostics['parameter_stderr'] = {
                    name: float(error) for name, error in zip(param_names, errors)
                }
    return diagnostics


def _model_selection_score(
    model,
    pressure: ArrayLike,
    loading: ArrayLike,
    criterion: str,
) -> float:
    """Score common loading error or the candidate's fit residual-mode RMSE."""
    n_points = len(loading)
    n_parameters = len(model.param_names)
    if criterion == 'legacy':
        score = float(model.fit_info['rmse_residual_mode'])
    else:
        predicted = numpy.asarray(model.loading(pressure), dtype=float)
        if predicted.shape != loading.shape or not numpy.all(numpy.isfinite(predicted)):
            raise CalculationError("Cannot score loading predictions at every observed pressure.")

        # Scale the sum of squares to avoid overflowing for large finite loadings.
        with numpy.errstate(over='ignore', invalid='ignore'):
            errors = predicted - loading
        scale = numpy.max(numpy.abs(errors))
        if not numpy.isfinite(scale):
            raise CalculationError("Loading prediction errors are not finite.")
        mean_square = numpy.mean((errors / scale)**2) if scale > 0 else 0.0
        loading_rmse = float(scale * numpy.sqrt(mean_square))
        score = loading_rmse

        if criterion == 'aicc':
            # Include the estimated Gaussian error variance, not just curve parameters.
            count = n_parameters + 1
            if n_points <= count + 1:
                raise CalculationError(
                    f"AICc requires more than {count + 1} observations for {model.name} "
                    "(including one estimated variance parameter)."
                )
            if scale == 0:
                raise ParameterError(
                    "AICc is undefined for zero residual variance; use loading RMSE instead."
                )

            log_mean_square = 2 * numpy.log(scale) + numpy.log(mean_square)
            score = (
                n_points * log_mean_square + 2 * count + 2 * count * (count + 1) /
                (n_points - count - 1)
            )

    if not numpy.isfinite(score):
        raise CalculationError(f"The {criterion} selection score is not finite.")
    return float(score)


def _fit_pressure_bounds(
    model,
    pressure: ArrayLike,
    notify: bool = True,
) -> dict[
    str,
    tuple[float, float],
]:
    """Intersect fitting bounds with the model's pressure-domain constraints.

    Parameters
    ----------
    model : IsothermBaseModel
        Model declaring relative-pressure or singularity-pressure constraints.
    pressure : ndarray
        Fitted pressures in the model's native units.
    notify : bool, optional
        Log tightened singularity-pressure bounds; disable for automatic guesses.

    Returns
    -------
    dict
        Effective parameter bounds without changing the model's stored bounds.

    Raises
    ------
    ParameterError
        If pressures or parameter bounds cannot satisfy the physical domain.
    """
    bounds = model.param_bounds.copy()
    parameter = model.singularity_pressure_parameter
    if not model.requires_relative_pressure and parameter is None:
        return bounds
    pressure = numpy.asarray(pressure, dtype=float)
    if pressure.size == 0 or numpy.any(~numpy.isfinite(pressure) | (pressure < 0)):
        raise ParameterError(f"{model.name} fitting requires finite nonnegative pressures.")
    maximum = numpy.max(pressure)
    if model.requires_relative_pressure and maximum > 1:
        raise ParameterError(
            f"{model.name} fitting requires relative pressures between zero and one."
        )
    if parameter is not None and maximum > 0:
        with numpy.errstate(over='ignore'):
            limit = numpy.nextafter(1.0 / maximum, 0.0)
        if limit * maximum >= 1:
            limit = numpy.nextafter(limit, 0.0)
        lower, upper = bounds[parameter]
        effective = (max(0.0, lower), min(upper, limit))
        if not effective[0] < effective[1]:
            raise ParameterError(
                f"{model.name} bounds for {parameter} cannot keep the singularity pressure above the fitted pressures."
            )
        if effective != (lower, upper) and notify:
            logger.warning(
                f"{model.name} fitting bounds for {parameter} tightened to {effective} "
                "to keep the singularity pressure outside the fitted range."
            )
        bounds[parameter] = effective
    return bounds


def _log_site_coverage(log_pressure, log_affinity, exponent):
    """Return Langmuir/Toth log coverage without forming large powers.

    Parameters
    ----------
    log_pressure, log_affinity : float or ndarray
        Natural logarithms of pressure and positive affinity.
    exponent : float
        Positive Toth exponent; one gives Langmuir coverage.

    Returns
    -------
    float or ndarray
        Natural logarithm of fractional site coverage.
    """
    z = log_affinity + log_pressure
    if isinstance(z, (float, int, numpy.floating)):
        return min(z, 0.0) - math.log1p(math.exp(-exponent * abs(z))) / exponent
    return numpy.minimum(z, 0.0) - numpy.logaddexp(0.0, -exponent * numpy.abs(z)) / exponent


def _site_loading(pressure, capacity, affinity, exponent):
    """Evaluate a Langmuir/Toth site, including inactive sites and zero pressure.

    Parameters
    ----------
    pressure : float or ndarray
        Nonnegative pressure.
    capacity, affinity, exponent : float
        Site capacity, affinity and positive Toth exponent.

    Returns
    -------
    float or ndarray
        Site loading, without power or affinity-pressure product overflow.
    """
    if capacity == 0 or affinity == 0:
        return numpy.zeros_like(pressure, dtype=float)
    with numpy.errstate(divide='ignore'):
        log_coverage = _log_site_coverage(numpy.log(pressure), numpy.log(affinity), exponent)
    return capacity * numpy.exp(log_coverage)


def _site_spreading_pressure(pressure, capacity, affinity, exponent):
    """Evaluate a Toth site integral using hypergeometric and vacancy expansions."""
    pressure = numpy.asarray(pressure, dtype=float)
    if capacity == 0 or affinity == 0:
        result = numpy.zeros_like(pressure)
        return result.item() if result.ndim == 0 else result
    with numpy.errstate(divide='ignore', over='ignore'):
        log_activity = numpy.log(affinity) + numpy.log(pressure)
        if exponent == 1:
            return capacity * numpy.logaddexp(0.0, log_activity)
        scaled = exponent * log_activity
    a = 1 / exponent
    vacancy = numpy.exp(-numpy.logaddexp(0.0, scaled))
    near_saturation = (vacancy <= 0.1) & (a * vacancy <= 0.1)
    result = numpy.empty_like(pressure)
    ordinary = ~near_saturation
    z = -numpy.expm1(-numpy.logaddexp(0.0, scaled[ordinary]))
    with numpy.errstate(over='ignore'):
        log_coverage = _log_site_coverage(log_activity[ordinary], 0.0, exponent)
    hypergeometric = numpy.empty_like(z)
    use_series = (a > 10) & (z > 0.5)
    hypergeometric[~use_series] = special.hyp2f1(a, 1, a + 1, z[~use_series])
    if numpy.any(use_series):
        # SciPy's continuation can fail for large a. This positive-term
        # 2F1(a,1;a+1;z) series has no cancellation.
        series_z = z[use_series]
        term = numpy.ones_like(series_z)
        total = term.copy()
        for k in range(1, 100000):
            term *= series_z * (a + k - 1) / (a + k)
            total += term
            if numpy.all(term <= numpy.finfo(float).eps * total * (1 - series_z)):
                break
        else:
            raise CalculationError("Toth spreading-pressure hypergeometric series did not converge.")
        hypergeometric[use_series] = total
    result[ordinary] = numpy.exp(log_coverage) * hypergeometric

    if numpy.any(near_saturation):
        # B_z(a, 0) = -ln(1-z) - gamma - psi(a)
        #             - sum_k (1-a)_k (1-z)^k / (k! k).
        # Keeping log vacancy separately avoids rounding z to one at saturation.
        w = vacancy[near_saturation]
        term = (1 - a) * w
        correction = term.copy()
        for k in range(2, 64):
            term *= (k - a) * w / k
            addition = term / k
            correction += addition
            if numpy.all(numpy.abs(addition) <= numpy.finfo(float).eps):
                break
        else:
            raise CalculationError("Toth spreading-pressure vacancy expansion did not converge.")
        constant = (
            1 - a * (numpy.euler_gamma + special.digamma(1 + a))
            if a < 1 else -a * (numpy.euler_gamma + special.digamma(a))
        )
        result[near_saturation] = (
            numpy.maximum(log_activity[near_saturation], 0.0)
            + a * numpy.logaddexp(0.0, -numpy.abs(scaled[near_saturation]))
            + constant - a * correction
        )
    if numpy.any(~numpy.isfinite(result)) or numpy.any(result < 0):
        raise CalculationError("Toth spreading-pressure evaluation produced an invalid result.")
    result *= capacity
    return result.item() if result.ndim == 0 else result


def _multisite_pressure(model, loading, sites):
    """Invert a sum of Toth or Langmuir sites in log-pressure coordinates.

    Parameters
    ----------
    model : IsothermBaseModel
        Owning model supplying generic root finding and domain handling.
    loading : float or ndarray
        Requested total loading.
    sites : iterable of tuple
        Capacity, affinity and positive exponent for each site.

    Returns
    -------
    float or ndarray
        Pressure under the shared domain policy. Inactive sites are
        excluded, and a vacancy residual avoids cancellation near capacity.
        Individual-site inverses at the requested fractional total coverage
        provide model-derived lower and upper pressure brackets.
    """
    active = [(capacity, affinity, exponent)
              for capacity, affinity, exponent in sites
              if capacity > 0 and affinity > 0]
    capacity = sum(site[0] for site in active)

    def calculate(values):
        coefficients = [(n_m, math.log(affinity), exponent) for n_m, affinity, exponent in active]
        log_coverage = _log_site_coverage

        def residual(log_pressure, target):
            near_capacity = target > capacity / 2
            total = 0.0
            for n_m, log_K, t in coefficients:
                if t == 1.0:
                    z = log_pressure + log_K
                    small = math.exp(-abs(z))
                    fraction = small / (1 + small)
                    coverage = 1 - fraction if z >= 0 else fraction
                    vacancy = fraction if z >= 0 else 1 - fraction
                    total += -n_m * vacancy if near_capacity else n_m * coverage
                    continue
                site_log_coverage = log_coverage(log_pressure, log_K, t)
                total += n_m * (
                    math.expm1(site_log_coverage) if near_capacity else math.exp(site_log_coverage)
                )
            return (capacity - target) + total if near_capacity else total - target

        log_fraction = numpy.empty_like(values)
        near_capacity = values > capacity / 2
        log_fraction[near_capacity] = numpy.log1p((values[near_capacity] - capacity) / capacity)
        log_fraction[~near_capacity] = numpy.log(values[~near_capacity]) - math.log(capacity)
        lower = numpy.full_like(values, numpy.inf)
        upper = numpy.full_like(values, -numpy.inf)
        for _, log_K, t in coefficients:
            log_inverse = log_fraction - log_K - numpy.log(-numpy.expm1(t * log_fraction)) / t
            lower = numpy.minimum(lower, log_inverse)
            upper = numpy.maximum(upper, log_inverse)
        # Widen exact bounds slightly so rounding cannot exclude the root.
        margin = 1e-12 * numpy.maximum(1.0, numpy.maximum(numpy.abs(lower), numpy.abs(upper)))
        roots = model._bracketed_root(
            residual,
            values,
            numpy.log(numpy.nextafter(0.0, 1.0)),
            numpy.log(numpy.finfo(float).max),
            brackets=(lower - margin, upper + margin),
        )
        return numpy.exp(roots)

    return model._pressure_from_loading(loading, calculate, capacity=capacity)
