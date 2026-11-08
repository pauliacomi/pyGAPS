"""Quadratic isotherm model."""

import numpy

from pygaps.modelling.base_model import IsothermBaseModel


class Quadratic(IsothermBaseModel):
    r"""
    Quadratic isotherm model.

    .. math::

        n(p) = n_m \frac{p (K_a + 2 K_b p)}{1 + K_a p + K_b p^2}

    Notes
    -----
    The quadratic adsorption isotherm can exhibit an inflection point. Loading
    starts convex when :math:`K_b > K_a^2/2`, giving an S-shape as it saturates.
    The S-shape can be explained by adsorbate-adsorbate attractive
    forces; the initial convexity is due to a cooperative
    effect of adsorbate-adsorbate attractions aiding in the recruitment of
    additional adsorbate molecules [#]_.

    For positive :math:`K_b`, saturation loading is :math:`2n_m`; ``n_m`` is
    half the capacity. The limit :math:`K_a=2K`, :math:`K_b=K^2` is Langmuir
    with affinity :math:`K` and capacity :math:`2n_m`.

    The parameter :math:`K_a` can be interpreted as the Langmuir constant; the
    strength of the adsorbate-adsorbate attractive forces is embedded in
    :math:`K_b`. It is often useful in systems where the energy of guest-guest
    interactions is actually higher than the energy of adsorption, such as when
    adsorbing water on a hydrophobic surface.

    References
    ----------
    .. [#]  T. L. Hill, An introduction to statistical thermodynamics, Dover
       Publications, 1986.

    """

    # Model parameters
    name = 'Quadratic'
    formula = r"n(p) = n_m \frac{p (K_a + 2 K_b p)}{1 + K_a p + K_b p^2}"
    calculates = 'loading'
    supports_iast = True
    guess_priority = 5
    param_names = ("n_m", "Ka", "Kb")
    param_default_bounds = (
        (0.0, numpy.inf),
        (0.0, numpy.inf),
        (0.0, numpy.inf),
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
        nm = self.params["n_m"]
        Ka = self.params["Ka"]
        Kb = self.params["Kb"]
        return nm * (Ka + 2.0 * Kb * pressure) * pressure / (1.0 + Ka * pressure + Kb * pressure**2)

    def pressure(self, loading):
        """
        Calculate pressure at specified loading.

        For the Quadratic model, an analytical inversion is possible.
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
        nm = self.params['n_m']
        Ka = self.params['Ka']
        Kb = self.params['Kb']

        capacity = 2 * nm if Kb != 0 else nm if Ka != 0 else 0
        return self._pressure_from_loading(
            loading,
            lambda n: self._positive_quadratic_root(n, (2 * nm - n) * Kb, (nm - n) * Ka),
            capacity=capacity,
        )

    def spreading_pressure(self, pressure):
        r"""
        Calculate spreading pressure at specified gas pressure.

        Function that calculates spreading pressure by solving the
        following integral at each point i.

        .. math::

            \pi = \int_{0}^{p_i} \frac{n_i(p_i)}{p_i} dp_i

        The integral for the Quadratic model is solved analytically.

        .. math::

            \pi = n_m \ln{1+K_a p + K_b p^2}

        Parameters
        ----------
        pressure : float
            The pressure at which to calculate the spreading pressure.

        Returns
        -------
        float
            Spreading pressure at specified pressure.
        """
        return self.params["n_m"] * numpy.log(1.0 + self.params["Ka"] * pressure + self.params["Kb"] * pressure**2)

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
        guess = {"n_m": saturation_loading / 2.0, "Ka": 2 * langmuir_k, "Kb": langmuir_k**2.0}
        guess = self.initial_guess_bounds(guess)
        return guess

    def initial_guess_candidates(self, pressure, loading):
        """Supplement the Langmuir start with a low-pressure curvature estimate."""
        guess = self.initial_guess(pressure, loading)
        pressure = numpy.atleast_1d(numpy.asarray(pressure, dtype=float))
        loading = numpy.atleast_1d(numpy.asarray(loading, dtype=float))
        valid = numpy.isfinite(pressure) & numpy.isfinite(loading) & (pressure > 0) & (loading > 0)
        pressure, loading = pressure[valid], loading[valid]
        points = numpy.unique(pressure)[:5]
        if len(points) < 3:
            return [guess]
        means = numpy.array([numpy.mean(numpy.sort(loading[pressure == value])) for value in points])
        scaled = points / points[-1]
        linear, quadratic = numpy.linalg.lstsq(numpy.column_stack((scaled, scaled**2)), means, rcond=None)[0]
        affinity = max(0.0, linear / points[-1] / guess['n_m'])
        # n(p) = n_m [Ka*p + (2*Kb - Ka**2)*p**2 + ...].
        cooperative = max(0.0, 0.5 * (quadratic / points[-1]**2 / guess['n_m'] + affinity**2))
        curved = self.initial_guess_bounds(dict(guess, Ka=affinity, Kb=cooperative))
        return [guess, curved]
