"""Shared numerical mathematics for isotherm models."""

import math

import numpy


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
                site_log_coverage = log_coverage(log_pressure, log_K, t)
                total += n_m * (math.expm1(site_log_coverage) if near_capacity else math.exp(site_log_coverage))
            return (capacity - target) + total if near_capacity else total - target

        roots = model._bracketed_root(
            residual, values, numpy.log(numpy.nextafter(0.0, 1.0)), numpy.log(numpy.finfo(float).max),
        )
        return numpy.exp(roots)

    return model._pressure_from_loading(loading, calculate, capacity=capacity)
