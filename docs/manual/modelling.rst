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

Many types of theoretical models have been developed which attempt to describe
the phenomenon of adsorption. While none can accurately describe all situations,
different behaviours, interactions and pressure ranges, experimental data can be
often be reliably fitted to a suitable model.

.. caution::

    It is left to the best judgement of the user when to apply a specific model.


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


Alternatively, a list of model names can be passed that will be fitted
sequentially, returning the model with the best RMSE fit. If ``model='guess'``,
pyGAPS will attempt to fit some of the common models.

.. caution::

    This mode should be used carefully, as there's no guarantee that the the
    best fitting model is the one with any physical significance. It it also
    worth noting that, since a lot of models may be evaluated, this option will
    take significantly more resources than simply specifying the model manually.

As a consequence, some models which require a lot of overhead, such as the
virial model, have been excluded from this option.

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

The ``param_guess`` and ``param_bounds`` dictionaries accept partial parameter
overrides. Unspecified guesses are calculated automatically, and unspecified
bounds retain each model's defaults. When selecting among models, an override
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

Default fitting bounds restrict TemkinApprox's interaction parameter to
``[-1, 3]`` (nondecreasing loading), Quadratic equilibrium constants to
nonnegative values, and DA's exponent to ``[1, 6]``. DA starts with an exponent
guess of two.

Singular endpoints are excluded using small numerical margins:

- FHVST ``a1v >= -1 + 1e-6``;
- WVST ``L1v, Lv1 >= 1e-6``;
- Freundlich ``m >= 1e-6`` and all Toth exponents ``t >= 1e-6`` (including
  DSToth and ChemiPhysisorption);
- DR/DA ``e >= 1e-6`` J/mol;
- Virial ``K >= 1e-12`` in the current loading/pressure units.

These margins are numerical safeguards, not physical minimum values, and do
not guarantee good conditioning near a bound. In particular, Virial's margin
is unit-dependent. Explicit ``param_bounds`` overrides remain available; they
can also permit nonphysical or singular regions, so use them with care.
Bounds apply to fitting, not validation of directly supplied model parameters.
BET/GAB and JensenSeaton bounds are unchanged.

Virial fits require at least three measured points below half the maximum
observed loading. The former ``optimization_params={'add_point': True}``
option is deprecated and ignored with a logger warning from Virial: synthetic
observations are no longer added to make sparse data pass this safeguard.
Remove the key from your options and collect additional low-loading
measurements if needed.

Once the a ``ModelIsotherm`` is generated, it can be used as a regular
``PointIsotherm``, as it contains the same common methods. Some slight
differences exist:

- ``ModelIsotherm``s do not contain the ``isotherm.data()`` method, as they
  contain no data. Instead the user can access the ``isotherm.model.params``
  property, to get a dictionary of the calculated model parameters.

- The ``isotherm.loading()`` and ``isotherm.pressure()`` functions will return
  equidistant points over the whole range of the isotherm instead of returning
  actual datapoints.

- Some models calculate pressure as a function of loading, others calculate
  loading as a function of pressure. If the model function cannot be inverted,
  the requested data will have to be computed using numerical methods. Depending
  on the model, the minimisation may or may not converge.

Temperature-dependent models
~~~~~~~~~~~~~~~~~~~~~~~~~~~~

DR, DA and ChemiPhysisorption require an explicit temperature to evaluate or
fit their equations. A ``ModelIsotherm`` supplies its temperature in Kelvin,
regardless of the temperature unit used in its metadata. This applies both
when fitting data and when attaching a model instance, including models read
from older files.

For standalone models, pass ``temperature`` in Kelvin:

.. code:: python

    model = pgm.get_isotherm_model(
        'DR',
        parameters={'n_m': 10, 'e': 2000},
        temperature=77.35,
    )
    restored = pgm.model_from_dict(model.to_dict())

Model dictionaries preserve this temperature outside the fitted parameters.
An uninitialized model can still be constructed, but temperature-dependent
evaluation or guessing raises ``ParameterError`` until a finite positive
temperature is supplied. The previous implicit assumption ``RT=1000`` is no
longer used.

When an attached model has a different temperature, pyGAPS warns and uses the
owning isotherm's temperature. Temperature-dependent instances are shallow-copied
when attached, so changing the context does not alter another isotherm using
the same original instance. Fitted parameter dictionaries remain shared.


Analytical pressure inverses
~~~~~~~~~~~~~~~~~~~~~~~~~~~

For models with an analytical pressure inverse (Henry, Langmuir, DSLangmuir,
BET, GAB, Freundlich, DA, DR, Quadratic and Toth), negative, non-finite or
unattainable loadings return ``NaN`` and emit a pyGAPS logger warning. For array
inputs, only invalid elements become ``NaN``; valid elements are still evaluated
and the input shape is preserved. Scalar inputs return a scalar.

Zero loading returns zero pressure. At a positive finite capacity reached only
as pressure tends to infinity, the inverse returns ``+inf`` without a warning.
DA and DR instead reach their capacity at a relative pressure of one, which
remains their inverse value at capacity. Above capacity, all these inverses
return ``NaN`` with a warning.

Capacity is determined by the model parameters, not the range of fitted data.
For example, a DSLangmuir site with zero affinity contributes no capacity, BET
with ``N=0`` has the finite Langmuir capacity, and Quadratic with ``Kb=0`` has
capacity ``n_m`` rather than ``2*n_m``. If all adsorption contributions vanish,
only zero loading can be inverted. Numerical pressure inverses do not yet
share this contract.


.. _modelling-compare:

Comparing models and data
-------------------------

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
        pressure_points=[1,2,3,4],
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
section


.. _modelling-custom:

Custom models
-------------

Custom models can be implemented. In the ``pygaps/modelling/base_model.py``
folder, there is a model template
(:mod:`~pygaps.modelling.base_model.IsothermBaseModel`) which contains the
functions which should be inherited by a custom model.

The parameters to be specified are the following:

- The model name ``name`` and whether it calculates pressure or loading
  ``calculates``.
- Dictionaries with the model parameters names ``param_names`` and possible
  bounds ``param_bounds``.
- A function that returns an initial guess for the model parameters
  (``initial_guess()``).
- A fitting function that determines the model parameters starting from the
  loading and pressure data (``fit()``). Alternatively, the template fitting
  function can be used directly if suitable.
- Functions that return the loading and pressure calculated from the model
  parameters (``loading(pressure)`` and ``pressure(loading)``). These can be
  calculated analytically or numerically.
- A function which returns the spreading pressure, if the model is to be used
  for IAST calculations (``spreading_pressure(pressure)``).

Once the model is written, it should be added to the list of usable models. This
can be found in the ``pygaps/modelling/__init__.py`` file.

Don't forget to write some tests to make sure that the model works as intended.
You can find the current parametrised tests in
``tests/modelling/test_models_isotherm.py``.
