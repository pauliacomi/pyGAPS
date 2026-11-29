"""Flory-Huggins-VST isotherm model."""

import numpy

from pygaps.modelling.base_model import IsothermBaseModel


class FHVST(IsothermBaseModel):
    r"""
    Flory-Huggins Vacancy Solution Theory isotherm model.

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
    * The entire system including the adsorbent are in thermal equilibrium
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
    Cochran [#]_ developed a simpler, three
    parameter equation based on the Flory – Huggins equation for the activity coefficient.
    The equation then becomes:

    .. math::

        p = \bigg( \frac{n_m}{K_H} \frac{\theta}{1-\theta} \bigg)
            \exp{\frac{\alpha^2_{1v}\theta}{1+\alpha_{1v}\theta}}

    Here :math:`\theta = n/n_m`, :math:`K_H` is stored as the parameter ``K``,
    and

    .. math::

        \alpha_{1v} = \frac{\alpha_{1}}{\alpha_{v}} - 1

    where :math:`\alpha_{1}` and :math:`\alpha_{v}` are the molar areas of the adsorbate
    and the vacancy respectively.

    References
    ----------
    .. [#] Suwanayuen, S.; Danner, R. P., Gas-Adsorption Isotherm Equation Based On
       Vacancy Solution Theory. AIChE Journal 1980, 26, (1), 68-76.
    .. [#] Cochran, T. W.; Kabel, R. L.; Danner, R. P., Vacancy solution theory of
       adsorption using Flory-Huggins activity coefficient equations. AIChE J. 1985, 31, 268-77.

    """

    # Model parameters
    name = 'FHVST'
    calculates = 'pressure'
    param_names = ("n_m", "K", "a1v")
    param_default_bounds = (
        (0, numpy.inf),
        (0, numpy.inf),
        (-1 + 1e-6, numpy.inf),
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

        The FH-VST model calculates the pressure directly.

        Parameters
        ----------
        loading : float
            The loading at which to calculate the pressure.

        Returns
        -------
        float
            Pressure at specified loading.
        """
        nm = self.params["n_m"]
        K = self.params["K"]
        a1v = self.params["a1v"]
        cov = loading / nm
        return (nm / K) * (cov / (1 - cov)) * numpy.exp(a1v**2 * cov / (1 + a1v * cov))

    def spreading_pressure(self, pressure):
        r"""
        Calculate spreading pressure at specified gas pressure.

        Function that calculates spreading pressure by solving the
        following integral at each point i.

        .. math::

            \pi(p_i) = \int_{0}^{p_i} \frac{n(p)}{p} \, dp

        The analytic expression uses :math:`\theta = n(p)/n_m`, obtained
        from the existing numerical loading inverse:

        .. math::

            \pi(p) = n_m\left[-\ln(1-\theta) + \ln(1+\alpha_{1v}\theta)
                     - \frac{\alpha_{1v}\theta}{1+\alpha_{1v}\theta}\right].

        Parameters
        ----------
        pressure : float or ndarray
            The pressure at which to calculate the spreading pressure.

        Returns
        -------
        float or ndarray
            Spreading pressure, preserving shape and the loading inverse's
            element-wise NaN policy. The pressure equation recovers log vacancy
            near saturation, even when loading rounds to capacity.
        """
        nm, K, a = (self.params[key] for key in ('n_m', 'K', 'a1v'))
        pressure = numpy.asarray(pressure, dtype=float)
        loading = self.loading(pressure)
        if nm == 0:
            return loading
        cov = numpy.asarray(loading) / nm
        log_vacancy = numpy.full_like(cov, numpy.nan)
        low = cov <= 0.5
        log_vacancy[low] = -numpy.log1p(-cov[low])
        high = numpy.isfinite(cov) & ~low
        log_vacancy[high] = (
            numpy.log(pressure[high]) + numpy.log(K) - numpy.log(nm)
            - numpy.log(cov[high]) - a * a * cov[high] / (1 + a * cov[high])
        )
        interaction = a * cov
        correction = numpy.asarray(numpy.log1p(interaction) - interaction / (1 + interaction))
        small = numpy.abs(interaction) < 1e-4
        x = interaction[small]
        # The two interaction terms cancel to first order.
        correction[small] = x * x * (0.5 + x * (-2 / 3 + x * (3 / 4 - 4 * x / 5)))
        result = nm * (log_vacancy + correction)
        return result.item() if result.ndim == 0 else result

    def _log_pressure(self, logit):
        """Evaluate log-pressure without exponentiating the activity term.

        Parameters
        ----------
        logit : float or ndarray
            Natural logarithm of coverage divided by vacancy fraction.

        Returns
        -------
        float or ndarray
            Natural logarithm of pressure.
        """
        coverage = numpy.exp(-numpy.logaddexp(0.0, -logit))
        vacancy = numpy.exp(-numpy.logaddexp(0.0, logit))
        a = self.params['a1v']
        return (
            numpy.log(self.params['n_m']) - numpy.log(self.params['K']) + logit
            + a * a * coverage / (vacancy + (1 + a) * coverage)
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
        guess = {"n_m": saturation_loading, "K": langmuir_k, "a1v": 0}
        guess = self.initial_guess_bounds(guess)
        return guess

    def initial_guess_candidates(self, pressure, loading):
        """Avoid zero interaction sensitivity and explore both interaction signs."""
        guess = self.initial_guess(pressure, loading)
        return [self.initial_guess_bounds(dict(guess, a1v=value)) for value in (1.0, -0.5)]
