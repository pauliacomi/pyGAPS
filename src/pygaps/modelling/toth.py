"""Toth isotherm model."""

import numpy

from pygaps.modelling._model_math import _site_loading
from pygaps.modelling._model_math import _site_spreading_pressure
from pygaps.modelling.base_model import IsothermBaseModel


class Toth(IsothermBaseModel):
    r"""
    Toth isotherm model.

    .. math::

        n(p) = n_m \frac{K p}{\sqrt[t]{1 + (K p)^t}}

    Notes
    -----
    The Toth model [#]_ is an empirical modification to the Langmuir equation.
    The parameter :math:`t` is a measure of the system heterogeneity.

    Thanks to this additional parameter, the Toth equation can accurately describe a
    large number of adsorbent/adsorbate systems, such as
    hydrocarbons, carbon oxides, hydrogen sulphide and alcohols on
    activated carbons and zeolites.

    References
    ----------
    .. [#] J. Toth, Acta Chimica Academiae Scientiarum Hungaricae 69, 311 (1971).

    """

    # Model parameters
    name = 'Toth'
    formula = r"n(p) = n_m \frac{K p}{\sqrt[t]{1 + (K p)^t}}"
    calculates = 'loading'
    supports_iast = True
    guess_priority = 8
    param_names = ("n_m", "K", "t")
    param_default_bounds = (
        (0, numpy.inf),
        (0, numpy.inf),
        (1e-6, numpy.inf),
    )

    def loading(self, pressure):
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

        Notes
        -----
        Coverage is evaluated in the log domain to avoid large powers.
        """
        return _site_loading(pressure, self.params['n_m'], self.params['K'], self.params['t'])

    def pressure(self, loading):
        r"""
        Calculate pressure at specified loading.

        For the Toth model, a direct relationship can be found
        analytically:

        .. math::

            p = \frac{n/(n_m K)}{\sqrt[t]{1-(n/n_m)^t}}

        Parameters
        ----------
        loading : float
            The loading at which to calculate the pressure.

        Returns
        -------
        float
            Pressure at specified loading.
        """
        n_m = self.params["n_m"]
        K = self.params["K"]
        t = self.params["t"]
        return self._pressure_from_loading(
            loading,
            lambda n: (n / (n_m * K)) / (-numpy.expm1(t * numpy.log(n / n_m))) ** (1 / t),
            capacity=n_m if K > 0 and t > 0 else 0,
        )

    def spreading_pressure(self, pressure):
        r"""
        Calculate spreading pressure at specified gas pressure.

        Function that calculates spreading pressure by solving the
        following integral at each point i.

        .. math::

            \pi(p_i) = \int_{0}^{p_i} \frac{n(p)}{p} \, dp

        The analytic Toth integral is

        .. math::

            \pi(p) = n_m Kp\,{}_2F_1(1/t,1/t;1+1/t;-(Kp)^t).

        A transformed hypergeometric function and a vacancy expansion near
        saturation avoid large powers and loss of precision.

        Parameters
        ----------
        pressure : float or ndarray
            The pressure at which to calculate the spreading pressure.

        Returns
        -------
        float or ndarray
            Spreading pressure at specified pressure.

        Raises
        ------
        CalculationError
            If the special-function evaluation fails.
        """
        return _site_spreading_pressure(
            pressure, self.params['n_m'], self.params['K'], self.params['t'],
        )

    def toth_correction(self, pressure):
        r"""Calculate the Toth correction to the Polanyi adsorption potential.

        .. math::

            \varepsilon_{ads} = RT \ln\left(\frac{\Psi P_{sat}}{P}\right)

        .. math::
            \Psi = \frac{n}{P} \frac{\mathrm{d}P}{\mathrm{d}n} - 1

        For the Toth model:

        .. math::

            \Psi = (KP)^t

        Note that this can be expressed in terms of the fractional coverage
        :math:`\theta = \frac{n}{n_m}`.

        .. math::

            \Psi = \frac{\theta^t}{1-\theta^t}

        However here we calculate from pressure, :math:`P`.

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
        return (self.params["K"] * pressure) ** self.params["t"]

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
        guess = {"n_m": saturation_loading, "K": langmuir_k, "t": 1}
        guess = self.initial_guess_bounds(guess)
        return guess
