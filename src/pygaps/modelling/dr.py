"""Dubinin-Radushkevitch isotherm model."""

import numpy
from scipy import special

from pygaps.modelling.base_model import IsothermBaseModel


class DR(IsothermBaseModel):
    r"""
    Dubinin-Radushkevitch (DR) adsorption isotherm.

    .. math::

        n(p) = n_m \exp\Big[-\Big(\frac{-RT\ln(p/p_0)}{\varepsilon}\Big)^{2}\Big]

    The pressure passed should be in a relative basis.

    Notes
    -----
    The Dubinin-Radushkevich isotherm model [#]_ extends the potential theory of
    Polanyi, which asserts that molecules near a surface are subjected to a
    potential field. The adsorbate at the surface is in a liquid state and its
    local pressure is conversely equal to the vapour pressure at the adsorption
    temperature. The Polanyi theory attempts to relate the surface coverage with
    the Gibbs free energy of adsorption,
    :math:`\Delta G^{ads} = - R T \ln p/p_0` and the total coverage
    :math:`\theta`.

    There are two parameters which define the model:

    * The limiting loading (`n_m`) at saturation pressure, analogous to the
      monolayer capacity in the Langmuir model.
    * A potential energy term `e`.

    It describes adsorption in a single uniform type of pores. To note
    that the model does not reduce to Henry's law at low pressure
    and is therefore not strictly physical.

    References
    ----------
    .. [#] B. P. Bering, M. M. Dubinin, and V. V. Serpinsky,
       “Theory of volume filling for vapor adsorption,”
       Journal of Colloid and Interface Science, vol. 21, no. 4, pp. 378–393, Apr. 1966.

    """

    # Model parameters
    name = 'DR'
    formula = r"n(p) = n_m \exp [-(\frac{-RT\ln(p/p_0)}{\varepsilon})^{2}]"
    calculates = 'loading'
    guess_priority = 3
    param_names = ("n_m", "e")
    param_default_bounds = (
        (0, numpy.inf),
        (1e-6, numpy.inf),
    )
    requires_temperature = True
    requires_relative_pressure = True

    @property
    def minus_rt(self):
        """Return -RT from the model's Kelvin temperature."""
        return -self.rt

    def loading(self, pressure):
        """
        Calculate loading at specified pressure.

        Parameters
        ----------
        pressure : float or ndarray
            Normalized relative pressure, between zero and one inclusive.

        Returns
        -------
        float or ndarray
            Loading at specified pressure.

        Notes
        -----
        Zero pressure returns zero loading.
        """
        nm = self.params['n_m']
        e = self.params['e']
        with numpy.errstate(divide='ignore'):
            return nm * numpy.exp(-((self.minus_rt * numpy.log(pressure) / e) ** 2))

    def pressure(self, loading):
        r"""
        Calculate pressure at specified loading.

        For the DR model, a direct relationship can be found analytically.

        .. math::

            p/p_0 = \exp\Big( -\frac{\varepsilon}{RT}\sqrt{-\ln n/n_m} \Big)

        Parameters
        ----------
        loading : float
            The loading at which to calculate the pressure.

        Returns
        -------
        float
            Pressure at specified loading.

        """
        nm = self.params['n_m']
        e = self.params['e']
        return self._pressure_from_loading(
            loading,
            lambda n: numpy.exp(e / self.minus_rt * numpy.sqrt(-numpy.log(n / nm))),
            capacity=nm if e > 0 and self.minus_rt < 0 else 0,
            saturation_pressure=1.0,
        )

    def spreading_pressure(self, pressure):
        r"""
        Calculate spreading pressure at specified gas pressure.

        Function that calculates spreading pressure by solving the
        following integral at each point i.

        .. math::

            \pi(p_i) = \int_{0}^{p_i} \frac{n(p)}{p} \, dp

        The analytic expression uses the complementary error function:

        .. math::

            \pi(x) = \frac{n_m a\sqrt{\pi}}{2}
                     \operatorname{erfc}\left(\frac{-\ln x}{a}\right),
            \qquad a = \frac{\varepsilon}{RT},\quad x = p/p_0.

        Parameters
        ----------
        pressure : float or ndarray
            Normalized relative pressure, between zero and one inclusive.

        Returns
        -------
        float or ndarray
            Spreading pressure at specified pressure.

        Notes
        -----
        Callers must supply physical pressures. ModelIsotherm validates inputs.
        Zero pressure returns zero spreading pressure.
        """
        a = self.params['e'] / self.rt
        with numpy.errstate(divide='ignore'):
            return self.params['n_m'] * a * numpy.sqrt(numpy.pi) / 2 * special.erfc(
                -numpy.log(pressure) / a,
            )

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
        guess = {"n_m": saturation_loading, "e": -self.minus_rt}
        guess = self.initial_guess_bounds(guess)
        return guess
