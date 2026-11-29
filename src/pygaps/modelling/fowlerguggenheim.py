"""Single-phase Fowler-Guggenheim lattice-gas isotherm."""

from copy import copy

import numpy
from scipy.special import expit

from pygaps.modelling.base_model import IsothermBaseModel
from pygaps.utilities.exceptions import ParameterError


class FowlerGuggenheim(IsothermBaseModel):
    r"""
    Single-phase Fowler-Guggenheim isotherm model.

    .. math::

        Kp = \frac{\theta}{1-\theta}\exp(-g\theta),\qquad
        \theta=n/n_m.

    Notes
    -----
    The Fowler-Guggenheim model [#fg]_ extends localized Langmuir adsorption
    with a mean-field contribution from lateral adsorbate interactions.

    Here ``n_m`` is the monolayer capacity, in the same units as loading, and
    :math:`\theta=n/n_m` is fractional coverage.
    ``K`` has inverse-pressure units. ``g`` is dimensionless with positive values
    denoting attraction and negative values repulsion. If the pressure equation
    uses an attractive interaction exponent :math:`-2w\theta/(RT)`,
    then :math:`g=2w/(RT)`.
    The implementation requires ``g<4``, for which pressure increases
    monotonically with coverage and there is a unique equilibrium root.
    ``g=0`` is Langmuir. The coexistence region at ``g>4`` is deliberately
    unsupported: selecting an arbitrary numerical root is not equilibrium
    phase selection.

    The single-phase condition follows from

    .. math::

        \frac{d\ln p}{d\theta}
            =\frac{1}{\theta(1-\theta)}-g.

    The first term has a minimum of four, so ``g<4`` guarantees a strictly
    increasing pressure on ``0<theta<1``. The Henry coefficient is
    :math:`n_m K`.

    References
    ----------
    .. [#fg] R. H. Fowler and E. A. Guggenheim, Statistical Thermodynamics,
       Cambridge University Press (1939).
    """

    name = 'FowlerGuggenheim'
    formula = r"p(n)=\frac{\theta}{K(1-\theta)}\exp(-g\theta)"
    calculates = 'pressure'
    supports_iast = True
    param_names = ('n_m', 'K', 'g')
    param_default_bounds = (
        (1e-12, numpy.inf),
        (1e-12, numpy.inf),
        (-numpy.inf, 4 - 1e-6),
    )

    def _interaction(self):
        """Validate the site parameters and return the interaction coefficient.

        Returns
        -------
        float
            Dimensionless interaction coefficient.

        Raises
        ------
        ParameterError
            If capacity or affinity is non-finite or nonpositive, or the
            interaction is non-finite or at least four.
        """
        g = self.params['g']
        if not numpy.isfinite(g) or g >= 4:
            raise ParameterError("FowlerGuggenheim requires a finite interaction g < 4.")
        nm, K = self.params['n_m'], self.params['K']
        if not numpy.isfinite([nm, K]).all() or nm <= 0 or K <= 0:
            raise ParameterError("FowlerGuggenheim requires finite positive n_m and K.")
        return g

    def loading(self, pressure):
        """
        Calculate loading at specified pressure.

        The implicit equation is inverted independently for each pressure
        using the shared bracketed solver in logit-coverage coordinates.

        Parameters
        ----------
        pressure : float or ndarray
            Nonnegative pressure in units consistent with the fitted affinity.

        Returns
        -------
        float or ndarray
            Loading at specified pressure, preserving the input shape.

        Raises
        ------
        ParameterError
            If the parameters are outside the single-phase physical domain.

        Notes
        -----
        The residual uses log-pressure, avoiding exponential overflow.
        Zero pressure returns zero loading. Invalid pressures or failed roots
        return NaN element-wise with a logger warning. At sufficiently high
        finite pressure, loading can round to the monolayer capacity.
        """
        nm, K = self.params['n_m'], self.params['K']
        g = self._interaction()

        def calculate(values):
            roots = self._bracketed_root(
                lambda logit, target: logit - g * expit(logit) - target,
                numpy.log(K) + numpy.log(values),
                numpy.log(numpy.nextafter(0.0, 1.0)) - numpy.log(nm),
                numpy.finfo(float).max,
            )
            return numpy.minimum(nm, nm * expit(roots))

        return self._inverse_values(pressure, calculate, numpy.inf, nm, 'loading')

    def pressure(self, loading):
        r"""
        Calculate pressure at specified loading.

        The Fowler-Guggenheim model calculates pressure directly:

        .. math::

            p(n)=\frac{n}{K(n_m-n)}\exp\left(-g\frac{n}{n_m}\right).

        Parameters
        ----------
        loading : float or ndarray
            Loading at which to calculate pressure.

        Returns
        -------
        float or ndarray
            Pressure at specified loading, preserving the input shape.

        Raises
        ------
        ParameterError
            If the parameters are outside the single-phase physical domain.

        Notes
        -----
        Logarithmic evaluation avoids forming large intermediate factors.
        Zero loading returns zero pressure, monolayer capacity returns
        infinity. Invalid loadings or unrepresentable interior pressures
        return NaN element-wise with a logger warning.
        """
        nm, K = self.params['n_m'], self.params['K']
        g = self._interaction()
        return self._pressure_from_loading(
            loading,
            lambda n: numpy.exp(numpy.log(n) - numpy.log(nm - n) - numpy.log(K) - g * n / nm),
            capacity=nm if K > 0 else 0,
        )

    def spreading_pressure(self, pressure):
        r"""
        Calculate spreading pressure at specified gas pressure.

        The analytical integral uses coverage from the loading inverse:

        .. math::

            \pi(p)=\int_0^p\frac{n(q)}{q}\,dq
                  =n_m\left[-\ln(1-\theta)-\frac{g\theta^2}{2}\right],
            \qquad \theta=n(p)/n_m.

        Parameters
        ----------
        pressure : float or ndarray
            Nonnegative pressure in units consistent with the fitted affinity.

        Returns
        -------
        float or ndarray
            Reduced spreading pressure in loading units, preserving input shape.

        Raises
        ------
        ParameterError
            If the parameters are outside the single-phase physical domain.

        Notes
        -----
        Only the unique ``g<4`` branch is evaluated. Near saturation,
        log-vacancy is recovered from the pressure equation even if loading
        rounds to capacity. Zero pressure returns zero spreading pressure.
        Invalid pressures or failed loading inverses propagate NaN with the
        loading inverse's logger warning.
        """
        nm, K = self.params['n_m'], self.params['K']
        g = self._interaction()
        pressure = numpy.asarray(pressure, dtype=float)
        theta = numpy.asarray(self.loading(pressure)) / nm
        log_vacancy = numpy.full_like(theta, numpy.nan)
        low = theta <= 0.5
        log_vacancy[low] = -numpy.log1p(-theta[low])
        high = numpy.isfinite(theta) & ~low
        log_vacancy[high] = numpy.log(K) + numpy.log(pressure[high]) - numpy.log(theta[high]
                                                                                 ) + g * theta[high]
        result = nm * (log_vacancy - g * theta**2 / 2)
        return result.item() if result.ndim == 0 else result

    def initial_guess(self, pressure, loading):
        """
        Return initial guesses for fitting.

        Parameters
        ----------
        pressure : float or ndarray
            Pressure data.
        loading : float or ndarray
            Corresponding loading data.

        Returns
        -------
        dict
            Guesses for capacity, affinity and interaction, adjusted to lie
            inside the parameter bounds.

        Notes
        -----
        The base estimate supplies an order-independent capacity and affinity.
        Starting at ``g=0`` uses the Langmuir limit.
        """
        nm, K = super().initial_guess(pressure, loading)
        return self.initial_guess_bounds({'n_m': nm, 'K': K, 'g': 0.0})

    def fit(
        self,
        pressure,
        loading,
        param_guess,
        optimization_params=None,
        initial_guesses=None,
        residual_mode=None,
        verbose=False,
    ):
        """
        Fit native pressure with capacity above observations and g below four.

        Parameters
        ----------
        pressure : ndarray
            Observed finite pressures.
        loading : ndarray
            Corresponding finite nonnegative loadings.
        param_guess : dict
            Starting guesses for capacity, affinity and interaction.
        optimization_params : dict, optional
            Options passed to the base least-squares optimizer. Use
            ``param_bounds``, not solver ``bounds``, to change parameter bounds.
        initial_guesses : list of dict, optional
            Additional deterministic starting guesses for the base fitting routine.
        residual_mode : {'absolute', 'relative', 'log'}, optional
            Residual definition in native pressure coordinates. Defaults to
            absolute-pressure residuals.
        verbose : bool, optional
            Print information about fitting progress.

        Returns
        -------
        None
            Parameters and fit statistics are published after successful fitting.

        Raises
        ------
        ParameterError
            If observations, bounds or options cannot satisfy the model domain.
        CalculationError
            If the base least-squares optimizer or diagnostic evaluation fails.

        Notes
        -----
        Capacity must exceed every observed loading, and interaction must
        remain strictly below four. Effective bounds are tightened on an
        isolated copy without changing the stored bounds. Failed fits leave
        the original parameters and fit statistics unchanged.
        """
        if 'bounds' in (optimization_params or {}):
            raise ParameterError(
                "Use param_bounds, not optimization_params['bounds'], for FowlerGuggenheim."
            )
        loading = numpy.asarray(loading, dtype=float)
        if loading.size == 0 or numpy.any(~numpy.isfinite(loading) | (loading < 0)):
            raise ParameterError("FowlerGuggenheim fitting requires finite nonnegative loadings.")
        trial = copy(self)
        trial.params = self.params.copy()
        trial.param_bounds = self.param_bounds.copy()
        lower, upper = trial.param_bounds['n_m']
        # Native pressure is singular when an observation reaches capacity.
        trial.param_bounds['n_m'] = (
            max(lower, numpy.nextafter(numpy.max(loading), numpy.inf)), upper
        )
        lower, upper = trial.param_bounds['g']
        trial.param_bounds['g'] = (lower, min(upper, numpy.nextafter(4.0, -numpy.inf)))
        for parameter in ('n_m', 'g'):
            lower, upper = trial.param_bounds[parameter]
            if not lower < upper:
                raise ParameterError(
                    f"FowlerGuggenheim bounds for {parameter} exclude its physical fitting domain."
                )
        IsothermBaseModel.fit(
            trial,
            pressure,
            loading,
            param_guess,
            optimization_params,
            initial_guesses,
            residual_mode,
            verbose,
        )
        self.params.update(trial.params)
        self.fit_info = trial.fit_info
