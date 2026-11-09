.. _modelling-manual:

Isotherm model fitting
======================

.. _modelling-general:

Overview
--------

In adsorption, a model is a physical or empirical relationship between bulk
phase adsorbate pressure and the amount adsorbed on the material, or loading.
Therefore it can be expressed as a function:

.. math::

    n = f(p, ...)

    or

    p = f(n, ...)

Many theoretical models have been developed to describe adsorption. None can
accurately describe every situation, behaviour, interaction or pressure range,
but experimental data can often be fitted reliably to a suitable model.

.. caution::

    It is left to the user's best judgement when to apply a specific model.


.. _modelling-implementation:

Model fitting in pyGAPS
-----------------------

In pyGAPS, the :class:`~pygaps.core.pointisotherm.PointIsotherm` stores
experimental point data, while the
:class:`~pygaps.core.modelisotherm.ModelIsotherm` stores a fitted model and
metadata rather than the input points. A ModelIsotherm represents one branch,
selected when it is initialized.

Currently the models implemented are:

- :mod:`~pygaps.modelling.henry` - Henry
- :mod:`~pygaps.modelling.langmuir` - Langmuir
- :mod:`~pygaps.modelling.dslangmuir` - Double Site Langmuir
- :mod:`~pygaps.modelling.tslangmuir` - Triple Site Langmuir
- :mod:`~pygaps.modelling.bet` - Brunnauer-Emmet-Teller (BET)
- :mod:`~pygaps.modelling.gab` - Guggenheim-Anderson-de Boer (GAB)
- :mod:`~pygaps.modelling.freundlich` - Freundlich
- :mod:`~pygaps.modelling.dr` - Dubinin-Radushkevitch (DR)
- :mod:`~pygaps.modelling.da` - Dubinin-Astakov (DA)
- :mod:`~pygaps.modelling.quadratic` - Quadratic
- :mod:`~pygaps.modelling.temkinapprox` - Temkin Approximation
- :mod:`~pygaps.modelling.toth` - Toth
- :mod:`~pygaps.modelling.jensenseaton` - Jensen-Seaton
- :mod:`~pygaps.modelling.virial` - Virial
- :mod:`~pygaps.modelling.dstoth` - Dual-Site Toth
- :mod:`~pygaps.modelling.chemiphysisorption` - ChemiPhysisorption
- :mod:`~pygaps.modelling.wvst` - Wilson Vacancy Solution Theory (W-VST)
- :mod:`~pygaps.modelling.fhvst` - Flory-Huggins Vacancy Solution Theory
  (FH-VST)
- :mod:`~pygaps.modelling.unilan` - Uniform-energy Langmuir (Unilan)
- :mod:`~pygaps.modelling.sips` - Sips (Langmuir-Freundlich)
- :mod:`~pygaps.modelling.fowlerguggenheim` - Single-phase Fowler-Guggenheim
- :mod:`~pygaps.modelling.dubininserpinsky` - Dubinin-Serpinsky water clusters

For an explanation of each model, visit its respective reference page. Custom
models can also be added to the list if you are willing to write them. See the
procedure :ref:`below <modelling-custom>`.


.. _modelling-examples:

Working with models
-------------------

A :class:`~pygaps.core.modelisotherm.ModelIsotherm` can be created from raw
values, as detailed in the
:ref:`isotherms section <isotherms-manual-create-model>`. However, for most use
case scenarios, the user will want to create a ModelIsotherm starting from a
previously created PointIsotherm class.

To do so, the class includes a specific class method,
:meth:`~pygaps.core.modelisotherm.ModelIsotherm.from_pointisotherm`, which
allows a PointIsotherm to be used. Alternatively, a utility function
``pygaps.modelling.model_iso`` is provided. An example is:

.. code:: python

    model_isotherm = pygaps.ModelIsotherm.from_pointisotherm(
        point_isotherm,
        branch='ads',
        model='Henry',
    )
    # or using the convenience function
    import pygaps.modelling as pgm
    model_isotherm = pgm.model_iso(
        point_isotherm,
        branch='ads',
        model='Henry',
    )


Alternatively, pass a list of model names to fit sequentially. By default,
the model with the lowest loading RMSE is returned. ``model='guess'`` fits a
predefined subset; to include other models, pass their names explicitly.

.. caution::

    This mode should be used carefully, as there's no guarantee that the
    best fitting model is the one with any physical significance. It is also
    worth noting that evaluating multiple models takes more resources than
    specifying one model.

.. code:: python

    import pygaps.modelling as pgm

    # Attempting all basic models
    model_isotherm = pgm.model_iso(
        point_isotherm,
        branch='des',
        model='guess',
    )

    # With a subset of models instead
    model_isotherm = pgm.model_iso(
        point_isotherm,
        branch='des',
        model=['Henry', 'Langmuir', 'BET', 'Virial'],
    )


