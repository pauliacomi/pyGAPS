"""Jensen-Seaton isotherm model."""

import numpy
from scipy import integrate

from pygaps.modelling._model_math import _log_site_coverage
from pygaps.modelling.base_model import IsothermBaseModel


class JensenSeaton(IsothermBaseModel):
    r"""
    Jensen-Seaton isotherm model.

    .. math::

        n(p) = K p \Big[1 + \Big(\frac{K p}{n_m (1 + k p)}\Big)^t\Big]^{-1/t}

    Notes
    -----
    When modelling adsorption in micropores, a requirement was highlighted by
    Jensen and Seaton in 1996 [#]_, that at sufficiently high pressures the
    adsorption isotherm should not reach a horizontal plateau corresponding
    to saturation but that this asymptote should continue to rise due to
    the compression of the adsorbate in the pores. They came up with a
    semi-empirical equation to describe this phenomenon based on a function
    that interpolates between two asymptotes: the Henry’s law asymptote
    at low pressure and an asymptote reflecting the compressibility of the
    adsorbate at high pressure.

    Here :math:`K` is the Henry constant, :math:`k` is the compressibility of the
    adsorbed phase and :math:`t` an empirical constant.

    The equation can be used to model both absolute and excess adsorption as
    the pore volume can be incorporated into the definition of :math:`k`,
    although this can lead to negative adsorption slopes for the
    compressibility asymptote. This equation has been found to provide a
    better fit for experimental data from microporous solids than the Langmuir
    or Toth equation, in particular for adsorbent/adsorbate systems with
    high Henry’s constants where the amount adsorbed increases rapidly at
    relatively low pressures and then slows down dramatically.

    References
    ----------
    .. [#] Jensen, C. R. C.; Seaton, N. A., An Isotherm Equation for Adsorption to High
       Pressures in Microporous Adsorbents. Langmuir 1996, 12, 2866-2867.

    """

    # Model parameters
    name = 'JensenSeaton'
    formula = r"n(p) = K p [1 + (\frac{K p}{n_m (1 + k p)})^t]^{-1/t}"
    calculates = 'loading'
    supports_iast = True
    guess_priority = 9
    param_names = ("K", "n_m", "k", "t")
    param_default_bounds = (
        (0.0, numpy.inf),
        (0.0, numpy.inf),
        (0.0, numpy.inf),
        (1e-3, numpy.inf),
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
        The equation is evaluated in the log domain to avoid large powers.
        """
        with numpy.errstate(divide='ignore'):
            return numpy.exp(self._log_loading(numpy.log(pressure)))

    def pressure(self, loading):
        """
        Calculate pressure at specified loading.

        Invert each loading independently with a bracketed root in log-pressure
        coordinates with a stable log-loading residual. For zero
        compressibility, the capacity is ``n_m``.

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
        with a logger warning. For a negative compressibility override,
        trial pressures remain below the singularity pressure at ``-1/k``.
        """
        capacity = self.params['n_m'] if self.params['k'] == 0 else numpy.inf
        if self.params['K'] == 0 or self.params['n_m'] == 0:
            capacity = 0.0
        limit = numpy.nextafter(-1 / self.params['k'], 0.0) if self.params['k'] < 0 else numpy.finfo(float).max

        def calculate(values):
            if self.params['k'] == 0:
                n_m = self.params['n_m']
                log_n_m = numpy.log(n_m)
                log_affinity = numpy.log(self.params['K']) - log_n_m
                targets = numpy.where(
                    values > n_m / 2, numpy.log1p((values - n_m) / n_m), numpy.log(values) - log_n_m,
                )

                def residual(coordinate, target):
                    return _log_site_coverage(coordinate, log_affinity, self.params['t']) - target
            else:
                targets = numpy.log(values)

                def residual(coordinate, target):
                    return self._log_loading(coordinate) - target

            roots = self._bracketed_root(
                residual, targets, numpy.log(numpy.nextafter(0.0, 1.0)), numpy.log(limit),
            )
            return numpy.minimum(numpy.exp(roots), limit)

        return self._pressure_from_loading(
            loading, calculate, capacity=capacity,
        )

    def spreading_pressure(self, pressure):
        r"""
        Calculate spreading pressure at specified gas pressure.

        Function that calculates spreading pressure by solving the
        following integral at each point i.

        .. math::

            \pi = \int_{0}^{p_i} \frac{n_i(p_i)}{p_i} dp_i

        The integral for the Jensen-Seaton model cannot be solved analytically
        and must be calculated numerically.

        Parameters
        ----------
        pressure : float
            The pressure at which to calculate the spreading pressure.

        Returns
        -------
        float
            Spreading pressure at specified pressure.
        """
        if pressure == 0:
            return 0.0
        return integrate.quad(lambda x: self.loading(x) / x, 0, pressure)[0]

    def _log_loading(self, log_pressure):
        """Evaluate log-loading without forming large powers.

        Parameters
        ----------
        log_pressure : float or ndarray
            Natural logarithm of pressure.

        Returns
        -------
        float or ndarray
            Natural logarithm of loading.
        """
        if self.params['K'] == 0 or self.params['n_m'] == 0:
            return numpy.full_like(log_pressure, -numpy.inf, dtype=float)
        k = self.params['k']
        t = self.params['t']
        with numpy.errstate(divide='ignore'):
            a = numpy.log(self.params['K']) + log_pressure
            swelling = numpy.logaddexp(0.0, numpy.log(k) + log_pressure) if k >= 0 else numpy.log1p(k * numpy.exp(log_pressure))
        b = numpy.log(self.params['n_m']) + swelling
        return numpy.minimum(a, b) - numpy.logaddexp(0.0, -t * numpy.abs(a - b)) / t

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
        guess = {"K": langmuir_k, "n_m": saturation_loading, "k": 0.1, "t": 1}
        guess = self.initial_guess_bounds(guess)
        return guess
