"""Original Dubinin-Serpinsky water-cluster isotherm."""

import numpy

from pygaps.modelling.base_model import IsothermBaseModel
from pygaps.utilities.exceptions import ParameterError


class DubininSerpinsky(IsothermBaseModel):
    r"""
    Dubinin-Serpinsky water-cluster isotherm model.

    .. math::

        n(x)=n_0\frac{cx}{1-cx},\qquad x=p/p_0.

    Notes
    -----
    This two-parameter water-adsorption equation [#ds]_ describes adsorption
    at primary centres followed by cluster growth, with adsorbed water
    contributing additional adsorption centres.

    ``n_0`` represents the amount associated with primary adsorption centres
    - it is not a saturation capacity. ``c`` is dimensionless. This original
    two-parameter equation is restricted to ``0<=x<=1`` and ``cx<1``.

    It only describes cluster growth, not a complete water isotherm or condensation.
    The dilute slope with respect to relative pressure is :math:`n_0 c`.
    If ``c>=1`` a singularity lies at or below saturation pressure,
    so the equation cannot describe the whole relative-pressure interval.

    The model is not enabled for IAST.

    References
    ----------
    .. [#ds] M. M. Dubinin and V. V. Serpinsky, Isotherm equation for water vapor
       adsorption by microporous carbonaceous adsorbents, Carbon 19,
       402-403 (1981), doi:10.1016/0008-6223(81)90066-X.
    """

    name = 'DubininSerpinsky'
    formula = r"n(x)=n_0\frac{cx}{1-cx}"
    calculates = 'loading'
    param_names = ('n_0', 'c')
    param_default_bounds = (
        (0, numpy.inf),
        (0, numpy.inf),
    )
    requires_relative_pressure = True
    singularity_pressure_parameter = 'c'

    def _parameters(self):
        """Validate and return the cluster-model parameters.

        Returns
        -------
        tuple
            Primary-centre amount and dimensionless cluster constant.

        Raises
        ------
        ParameterError
            If either parameter is non-finite or negative.
        """
        n0, c = self.params['n_0'], self.params['c']
        if not numpy.isfinite([n0, c]).all() or n0 < 0 or c < 0:
            raise ParameterError("DubininSerpinsky requires finite n_0 >= 0 and c >= 0.")
        return n0, c

    def loading(self, pressure):
        """
        Calculate loading at specified relative pressure.

        Parameters
        ----------
        pressure : float or ndarray
            Normalized relative pressure, between zero and one inclusive,
            with ``c*p < 1``.

        Returns
        -------
        float or ndarray
            Loading at specified relative pressure.

        Raises
        ------
        ParameterError
            If model parameters are outside their physical domain.

        Notes
        -----
        Standalone callers must supply physical pressures. ModelIsotherm
        applies relative-pressure and pole guards before evaluation.
        Zero pressure returns zero loading.
        """
        n0, c = self._parameters()
        activity = c * numpy.asarray(pressure)
        return n0 * activity / (1 - activity)

    def pressure(self, loading):
        r"""
        Calculate relative pressure at specified loading.

        The equation can be inverted analytically:

        .. math::

            x(n)=\frac{n}{c(n_0+n)},\qquad x=p/p_0.

        Parameters
        ----------
        loading : float or ndarray
            Loading at which to calculate normalized relative pressure.

        Returns
        -------
        float or ndarray
            Relative pressure at specified loading, preserving input shape.

        Raises
        ------
        ParameterError
            If model parameters are outside their physical domain.

        Notes
        -----
        For ``0<c<1``, the largest valid loading is ``n_0*c/(1-c)``,
        reached at relative pressure one. For ``c>=1``, loading is unbounded.
        Zero loading returns zero pressure. Invalid loadings return NaN
        element-wise with a logger warning.
        """
        n0, c = self._parameters()
        capacity = n0 * c / (1 - c) if 0 < c < 1 else numpy.inf
        if n0 == 0 or c == 0:
            capacity = 0
        return self._pressure_from_loading(
            loading,
            lambda n: numpy.exp(-numpy.log(c) - numpy.log1p(n0 / n)),
            capacity=capacity,
            saturation_pressure=1.0,
        )

    def spreading_pressure(self, pressure):
        r"""
        Calculate spreading pressure at specified relative pressure.

        The integral is solved analytically:

        .. math::

            \pi(x)=\int_0^x\frac{n(u)}{u}\,du=-n_0\ln(1-cx).

        Parameters
        ----------
        pressure : float or ndarray
            Normalized relative pressure, between zero and one inclusive,
            with ``c*p < 1``.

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
        ``log1p`` retains precision in the dilute region. Zero pressure
        returns zero spreading pressure.
        Integral availability does not make this restricted model IAST-eligible.
        """
        n0, c = self._parameters()
        return -n0 * numpy.log1p(-c * numpy.asarray(pressure))

    def initial_guess(self, pressure, loading):
        """
        Return initial guesses for fitting.

        Parameters
        ----------
        pressure : float or ndarray
            Normalized relative-pressure data.
        loading : float or ndarray
            Corresponding loading data.

        Returns
        -------
        dict
            Guesses for primary-centre amount and cluster constant, adjusted
            to lie inside the parameter bounds.

        Notes
        -----
        The base capacity estimate initializes the primary-centre amount. The dilute
        affinity estimate initializes ``c`` with a pole above the observed
        pressure range.
        """
        n0, affinity = super().initial_guess(pressure, loading)
        maximum = numpy.max(pressure)
        c = affinity / (1 + affinity * maximum)
        return self.initial_guess_bounds({'n_0': n0, 'c': c})
