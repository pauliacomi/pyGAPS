"""ChemiPhysisorption (CP) isotherm model."""

import numpy

from pygaps.modelling._model_math import _multisite_pressure
from pygaps.modelling._model_math import _site_loading
from pygaps.modelling._model_math import _site_spreading_pressure
from pygaps.modelling.base_model import IsothermBaseModel


class ChemiPhysisorption(IsothermBaseModel):
    r"""
    ChemiPhysisorption isotherm model.

    .. math::

        n(p) = n_{m_1}\frac{K_1 p}{\sqrt[t_1]{1+(K_1 p)^{t_1}}} +
        \left[ n_{m_2}\frac{K_2 p}{1+K_2 p} \right] \exp\left(\frac{-E_a}{RT}\right)

    Notes
    -----
    A recently (2023) proposed model by the Petit group. It is an adaptation of
    the Dual-Site Toth model, and can be distinguished by the fact that the
    exponent (t) is 1 for the chemisorption portion (i.e. it is a Langmuir
    isotherm) [#]_. Further, the model assumes that at a given activation
    energy, E_a, molecules will have sufficient energy to take part in
    chemisorption, thus the chemisorption term is multiplied by an Arrhenius
    term;

    .. math::
        n(p) = n_{m_1}\frac{K_1 p}{\sqrt[t_1]{1+(K_1 p)^{t_1}}} +
        \left[ n_{m_2}\frac{K_2 p}{1+K_2 p} \right] \exp\left(\frac{-E_a}{RT}\right)

    This was applied by the Petit group to CO_2 isotherms measured at
    temperatures in the range 288-393 K, and pressures up to 1 bar.

    Warning
    -------
    At a single temperature, ``n_m2`` and ``Ea`` enter the model only through
    the product ``n_m2 * exp(-Ea / (R T))``, so they are not individually
    identifiable from one isotherm: different (``n_m2``, ``Ea``) pairs give
    identical loading curves. Fitting one isotherm determines only their
    product; individual values reflect the starting guess. Interpreting the
    fitted ``Ea`` as a physical activation energy, or extrapolating to other
    temperatures, requires simultaneous fitting at several temperatures.

    References
    ----------
    .. [#] Low, M-Y A.; Danaci, D.; Azzan, H.; Woodward, R. T.; Petit, C.
       (2023). Measurement of Physicochemical Properties and CO2, N2, Ar, O2 and
       H2O Unary Adsorption Isotherms of Purolite A110 and Lewatit VP OC 1065 for
       Application in Direct Air Capture. J. Chem. Eng. Data.
    """

    # Model parameters
    name = 'ChemiPhysisorption'
    formula = (
        r"n_{m_1}\frac{K_1 p}{\sqrt[t_1]{1+(K_1 p)^{t_1}}} + "
        r"\left[n_{m_2}\frac{K_2 p}{1+K_2 p}\right] \exp\left(\frac{-E_a}{RT}\right)"
    )
    calculates = 'loading'
    supports_iast = True
    param_names = (
        "n_m1",
        "K1",
        "t1",
        "n_m2",
        "K2",
        "Ea",
    )
    param_default_bounds = (
        (0.0, numpy.inf),
        (0.0, numpy.inf),
        (1e-6, numpy.inf),
        (0.0, numpy.inf),
        (0.0, numpy.inf),
        (0.0, numpy.inf),
    )
    requires_temperature = True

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
        gamma = numpy.exp(-self.params['Ea'] / self.rt)
        return _site_loading(pressure, self.params['n_m1'], self.params['K1'], self.params['t1']) + _site_loading(
            pressure, gamma * self.params['n_m2'], self.params['K2'], 1.0,
        )

    def pressure(self, loading):
        """
        Calculate pressure at specified loading.

        Invert each loading independently with a bracketed root in log-pressure
        coordinates, using stable log-coverages and a vacancy residual near
        saturation. Capacity includes the Arrhenius-weighted chemisorption
        contribution and excludes inactive sites.

        Parameters
        ----------
        loading : float or ndarray
            The loading at which to calculate the pressure.

        Returns
        -------
        float or ndarray
            Pressure at specified loading, preserving the input shape.

        Raises
        ------
        ParameterError
            If the model temperature has not been initialized.

        Notes
        -----
        Zero loading returns zero pressure; positive finite capacity returns
        infinity. Invalid loadings or failed roots return NaN element-wise
        with a logger warning.
        """
        gamma = numpy.exp(-self.params['Ea'] / self.rt)
        return _multisite_pressure(
            self, loading,
            [
                (self.params['n_m1'], self.params['K1'], self.params['t1']),
                (gamma * self.params['n_m2'], self.params['K2'], 1.0),
            ],
        )

    def spreading_pressure(self, pressure):
        r"""
        Calculate spreading pressure at specified gas pressure.

        Function that calculates spreading pressure by solving the
        following integral at each point i.

        .. math::

            \pi(p_i) = \int_{0}^{p_i} \frac{n(p)}{p} \, dp

        The analytic expression combines a hypergeometric Toth site integral
        with an Arrhenius-weighted logarithmic Langmuir site integral.

        Parameters
        ----------
        pressure : float or ndarray
            The pressure at which to calculate the spreading pressure.

        Returns
        -------
        float or ndarray
            Spreading pressure at specified pressure.
        """
        gamma = numpy.exp(-self.params['Ea'] / self.rt)
        return _site_spreading_pressure(
            pressure, self.params['n_m1'], self.params['K1'], self.params['t1'],
        ) + _site_spreading_pressure(
            pressure, gamma * self.params['n_m2'], self.params['K2'], 1.0,
        )

    def toth_correction(self, pressure):
        r"""Calculate the Toth correction to the Polanyi adsorption potential.

        .. math::
            \varepsilon_{ads} = RT \ln\left(\frac{\Psi P_{sat}}{P}\right)

        The correction is :math:`\Psi = (n/P)(\mathrm{d}P/\mathrm{d}n) - 1`.
        For the ChemiPhysisorption model, define
        :math:`\gamma = \exp(-E_a/(RT))`. The expression becomes:

        .. math::
            \Psi = \frac{
                \frac{n_{m_1}K_1}{(1+(K_1 P)^{t_1})^{1/t_1}}
                + \frac{\gamma n_{m_2} K_2}{1+K_2P}
            }{
                \frac{n_{m_1}K_1}{(1+(K_1 P)^{t_1})^{(t_1+1)/t_1}}
                + \frac{\gamma n_{m_2} K_2}{(1+K_2P)^2}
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
        invt1 = 1 / self.params["t1"]

        gammanm2K2 = numpy.exp(-self.params["Ea"] / self.rt) * self.params["n_m2"] * self.params["K2"]
        K2P = self.params["K2"] * pressure

        n_P = (nm1K1 / ((1 + K1Pt1) ** invt1)) + (gammanm2K2 / (1 + K2P))

        def dn_dP_singlesite(gamma, nm, K, t):
            Kpt = (K * pressure) ** t
            gammanmK = gamma * nm * K
            return gammanmK / (1 + Kpt) ** ((t + 1) / t)

        dP_dn = 1 / (
            dn_dP_singlesite(1, self.params["n_m1"], self.params["K1"], self.params["t1"])
            + dn_dP_singlesite(numpy.exp(-self.params["Ea"] / self.rt), self.params["n_m2"], self.params["K2"], 1)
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
        activation_energy = self.rt * numpy.exp(1)
        chemical_fraction = numpy.exp(-activation_energy / self.rt)

        guess = {
            "n_m1": 0.5 * saturation_loading,
            "K1": (10 / 5.5) * langmuir_k,
            "n_m2": 0.5 * saturation_loading / chemical_fraction,
            "K2": (1 / 5.5) * langmuir_k,
            "t1": 1,
            "Ea": activation_energy,
        }
        guess = self.initial_guess_bounds(guess)
        return guess

    def initial_guess_candidates(self, pressure, loading):
        """Try both affinity assignments because the two site equations differ."""
        guess = self.initial_guess(pressure, loading)
        swapped = dict(guess, K1=guess['K2'], K2=guess['K1'])
        return [guess, self.initial_guess_bounds(swapped)]
