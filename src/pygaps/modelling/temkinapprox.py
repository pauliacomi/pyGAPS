"""Temkin Approximation isotherm model."""

import numpy

from pygaps.modelling.base_model import IsothermBaseModel
from pygaps.utilities.exceptions import ParameterError


class TemkinApprox(IsothermBaseModel):
    r"""
    Asymptotic approximation to the Temkin isotherm.

    .. math::

        n(p) = n_m \frac{K p}{1 + K p} + n_m \theta (\frac{K p}{1 + K p})^2 (\frac{K p}{1 + K p} -1)

    Notes
    -----
    The Temkin adsorption isotherm [#]_, like the Langmuir model, considers
    a surface with n_m identical adsorption sites, but takes into account adsorbate-
    adsorbate interactions by assuming that the enthalpy of adsorption is a linear
    function of the coverage. The Temkin isotherm is derived [#]_ using a
    mean-field argument and used an asymptotic approximation
    to obtain an explicit equation for the loading.

    Here, :math:`n_m` and K have the same physical meaning as in the Langmuir model.
    The additional parameter :math:`\theta` describes the strength of the adsorbate-adsorbate
    interactions (:math:`\theta < 0` for attractions).

    References
    ----------
    .. [#]  V. P. M.I. Tempkin, Kinetics of ammonia synthesis on promoted iron
       catalyst, Acta Phys. Chim. USSR 12 (1940) 327–356.
    .. [#] Phys. Chem. Chem. Phys., 2014,16, 5499-5513

    """

    # Model parameters
    name = 'TemkinApprox'
    formula = r"n(p) = n_m \frac{K p}{1 + K p} + n_m \theta (\frac{K p}{1 + K p})^2 (\frac{K p}{1 + K p} -1)"
    calculates = 'loading'
    supports_iast = True
    guess_priority = 7
    param_names = ("n_m", "K", "tht")
    param_default_bounds = (
        (0, numpy.inf),
        (0, numpy.inf),
        (-1, 3),
    )

    def loading(self, pressure):
        """
        Calculate loading at specified pressure.

        Parameters
        ----------
        pressure : float
            The pressure at which to calculate the loading.

        Returns
        -------
        float
            Loading at specified pressure.
        """
        n_m = self.params["n_m"]
        Kp = self.params["K"] * pressure
        tht = self.params["tht"]
        lang_load = Kp / (1.0 + Kp)
        return n_m * (lang_load + tht * lang_load**2 * (lang_load - 1))

    def pressure(self, loading):
        r"""
        Calculate pressure at specified loading.

        Solve the coverage cubic analytically on the physical branch:

        .. math::

            \theta \lambda^3 - \theta \lambda^2 + \lambda - n/n_m = 0,
            \qquad p = \frac{\lambda}{K(1-\lambda)}.

        Zero interaction uses the Langmuir limit. The repeated-root case at
        ``tht=3`` is evaluated separately.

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
            If ``tht`` is outside [-1, 3], where a unique physical inverse
            is not guaranteed.

        Notes
        -----
        Zero loading returns zero pressure; positive finite capacity returns
        infinity. Invalid loadings or failed evaluations return NaN
        element-wise with a logger warning.
        """
        nm = self.params['n_m']
        K = self.params['K']
        tht = self.params['tht']
        if not -1 <= tht <= 3:
            raise ParameterError("TemkinApprox inversion requires -1 <= tht <= 3 for a unique physical branch.")

        def inverse(n):
            q = n.astype(numpy.longdouble) / nm
            if tht == 0:
                return numpy.asarray(q / (K * (1 - q)), dtype=float)
            a = (3 - numpy.longdouble(tht)) / (3 * tht)
            b = (q - numpy.longdouble(1) / 3) / tht + numpy.longdouble(2) / 27
            if tht == 3:
                coverage = numpy.longdouble(1) / 3 + numpy.cbrt(b)
            elif tht > 0:
                scale = numpy.sqrt(a / 3)
                coverage = numpy.longdouble(1) / 3 + 2 * scale * numpy.sinh(numpy.arcsinh(b / (2 * scale**3)) / 3)
            else:
                scale = numpy.sqrt(-a / 3)
                angle = numpy.arccos(numpy.clip(b / (2 * scale**3), -1, 1)) / 3
                coverage = numpy.longdouble(1) / 3 + 2 * scale * numpy.cos(angle - 2 * numpy.longdouble(numpy.pi) / 3)
            # Rationalized coverage/vacancy avoid subtractive cancellation at either endpoint.
            vacancy = 1 - coverage
            low_coverage = q / (1 + tht * coverage * (coverage - 1))
            low_vacancy = (1 - q) / (1 + tht - 2 * tht * vacancy + tht * vacancy**2)
            return numpy.asarray(
                numpy.where(
                    q <= 0.5,
                    low_coverage / (K * (1 - low_coverage)),
                    (1 - low_vacancy) / (K * low_vacancy),
                ),
                dtype=float,
            )

        return self._pressure_from_loading(loading, inverse, capacity=nm if K > 0 else 0)

    def spreading_pressure(self, pressure):
        r"""
        Calculate spreading pressure at specified gas pressure.

        Function that calculates spreading pressure by solving the
        following integral at each point i.

        .. math::

            \pi = \int_{0}^{p_i} \frac{n_i(p_i)}{p_i} dp_i

        The integral for the TemkinApprox model is solved analytically.

        .. math::

            \pi = n_m \Big( \ln{(1 + K p)} - \frac{\theta (K p)^2}{2(1 + K p)^2}\Big)

        Parameters
        ----------
        pressure : float
            The pressure at which to calculate the spreading pressure.

        Returns
        -------
        float
            Spreading pressure at specified pressure.
        """
        n_m = self.params["n_m"]
        Kp = self.params["K"] * pressure
        tht = self.params["tht"]
        lang_load = Kp / (1.0 + Kp)
        return n_m * (numpy.log1p(Kp) - 0.5 * tht * lang_load**2)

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
        guess = {"n_m": saturation_loading, "K": langmuir_k, "tht": 0.0}
        guess = self.initial_guess_bounds(guess)
        return guess