Once a ``ModelIsotherm`` is generated, it can be used as a regular
``PointIsotherm``, as it contains the same common methods. Some slight
differences exist:

- ``ModelIsotherm``s do not contain the ``isotherm.data()`` method, as they
  contain no data. Instead the user can access the ``isotherm.model.params``
  property, to get a dictionary of the calculated model parameters.

- The ``isotherm.loading()`` and ``isotherm.pressure()`` functions generate
  model points rather than returning experimental datapoints. For
  loading-native models the points are equidistant in pressure; for
  pressure-native models they are equidistant in loading.

- Some models calculate pressure as a function of loading, others calculate
  loading as a function of pressure. If the model function cannot be inverted
  analytically, pyGAPS uses numerical methods to calculate the inverse.

Tweaking fitting options
~~~~~~~~~~~~~~~~~~~~~~~~

Fitting residuals
.................

The optional ``residual_mode`` controls how target responses ``y`` and model
predictions ``f`` are compared:

================  ==============================
Mode              Residual
================  ==============================
``'absolute'``    ``f - y``
``'relative'``    ``(f - y) / y``
``'log'``         ``log(f) - log(y)``
================  ==============================

It is clear that the choice of residuals puts different emphasis on the types
of errors that are considered important. For example, absolute residuals treat
all deviations equally, relative residuals give more weight to errors at low
values, and log residuals emphasize multiplicative differences. Most models
default to absolute residuals.

To then specify the residual mode during fitting:

.. code:: python

    fitted = pgm.model_iso(
        point_isotherm,
        model='Langmuir',
        residual_mode='relative',
    )

These options are accepted by ModelIsotherm constructors, convenience methods
and standalone ``model.fit()``.

Fit error metrics
.................

After fitting, ``model.fit_info`` stores a few key error metrics:

* ``rmse``: absolute, unnormalized prediction RMSE in the model's native
  response units, regardless of ``residual_mode``.
* ``residual_mode``: the residual mode used for fitting, as specified by the user.
* ``rmse_residual_mode``: RMSE of the selected residuals, before any robust
  loss is applied.
* ``n_points``: number of data points used in the fit.
* ``cost``: the final value of the optimizer's cost function, reflecting the fit quality.


The native response is given by ``model.calculates``: loading or pressure.
For absolute residuals, both values are equal. For relative or log residuals,
``rmse_residual_mode`` is dimensionless, while ``rmse`` remains in loading or
pressure units.

Model selection calculates a separate absolute loading RMSE for every candidate
on the same observations. This ranking score is not stored in ``fit_info``;
it is reported during verbose selection.

Bounds
......

The ``param_guess`` and ``param_bounds`` dictionaries accept partial parameter
overrides. Unspecified guesses are calculated automatically, and unspecified
bounds keep each model's defaults. When selecting among models, an override
applies to every candidate with that parameter name. A name not recognized by
any selected candidate raises ``ParameterError``. For example, this supplies
``K`` bounds to both candidates and a starting ``n_m`` only to Langmuir:

.. code:: python

    model_isotherm = pgm.model_iso(
        point_isotherm,
        model=['Henry', 'Langmuir'],
        param_bounds={'K': (0.1, 10)},
        param_guess={'n_m': 5},
    )

Comparing and selecting models
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

When fitting multiple models or using a model list or ``model='guess'``, choose a
``selection_criterion``:

* ``'rmse'`` (default): unweighted absolute loading RMSE on the same selected
  observations for every candidate, independent of the fitting residual mode.
* ``'aicc'``: a loading-based corrected Akaike information criterion; lower
  scores balance loading error against nominal model complexity.
* ``'legacy'``: each candidate's ``rmse_residual_mode``; scores may use
  different coordinates or scales and are not generally comparable.

For a single named model, ``selection_criterion`` has no effect.

.. code:: python

    fitted = pgm.model_iso(
        point_isotherm,
        model=['Langmuir', 'Toth', 'DSLangmuir'],
        selection_criterion='aicc',
        verbose=True,
    )

With ``verbose=True``, selection reports its score basis, candidate scores,
parameter/observation counts and failure/exclusion reasons, and plots the
candidate fits. For AICc it also reports score differences from the winner.

For AICc, let ``N`` be the number of observations, ``RMSE_loading`` the same
absolute loading RMSE used for default ranking, and ``k`` the number of curve
parameters **plus one** for the estimated Gaussian error variance. The score,
omitting a constant shared by all candidates, is:

.. math::

    \mathrm{AICc} = 2N\ln(\mathrm{RMSE}_{loading}) + 2k
                   + \frac{2k(k+1)}{N-k-1}.

