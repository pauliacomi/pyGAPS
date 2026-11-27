"""Triple Site Langmuir isotherm model."""

import numpy

from pygaps.modelling._model_math import _multisite_pressure
from pygaps.modelling._model_math import _site_loading
from pygaps.modelling.base_model import IsothermBaseModel


class TSLangmuir(IsothermBaseModel):
    r"""
    Triple-site Langmuir (TSLangmuir) adsorption isotherm.

    .. math::

        n(p) = n_{m_1} \frac{K_1 p}{1+K_1 p} +  n_{m_2} \frac{K_2 p}{1+K_2 p} + n_{m_3} \frac{K_3 p}{1+K_3 p}

    Notes
    -----
    An extension to the Langmuir model is to consider the experimental isotherm
    to be the sum of several Langmuir-type isotherms with different monolayer
    capacities and affinities [#]_. The assumption is that the adsorbent
    material presents several distinct types of homogeneous adsorption sites,
    and that separate Langmuir equations should be applied to each. This is
    particularly applicable in cases where the structure of the adsorbent
    suggests that different types of sites are present, such as in crystalline
    materials of variable chemistry like zeolites and MOFs. The resulting
    isotherm equation is:

    .. math::

        n(p) = \sum_i n_{m_i}\frac{K_i p}{1+K_i p}

    In practice, up to three adsorption sites are considered.
    This model is the triple-site model (:math:`i=3`).

    References
    ----------
    .. [#] Langmuir, I., The adsorption of gases on plane surfaces of glass, mica and platinum.
       J. Am. Chem. Soc. 1918, 40, 1361-1402.

    """

    # Model parameters
    name = 'TSLangmuir'
    formula = r"n(p) = n_{m_1} \frac{K_1 p}{1+K_1 p} + n_{m_2} \frac{K_2 p}{1+K_2 p} + n_{m_3} \frac{K_3 p}{1+K_3 p}"
    calculates = 'loading'
    supports_iast = True
    param_names = ("n_m1", "n_m2", "n_m3", "K1", "K2", "K3")
    param_default_bounds = (
        (0.0, numpy.inf),
        (0.0, numpy.inf),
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
            for i in (1, 2, 3)
        )

    def pressure(self, loading):
        """
        Calculate pressure at specified loading.

        Invert each loading independently with a bracketed root in log-pressure
        coordinates, using stable log-coverages and a vacancy residual near
        saturation. Only active sites contribute to capacity.

        Parameters
        ----------
        loading : float or ndarray
            The loading at which to calculate the pressure.

        Returns
        -------
        float or ndarray
            Pressure at specified loading, preserving the input shape.

        Notes
        -----
        Zero loading returns zero pressure; positive finite capacity returns
        infinity. Invalid loadings or failed roots return NaN element-wise
        with a logger warning.
        """
        return _multisite_pressure(
            self, loading, [(self.params[f'n_m{i}'], self.params[f'K{i}'], 1.0) for i in (1, 2, 3)],
        )

    def spreading_pressure(self, pressure):
        r"""
        Calculate spreading pressure at specified gas pressure.

        Function that calculates spreading pressure by solving the
        following integral at each point i.

        .. math::

            \pi = \int_{0}^{p_i} \frac{n_i(p_i)}{p_i} dp_i

        The integral for the Triple Site Langmuir model is solved analytically.

        .. math::

            \pi = n_{m_1} \log{1 + K_1 p} +  n_{m_2} \log{1 + K_2 p} + n_{m_3} \log{1 + K_3 p}

        Parameters
        ----------
        pressure : float
            The pressure at which to calculate the spreading pressure.

        Returns
        -------
        float
            Spreading pressure at specified pressure.
        """
        return (
            self.params["n_m1"] * numpy.log(1.0 + self.params["K1"] * pressure)
            + self.params["n_m2"] * numpy.log(1.0 + self.params["K2"] * pressure)
            + self.params["n_m3"] * numpy.log(1.0 + self.params["K3"] * pressure)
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
        nm3K3 = self.params["n_m3"] * self.params["K3"]
        K3P = self.params["K3"] * pressure

        n_P = (nm1K1 / (1 + K1P)) + (nm2K2 / (1 + K2P)) + (nm3K3 / (1 + K3P))

        def dn_dP_singlesite(n_m, K):
            return (n_m * K) / (1 + (K * pressure)) ** 2

        dP_dn = 1 / (
            dn_dP_singlesite(self.params["n_m1"], self.params["K1"])
            + dn_dP_singlesite(self.params["n_m2"], self.params["K2"])
            + dn_dP_singlesite(self.params["n_m3"], self.params["K3"])
        )

        return (n_P * dP_dn) - 1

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
            "n_m1": 0.4 * saturation_loading,
            "K1": (10 / 4.42) * langmuir_k,
            "n_m2": 0.4 * saturation_loading,
            "K2": (1 / 4.42) * langmuir_k,
            "n_m3": 0.2 * saturation_loading,
            "K3": (0.1 / 4.42) * langmuir_k,
        }
        guess = self.initial_guess_bounds(guess)
        return guess
