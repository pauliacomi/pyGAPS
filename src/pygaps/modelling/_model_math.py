"""Shared numerical mathematics for isotherm models."""

import math

import numpy

from pygaps import logger
from pygaps.utilities.exceptions import ParameterError


def _fit_pressure_bounds(model, pressure, notify=True):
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
        raise ParameterError(f"{model.name} fitting requires relative pressures between zero and one.")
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
    active = [(capacity, affinity, exponent) for capacity, affinity, exponent in sites if capacity > 0 and affinity > 0]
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
                total += n_m * (math.expm1(site_log_coverage) if near_capacity else math.exp(site_log_coverage))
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
            residual, values, numpy.log(numpy.nextafter(0.0, 1.0)), numpy.log(numpy.finfo(float).max),
            brackets=(lower - margin, upper + margin),
        )
        return numpy.exp(roots)

    return model._pressure_from_loading(loading, calculate, capacity=capacity)