Thus AICc combines log-transformed loading RMSE with a complexity penalty.


Temperature-dependent models
~~~~~~~~~~~~~~~~~~~~~~~~~~~~

DR, DA and ChemiPhysisorption require an explicit temperature to evaluate or
fit their equations. A ``ModelIsotherm`` supplies its temperature in Kelvin,
regardless of the temperature unit used in its metadata. For standalone models,
pass ``temperature`` in Kelvin:

.. code:: python

    model = pgm.get_isotherm_model(
        'DR',
        parameters={'n_m': 10, 'e': 2000},
        temperature=77.35,
    )
    restored = pgm.model_from_dict(model.to_dict())


Pressure domains
~~~~~~~~~~~~~~~~

DR, DA and DubininSerpinsky require normalized relative pressure.
For these models,
``ModelIsotherm`` requires ``pressure_mode='relative'``;
convert other pressure modes on the ``PointIsotherm`` before fitting.
Standalone models also assume normalized relative pressure. Model selection
skips these models when the input pressure mode is incompatible.
DubininSerpinsky additionally requires ``c*p < 1``.

BET and GAB physical pressure domain is ``p < 1/N`` (BET) or ``p < 1/K`` (GAB).
``ModelIsotherm.loading_at`` and ``spreading_pressure_at`` check these limits
after converting input pressure coordinates. Invalid pressures, including
negative and non-finite values, return ``NaN`` element-wise with one logger
warning per evaluation.


.. _modelling-compare:

Visualising models and data
---------------------------

``ModelIsotherms`` can easily be plotted using the same function as
``PointIsotherms``. For example, to graphically compare a model and an
experimental isotherm:

.. code:: python

    import pygaps.graphing as pgg
    pgg.plot_iso([model_isotherm, point_isotherm])


One may notice that the loading is calculated at different pressure points from
the ``PointIsotherm``. This is done to keep the plotting function general. If
the user wants the pressure points to be identical one can pass the pressure or
loading points in the plotting function as the ``x_points`` and ``y1_points``,
respectively.

.. code:: python

    pgg.plot_iso(
        [model_isotherm, point_isotherm],
        x_points=point_isotherm.pressure(),
    )


.. _modelling-topoints:

Turning a model to points
-------------------------

Sometimes, a user might want to generate a PointIsotherm based on a model. A
class method
:meth:`~pygaps.core.pointisotherm.PointIsotherm.from_modelisotherm()` is
provided for this purpose. The function method takes as parameters a
ModelIsotherm, and a ``pressure_points`` keyword. This can be used to specify
the array of points where the loading is calculated. If a PointIsotherm is
passed instead, the loading is calculated at each of the points of this
isotherm.

.. code:: python

    # Create a PointIsotherm from the model
    new_point_isotherm = pygaps.PointIsotherm.from_modelisotherm(
        model_isotherm,
        pressure_points=[1, 2, 3, 4],
    )

    # Use a previous PointIsotherm as reference
    new_point_isotherm = pygaps.PointIsotherm.from_modelisotherm(
        model_isotherm,
        pressure_points=point_isotherm,
    )


.. _modelling-manual-examples:

Modelling examples
------------------

Check out the Jupyter notebook in the `examples <../examples/modelling.ipynb>`_
section.


.. _modelling-custom:

Custom models
-------------

Custom models can be implemented by inheriting
:class:`~pygaps.modelling.base_model.IsothermBaseModel` from
``pygaps/modelling/base_model.py``.

The parameters to be specified are the following:

- The model name ``name`` and whether it calculates pressure or loading
  ``calculates``.
- A sequence of model parameter names ``param_names`` and corresponding
  default bounds ``param_default_bounds``.
- A function that returns an initial guess for the model parameters
  (``initial_guess()``).
- A fitting function that determines the model parameters starting from the
  loading and pressure data (``fit()``). Alternatively, the template fitting
  function can be used directly if suitable.
- Functions that return the loading and pressure calculated from the model
  parameters (``loading(pressure)`` and ``pressure(loading)``). These can be
  calculated analytically or numerically.
- A function which returns the spreading pressure, if the model is to be used
  for IAST calculations (``spreading_pressure(pressure)``), and
  ``supports_iast=True`` after assessing its scientific suitability.
- Optional ``guess_priority``: a nonnegative integer selecting and ordering
  the model in the curated automatic-fit subset; ``None`` (default)
  excludes it.

Once written, add the model to the list of usable models in
``pygaps/modelling/__init__.py``.

Don't forget to write some tests to make sure that the model works as intended.
You can find the current parametrised tests in
``tests/modelling/test_models_isotherm.py``.
