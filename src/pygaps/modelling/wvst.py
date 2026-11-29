"""Wilson-VST isotherm model."""

import numpy

from pygaps.modelling.base_model import IsothermBaseModel


class WVST(IsothermBaseModel):
    r"""
    Wilson Vacancy Solution Theory isotherm model.

    Notes
    -----
    As a part of the Vacancy Solution Theory (VST) family of models, it is based on concept
    of a “vacancy” species, denoted v, and assumes that the system consists of a
    mixture of these vacancies and the adsorbate [#]_.

    The VST model is defined as follows:

    * A vacancy is an imaginary entity defined as a vacuum space which acts as
      the solvent in both the gas and adsorbed phases.
    * The properties of the adsorbed phase are defined as excess properties in
      relation to a dividing surface.
    * The entire system including the material are in thermal equilibrium
      however only the gas and adsorbed phases are in thermodynamic equilibrium.
    * The equilibrium of the system is maintained by the spreading pressure
      which arises from a potential field at the surface

    It is possible to derive expressions for the vacancy chemical potential in both
    the adsorbed phase and the gas phase, which when equated give the following equation
    of state for the adsorbed phase:

    .. math::

        \pi = - \frac{R_g T}{\sigma_v} \ln{y_v x_v}

    where :math:`y_v` is the activity coefficient and  :math:`x_v` is the mole fraction of
    the vacancy in the adsorbed phase.
    This can then be introduced into the Gibbs equation to give a general isotherm equation
    for the Vacancy Solution Theory where :math:`K_H` is the Henry’s constant and
    :math:`f(\theta)` is a function that describes the non-ideality of the system based
    on activity coefficients:

    .. math::

        p = \frac{n_m}{K_H} \frac{\theta}{1-\theta} f(\theta)

    The general VST equation requires an expression for the activity coefficients.
    The Wilson equation can be used, which expresses the activity coefficient in terms
    of the mole fractions of the two species (adsorbate and vacancy) and two constants
    :math:`\Lambda_{1v}` and :math:`\Lambda_{v1}`. With :math:`\theta = n/n_m`
    and :math:`K_H` stored as the parameter ``K``, the equation becomes:

    .. math::

        p = \bigg( \frac{n_m}{K_H} \frac{\theta}{1-\theta} \bigg)
            \bigg( \Lambda_{1v} \frac{1-(1-\Lambda_{v1})\theta}{\Lambda_{1v}+(1-\Lambda_{1v})\theta} \bigg)
            \exp{\bigg( -\frac{\Lambda_{v1}(1-\Lambda_{v1})\theta}{1-(1-\Lambda_{v1})\theta}
            -\frac{(1 - \Lambda_{1v})\theta}{\Lambda_{1v} + (1-\Lambda_{1v})\theta} \bigg)}

    References
    ----------
    .. [#] Suwanayuen, S.; Danner, R. P., Gas-Adsorption Isotherm Equation Based On
       Vacancy Solution Theory. AIChE Journal 1980, 26, (1), 68-76.

    """

    # Model parameters
    name = 'WVST'
    calculates = 'pressure'
    param_names = ("n_m", "K", "L1v", "Lv1")
    param_default_bounds = (
        (0, numpy.inf),
        (0, numpy.inf),
        (1e-6, numpy.inf),
        (1e-6, numpy.inf),
    )

    def loading(self, pressure):
        """
        Calculate loading at specified pressure.

        Invert each pressure independently with a bracketed root in
        logit-coverage coordinates, using a log-pressure residual to avoid
        exponential overflow.

        Parameters
        ----------
        pressure : float or ndarray
            The pressure at which to calculate the loading.

        Returns
        -------
        float or ndarray
            Loading at specified pressure, preserving the input shape.

        Notes
        -----
        Zero pressure returns zero loading. Negative or non-finite pressures
        and failed roots return NaN element-wise with a logger warning.
        Very high finite pressures can round the result to ``n_m``.
        """
        capacity = self.params['n_m']

        def calculate(values):
            log_capacity = numpy.log(capacity)
            roots = self._bracketed_root(
                lambda coordinate, target: self._log_pressure(coordinate) - target,
                numpy.log(values),
                numpy.log(numpy.nextafter(0.0, 1.0)) - log_capacity,
                numpy.finfo(float).max,
            )
            return numpy.minimum(capacity, numpy.exp(log_capacity - numpy.logaddexp(0.0, -roots)))

        return self._inverse_values(pressure, calculate, numpy.inf, capacity, 'loading')

    def pressure(self, loading):
        """
        Calculate pressure at specified loading.

        The W-VST model calculates the pressure directly.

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
        Lv1 = self.params["Lv1"]
        L1v = self.params["L1v"]
        cov = loading / n_m
        covX1minLv1 = (1 - Lv1) * cov
        covX1minL1v = (1 - L1v) * cov

        coef = L1v * (1 - covX1minLv1) / (L1v + covX1minL1v)
        expcoef = -((Lv1 * covX1minLv1) / (1 - covX1minLv1)) - (covX1minL1v / (L1v + covX1minL1v))
        res = (n_m / self.params["K"] * cov / (1 - cov)) * coef * numpy.exp(expcoef)

        return res

    def spreading_pressure(self, pressure):
        r"""
        Calculate spreading pressure at specified gas pressure.

        The integral

        .. math::

            \pi(p_i) = \int_{0}^{p_i} \frac{n(p)}{p} \, dp

        is evaluated analytically. With :math:`\theta = n/n_m` and
        :math:`g(\theta) = \ln(p/n)`, integration by parts gives

        .. math::

            \pi = n_m \left[\theta\, g(\theta) + \theta
                  - \int_0^\theta g(t)\,\mathrm{d}t\right].

        With :math:`a = 1 - \Lambda_{v1}` and :math:`b = 1 - \Lambda_{1v}`,
        the integrand is
        :math:`g = -\ln(K/\Lambda_{1v}) - \ln(1-\theta) + \ln(1-a\theta)
        - \Lambda_{v1}a\theta/(1-a\theta) - \ln(\Lambda_{1v}+b\theta)
        - b\theta/(\Lambda_{1v}+b\theta)` and its antiderivative is

        .. math::

            I(\theta) = -\theta\ln\!\left(\frac{K}{\Lambda_{1v}}\right)
            + (1-\theta)\ln(1-\theta)
            - \frac{(1-a\theta)\ln(1-a\theta)}{a}
            + \frac{\Lambda_{v1}}{a}\left[\ln(1-a\theta)+a\theta\right]
            - \frac{(\Lambda_{1v}+b\theta)\ln(\Lambda_{1v}+b\theta)}{b}
            + \frac{\Lambda_{1v}}{b}\ln(\Lambda_{1v}+b\theta)
            + \frac{\Lambda_{1v}}{b}\ln\!\left(\frac{\Lambda_{1v}+b\theta}
            {\Lambda_{1v}}\right).

        The Wilson limits :math:`\Lambda_{v1}=1` and :math:`\Lambda_{1v}=1`
        are exact: the corresponding :math:`a` or :math:`b` integrand terms
        vanish identically and are dropped.

        Parameters
        ----------
        pressure : float or ndarray
            The pressure at which to calculate the spreading pressure.

        Returns
        -------
        float or ndarray
            Spreading pressure, preserving shape and the loading inverse's
            element-wise NaN policy for invalid or unavailable pressures.
        """
        coverage = self.loading(pressure) / self.params['n_m']
        n_m = self.params['n_m']
        K = self.params['K']
        L1v = self.params['L1v']
        Lv1 = self.params['Lv1']
        a = 1 - Lv1
        b = 1 - L1v

        def log_ratio(theta):
            value = -numpy.log(K / L1v) - numpy.log1p(-theta)
            if a != 0:
                value += numpy.log1p(-a * theta) - Lv1 * a * theta / (1 - a * theta)
            if b != 0:
                value += -numpy.log(L1v + b * theta) - b * theta / (L1v + b * theta)
            return value

        def integral(theta):
            value = -theta * numpy.log(K / L1v) + (1 - theta) * numpy.log1p(-theta)
            if a != 0:
                value += -(1 - a * theta) * numpy.log1p(-a * theta) / a
                value += (Lv1 / a) * (numpy.log1p(-a * theta) + a * theta)
            else:
                value += theta
            if b != 0:
                value += -(L1v + b * theta) * numpy.log(L1v + b * theta) / b
                value += (L1v / b) * numpy.log(L1v)
                value += (L1v / b) * numpy.log1p(b * theta / L1v)
            return value

        with numpy.errstate(divide='ignore', invalid='ignore'):
            values = n_m * (coverage * log_ratio(coverage) + coverage - integral(coverage))
        values = numpy.where(numpy.isnan(coverage), numpy.nan, values)
        return values.item() if values.ndim == 0 else values

    def _log_pressure(self, logit):
        """Evaluate log-pressure using positive coverage-vacancy sums.

        Parameters
        ----------
        logit : float or ndarray
            Natural logarithm of coverage divided by vacancy fraction.

        Returns
        -------
        float or ndarray
            Natural logarithm of pressure without exponentiating activity.
        """
        coverage = numpy.exp(-numpy.logaddexp(0.0, -logit))
        vacancy = numpy.exp(-numpy.logaddexp(0.0, logit))
        L1v, Lv1 = self.params['L1v'], self.params['Lv1']
        denominator1 = vacancy + Lv1 * coverage
        denominator2 = L1v * vacancy + coverage
        return (
            numpy.log(self.params['n_m']) - numpy.log(self.params['K']) + logit
            + numpy.log(L1v) + numpy.log(denominator1) - numpy.log(denominator2)
            - Lv1 * ((1 - Lv1) * coverage / denominator1)
            - (1 - L1v) * coverage / denominator2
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
        guess = {"n_m": saturation_loading, "K": langmuir_k, "L1v": 1, "Lv1": 1}
        guess = self.initial_guess_bounds(guess)
        return guess
