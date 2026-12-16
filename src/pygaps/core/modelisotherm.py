"""Class representing a model of and isotherm."""

import typing as t
from copy import copy
from inspect import signature

import numpy
import pandas
from numpy.typing import ArrayLike
from scipy import optimize

from pygaps import logger
from pygaps.core.baseisotherm import BaseIsotherm
from pygaps.modelling import _GUESS_MODELS
from pygaps.modelling import get_isotherm_model
from pygaps.modelling import is_model
from pygaps.modelling import is_model_class
from pygaps.modelling._model_math import _fit_pressure_bounds
from pygaps.modelling._model_math import _model_selection_score
from pygaps.modelling._model_math import _validate_fit_residual
from pygaps.units.converter_mode import c_loading_material
from pygaps.units.converter_mode import c_pressure
from pygaps.utilities.exceptions import CalculationError
from pygaps.utilities.exceptions import ParameterError


class ModelIsotherm(BaseIsotherm):
    """Class to characterize pure-component isotherm data with an analytical model. Data fitting is done during instantiation.

    A `ModelIsotherm` class is instantiated by passing it the
    pure-component adsorption isotherm in the form of a Pandas DataFrame.

    Parameters
    ----------
    pressure : list
        Create an isotherm directly from an array. Values for pressure.
        If the ``isotherm_data`` dataframe is specified, these values are ignored.
    loading : list
        Create an isotherm directly from an array. Values for loading.
        If the ``isotherm_data`` dataframe is specified, these values are ignored.
    isotherm_data : DataFrame
        Pure-component adsorption isotherm data.
    pressure_key : str
        Column of the pandas DataFrame where the pressure is stored.
    loading_key : str
        Column of the pandas DataFrame where the loading is stored.
    model : str or Model class
        The model to be used to describe the isotherm.
    param_guess : dict
        Starting guess for model parameters in the data fitting routine.
        Missing parameters are initialized automatically.
    param_bounds : dict
        Bounds for model parameters in the data fitting routine (applicable to some models).
        Missing parameters retain their default bounds.
    branch : ['ads', 'des'], optional
        The branch on which the model isotherm is based on. It is assumed to be the
        adsorption branch, as it is the most commonly modelled part, although may
        set to desorption as well.
    material : str
        Name of the material on which the isotherm is measured.
    adsorbate : str
        Isotherm adsorbate.
    temperature : float
        Isotherm temperature.

    Other Parameters
    ----------------
    optimization_params : dict
        Dictionary to be passed to the minimization function to use in fitting model to data.
        See `here
        <https://docs.scipy.org/doc/scipy/reference/generated/scipy.optimize.least_squares.html>`__.
    residual_mode : {'absolute', 'relative', 'log'}, optional
        Error definition for fitting. Defaults to absolute.
    pressure_mode : str, optional
        The pressure mode, either 'absolute' pressure or 'relative'
        ('relative%') in the form of p/p0.
    pressure_unit : str, optional
        Unit of pressure, if applicable.
    loading_basis : str, optional
        Whether the adsorbed amount is in terms of either 'volume_gas'
        'volume_liquid', 'molar', 'mass', or a fraction/percent basis.
    loading_unit : str, optional
        Unit in which the loading basis is expressed.
    loading_definition : {'absolute', 'excess', 'net', None}, optional
        Definition of the model's loading. It cannot be changed after construction.
    material_basis : str, optional
        Whether the underlying material is in terms of 'per volume'
        'per molar amount' or 'per mass' of material.
    material_unit : str, optional
        Unit in which the material basis is expressed.

    Notes
    -----
    Models supported are found in :mod:modelling. Here, :math:`L` is the
    adsorbate uptake and :math:`P` is pressure (fugacity technically).

    """

    _reserved_params = BaseIsotherm._reserved_params + [
        'model',
    ]

    ##########################################################
    #   Instantiation and classmethods

    def __init__(
        self,
        pressure: list[float] | ArrayLike | None = None,
        loading: list[float] | ArrayLike | None = None,
        isotherm_data: pandas.DataFrame | None = None,
        pressure_key: str | None = None,
        loading_key: str | None = None,
        branch: str = 'ads',
        model: t.Union[str, list[str], t.Any] = None,
        param_guess: dict = None,
        param_bounds: dict = None,
        optimization_params: dict = None,
        residual_mode: str | None = None,
        verbose: bool = False,
        **other_properties,
    ) -> None:
        """
        Instantiate a ModelIsotherm by fitting a model to the provided data.

        Instantiation is done by passing the data to be fitted, model to be
        used and fitting method as well as the parameters required by parent
        class.
        """
        # Run base class constructor
        super().__init__(**other_properties)

        # Checks
        if model is None:
            raise ParameterError(
                "Specify a model to fit to the pure-component isotherm data. e.g. model=\"Langmuir\""
            )

        if isotherm_data is not None or pressure is not None or loading is not None:
            pressure, loading = self._prepare_fit_data(
                pressure, loading, isotherm_data, pressure_key, loading_key, branch,
            )

        elif is_model_class(model):
            if residual_mode is not None:
                raise ParameterError("Residual options require observations to fit, not an already fitted model.")
            self.model = copy(model) if model.requires_temperature else model
            self.branch = branch

        else:
            raise ParameterError(
                "Pass isotherm data to fit in a pandas.DataFrame as ``isotherm_data``"
                " or directly ``pressure`` and ``loading`` as arrays."
                "Alternatively, pass an isotherm model instance."
            )

        if pressure is not None and loading is not None:
            # Branch the isotherm model is based on.
            self.branch = branch

            # Name of analytical model to fit to pure-component isotherm data
            # adsorption isotherm.
            self.model = get_isotherm_model(
                model,
                pressure_range=(min(pressure), max(pressure)),
                loading_range=(min(loading), max(loading)),
                param_bounds=param_bounds,
            )

        if self.model.requires_relative_pressure and self.pressure_mode != 'relative':
            raise ParameterError(
                f"{self.model.name} requires normalized relative pressure (pressure_mode='relative'); "
                "convert the input isotherm before modelling."
            )

        if self.model.requires_temperature and self.model.temperature is not None:
            if not numpy.isclose(self.model.temperature, self.temperature, rtol=1e-12, atol=1e-10):
                logger.warning(
                    f"{self.model.name} model temperature {self.model.temperature} K differs from "
                    f"the isotherm temperature {self.temperature} K; using the isotherm temperature."
                )
        self.model.__init_parameters__({**other_properties, 'temperature': self.temperature, 'temperature_unit': 'K'})

        if pressure is not None and loading is not None:
            _fit_pressure_bounds(self.model, pressure, notify=False)
            fit_options = {}
            if residual_mode is not None:
                fit_options.update(residual_mode=residual_mode)

            # Dictionary of parameters as a starting point for data fitting.
            if param_guess:
                for param in param_guess.keys():
                    if param not in self.model.param_names:
                        raise ParameterError(
                            f"'{param}' is not a valid parameter in the '{model}' model."
                        )
                if len(param_guess) < len(self.model.param_names):
                    param_guess = {**self.model.initial_guess(pressure, loading), **param_guess}
            else:
                candidates = (
                    [self.model.initial_guess(pressure, loading)]
                    if 'x0' in (optimization_params or {})
                    else self.model.initial_guess_candidates(pressure, loading)
                )
                param_guess = candidates[0]
                if len(candidates) > 1 and 'x0' not in (optimization_params or {}):
                    fit_options['initial_guesses'] = candidates

            # fit model to isotherm data
            self.model.fit(
                pressure,
                loading,
                param_guess,
                optimization_params=optimization_params,
                verbose=verbose,
                **fit_options,
            )

        # Plot fit if verbose
        if verbose and other_properties.pop('plot_fit', True):
            from pygaps.graphing.model_graphs import plot_model_guesses

            plot_model_guesses([self], pressure, loading)

    @classmethod
    def _prepare_fit_data(
        cls,
        pressure: list[float] | ArrayLike | None,
        loading: list[float] | ArrayLike | None,
        isotherm_data: pandas.DataFrame | None,
        pressure_key: str | None,
        loading_key: str | None,
        branch: str,
    ) -> tuple[numpy.ndarray, numpy.ndarray]:
        """Select observations once so fitting and scoring stay aligned."""
        if isotherm_data is not None:
            if pressure_key is None or loading_key is None:
                raise ParameterError(
                    "Pass loading_key and pressure_key, the names of the loading and pressure columns in the DataFrame, to the constructor."
                )

            data = isotherm_data.copy()

            # If branch column is already set
            if 'branch' not in isotherm_data.columns:
                data['branch'] = cls._splitdata(data, pressure_key)

            if branch == 'ads':
                selected = data['branch'] == 0
            elif branch == 'des':
                selected = data['branch'] == 1
            else:
                raise ParameterError("ModelIsotherm branch must be singular: 'ads' or 'des'.")

            data = data.loc[selected]

            if data.empty:
                raise ParameterError("The required isotherm branch does not contain any points.")

            # Get just the pressure and loading columns
            pressure = numpy.asarray(data[pressure_key].values, dtype=float)
            loading = numpy.asarray(data[loading_key].values, dtype=float)

        else:
            if pressure is None or loading is None:
                raise ParameterError(
                    "If you've chosen to pass loading and pressure directly as arrays, make sure both are specified!"
                )
            if len(pressure) != len(loading):
                raise ParameterError("Pressure and loading arrays are not equal!")

        pressure = numpy.asarray(pressure, dtype=float)
        loading = numpy.asarray(loading, dtype=float)
        _validate_fit_residual(pressure, 'absolute')
        _validate_fit_residual(loading, 'absolute')
        if pressure.shape != loading.shape:
            raise ParameterError("Pressure and loading arrays are not equal!")

        return pressure, loading

    @classmethod
    def from_isotherm(
        cls,
        isotherm: BaseIsotherm,
        pressure: list[float] | ArrayLike | None = None,
        loading: list[float] | ArrayLike | None = None,
        isotherm_data: pandas.DataFrame | None = None,
        pressure_key: str | None = None,
        loading_key: str | None = None,
        branch: str = 'ads',
        model: t.Union[str, list[str], t.Any] = None,
        param_guess: dict = None,
        param_bounds: dict = None,
        optimization_params: dict = None,
        residual_mode: str | None = None,
        verbose: bool = False,
    ) -> "ModelIsotherm":
        """Construct a ModelIsotherm using a parent isotherm as the template for all the parameters.

        Parameters
        ----------
        isotherm : BaseIsotherm
            An instance of the BaseIsotherm parent class.
        pressure : list
            Create an isotherm directly from an array. Values for pressure.
            If the ``isotherm_data`` dataframe is specified, these values are ignored.
        loading : list
            Create an isotherm directly from an array. Values for loading.
            If the ``isotherm_data`` dataframe is specified, these values are ignored.
        isotherm_data : DataFrame
            Pure-component adsorption isotherm data.
        pressure_key : str
            Column of the pandas DataFrame where the pressure is stored.
        loading_key : str
            Column of the pandas DataFrame where the loading is stored.
        branch : ['ads', 'des'], optional
            The branch on which the model isotherm is based on. It is assumed to be the
            adsorption branch, as it is the most commonly modelled.
        model : str
            The model to be used to describe the isotherm.
        param_guess : dict
            Starting guess for model parameters in the data fitting routine.
        param_bounds : dict
            Bounds for model parameters in the data fitting routine.
        optimization_params : dict
            Dictionary to be passed to the minimization function to use in fitting model to data.
            See `here
            <https://docs.scipy.org/doc/scipy/reference/optimize.html#module-scipy.optimize>`__.
            Defaults to "Nelder-Mead".
        residual_mode : {'absolute', 'relative', 'log'}, optional
            Native-response residual definition; preserves model defaults if omitted.
        verbose : bool
            Prints out extra information about steps taken.
        """
        # get isotherm parameters as a dictionary
        iso_params = isotherm.to_dict()
        # insert or update values
        iso_params['pressure'] = pressure
        iso_params['loading'] = loading
        iso_params['isotherm_data'] = isotherm_data
        iso_params['pressure_key'] = pressure_key
        iso_params['loading_key'] = loading_key
        iso_params['model'] = model
        iso_params['param_guess'] = param_guess
        iso_params['param_bounds'] = param_bounds
        iso_params['optimization_params'] = optimization_params
        iso_params['residual_mode'] = residual_mode
        iso_params['branch'] = branch
        iso_params['verbose'] = verbose

        return cls(**iso_params)

    @classmethod
    def from_pointisotherm(
        cls,
        isotherm,
        branch: str = 'ads',
        model: t.Union[str, list[str], t.Any] = None,
        param_guess: dict = None,
        param_bounds: dict = None,
        optimization_params: dict = None,
        residual_mode: str | None = None,
        selection_criterion: str = 'rmse',
        verbose: bool = False,
    ) -> "ModelIsotherm":
        """Construct a ModelIsotherm using data from a PointIsotherm and all its parameters.

        Parameters
        ----------
        isotherm : PointIsotherm
            An instance of the PointIsotherm parent class to model.
        branch : [None, 'ads', 'des'], optional
            Branch of isotherm to model. Defaults to adsorption branch.
        model : str, list, 'guess'
            The model to be used to describe the isotherm. Give a single model
            name (`"Langmuir"`) to fit it. Give a list of many model names to
            try them all and return the best fit (`[`Henry`, `Langmuir`]`).
            Specify `"guess"` to try all available models.
        param_guess : dict, optional
            Starting guess for model parameters in the data fitting routine.
            Partial guesses override automatic values. For model selection,
            each override applies to candidates with that parameter.
        param_bounds : dict
            Bounds for model parameters in the data fitting routine.
            Partial bounds override model defaults. For model selection,
            each override applies to candidates with that parameter.
        optimization_params : dict, optional
            Dictionary to be passed to the minimization function to use in fitting model to data.
            See `here
            <https://docs.scipy.org/doc/scipy/reference/optimize.html#module-scipy.optimize>`__.
        residual_mode : {'absolute', 'relative', 'log'}, optional
            Native-response residual definition; preserves model defaults if omitted.
        selection_criterion : {'rmse', 'aicc', 'legacy'}, optional
            Rank multiple models by common loading RMSE (default), loading-based
            AICc, or their fit residual-mode RMSE. Does not change single-model fitting.
        verbose : bool
            Prints out extra information about steps taken.
        """
        if not model:
            raise ParameterError("Provide a model name (or a list of them) to fit.")
        # get isotherm parameters as a dictionary
        iso_params = isotherm.to_dict()
        iso_params['isotherm_data'] = isotherm.data(branch=branch)
        iso_params['pressure_key'] = isotherm.pressure_key
        iso_params['loading_key'] = isotherm.loading_key

        if isinstance(model, str):
            if model != 'guess':
                return cls(
                    branch=branch,
                    model=model,
                    param_guess=param_guess,
                    param_bounds=param_bounds,
                    optimization_params=optimization_params,
                    residual_mode=residual_mode,
                    verbose=verbose,
                    **iso_params,
                )

        return ModelIsotherm.guess(
            branch=branch,
            models=model,
            param_guess=param_guess,
            param_bounds=param_bounds,
            optimization_params=optimization_params,
            residual_mode=residual_mode,
            selection_criterion=selection_criterion,
            verbose=verbose,
            **iso_params,
        )

    @classmethod
    def guess(
        cls,
        pressure: list[float] | ArrayLike | None = None,
        loading: list[float] | ArrayLike | None = None,
        isotherm_data: pandas.DataFrame | None = None,
        pressure_key: str | None = None,
        loading_key: str | None = None,
        branch: str = 'ads',
        models: t.Union[str, list[str]] = 'guess',
        optimization_params: dict = None,
        param_bounds: dict = None,
        param_guess: dict = None,
        residual_mode: str | None = None,
        selection_criterion: str = 'rmse',
        verbose: bool = False,
        **other_properties,
    ) -> "ModelIsotherm":
        """Fit candidate models and return the one with the lowest selection score.

        May take a long time depending on the number of datapoints.
        By default every candidate is scored on the same loading observations.

        Parameters
        ----------
        pressure : list
            Create an isotherm directly from an array. Values for pressure.
            If the ``isotherm_data`` dataframe is specified, these values are ignored.
        loading : list
            Create an isotherm directly from an array. Values for loading.
            If the ``isotherm_data`` dataframe is specified, these values are ignored.
        isotherm_data : DataFrame
            Pure-component adsorption isotherm data.
        pressure_key : str
            Column of the pandas DataFrame where the pressure is stored.
        loading_key : str
            Column of the pandas DataFrame where the loading is stored.
        models : 'guess', list of model names
            Attempt to guess which model best fits the isotherm data
            from the model name list supplied. If set to 'guess'
            A calculation of all models available will be performed,
            therefore it will take a longer time.

        optimization_params : dict
            Dictionary to be passed to the minimization function to use in fitting model to data.
            See `here
            <https://docs.scipy.org/doc/scipy/reference/optimize.html#module-scipy.optimize>`__.
        branch : ['ads', 'des'], optional
            The branch on which the model isotherm is based on. It is assumed to be the
            adsorption branch, as it is the most commonly modelled part, although may
            set to desorption as well.
        param_guess : dict, optional
            Parameter-name overrides for automatic initial guesses. Each entry
            applies to candidates with that parameter; unknown names are rejected.
        param_bounds : dict, optional
            Parameter-name overrides for model-default bounds. Each entry applies
            to candidates with that parameter; unknown names are rejected.
        residual_mode : {'absolute', 'relative', 'log'}, optional
            Residual definition in each candidate's native response.
        selection_criterion : {'rmse', 'aicc', 'legacy'}, optional
            Common loading RMSE, loading-based AICc with estimated variance, or
            each candidate's fit residual-mode RMSE. AICc assumes independent Gaussian loading
            errors and is approximate for fits optimized on a different objective.
        verbose : bool, optional
            Prints out extra information about steps taken.
        other_properties:
            Any other parameters of the isotherm which should be stored internally.
        """
        if selection_criterion not in ('rmse', 'aicc', 'legacy'):
            raise ParameterError("selection_criterion must be 'rmse', 'aicc' or 'legacy'.")

        # Prepare one branch once; fitting and scoring must use exactly the same rows.
        pressure, loading = cls._prepare_fit_data(
            pressure, loading, isotherm_data, pressure_key, loading_key, branch,
        )
        attempts = []
        failures = []
        if models == 'guess':
            guess_models = _GUESS_MODELS
        else:
            try:
                guess_models = [m for m in models if is_model(m)]
            except TypeError as ex:
                raise ParameterError(
                    "Could not figure out the list of models. Is it a list?"
                ) from ex
            if len(guess_models) != len(models):
                raise ParameterError(
                    f'Not all models correspond to internal models. Possible models are f{models}'
                )

        model_parameters = {
            model: get_isotherm_model(model).param_names for model in guess_models
        }
        optimizer_options = set(signature(optimize.least_squares).parameters)
        if guess_models and all(get_isotherm_model(model).name == 'Virial' for model in guess_models):
            optimizer_options.add('add_point')  # Retain Virial's deprecated compatibility option.
        unsupported_options = set(optimization_params or {}) - optimizer_options
        if unsupported_options:
            raise ParameterError(f"Unknown optimizer options: {', '.join(sorted(unsupported_options))}.")

        # Reject global residual mistakes before isolating candidate failures.
        for model in guess_models:
            candidate = get_isotherm_model(model)
            mode = ('log' if candidate.name == 'Virial' else 'absolute') if residual_mode is None else residual_mode
            if candidate.name == 'Virial' and residual_mode is None:
                mode = 'absolute'  # The legacy Virial fit filters nonpositive points.
            response = loading if candidate.calculates == 'loading' else pressure
            _validate_fit_residual(response, mode)

        known_parameters = {param for params in model_parameters.values() for param in params}
        for overrides in (param_guess, param_bounds):
            if overrides:
                for param in overrides:
                    if param not in known_parameters:
                        raise ParameterError(f"'{param}' is not a valid parameter in the selected models.")

        for model in guess_models:
            candidate = get_isotherm_model(model)
            if candidate.requires_relative_pressure and other_properties.get('pressure_mode', 'absolute') != 'relative':
                reason = "Normalized relative pressure is required."
                failures.append(f"{candidate.name}: skipped: {reason}")
                logger.info(f"Skipping {model}: {reason}")
                continue
            params = model_parameters[model]
            model_guess = {key: value for key, value in (param_guess or {}).items() if key in params}
            model_bounds = {key: value for key, value in (param_bounds or {}).items() if key in params}
            try:
                isotherm = cls(
                    pressure=pressure,
                    loading=loading,
                    model=model,
                    param_guess=model_guess,
                    param_bounds=model_bounds,
                    optimization_params=optimization_params,
                    residual_mode=residual_mode,
                    branch=branch,
                    verbose=verbose,
                    plot_fit=False,  # we don't want to plot at this stage
                    **other_properties,
                )

            except (CalculationError, ParameterError) as err:
                failures.append(f"{candidate.name}: failed: {err}")
                logger.warning(f"Modelling using {model} failed: {err}")
                continue

            try:
                score = _model_selection_score(isotherm.model, pressure, loading, selection_criterion)
            except (CalculationError, NotImplementedError) as err:
                failures.append(f"{candidate.name}: unscorable: {err}")
                logger.warning(f"Cannot score {model}: {err}")
                continue

            if selection_criterion == 'aicc':
                # This evaluates existing fits; it does not refit them under a new likelihood.
                info = isotherm.model.fit_info
                approximate = (
                    isotherm.model.calculates != 'loading'
                    or info['residual_mode'] != 'absolute'
                    or (optimization_params or {}).get('loss', 'linear') != 'linear'
                )
                if approximate:
                    logger.warning(
                        f"{model} loading-based AICc is approximate: the fitting objective "
                        "does not match unweighted Gaussian loading errors."
                    )

            attempts.append((isotherm, score))

        if not attempts:
            reasons = "\n".join(failures)
            raise CalculationError(f"No model could be reliably fit and scored on the isotherm.\n{reasons}")

        best_fit, best_score = min(attempts, key=lambda attempt: attempt[1])

        # Report ambiguity without retaining selection state on the fitted model.
        near_ties = []
        if selection_criterion == 'aicc':
            for isotherm, score in attempts:
                if isotherm is not best_fit and score - best_score < 2:
                    near_ties.append(isotherm.model.name)
            if near_ties:
                logger.warning(f"AICc near-ties (delta < 2) with {best_fit.model.name}: {', '.join(near_ties)}.")

        if verbose:
            from pygaps.graphing.model_graphs import plot_model_guesses

            score_basis = 'fit-residual' if selection_criterion == 'legacy' else 'loading'
            logger.info(f"Model selection ({selection_criterion}, score-basis={score_basis}):")
            for isotherm, score in attempts:
                delta = f", delta={score - best_score:.5g}" if selection_criterion == 'aicc' else ''
                logger.info(
                    f"  {isotherm.model.name}: score={score:.8g}, "
                    f"parameters={len(isotherm.model.param_names)}, observations={len(loading)}{delta}"
                )
            for failure in failures:
                logger.info(f"  {failure}")

            plot_model_guesses([attempt[0] for attempt in attempts], pressure, loading)
            logger.info(
                f"Best model fit is {best_fit.model.name} "
                f"({selection_criterion} score: {best_score:.5g})."
            )

        return best_fit

    ###########################################################
    #   Info functions

    def __str__(self) -> str:
        """Print a short summary of all the isotherm parameters."""
        return super().__str__() + self.model.__str__()

    def print_info(self, **plot_iso_args):
        """
        Print a short summary of the isotherm parameters and a graph.

        Parameters
        ----------
        show : bool, optional
            Specifies if the graph is shown automatically or not.

        Other Parameters
        ----------------
        plot_iso_args : dict
            options to be passed to pygaps.plot_iso()

        Returns
        -------
        axes : matplotlib.axes.Axes or numpy.ndarray of them

        """
        print(self)
        return self.plot(**plot_iso_args)

    def plot(self, **plot_iso_args):
        """
        Plot the isotherm using pygaps.plot_iso().

        Parameters
        ----------
        show : bool, optional
            Specifies if the graph is shown automatically or not.

        Other Parameters
        ----------------
        plot_iso_args : dict
            options to be passed to pygaps.plot_iso()

        Returns
        -------
        axes : matplotlib.axes.Axes or numpy.ndarray of them

        """
        plot_dict = {
            "material_basis": self.material_basis,
            "material_unit": self.material_unit,
            "loading_basis": self.loading_basis,
            "loading_unit": self.loading_unit,
            "pressure_unit": self.pressure_unit,
            "pressure_mode": self.pressure_mode,
        }
        plot_dict.update(plot_iso_args)

        from pygaps.graphing.isotherm_graphs import plot_iso

        return plot_iso(self, **plot_dict)

    ##########################################################
    #   Getters/Setters

    @BaseIsotherm.loading_definition.setter
    def loading_definition(self, value: str | None):
        """Set the model loading definition only during construction."""
        self._validate_loading_definition(value)
        if hasattr(self, '_loading_definition') and value != self._loading_definition:
            raise ParameterError('The loading_definition of a ModelIsotherm cannot be changed.')
        self._loading_definition = value

    @staticmethod
    def _validate_loading_definition_override(metadata: dict, overrides: dict):
        """Prevent reinterpreting a serialized model through parser overrides."""
        if 'loading_definition' in overrides and overrides['loading_definition'] != metadata.get('loading_definition'):
            raise ParameterError('The loading_definition of a serialized ModelIsotherm cannot be changed.')

    ##########################################################
    #   Methods

    def has_branch(self, branch: str) -> bool:
        """
        Check if the isotherm has an specific branch.

        Parameters
        ----------
        branch : {None, 'ads', 'des'}
            The branch of the data to check for.

        Returns
        -------
        bool
            Whether the data exists or not.

        """
        return self.branch == branch

    def pressure(
        self,
        points: int = 60,
        branch: str = None,
        pressure_unit: str = None,
        pressure_mode: str = None,
        limits: tuple[float, float] = None,
        indexed: bool = False,
    ):
        """
        Return a numpy.linspace generated array of equidistant points within the model pressure range.

        The array has a fixed number of equidistant points within the
        pressure range the model was created.

        Parameters
        ----------
        points : int
            The number of points to get.
        branch : {None, 'ads', 'des'}
            The branch of the pressure to return. If ``None``, returns the branch
            the isotherm is modelled on.
        pressure_unit : str, optional
            Unit in which the pressure should be returned. If None
            it defaults to which pressure unit the isotherm is currently in.
        pressure_mode : {None, 'absolute', 'relative', 'relative%'}
            The mode in which to return the pressure, if possible. If ``None``,
            returns mode the isotherm is currently in.
        limits : [float, float], optional
            Inclusive minimum and maximum pressure limits.
            Put None or -+np.inf for no limit.
        indexed : bool, optional
            If this is specified to true, then the function returns an indexed
            pandas.Series with the columns requested instead of an array.

        Returns
        -------
        numpy.array or pandas.Series
            Pressure points in the model pressure range.

        """
        if branch and branch not in [self.branch, 'all']:
            raise ParameterError(
                f"ModelIsotherm is based on an '{self.branch}' branch (while parameter supplied was '{branch}')."
            )
        # TODO: to calculate limits like this, better to put the limits directly to evaluate
        # Generate pressure points
        if self.model.calculates == 'loading':
            ret = numpy.linspace(
                self.model.pressure_range[0],
                self.model.pressure_range[1],
                points,
            )

            # Convert if needed
            if pressure_mode or pressure_unit:
                if not pressure_mode:
                    pressure_mode = self.pressure_mode
                if not pressure_unit:
                    pressure_unit = self.pressure_unit

                ret = c_pressure(
                    ret,
                    mode_from=self.pressure_mode,
                    mode_to=pressure_mode,
                    unit_from=self.pressure_unit,
                    unit_to=pressure_unit,
                    adsorbate=self.adsorbate,
                    temp=self.temperature,
                )
        elif self.model.calculates == 'pressure':
            ret = self.pressure_at(
                self.loading(points),
                pressure_mode=pressure_mode,
                pressure_unit=pressure_unit,
            )

        # Select required points
        if limits is not None:
            ret = ret[((-numpy.inf if limits[0] is None else limits[0]) <= ret)
                      & (ret <= (numpy.inf if limits[1] is None else limits[1]))]

        if indexed:
            return pandas.Series(ret)
        return ret

    def loading(
        self,
        points: int = 60,
        branch: str = None,
        loading_unit: str = None,
        loading_basis: str = None,
        material_unit: str = None,
        material_basis: str = None,
        limits: tuple[float, float] = None,
        indexed: bool = False,
    ):
        """Return the loading calculated at equidistant pressure points within the pressure range the model was created.

        Parameters
        ----------
        points : int
            The number of points to get.
        branch : {None, 'ads', 'des'}
            The branch of the loading to return. If ``None``, returns entire
            dataset.
        loading_unit : str, optional
            Unit in which the loading should be returned. If None
            it defaults to which loading unit the isotherm is currently in.
        loading_basis : {None, 'mass', 'volume_gas', 'volume_liquid'}
            The basis on which to return the loading, if possible. If ``None``,
            returns on the basis the isotherm is currently in.
        material_unit : str, optional
            Unit in which the material should be returned. If None
            it defaults to which loading unit the isotherm is currently in.
        material_basis : {None, 'mass', 'volume'}
            The basis on which to return the material, if possible. If ``None``,
            returns on the basis the isotherm is currently in.
        limits : [float, float], optional
            Inclusive minimum and maximum loading limits.
            Put None or -+np.inf for no limit.
        indexed : bool, optional
            If this is specified to true, then the function returns an indexed
            pandas.Series with the columns requested instead of an array.

        Returns
        -------
        numpy.array or pandas.Series
            Loading calculated at points the model pressure range.

        """
        if branch and branch != self.branch:
            raise ParameterError(
                f"ModelIsotherm is based on an '{self.branch}' branch (while parameter supplied was '{branch}')."
            )

        if self.model.calculates == 'pressure':
            ret = numpy.linspace(
                self.model.loading_range[0],
                self.model.loading_range[1],
                points,
            )

            target_loading_basis = loading_basis if loading_basis is not None else self.loading_basis
            target_loading_unit = loading_unit if loading_unit is not None else self.loading_unit
            target_material_basis = material_basis if material_basis is not None else self.material_basis
            target_material_unit = material_unit if material_unit is not None else self.material_unit

            ret = c_loading_material(
                ret,
                loading_basis_from=self.loading_basis,
                loading_unit_from=self.loading_unit,
                material_basis_from=self.material_basis,
                material_unit_from=self.material_unit,
                loading_basis_to=target_loading_basis,
                loading_unit_to=target_loading_unit,
                material_basis_to=target_material_basis,
                material_unit_to=target_material_unit,
                adsorbate=self.adsorbate,
                temp=self.temperature,
                material=self.material,
            )
        else:
            ret = self.loading_at(
                self.pressure(points),
                loading_unit=loading_unit,
                loading_basis=loading_basis,
                material_unit=material_unit,
                material_basis=material_basis,
            )

        # Select required points
        if limits is not None:
            ret = ret[((-numpy.inf if limits[0] is None else limits[0]) <= ret)
                      & (ret <= (numpy.inf if limits[1] is None else limits[1]))]

        if indexed:
            return pandas.Series(ret)
        return ret

    @property
    def other_keys(self):
        """Return column names of any supplementary data points."""
        return []

    ##########################################################
    #   Functions that calculate values of the isotherm data

    def pressure_at(
        self,
        loading: t.Union[float, list[float]],
        branch: str = None,
        pressure_unit: str = None,
        pressure_mode: str = None,
        loading_unit: str = None,
        loading_basis: str = None,
        material_unit: str = None,
        material_basis: str = None,
    ):
        """
        Compute pressure at loading L, given stored model parameters.

        Depending on the model, may be calculated directly or through
        a numerical minimisation.

        Parameters
        ----------
        loading : float or array
            Loading at which to compute pressure.
        branch : {None, 'ads', 'des'}
            The branch the calculation is based on.

        pressure_unit : str
            Unit the pressure is returned in. If ``None``, it defaults to
            internal isotherm units.
        pressure_mode : str
            The mode the pressure is returned in. If ``None``, it defaults to
            internal isotherm mode.

        loading_unit : str
            Unit the loading is specified in. If ``None``, it defaults to
            internal isotherm units.
        loading_basis : {None, 'mass', 'volume_gas', 'volume_liquid'}
            The basis the loading is specified in. If ``None``,
            assumes the basis the isotherm is currently in.
        material_unit : str, optional
            Unit in which the material is passed in. If None
            it defaults to which loading unit the isotherm is currently in
        material_basis : str
            The basis the loading is passed in. If ``None``, it defaults to
            internal isotherm basis.

        Returns
        -------
        float or array
            Predicted pressure at loading L using fitted model
            parameters.

        """
        if branch and branch != self.branch:
            raise ParameterError(
                f"ModelIsotherm is based on an '{self.branch}' branch (while parameter supplied was '{branch}')."
            )

        # Convert to numpy array just in case
        loading = numpy.asarray(loading)

        loading = self._convert_loading_input(
            loading, loading_unit, loading_basis, material_unit, material_basis,
        )

        # Calculate pressure using internal model
        pressure = self.model.pressure(loading)

        # Ensure pressure is in correct units and mode requested
        if pressure_mode or pressure_unit:
            if not pressure_mode:
                pressure_mode = self.pressure_mode
            if not pressure_unit:
                pressure_unit = self.pressure_unit

            pressure = c_pressure(
                pressure,
                mode_from=self.pressure_mode,
                mode_to=pressure_mode,
                unit_from=self.pressure_unit,
                unit_to=pressure_unit,
                adsorbate=self.adsorbate,
                temp=self.temperature,
            )

        return pressure

    def loading_at(
        self,
        pressure: t.Union[float, list[float]],
        branch: str = None,
        pressure_unit: str = None,
        pressure_mode: str = None,
        loading_unit: str = None,
        loading_basis: str = None,
        material_unit: str = None,
        material_basis: str = None,
    ):
        """
        Compute loading at pressure P, given stored model parameters.

        Depending on the model, may be calculated directly or through
        a numerical minimisation.

        Parameters
        ----------
        pressure : float or array
            Pressure at which to compute loading.
        branch : {None, 'ads', 'des'}
            The branch the calculation is based on.

        pressure_unit : str
            Unit the pressure is specified in. If ``None``, it defaults to
            internal isotherm units.
        pressure_mode : str
            The mode the pressure is passed in. If ``None``, it defaults to
            internal isotherm mode.

        loading_unit : str, optional
            Unit in which the loading should be returned. If None
            it defaults to which loading unit the isotherm is currently in.
        loading_basis : {None, 'mass',  'volume_gas', 'volume_liquid'}
            The basis on which to return the loading, if possible. If ``None``,
            returns on the basis the isotherm is currently in.
        material_unit : str, optional
            Unit in which the material should be returned. If None
            it defaults to which loading unit the isotherm is currently in.
        material_basis : {None, 'mass', 'volume'}
            The basis on which to return the material, if possible. If ``None``,
            returns on the basis the isotherm is currently in.

        Returns
        -------
        float or array
            Predicted loading at pressure P using fitted model
            parameters.

        """
        if branch and branch != self.branch:
            raise ParameterError(
                f"ModelIsotherm is based on an '{self.branch}' branch (while parameter supplied was '{branch}')."
            )

        # Convert to numpy array just in case
        pressure = numpy.asarray(pressure)

        pressure = self._convert_pressure_input(pressure, pressure_unit, pressure_mode)

        # Calculate loading using internal model
        loading = self._evaluate_model_pressure(pressure, self.model.loading)

        target_loading_basis = loading_basis if loading_basis is not None else self.loading_basis
        target_loading_unit = loading_unit if loading_unit is not None else self.loading_unit
        target_material_basis = material_basis if material_basis is not None else self.material_basis
        target_material_unit = material_unit if material_unit is not None else self.material_unit

        loading = c_loading_material(
            loading,
            loading_basis_from=self.loading_basis,
            loading_unit_from=self.loading_unit,
            material_basis_from=self.material_basis,
            material_unit_from=self.material_unit,
            loading_basis_to=target_loading_basis,
            loading_unit_to=target_loading_unit,
            material_basis_to=target_material_basis,
            material_unit_to=target_material_unit,
            adsorbate=self.adsorbate,
            temp=self.temperature,
            material=self.material,
        )

        return loading

    def spreading_pressure_at(
        self,
        pressure: t.Union[float, list[float]],
        branch: str = None,
        pressure_unit: str = None,
        pressure_mode: str = None,
    ):
        r"""
        Calculate reduced spreading pressure at a bulk gas pressure P.

        The reduced spreading pressure is an integral involving the isotherm
        :math:`L(P)`:

        .. math::

            \Pi(p) = \int_0^p \frac{L(\hat{p})}{ \hat{p}} d\hat{p},

        which is computed analytically or numerically, depending on the
        model used.

        Parameters
        ----------
        pressure : float
            Pressure (in corresponding units as data in instantiation)
        branch : {'ads', 'des'}
            The branch of the use for calculation. Defaults to adsorption.
        pressure_unit : str
            Unit the pressure is returned in. If ``None``, it defaults to
            internal isotherm units.
        pressure_mode : str
            The mode the pressure is returned in. If ``None``, it defaults to
            internal isotherm mode.

        Returns
        -------
        float
            Spreading pressure, :math:`\Pi`.

        """
        if branch and branch != self.branch:
            raise ParameterError(
                f"ModelIsotherm is based on an '{self.branch}' branch (while parameter supplied was '{branch}')."
            )

        # Convert to numpy array just in case
        pressure = numpy.asarray(pressure)

        pressure = self._convert_pressure_input(pressure, pressure_unit, pressure_mode)

        # calculate based on model
        return self._evaluate_model_pressure(pressure, self.model.spreading_pressure)

    def toth_correction_at(
        self,
        pressure: t.Union[float, list[float]],
    ):
        """
        Calculate the Toth correction factor at a given pressure.

        Parameters
        ----------
        pressure : float
            The pressure at which to calculate the Toth correction factor.

        Returns
        -------
        float
            The Toth correction factor at the given pressure.

        """
        return self.model.toth_correction(pressure)

    def _evaluate_model_pressure(self, pressure, calculate):
        """Evaluate a model equation within its declared pressure domain.

        Parameters
        ----------
        pressure : ndarray
            Pressures already converted to the model's native coordinates.
        calculate : callable
            Model loading or spreading-pressure equation.

        Returns
        -------
        float or ndarray
            Results preserving input shape. Invalid pressures become NaN with
            one logger warning. Models without a declared domain are unchanged.
        """
        model = self.model
        parameter = model.singularity_pressure_parameter
        if not model.requires_relative_pressure and parameter is None:
            return calculate(pressure)
        pressure = numpy.asarray(pressure, dtype=float)
        valid = numpy.isfinite(pressure) & (pressure >= 0)
        if model.requires_relative_pressure:
            valid &= pressure <= 1.0
        if parameter is not None:
            coefficient = model.params[parameter]
            if coefficient > 0:
                with numpy.errstate(over='ignore'):
                    valid &= coefficient * pressure < 1.0
        if numpy.all(valid):
            return calculate(pressure)
        result = numpy.full(pressure.shape, numpy.nan)
        if numpy.any(valid):
            result[valid] = calculate(pressure[valid])
        logger.warning(f"{model.name} pressure is outside its physical domain; returning NaN for invalid elements.")
        return result.item() if result.ndim == 0 else result
