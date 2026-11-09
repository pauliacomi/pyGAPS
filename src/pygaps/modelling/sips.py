"""Sips (Langmuir-Freundlich) isotherm model."""

import numpy
from scipy.special import expit

from pygaps.modelling.base_model import IsothermBaseModel
from pygaps.utilities.exceptions import ParameterError


class Sips(IsothermBaseModel):
    r"""
    Sips (Langmuir-Freundlich) isotherm model.

    .. math::

        n(p) = n_m \frac{(Kp)^t}{1+(Kp)^t}.

    Notes
    -----
    The Sips equation [#sips]_ combines a Freundlich-type dilute region with
    a finite saturation loading. It describes localized adsorption on a
    heterogeneous surface without explicitly modelling lateral interactions.
    Here ``n_m`` is the saturation capacity, in the same units as loading.
    ``K`` has inverse-pressure units; ``t`` is the power. The
    heterogeneous-site interpretation usually uses
    :math:`0<t\leq1` with larger powers allowing empirical sigmoidal curves.
    At ``t=1`` the model is Langmuir.

    For positive capacity and affinity, the dilute limit is
    :math:`n(p)\sim n_m(Kp)^t`. Consequently, the Henry coefficient is infinite
    for ``t<1`` and zero for ``t>1``. Only ``t=1`` has a finite, nonzero
    Henry limit. The model is therefore not enabled for IAST by default.

    References
    ----------
    .. [#sips] R. Sips, On the Structure of a Catalyst Surface, J. Chem. Phys. 16,
       490-495 (1948), doi:10.1063/1.1746922.
    """

    name = 'Sips'
    formula = r"n(p) = n_m\frac{(Kp)^t}{1+(Kp)^t}"
    calculates = 'loading'
    param_names = ('n_m', 'K', 't')
    param_default_bounds = ((0, numpy.inf), (0, numpy.inf), (1e-6, numpy.inf))

    def _parameters(self):
        """Validate and return the site parameters.

        Returns
        -------
        tuple
            Capacity, affinity and positive exponent.

        Raises
        ------
        ParameterError
            If parameters are non-finite, capacity or affinity is negative,
            or the exponent is not strictly positive.
        """
        nm, K, t = (self.params[key] for key in ('n_m', 'K', 't'))
        if not numpy.isfinite([nm, K, t]).all() or nm < 0 or K < 0 or t <= 0:
            raise ParameterError("Sips requires finite n_m >= 0, K >= 0 and t > 0.")
        return nm, K, t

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
        Logarithmic activity and the logistic function avoid overflowing
        affinity-pressure products and powers. Zero pressure, zero capacity,
        or zero affinity returns zero loading.
        """
        nm, K, t = self._parameters()
        if nm == 0 or K == 0:
            result = numpy.zeros_like(pressure, dtype=float)
            return result.item() if result.ndim == 0 else result
        with numpy.errstate(divide='ignore', over='ignore'):
            activity = t * (numpy.log(K) + numpy.log(pressure))
        return nm * expit(activity)

    def pressure(self, loading):
        r"""
        Calculate pressure at specified loading.

        The Sips equation can be inverted analytically:

        .. math::

            p = \frac{1}{K}\left(\frac{n}{n_m-n}\right)^{1/t}.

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
        The inverse is evaluated in logarithmic coordinates. Zero loading
        returns zero pressure; positive finite capacity returns infinity.
        Invalid loadings or unrepresentable interior inverses return NaN
        element-wise with a logger warning.
        """
        nm, K, t = self._parameters()
        return self._pressure_from_loading(
            loading,
            lambda n: numpy.exp((numpy.log(n) - numpy.log(nm - n)) / t - numpy.log(K)),
            capacity=nm if K > 0 and t > 0 else 0,
        )

    def spreading_pressure(self, pressure):
        r"""
        Calculate spreading pressure at specified gas pressure.

        The integral is solved analytically:

        .. math::

            \pi(p) = \int_0^p \frac{n(q)}{q}\,dq
                   = \frac{n_m}{t}\ln\left(1+(Kp)^t\right).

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

        Notes
        -----
        Logarithmic evaluation avoids overflowing powers. Zero pressure,
        zero capacity, or zero affinity returns zero spreading pressure.
        Integral availability alone does not make the model suitable for IAST.
        """
        nm, K, t = self._parameters()
        if nm == 0 or K == 0:
            result = numpy.zeros_like(pressure, dtype=float)
            return result.item() if result.ndim == 0 else result
        with numpy.errstate(divide='ignore', over='ignore'):
            log_activity = numpy.log(K) + numpy.log(pressure)
            scaled = t * log_activity
        return nm * (numpy.maximum(log_activity, 0) + numpy.logaddexp(0, -numpy.abs(scaled)) / t)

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
            Guesses for capacity, affinity and exponent, adjusted to lie
            inside the parameter bounds.

        Notes
        -----
        The base estimate supplies an order-independent capacity and dilute
        affinity. Starting at ``t=1`` uses the Langmuir limit.
        """
        nm, K = super().initial_guess(pressure, loading)
        return self.initial_guess_bounds({'n_m': nm, 'K': K, 't': 1.0})
