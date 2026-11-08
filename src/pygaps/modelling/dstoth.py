"""Double Site Toth isotherm model."""

import numpy

from pygaps.modelling._model_math import _multisite_pressure
from pygaps.modelling._model_math import _site_loading
from pygaps.modelling._model_math import _site_spreading_pressure
from pygaps.modelling.base_model import IsothermBaseModel


class DSToth(IsothermBaseModel):
    r"""
    Dual-site Toth adsorption isotherm.

    .. math::

        n(p) = n_{m_1}\frac{K_1 p}{\sqrt[t_1]{1 + (K_1 p)^{t_1}}} +
        n_{m_2}\frac{K_2 p}{\sqrt[t_2]{1+(K_2 p)^{t_2}}}

    Notes
    -----
    An extension to the Toth model to consider two adsorption sites, with
    different monolayer capacities, affinities, and exponents [#dstoth]_. This was
    first proposed by Serna-Guerrero, Balmabkhout, and Sayari to model ambient
    temperature CO2 isotherms up to 20 bar, with the two sites representing
    chemical and physical adsorption, respectively [#dstoth]_.

    .. math::

        n(p) = \sum_i n_{m_i} \frac{K_i p}{\sqrt[t_i]{1+(K_i p)^{t_i}}}

    In practice, thus far only two adsorption sites (chemical and physical
    adsorption) are considered.

    .. math::
        n(p) = n_{m_1}\frac{K_1 p}{\sqrt[t_1]{1+(K_1 p)^{t_1}}} +
        n_{m_2}\frac{K_2 p}{\sqrt[t_2]{1+(K_2 p)^{t_2}}}

    In Serna-Guerrero et al.'s original work, the physical part of the equation
    is determined by measurement of a CO_2 isotherm on an adsorbent which should
    be expected to have no chemical adsorption component. It nonetheless appears
    to give a good fit to CO_2 isotherms when each of the sites are determined
    independently.

    References
    ----------
    .. [#dstoth] Serna-Guerrero, R., Belmabkhout, Y., & Sayari, A. (2010). Modeling
       CO2 adsorption on amine-functionalized mesoporous silica: 1. A
       semi-empirical equilibrium model. Chemical Engineering Journal, 161(1-2), 173-181.
    """

    # Model parameters
    name = 'DSToth'
    formula = r"n(p) = n_{m_1}\frac{K_1 p}{\sqrt[t_1]{1+(K_1 p)^{t_1}}} + n_{m_2}\frac{K_2 p}{\sqrt[t_2]{1+(K_2 p)^{t_2}}}"
    calculates = 'loading'
    supports_iast = True
    param_names = ("n_m1", "K1", "t1", "n_m2", "K2", "t2")
    param_default_bounds = (
        (0.0, numpy.inf),
        (0.0, numpy.inf),
        (1e-6, numpy.inf),
        (0.0, numpy.inf),
        (0.0, numpy.inf),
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
        Site coverages are evaluated in the log domain to avoid large powers.
        """
        return sum(
            _site_loading(pressure, self.params[f'n_m{i}'], self.params[f'K{i}'], self.params[f't{i}'])
            for i in (1, 2)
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
            self, loading, [(self.params[f'n_m{i}'], self.params[f'K{i}'], self.params[f't{i}']) for i in (1, 2)],
        )

    def spreading_pressure(self, pressure):
        r"""
        Calculate spreading pressure at specified gas pressure.

        Function that calculates spreading pressure by solving the
        following integral at each point i.

        .. math::

            \pi(p_i) = \int_{0}^{p_i} \frac{n(p)}{p} \, dp

        The analytic expression is the sum of the two Toth site integrals,
        evaluated with transformed hypergeometric functions and vacancy
        expansions near saturation.

        Parameters
        ----------
        pressure : float or ndarray
            The pressure at which to calculate the spreading pressure.

        Returns
        -------
        float or ndarray
            Spreading pressure at specified pressure.
        """
        return sum(
            _site_spreading_pressure(
                pressure, self.params[f'n_m{i}'], self.params[f'K{i}'], self.params[f't{i}'],
            )
            for i in (1, 2)
        )

    def toth_correction(self, pressure):
        r"""Calculate the Toth correction to the Polanyi adsorption potential.

        .. math::
            \varepsilon_{ads} = RT \ln\left(\frac{\Psi P_{sat}}{P}\right)

        For the multi-site Toth model:

        .. math::
            \Psi = \frac{n}{P}\frac{\mathrm{d}P}{\mathrm{d}n} - 1
                 = \frac{
                     \sum_i n_{m_i} K_i \left(1+(K_i P)^{t_i}\right)^{-1/t_i}
                   }{
                     \sum_i n_{m_i} K_i \left(1+(K_i P)^{t_i}\right)^{-(t_i+1)/t_i}
                   } - 1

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
        K1Pt1 = (self.params["K1"] * pressure) ** self.params["t1"]
        nm2K2 = self.params["n_m2"] * self.params["K2"]
        K2Pt2 = (self.params["K2"] * pressure) ** self.params["t2"]
        invt1 = 1 / self.params["t1"]
        invt2 = 1 / self.params["t2"]

        n_P = (nm1K1 / ((1 + K1Pt1) ** invt1)) + (nm2K2 / ((1 + K2Pt2) ** invt2))

        def dn_dP_singlesite(nm, K, t):
            Kpt = (K * pressure) ** t
            nmK = nm * K
            return nmK / ((1 + Kpt) ** ((t + 1) / t))

        dP_dn = 1 / (
            dn_dP_singlesite(self.params["n_m1"], self.params["K1"], self.params["t1"])
            + dn_dP_singlesite(self.params["n_m2"], self.params["K2"], self.params["t2"])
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
            "n_m1": 0.5 * saturation_loading,
            "K1": (10 / 5.5) * langmuir_k,
            "n_m2": 0.5 * saturation_loading,
            "K2": (1 / 5.5) * langmuir_k,
            "t1": 1,
            "t2": 1,
        }
        guess = self.initial_guess_bounds(guess)
        return guess
