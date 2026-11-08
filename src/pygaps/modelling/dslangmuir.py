"""Double Site Langmuir isotherm model."""

import numpy

from pygaps.modelling._model_math import _site_loading
from pygaps.modelling.base_model import IsothermBaseModel


class DSLangmuir(IsothermBaseModel):
    r"""
    Dual-site Langmuir adsorption isotherm.

    .. math::

        n(p) = n_{m_1}\frac{K_1 p}{1+K_1 p} +  n_{m_2}\frac{K_2 p}{1+K_2 p}

    Notes
    -----
    An extension to the Langmuir model is to consider the experimental isotherm to be
    the sum of several Langmuir-type isotherms with different monolayer capacities and
    affinities [#]_. The assumption is that the adsorbent presents several distinct
    types of homogeneous adsorption sites, and that separate Langmuir equations
    should be applied to each. This is particularly applicable in cases where the
    structure of the adsorbent suggests that different types of sites are present,
    such as in crystalline materials of variable chemistry like zeolites and MOFs.
    The resulting isotherm equation is:

    .. math::

        n(p) = \sum_i n_{m_i} \frac{K_i p}{1+K_i p}

    In practice, up to three adsorption sites are considered.
    This model is the dual-site model (:math:`i=2`)

    References
    ----------
    .. [#] Langmuir, I., The adsorption of gases on plane surfaces of glass, mica and platinum.
       J. Am. Chem. Soc. 1918, 40, 1361-1402.

    """

    # Model parameters
    name = 'DSLangmuir'
    formula = r"n(p) = n_{m_1}\frac{K_1 p}{1+K_1 p} +  n_{m_2}\frac{K_2 p}{1+K_2 p}"
    calculates = 'loading'
    supports_iast = True
    guess_priority = 2
    param_names = ("n_m1", "K1", "n_m2", "K2")
    param_default_bounds = (
        (0.0, numpy.inf),
        (0.0, numpy.inf),
        (0.0, numpy.inf),
        (0.0, numpy.inf),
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
        Site coverages are evaluated in the log domain to avoid overflowing
        affinity-pressure products.
        """
        return sum(
            _site_loading(pressure, self.params[f'n_m{i}'], self.params[f'K{i}'], 1.0)
            for i in (1, 2)
        )

    def pressure(self, loading):
        """
        Calculate pressure at specified loading.

        For the Double Site Langmuir model, an analytical inversion is possible.
        See function code for implementation.

        Parameters
        ----------
        loading : float
            The loading at which to calculate the pressure.

        Returns
        -------
        float
            Pressure at specified loading.
        """
        nm1 = self.params['n_m1']
        K1 = self.params['K1']
        nm2 = self.params['n_m2']
        K2 = self.params['K2']

        capacity = (nm1 if K1 > 0 else 0) + (nm2 if K2 > 0 else 0)
        return self._pressure_from_loading(
            loading,
            lambda n: self._positive_quadratic_root(n, (nm1 + nm2 - n) * K1 * K2, nm1 * K1 + nm2 * K2 - n * (K1 + K2)),
            capacity=capacity,
        )

    def toth_correction(self, pressure):
        r"""Calculate the Toth correction to the Polanyi adsorption potential.

        .. math::
            \varepsilon_{ads} = RT \ln\left(\frac{\Psi P_{sat}}{P}\right)

        .. math::
            \Psi = \frac{n}{P} \frac{\mathrm{d}P}{\mathrm{d}n} - 1

        For multi-site Langmuir models:

        .. math::
            \Psi = \left[ \sum_i{\frac{n_{m_i}K_i}{1 + K_i P}} \right]
                   \left[ \sum_i{\frac{n_{m_i} K_i}{(1 + K_i P)^2}} \right]^{-1} - 1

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
        nm1K1 = self.params["n_m1"] * self.params["K1"]
        K1P = self.params["K1"] * pressure
        nm2K2 = self.params["n_m2"] * self.params["K2"]
        K2P = self.params["K2"] * pressure

        n_P = (nm1K1 / (1 + K1P)) + (nm2K2 / (1 + K2P))

        def dn_dP_singlesite(n_m, K):
            return (n_m * K) / (1 + (K * pressure)) ** 2

        dP_dn = 1 / (dn_dP_singlesite(self.params["n_m1"], self.params["K1"]) + dn_dP_singlesite(self.params["n_m2"], self.params["K2"]))

        return (n_P * dP_dn) - 1

    def spreading_pressure(self, pressure):
        r"""
        Calculate spreading pressure at specified gas pressure.

        Function that calculates spreading pressure by solving the
        following integral at each point i.

        .. math::

            \pi = \int_{0}^{p_i} \frac{n_i(p_i)}{p_i} dp_i

        The integral for the Double Site Langmuir model is solved analytically.

        .. math::

            \pi = n_{m_1} \log{1 + K_1 p} +  n_{m_2} \log{1 + K_2 p}

        Parameters
        ----------
        pressure : float
            The pressure at which to calculate the spreading pressure.

        Returns
        -------
        float
            Spreading pressure at specified pressure.
        """
        return self.params["n_m1"] * numpy.log(1.0 + self.params["K1"] * pressure) + self.params["n_m2"] * numpy.log(
            1.0 + self.params["K2"] * pressure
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

        guess = {
            "n_m1": 0.5 * saturation_loading, "K1": (10 / 5.5) * langmuir_k,
            "n_m2": 0.5 * saturation_loading, "K2": (1 / 5.5) * langmuir_k,
        }
        guess = self.initial_guess_bounds(guess)
        return guess
