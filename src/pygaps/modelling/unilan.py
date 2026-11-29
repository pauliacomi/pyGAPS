"""Uniform-energy-distribution Langmuir isotherm model."""

import numpy
from scipy import special

from pygaps.modelling.base_model import IsothermBaseModel
from pygaps.utilities.exceptions import CalculationError
from pygaps.utilities.exceptions import ParameterError


class Unilan(IsothermBaseModel):
    r"""
    Uniform-energy-distribution Langmuir (Unilan) isotherm model.

    .. math::

        n(p) = \frac{n_m}{2s}
               \ln\left(\frac{1+Kp e^s}{1+Kp e^{-s}}\right).

    Notes
    -----
    Unilan averages independent Langmuir sites over a uniform distribution of
    adsorption energies [#unilan]_. Sites do not interact, and their common
    total capacity is ``n_m``, in the same units as loading. With
    :math:`z=\ln(Kp)` and dimensionless energy offset :math:`u`, the coverage is

    .. math::

        \theta(p)=\frac{1}{2s}\int_{-s}^{s}
                  \frac{\exp(z+u)}{1+\exp(z+u)}\,du.

    ``K`` is the geometric-mean affinity, in inverse-pressure units.
    ``s`` is the nonnegative dimensionless energy half-width, equal to
    :math:`\Delta E/(RT)` for a distribution with energy half-width
    :math:`\Delta E`. At ``s=0`` the model is Langmuir. For finite ``s``
    the Henry coefficient is :math:`n_m K\sinh(s)/s` and capacity is ``n_m``.
    Capacity, affinity and energy half-width are nonnegative.

    The finite Henry limit and monotone curve permit IAST, but the model
    is not included in default automatic selection.

    References
    ----------
    .. [#unilan] W. Rudzinski and D. H. Everett, Adsorption of Gases on
       Heterogeneous Surfaces, Academic Press (1992).
    """

    name = 'Unilan'
    formula = r"n(p)=\frac{n_m}{2s}\ln\frac{1+Kp e^s}{1+Kp e^{-s}}"
    calculates = 'loading'
    supports_iast = True
    param_names = ('n_m', 'K', 's')
    param_default_bounds = ((0, numpy.inf), (0, numpy.inf), (0, numpy.inf))

    def _parameters(self):
        """Validate and return the site parameters.

        Returns
        -------
        tuple
            Capacity, geometric-mean affinity and dimensionless energy half-width.

        Raises
        ------
        ParameterError
            If any parameter is non-finite or negative.
        """
        nm, K, s = (self.params[key] for key in ('n_m', 'K', 's'))
        if not numpy.isfinite([nm, K, s]).all() or min(nm, K, s) < 0:
            raise ParameterError("Unilan requires finite n_m >= 0, K >= 0 and s >= 0.")
        return nm, K, s

    def loading(self, pressure):
        """
        Calculate loading at specified pressure.

        Parameters
        ----------
        pressure : float or ndarray
            Nonnegative pressure in units consistent with the fitted affinity.

        Returns
        -------
        float or ndarray
            Loading at specified pressure, preserving the input shape.

        Raises
        ------
        ParameterError
            If model parameters are outside their physical domain.

        Notes
        -----
        Log-domain averaging avoids large affinity-pressure products.
        A narrow-width expansion through fourth order avoids subtracting
        nearly equal terms and includes the exact Langmuir limit at ``s=0``.
        Zero pressure, zero capacity, or zero affinity returns zero loading.
        """
        nm, K, s = self._parameters()
        if nm == 0 or K == 0:
            result = numpy.zeros_like(pressure, dtype=float)
            return result.item() if result.ndim == 0 else result
        with numpy.errstate(divide='ignore'):
            z = numpy.log(K) + numpy.log(pressure)
        if s < 1e-3:
            theta = special.expit(z)
            curvature = theta * (1 - theta)
            return nm * (
                theta + s * s * curvature * (1 - 2 * theta) / 6 + s**4 * curvature * (1 - 14 * theta + 36 * theta**2 - 24 * theta**3) / 120
            )
        # The symmetric energy distribution gives theta(z) = 1 - theta(-z).
        negative = -numpy.abs(z)
        theta = (numpy.logaddexp(0, negative + s) - numpy.logaddexp(0, negative - s)) / s / 2
        return nm * numpy.where(z > 0, 1 - theta, theta)

    def pressure(self, loading):
        r"""
        Calculate pressure at specified loading.

        The Unilan equation can be inverted analytically. With
        :math:`\theta=n/n_m`,

        .. math::

            \ln(Kp)=s(2\theta-1)
                +\ln(1-e^{-2s\theta})
                -\ln(1-e^{-2s(1-\theta)}).

        At ``s=0``, the inverse is the Langmuir expression.

        Parameters
        ----------
        loading : float or ndarray
            Loading at which to calculate pressure.

        Returns
        -------
        float or ndarray
            Pressure at specified loading, preserving the input shape.

        Raises
        ------
        ParameterError
            If model parameters are outside their physical domain.

        Notes
        -----
        Logarithmic vacancy terms retain precision near saturation; a
        narrow-width expansion removes the apparent singularity at ``s=0``.
        Zero loading returns zero pressure; positive finite capacity returns
        infinity. Invalid loadings or unrepresentable interior inverses return
        NaN element-wise with a logger warning.
        """
        nm, K, s = self._parameters()

        def calculate(n):
            theta = n / nm
            vacancy = (nm - n) / nm
            if s < 1e-3:
                log_activity = numpy.log(theta) - numpy.log(vacancy) + (2 * theta - 1) * (s * s / 6 - s**4 * (theta**2 + vacancy**2) / 180)
            else:
                log_activity = s * (2 * theta - 1) + numpy.log(-numpy.expm1(-2 * s * theta)) - numpy.log(-numpy.expm1(-2 * s * vacancy))
            return numpy.exp(log_activity - numpy.log(K))

        return self._pressure_from_loading(loading, calculate, capacity=nm if K > 0 else 0)

    @staticmethod
    def _negative_primitive(z):
        r"""Evaluate the softplus antiderivative on the nonpositive half-axis.

        Parameters
        ----------
        z : float or ndarray
            Nonpositive logarithmic activity.

        Returns
        -------
        ndarray
            :math:`-\operatorname{Li}_2(-e^z)`, preserving input shape.

        Raises
        ------
        CalculationError
            If the dilute-region series fails to converge.

        Notes
        -----
        The dilute series avoids rounding ``1+exp(z)`` to one in ``spence``.
        """
        z = numpy.asarray(z)
        result = numpy.empty_like(z, dtype=float)
        tail = z < -2
        result[~tail] = -special.spence(1 + numpy.exp(z[~tail]))
        exponential = numpy.exp(z[tail])
        term = exponential.copy()
        total = term.copy()
        for k in range(2, 64):
            term *= -exponential
            addition = term / k**2
            total += addition
            if numpy.all(numpy.abs(addition) <= numpy.finfo(float).eps * numpy.abs(total)):
                break
        else:
            raise CalculationError("Unilan spreading-pressure series did not converge.")
        result[tail] = total
        return result

    def spreading_pressure(self, pressure):
        r"""
        Calculate spreading pressure at specified gas pressure.

        The integral is analytical in terms of the dilogarithm. With
        :math:`F(z)=-\operatorname{Li}_2(-e^z)` and :math:`z=\ln(Kp)`,

        .. math::

            \pi(p)=\int_0^p\frac{n(q)}{q}\,dq
                  =\frac{n_m}{2s}[F(z+s)-F(z-s)].

        Parameters
        ----------
        pressure : float or ndarray
            Nonnegative pressure in units consistent with the fitted affinity.

        Returns
        -------
        float or ndarray
            Reduced spreading pressure in loading units, preserving input shape.

        Raises
        ------
        ParameterError
            If model parameters are outside their physical domain.
        CalculationError
            If the dilute-region series fails to converge.

        Notes
        -----
        Dilute-region series and a narrow-width expansion retain precision
        near zero pressure and ``s=0``. Reflection of the dilogarithm avoids
        exponentiating large positive arguments. Zero pressure, zero capacity,
        or zero affinity returns zero spreading pressure.
        """
        nm, K, s = self._parameters()
        if nm == 0 or K == 0:
            result = numpy.zeros_like(pressure, dtype=float)
            return result.item() if result.ndim == 0 else result
        with numpy.errstate(divide='ignore'):
            z = numpy.log(K) + numpy.log(pressure)
        if s < 1e-3:
            theta = special.expit(z)
            curvature = theta * (1 - theta)
            return nm * (numpy.logaddexp(0, z) + s * s * curvature / 6 + s**4 * curvature * (1 - 6 * theta + 6 * theta**2) / 120)
        # Averaged softplus obeys pi(z)/n_m = z + pi(-z)/n_m.
        negative = -numpy.abs(z)
        high, low = negative + s, negative - s
        high = numpy.asarray(high)
        mean = numpy.empty_like(high)
        positive = high > 0
        # F(z) = z^2/2 + pi^2/6 - F(-z) for z > 0.
        mean[positive] = (high[positive] / s) * high[positive] / 4 + (numpy.pi**2 / 6 - self._negative_primitive(-high[positive])) / s / 2
        mean[~positive] = self._negative_primitive(high[~positive]) / s / 2
        mean -= self._negative_primitive(low) / s / 2
        result = nm * (numpy.maximum(z, 0) + mean)
        return result.item() if result.ndim == 0 else result

    def initial_guess(self, pressure, loading):
        """
        Return initial guesses for fitting.

        Parameters
        ----------
        pressure : float or ndarray
            Pressure data.
        loading : float or ndarray
            Corresponding loading data.

        Returns
        -------
        dict
            Guesses for capacity, affinity and energy half-width, adjusted
            to lie inside the parameter bounds.

        Notes
        -----
        The base estimate supplies an order-independent capacity and affinity.
        The initial half-width is one; starting exactly at zero would remove
        first-order sensitivity to the width.
        """
        nm, K = super().initial_guess(pressure, loading)
        return self.initial_guess_bounds({'n_m': nm, 'K': K, 's': 1.0})
