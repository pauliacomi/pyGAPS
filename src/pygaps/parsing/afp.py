"""Adapt between pyGAPS isotherms and adsorption-file-parser dictionaries."""

import json
import math
from numbers import Real
from typing import cast

import pandas
from adsorption_file_parser import ParsingError as AFPParsingError
from adsorption_file_parser.aif import AIF_VERSION
from adsorption_file_parser.aif._schema import _SCHEMA_REGISTRY
from adsorption_file_parser.aif._schema import normalize_version
from adsorption_file_parser.aif._write import _safe_aif_tag
from adsorption_file_parser.utils.unit_parsing import parse_loading_string
from adsorption_file_parser.utils.unit_parsing import parse_pressure_string
from adsorption_file_parser.utils.unit_parsing import parse_temperature_string
from adsorption_file_parser.utils.unit_parsing import temperature_scale
from adsorption_file_parser.utils.unit_parsing import time_scale

from pygaps import logger
from pygaps.core.adsorbate import Adsorbate
from pygaps.core.baseisotherm import BaseIsotherm
from pygaps.core.modelisotherm import ModelIsotherm
from pygaps.core.pointisotherm import PointIsotherm
from pygaps.modelling import model_from_dict
from pygaps.units.converter_mode import _LOADING_MODE
from pygaps.units.converter_mode import _MATERIAL_MODE
from pygaps.units.converter_mode import c_pressure
from pygaps.units.converter_mode import c_temperature
from pygaps.units.converter_unit import _MASS_UNITS
from pygaps.units.converter_unit import _MOLAR_UNITS
from pygaps.units.converter_unit import _PRESSURE_UNITS
from pygaps.units.converter_unit import _VOLUME_UNITS
from pygaps.units.converter_unit import c_unit
from pygaps.utilities.exceptions import ParameterError
from pygaps.utilities.exceptions import ParsingError
from pygaps.utilities.exceptions import pgError
from pygaps.utilities.pandas_utilities import try_numeric
from pygaps.utilities.python_utilities import normalize_numpy_scalars

# AIF versions

_AIF_VERSION_LATEST = AIF_VERSION
_AIF_METADATA_WRITE = _SCHEMA_REGISTRY[normalize_version(AIF_VERSION)]['metadata_write']
# AIF 1.0 declares _adsorptive_EOS, which AFP 1.0.4 does not yet list.
_AIF_METADATA_NAMES = frozenset(
    name.lower() for name in (*_AIF_METADATA_WRITE, *_AIF_METADATA_WRITE.values())
) | {'adsorptive_eos', '_adsorptive_eos'}

# Provenance marker written to `_audit_creation_method` for every file pyGAPS
# writes, and the value `isotherm_from_aif` checks for to recognize a
# pyGAPS-authored round-trip.
_PYGAPS_CREATION_METHOD = "pyGAPS export"

# The parser writes any metadata key it does not know as `_<key>`, JSON-encoding
# non-string values; this prefix is what the reader strips back off.
_PARSER_NAMESPACE = '_'

# Flattened pyGAPS names map to AFP dictionary names on export.
_META_WRITE_ALIASES = {
    # material-related keys
    'material': 'adsnt_material_name',
    'material_info': 'adsnt_info',
    'material_sample_name': 'adsnt_sample_name',
    'material_hashkey': 'adsnt_hashkey',
    'material_structure_csd_refcode': 'adsnt_structure_csd_refcode',
    'material_structure_topology': 'adsnt_structure_topology',
    'material_structure_smiles': 'adsnt_structure_smiles',
    'material_composition': 'adsnt_composition',
    'material_synthesis': 'adsnt_synthesis',
    'material_molar_mass': 'adsnt_molar_mass',
    'material_sample_mass': 'adsnt_sample_mass',
    'material_density': 'adsnt_sample_density',
    'material_activation_summary': 'adsnt_degas_summary',
    'material_activation_temperature': 'adsnt_degas_temperature',
    'material_activation_time': 'adsnt_degas_time',
    # adsorbate-related keys
    'adsorbate': 'adsorptive_name',
    'adsorbate_cas': 'adsorptive_cas',
    'adsorbate_smiles': 'adsorptive_smiles',
    'adsorbate_info': 'adsorptive_info',
    'adsorbate_inchi': 'adsorptive_inchi',
    'adsorbate_formula': 'adsorptive_formula',
    'adsorbate_molar_mass': 'adsorptive_molar_mass',
    'adsorbate_kinetic_diameter': 'adsorptive_kinetic_diameter',
    'adsorbate_quadrupole_moment': 'adsorptive_quadrupole_moment',
    # experimental-related keys
    'temperature': 'exptl_temperature',
    'experimental_method': 'exptl_method',
    'experimental_operator': 'exptl_operator',
    'experimental_instrument': 'exptl_instrument',
    'experimental_date': 'exptl_date',
    'loading_definition': 'isotherm_type',
    # citation-related keys
    'citation_institution': 'citation_institution',
}

_META_ALIASES = {aif_key: pygaps_key for pygaps_key, aif_key in _META_WRITE_ALIASES.items()}
_META_ALIASES['adsorptive_molecular_weight'] = 'adsorbate_molar_mass'
_META_ALIASES['exptl_isotherm_type'] = 'loading_definition'

_MATERIAL_NAMED_PROPERTIES = (
    'activation_temperature',
    'sample_mass',
    'sample_mass_unit',
    'sample_name',
)

_UNIT_HINTS = (
    'loading_basis',
    'loading_unit',
    'pressure_mode',
    'material_basis',
    'material_unit',
    'pressure_unit',
)

_RESERVED_METADATA_NAMES = set(_UNIT_HINTS) | {
    'json_columns',
    'reserved_properties',
    'model_name',
    'model_rmse',
    'model_pressure_range_min',
    'model_pressure_range_max',
    'model_loading_range_min',
    'model_loading_range_max',
    'model_fit_info',
    *(f'audit_previous_creation_{field}' for field in ('method', 'software', 'date')),
}

# Translate pyGAPS column names to AFP names; AFP maps these to AIF tags.
_LOOP_WRITE = {
    'loading': 'amount',
    'loading_excess': 'amount_excess',
    'loading_absolute': 'amount_absolute',
    'loading_net': 'amount_net',
    'saturation_pressure': 'pressure_saturation',
}

# Parser data loop columns that carry no isotherm information.
_DATA_DROP = {
    'index',
}

# Parser data loop columns, mapped onto the pyGAPS data column names.
_DATA_ALIASES = {
    'amount': 'loading',
    'amount_excess': 'loading_excess',
    'amount_absolute': 'loading_absolute',
    'amount_net': 'loading_net',
    'amount_uncertainty': 'loading_uncertainty',
    'p0': 'pressure_saturation',
}

_NUMERIC_LOOP_COLUMNS = (
    set(_LOOP_WRITE) | set(_LOOP_WRITE.values()) | set(_DATA_ALIASES)
    | {
        'index', 'pressure', 'pressure_relative', 'pressure_saturation', 'fugacity', 'enthalpy',
        'enthalpy_differential', 'enthalpy_integral', 'time_elapsed', 'henry', 'molefraction',
        'selectivity'
    }
)

# Parser-derived bases are construction inputs, not separate properties.
_DERIVED_UNITS = {
    'sorbed_amount_basis',
    'adsnt_basis',
}

# Each entry associates a dimensional metadata name with the AIF unit it
# requires. For example, adsnt_sample_mass requires units_mass. These are AFP
# dictionary names, not AIF text tags, so they omit the leading underscore.
_UNIT_DEPENDENCIES = {
    'adsnt_sample_mass': ('units_mass', ),
    'adsnt_sample_density': ('units_density', ),
    'adsnt_molar_mass': ('units_molar_mass', ),
    'adsnt_degas_time': ('units_time', ),
    'adsorptive_molecular_weight': ('units_molecular_weight', ),
    'adsorptive_molar_mass': ('units_molar_mass', ),
    'adsorptive_kinetic_diameter': ('units_kinetic_diameter', ),
    'adsorptive_quadrupole_moment': ('units_quadrupole_moment', ),
    'analysis_bet_area': ('units_surface_area', ),
    'analysis_langmuir_area': ('units_surface_area', ),
    'analysis_total_pore_volume': ('units_pore_volume', ),
    'analysis_psd_dimension': ('units_pore_size', ),
    'analysis_psd_dv_dd': ('units_pore_volume', 'units_pore_size'),
    # the same values, as they appear in the pyGAPS material dictionary
    'material_sample_mass': ('units_mass', ),
    'material_density': ('units_density', ),
    'material_molar_mass': ('units_molar_mass', ),
    'material_activation_time': ('units_time', ),
}

# The same, for the pyGAPS data columns the parser writes as loop columns.
_UNIT_DEPENDENCIES_LOOP_SUFFIX = {
    'enthalpy': ('units_enthalpy', ),
    'enthalpy_differential': ('units_enthalpy', ),
    'enthalpy_integral': ('units_enthalpy', ),
    'time_elapsed': ('units_time', ),
}

# Units intrinsic to the corresponding pyGAPS values.
_INTRINSIC_UNITS = {
    'units_density': 'g/cm3',
    'units_molar_mass': 'g/mol',
    'units_molecular_weight': 'g/mol',
    'units_enthalpy': 'kJ/mol',
    'units_kinetic_diameter': 'nm',
}

# Export


def _isotherm_to_parser(isotherm: BaseIsotherm, version: str):
    """Convert an isotherm into the parser's metadata and data dictionaries."""
    # The parser only writes the latest schema.
    if version != _AIF_VERSION_LATEST:
        raise ParameterError(
            f"Unknown AIF schema version {version!r}. "
            f"The parser can only write {_AIF_VERSION_LATEST}."
        )

    #
    # First work on generating the metadata
    # Convert the isotherm object into a dictionary - good starting point.
    meta = normalize_numpy_scalars(isotherm.to_dict())

    # Reject user properties that would be mistaken for generated markers.
    for key in meta:
        lower = key.lower()
        if lower.startswith('_pygaps_'):
            name = lower[len('_pygaps_'):]
            if name in _RESERVED_METADATA_NAMES or name.startswith('model_param_'):
                raise ParsingError(f"Metadata {key!r} conflicts with a reserved pyGAPS marker.")

    # Flatten nested sections for material and adsorbate, add some specific pyGAPS keys.
    _flatten_material(meta, isotherm)
    _flatten_adsorbate(meta, isotherm)

    # Stamp the provenance information into the metadata.
    _stamp_provenance(meta)

    # Translate units and preserve the original pyGAPS unit hints.
    _add_units_and_hints(meta, isotherm)

    # Map pyGAPS metadata keys to AIF metadata keys using the defined aliases.
    # Mapped fields override duplicate AFP metadata.
    if 'loading_definition' in meta:
        for key in ('isotherm_type', 'exptl_isotherm_type'):
            value = meta.pop(key, None)
            if value is not None and value != meta['loading_definition']:
                raise ParsingError(f"AIF {key} conflicts with loading_definition.")
    for pygaps_key, aif_key in _META_WRITE_ALIASES.items():
        if pygaps_key in meta:
            meta[aif_key] = meta.pop(pygaps_key)

    # Namespace custom metadata with a '_pygaps_' prefix to avoid
    # collisions with standard AIF keys.
    _namespace_custom_metadata(meta)

    #
    # now working on data
    data = _isotherm_data(isotherm, meta)

    if 'pressure_saturation_unit' in meta:
        meta.pop('pressure_saturation_unit')
        logger.warning("pressure_saturation_unit is ignored during AIF export.")

    if data:
        saturation_names = {
            f'{name}{suffix}'
            for name in ('pressure_saturation', 'saturation_pressure', 'p0')
            for suffix in ('', '_uncertainty', '_su')
        }
        saturation_columns = [key for key in data if key.lower() in saturation_names]
        if saturation_columns:
            # TODO Consider handling per-point saturation pressures in pyGAPS
            if isotherm.pressure_mode == 'absolute':
                logger.warning(
                    "pyGAPS does not track per-point saturation pressure units; AIF export assumes "
                    "they match the isotherm pressure unit."
                )
            else:
                logger.warning(
                    "Per-point saturation pressures are omitted from AIF export because pyGAPS "
                    "does not track their units. Relative pressures are converted using the "
                    "adsorbate and temperature."
                )
                if 'pressure_relative' in data:
                    raise ParsingError("Relative pressure is already the primary pressure column.")
                for column in saturation_columns:
                    data.pop(column)

        if isotherm.pressure_mode != 'absolute':
            if any(key.lower().startswith('fugacity') for key in data):
                raise ParsingError(
                    "Cannot export fugacity from a relative-pressure isotherm: "
                    "its absolute pressure unit is not tracked."
                )
            mode = isotherm.pressure_mode
            if not isinstance(mode, str):
                raise ParsingError("Relative pressure mode must be a string.")
            try:
                factor = c_pressure(
                    1.0,
                    mode_from=mode,
                    mode_to='absolute',
                    unit_from='',
                    unit_to='bar',
                    adsorbate=isotherm.adsorbate,
                    temp=isotherm.temperature,
                )
            except pgError as err:
                raise ParsingError(
                    "Cannot convert relative pressure to absolute pressure for AIF export."
                ) from err
            if not math.isfinite(factor) or factor <= 0:
                raise ParsingError(
                    "Relative-pressure conversion requires a finite positive saturation pressure."
                )
            for name in data:
                if name.lower() in ('pressure', 'pressure_uncertainty', 'pressure_su'):
                    data[name] = [
                        value * factor if value is not None else None for value in data[name]
                    ]
            meta['units_pressure'] = 'bar'

    # Finally add dependent units based on the current metadata and data.
    _add_dependent_units(meta, data)

    # CIF data names are case-insensitive even when Python dictionary keys are not.
    tags = {}
    for key, value in meta.items():
        if value is None or (isinstance(value, str) and not value):
            continue
        if key.endswith('_su') and key[:-3] in _AIF_METADATA_WRITE:
            tag = f'{_AIF_METADATA_WRITE[key[:-3]]}_su'
        else:
            tag = _AIF_METADATA_WRITE.get(key, key if key.startswith('_') else f'_{key}')
        tag = _safe_aif_tag(tag)
        previous = tags.get(tag.lower())
        if previous is not None:
            previous_key, previous_tag = previous
            # AFP intentionally gives explicit standard aliases precedence.
            if tag != previous_tag or not _is_aif_metadata_name(tag):
                raise ParsingError(
                    f"AIF metadata {previous_key!r} and {key!r} conflict as {tag!r}."
                )
        else:
            tags[tag.lower()] = (key, tag)

    return meta, data


def _flatten_material(meta: dict, isotherm: BaseIsotherm):
    """Flatten material properties that differ from the current registry."""
    _flatten_section(meta, 'material')


def _flatten_adsorbate(meta: dict, isotherm: BaseIsotherm):
    """Flatten adsorbate properties that differ from the current registry."""
    _flatten_section(meta, 'adsorbate')
    if not isinstance(isotherm.adsorbate, Adsorbate) or not isotherm.adsorbate.properties:
        return
    try:
        defaults = Adsorbate.find(isotherm.adsorbate.name).properties
    except ParameterError:
        defaults = {}
    # Registry defaults can be reconstructed by name; only changed or new
    # properties need to be written in addition to the adsorbate name.
    for key, value in isotherm.adsorbate.properties.items():
        if key in defaults and value == defaults[key]:
            continue
        meta[f"adsorbate_{key}"] = normalize_numpy_scalars(value)


def _flatten_section(iso_dict, section="material"):
    """Flatten section metadata without losing plain names or mutating nested data."""
    section_dict = iso_dict.pop(section, None)
    if section_dict is None:
        return

    if isinstance(section_dict, dict):
        section_dict = section_dict.copy()
        name = section_dict.pop('name', None)
        if name is not None:
            iso_dict[section] = name
    else:
        iso_dict[section] = section_dict
        return

    # For example, {'material': {'name': 'M', 'density': 1}} becomes
    # {'material': 'M', 'material_density': 1}.
    for key, value in section_dict.items():
        iso_dict[f"{section}_{key}"] = value


def _stamp_provenance(iso_dict: dict):
    """Record how the file was written."""
    # Preserve foreign audit values before stamping pyGAPS as the new creator.
    for field in ('method', 'software', 'date'):
        key = f'audit_creation_{field}'
        if key in iso_dict:
            iso_dict[f'_pygaps_audit_previous_creation_{field}'] = iso_dict.pop(key)

    iso_dict['audit_creation_method'] = _PYGAPS_CREATION_METHOD
    iso_dict['audit_creation_software'] = _pygaps_software_marker()


def _pygaps_software_marker():
    """Provenance string written to `_audit_creation_software`."""
    # imported here because pygaps imports this module while it is initialising
    import pygaps

    return 'pyGAPS' + (f" {pygaps.__version__}" if hasattr(pygaps, "__version__") else "")


def _add_units_and_hints(iso_dict: dict, isotherm: BaseIsotherm):
    """Translate AIF units and preserve the original pyGAPS unit hints."""
    for name in _UNIT_HINTS:
        # Model parameters and ranges depend on their original pressure unit.
        if name == 'pressure_unit' and not isinstance(isotherm, ModelIsotherm):
            continue
        value = getattr(isotherm, name)
        # AFP omits None scalar metadata, so encode it as a JSON null string.
        iso_dict[f'_pygaps_{name}'] = 'null' if value is None else value

    iso_dict['units_temperature'] = iso_dict.pop('temperature_unit')
    iso_dict['units_pressure'] = iso_dict.pop('pressure_unit')
    iso_dict['units_sorbed_amount'] = _loading_unit_string(isotherm)

    # The sample mass unit is independent of the loading denominator unit.
    sample_mass_unit = iso_dict.pop('material_sample_mass_unit', None)
    if sample_mass_unit:
        if iso_dict.get('units_mass') and iso_dict['units_mass'] != sample_mass_unit:
            raise ParsingError("The material mass units conflict.")
        iso_dict['units_mass'] = sample_mass_unit

    for unit in BaseIsotherm._unit_params:
        iso_dict.pop(unit, None)


def _loading_unit_string(isotherm: BaseIsotherm) -> str:
    """Return the AIF sorbed-amount unit string of an isotherm."""
    if isotherm.loading_basis == 'fraction':
        return f'{isotherm.material_basis} fraction'
    if isotherm.loading_basis == 'percent':
        return f'{isotherm.material_basis}%'
    return f'{isotherm.loading_unit}/{isotherm.material_unit}'


def _namespace_custom_metadata(meta: dict):
    """Keep unknown metadata in the pyGAPS namespace."""
    reserved_properties = {}
    original_keys = set(meta)
    for key in list(meta):
        if key.startswith('_pygaps_') or key == 'pressure_saturation_unit':
            continue

        value = meta[key]
        if key.startswith('adsorbate_'):
            name = f"adsorptive_{key[len('adsorbate_'):]}"
            if _is_aif_metadata_name(name) and not _is_row_list(value):
                meta[name] = meta.pop(key)
                continue
            if name in original_keys:
                raise ParsingError(f"Custom adsorbate metadata {key!r} conflicts with {name!r}.")
        elif not key.startswith('material_'
                                ) and _is_aif_metadata_name(key) and not _is_row_list(value):
            continue

        if key in _RESERVED_METADATA_NAMES or key.startswith('model_param_'):
            reserved_properties[key] = meta.pop(key)
            continue

        target = f'_pygaps_{key}'
        if target in meta:
            raise ParsingError(f"Custom metadata {key!r} conflicts with {target!r}.")
        # AFP and the pyGAPS reader interpret numeric and JSON-shaped text;
        # encode ambiguous strings so their original type and spacing survive.
        if value is None:
            value = 'null'
        elif isinstance(value, str) and (
            _requires_json_cell(value) or value != value.strip() or _try_json_decode(value) != value
        ):
            value = json.dumps(value)
        meta[target] = value
        del meta[key]

    if reserved_properties:
        if '_pygaps_reserved_properties' in meta:
            raise ParsingError("Custom metadata conflicts with the reserved properties marker.")
        meta['_pygaps_reserved_properties'] = {
            '__pygaps_reserved_properties_v1__': reserved_properties
        }


def _is_aif_metadata_name(name: str) -> bool:
    """Check AFP's standard scalar metadata names and uncertainty suffixes."""
    name = name.lower()
    if name in _AIF_METADATA_NAMES:
        return True
    for suffix in ('_uncertainty', '_su'):
        if name.endswith(suffix):
            return name[:-len(suffix)] in _AIF_METADATA_NAMES
    return False


def _is_row_list(value):
    """Check whether a property is a list of row dictionaries (an AIF loop)."""
    return isinstance(value,
                      list) and len(value) > 0 and all(isinstance(row, dict) for row in value)


def _isotherm_data(isotherm: BaseIsotherm, meta: dict) -> dict:
    """Build the parser data dictionary, the loop the file is built around."""
    if isinstance(isotherm, PointIsotherm):
        if isotherm.data_raw.empty:
            raise ParsingError("An empty PointIsotherm cannot be represented as an AIF data loop.")
        data = {}
        json_columns = []
        # The primary columns may have arbitrary user-defined names; map them
        # to AFP's fixed 'pressure' and 'amount' names before adding extras.
        columns = [isotherm.pressure_key, isotherm.loading_key, *isotherm.other_keys]
        for column in columns:
            values = list(isotherm.data_raw[column])
            if column == isotherm.pressure_key:
                name = 'pressure'
            elif column == isotherm.loading_key:
                name = 'amount'
            elif column.startswith('loading_component_'):
                name = column.replace('loading_component_', 'amount_component_', 1)
            else:
                name = _LOOP_WRITE.get(column, column)
                for suffix in ('_uncertainty', '_su'):
                    if name.endswith(suffix) and name[:-len(suffix)] in _LOOP_WRITE:
                        name = _LOOP_WRITE[name[:-len(suffix)]] + suffix
                        break
            aliases = {'p0': 'pressure_saturation', 'enthalpy_differential': 'enthalpy'}

            def canonical(column: str) -> str:
                # Compare names case-insensitively and treat aliases as the
                # same column, including their uncertainty suffixes. For
                # example, p0_su and pressure_saturation_su collide.
                column = column.lower()
                for suffix in ('_uncertainty', '_su'):
                    if column.endswith(suffix):
                        base = column[:-len(suffix)]
                        return aliases.get(base, base) + suffix
                return aliases.get(column, column)

            if any(canonical(existing) == canonical(name) for existing in data):
                raise ParsingError(f"Multiple isotherm columns map to AIF column {name!r}.")

            numeric = all(
                isinstance(v, Real) or (pandas.api.types.is_scalar(v) and pandas.isna(v))
                for v in values
            )
            if _numeric_loop_column(name.lower()) and not numeric:
                raise ParsingError(f"Isotherm column {column!r} must contain numeric values.")
            if any(_requires_json_cell(value) for value in values):
                # Encode every cell in the affected column as a one-item JSON
                # list: the string '001' becomes '["001"]', not the number 1.
                # The column marker tells the reader which cells to unwrap.
                try:
                    encoded_values = []
                    for value in values:
                        # JSON has null rather than pandas/NumPy missing values.
                        if pandas.api.types.is_scalar(value) and pandas.isna(value):
                            value = None
                        encoded = json.dumps([value], allow_nan=False)
                        if json.loads(encoded)[0] != value:
                            raise ParsingError(
                                f"Isotherm column {column!r} contains a value JSON cannot preserve."
                            )
                        encoded_values.append(encoded)
                    values = encoded_values
                except (TypeError, ValueError) as err:
                    raise ParsingError(
                        f"Isotherm column {column!r} contains a value that cannot be JSON-encoded."
                    ) from err
                json_columns.append(name.lower())
            data[name] = values
        if json_columns:
            meta['_pygaps_json_columns'] = json_columns
        data['branch'] = list(isotherm.data_raw['branch'])
        return data

    if isinstance(isotherm, ModelIsotherm):
        # TODO: Use standard AIF fit loops when AFP can write them; retain
        # pyGAPS-only state and legacy import (see docs/review/parsing.md).
        # Models have no point loop; retain their parameters in pyGAPS metadata.
        meta['_pygaps_model_name'] = isotherm.model.name
        meta['_pygaps_model_rmse'] = getattr(isotherm.model, 'rmse', None)
        meta['_pygaps_model_pressure_range_min'] = isotherm.model.pressure_range[0]
        meta['_pygaps_model_pressure_range_max'] = isotherm.model.pressure_range[1]
        meta['_pygaps_model_loading_range_min'] = isotherm.model.loading_range[0]
        meta['_pygaps_model_loading_range_max'] = isotherm.model.loading_range[1]
        for key, val in isotherm.model.params.items():
            meta[f"_pygaps_model_param_{key}"] = val
        # the fit info is written as a JSON object
        if hasattr(isotherm.model, 'fit_info') and isotherm.model.fit_info:
            meta['_pygaps_model_fit_info'] = json.dumps(isotherm.model.fit_info)

    return {}


def _numeric_loop_column(name: str) -> bool:
    """Identify columns which AFP reads according to a numeric AIF schema."""
    # The unit and numeric requirements also apply to uncertainty columns:
    # amount_component_1_su is checked as amount_component_1.
    for suffix in ('_uncertainty', '_su'):
        if name.endswith(suffix):
            base = name[:-len(suffix)]
            return base == 'date_step' or _numeric_loop_column(base)
    return name in _NUMERIC_LOOP_COLUMNS or name.startswith(
        ('amount_component_', 'composition_component_', 'fugacity_component_')
    )


def _requires_json_cell(value) -> bool:
    """Identify values that AFP cannot round-trip as ordinary loop cells."""
    if not pandas.api.types.is_scalar(value):
        return True
    if isinstance(value, str):
        # Empty and numeric-looking strings could otherwise be read as missing
        # values or numbers instead of their original strings.
        if not value.strip():
            return True
        try:
            float(value)
        except ValueError:
            return False
        return True
    return False


def _add_dependent_units(meta: dict, data: dict):
    """Write intrinsic units and require explicit units for other AIF values."""
    present = {key.lower() for key, value in meta.items() if value is not None}
    # Match namespaced material properties to their unit dependencies.
    present.update({
        key[len('_pygaps_'):]
        for key in present
        if key.startswith('_pygaps_material_')
    })
    needed = {unit for key in present for unit in _UNIT_DEPENDENCIES.get(key, ())}
    for key in data:
        base = key.lower()
        # Uncertainty columns use the unit of their corresponding base quantity.
        for suffix in ('_uncertainty', '_su'):
            if base.endswith(suffix):
                base = base[:-len(suffix)]
                break
        needed.update(_UNIT_DEPENDENCIES_LOOP_SUFFIX.get(base, ()))
    for unit_tag in sorted(needed):
        unit = meta.get(unit_tag)
        intrinsic = _INTRINSIC_UNITS.get(unit_tag)
        if intrinsic:
            if unit and _unit_factor(unit_tag, unit) != 1:
                raise ParsingError(f"{unit_tag} conflicts with the pyGAPS unit {intrinsic!r}.")
            meta[unit_tag] = intrinsic
        elif not unit:
            raise ParsingError(f"AIF values require {unit_tag}; specify this unit on the isotherm.")
        elif unit_tag == 'units_quadrupole_moment':
            # _unit_factor converts to pyGAPS units; export needs the inverse.
            meta['adsorptive_quadrupole_moment'] /= _unit_factor(unit_tag, unit)
        else:
            _validate_dependent_unit(unit_tag, unit)


# Import


def _parser_to_isotherm(meta: dict, data: dict, isotherm_parameters: dict, *, aif: bool = False):
    """Convert AFP metadata and data into a pyGAPS isotherm.

    ``isotherm_parameters`` contains caller-supplied overrides; ``aif`` selects
    the stricter unit handling required for AIF input.
    """
    # Normalize AFP names into pyGAPS names. raw_dict will become constructor
    # arguments; markers hold instructions such as model and JSON-column data.
    meta_filt, markers = _split_metadata(meta, isotherm_parameters)

    # Restore provenance that was replaced when the file was exported.
    for field in ('method', 'software', 'date'):
        previous = meta_filt.pop(f'audit_previous_creation_{field}', None)
        if previous is not None:
            meta_filt[f'audit_creation_{field}'] = previous
    if (
        'loading_definition' in markers['reserved_properties'] and 'loading_definition' in meta_filt
        and markers['reserved_properties']['loading_definition'] != meta_filt['loading_definition']
    ):
        raise ParsingError("The AIF isotherm type conflicts with loading_definition.")
    meta_filt.update(markers['reserved_properties'])

    if aif and meta_filt.get('experimental_method') == 'unspecified':
        meta_filt.pop('experimental_method')

    # Specific handling for relative-pressure models in AIF input.
    if aif and markers['model'] and markers['unit_hints'].get('pressure_mode'
                                                              ) in ('relative', 'relative%'):
        if meta_filt.get('units_pressure'):
            raise ParsingError(
                "Relative-pressure model parameters conflict with absolute AIF pressure units."
            )
        if markers['force_units']:
            raise ParsingError(
                "Cannot ignore the relative-pressure hint for a model without standard pressure units."
            )

    # AIF values must have the required unit tags. Convert values with intrinsic
    # pyGAPS units (such as density and enthalpy) before those tags are consumed.
    if aif:
        data = _convert_aif_units(meta_filt, data, markers['adsorbate_molar_mass_unit'])

    # Restore pressure, loading and temperature units.
    _restore_units(meta_filt, markers, aif)

    # Validate the file's standard units before allowing caller overrides.
    model_units = {}
    if aif and markers['model']:
        _validate_model_unit_hints(meta_filt, markers['unit_hints'])
        model_units = {
            key: meta_filt.get(key, default)
            for key, default in BaseIsotherm._unit_params.items()
            if key in _UNIT_HINTS
        }

    # Apply the remaining caller arguments after interpreting the file's units.
    # Material-dictionary overrides are handled separately below.
    if isotherm_parameters:
        if markers['model']:
            ModelIsotherm._validate_loading_definition_override(meta_filt, isotherm_parameters)
        meta_filt.update(isotherm_parameters)
        if aif and markers['model']:
            effective_units = model_units.copy()
            effective_units.update({key: meta_filt[key] for key in _UNIT_HINTS if key in meta_filt})
            _validate_model_unit_hints(effective_units, model_units)

    # Fold older bare sample names into the same flat material namespace used
    # by current AIF aliases. An existing material-prefixed value takes priority.
    bare_activation = meta_filt.get('activation_temperature') is not None
    for key in _MATERIAL_NAMED_PROPERTIES:
        if key in meta_filt:
            meta_filt.setdefault(f'material_{key}', meta_filt.pop(key))

    # AIF activation temperature uses the file's temperature unit. Convert it
    # to the restored isotherm unit, but do not reconvert a material-prefixed
    # property that did not come from the AIF tag or a bare alias.
    activation = meta_filt.get('material_activation_temperature')
    if aif and activation is not None and (
        meta.get('adsnt_degas_temperature') is not None
        or meta.get('_adsnt_degas_temperature') is not None or bare_activation
    ):
        meta_filt['material_activation_temperature'] = _temperature_from_aif(
            activation, meta['units_temperature'], meta_filt['temperature_unit']
        )

    # Named properties supplied in a material dictionary take precedence over
    # values read from the file; the remaining material fields are folded later.
    material_override = isotherm_parameters.get('material')
    if isinstance(material_override, dict):
        for key in _MATERIAL_NAMED_PROPERTIES:
            if key in material_override:
                meta_filt[f'material_{key}'] = material_override[key]

    # AIF's units_mass describes sample mass, not the loading denominator.
    # Move it to the material only when a sample mass exists (including zero).
    sample_mass = meta_filt.get('material_sample_mass', meta_filt.get('_material_sample_mass'))
    if sample_mass is not None and meta_filt.get('units_mass'):
        mass_unit = meta_filt.pop('units_mass')
        if isinstance(material_override, dict) and 'sample_mass_unit' in material_override:
            # Two explicit caller-provided units must agree.
            if 'units_mass' in isotherm_parameters and mass_unit != material_override[
                'sample_mass_unit']:
                raise ParsingError("The material mass units conflict.")
        else:
            meta_filt['material_sample_mass_unit'] = mass_unit

    # Rebuild nested material and adsorbate objects from their flat properties.
    # The fold preserves isotherm units such as material_unit at the top level.
    _fold_material(meta_filt)
    _fold_adsorbate(meta_filt)

    # A model marker selects ModelIsotherm even without point data.
    if markers['model']:
        return _build_model_isotherm(meta_filt, markers['model_data'])

    # Otherwise, use point data if present and not explicitly disabled.
    # Decode any marked JSON cells before constructing the PointIsotherm.
    if data and not meta_filt.pop('no_data', False):
        isotherm = PointIsotherm(
            isotherm_data=_dataframe_from_parser(data, markers['json_columns']),
            pressure_key='pressure',
            loading_key='loading',
            **meta_filt,
        )
        if aif and not markers['force_units'] \
                and markers['unit_hints'].get('pressure_mode') in ('relative', 'relative%') \
                and not any(key in isotherm_parameters for key in ('pressure_mode', 'pressure_unit')):
            _restore_relative_pressure(isotherm, markers['unit_hints']['pressure_mode'])
        return isotherm

    # With no usable points, return metadata as a BaseIsotherm. no_data is a
    # construction option, not a property to retain on the result.
    return BaseIsotherm(**meta_filt)


def _split_metadata(meta: dict, isotherm_parameters: dict) -> tuple:
    """Split metadata and extract options needed during reconstruction."""
    # raw_dict becomes constructor arguments and properties. aliases are held
    # separately so mapped AIF fields take precedence over plain properties,
    # regardless of the order in which the parser returned them.
    raw_dict = {}
    aliases = {}
    # Markers are instructions for later reconstruction, not properties of
    # the isotherm: provenance restoration, encoded columns, the unit to use
    # for molar mass, and the private fields needed to rebuild a model.
    markers = {
        # Detect our own output from AFP's unprefixed creation-method field
        # before iterating, regardless of that field's position in the metadata.
        'created_with_pygaps': meta.get('audit_creation_method')
        in (_PYGAPS_CREATION_METHOD, 'pyGAPS'),
        'json_columns': [],
        'unit_hints': {},
        'reserved_properties': {},
        # Default to the molar-mass unit; a molecular-weight name can select
        # the alternative unit during iteration.
        'adsorbate_molar_mass_unit': 'units_molar_mass',
        # A model-name marker selects model reconstruction even without points;
        # model_data collects the remaining private model fields.
        'model': '_pygaps_model_name' in meta,
        'model_data': {},
    }

    for key, value in meta.items():
        # Classify keys using lowercase names, but pass the original key to
        # the helpers and preserve it for unmapped plain properties.
        lkey = key.lower()

        # Missing values and the AIF schema version are not isotherm properties.
        if value is None or lkey == '_audit_aif_version':
            continue

        # Consume generated audit fields, leaving foreign audit metadata.
        if _is_provenance_marker(lkey, value, markers):
            continue

        # Both AIF names map to adsorbate_molar_mass. Record the corresponding
        # unit tag for conversion; if both appear, the last one sets the marker.
        if lkey in ('adsorptive_molecular_weight', '_adsorptive_molecular_weight'):
            markers['adsorbate_molar_mass_unit'] = 'units_molecular_weight'
        elif lkey in ('adsorptive_molar_mass', '_adsorptive_molar_mass'):
            markers['adsorbate_molar_mass_unit'] = 'units_molar_mass'

        # Handle our prefix before the generic '_' namespace. This separates
        # reconstruction hints and model fields from ordinary properties; other
        # _pygaps_ values are restored as JSON-decoded properties.
        if lkey.startswith('_pygaps_'):
            _split_pygaps_key(key, value, raw_dict, markers)

        # AFP prefixes unrecognised metadata with '_'. Strip that namespace,
        # except where material properties must stay distinct until folding;
        # recognised aliases are collected separately for precedence.
        elif lkey.startswith(_PARSER_NAMESPACE):
            _split_namespaced_key(key, value, raw_dict, aliases)

        # Translate known AFP names into pyGAPS names, e.g.
        # adsnt_sample_name becomes material_sample_name for later folding.
        elif lkey in _META_ALIASES:
            aliases[_META_ALIASES[lkey]] = value

        # Preserve any other metadata as a plain property.
        else:
            raw_dict[key] = value

    if (
        'loading_definition' in aliases and 'loading_definition' in raw_dict
        and aliases['loading_definition'] != raw_dict['loading_definition']
    ):
        raise ParsingError("The AIF isotherm type conflicts with loading_definition.")

    # Apply mapped fields last so they win over duplicate plain properties.
    raw_dict.update(aliases)
    markers['force_units'] = bool(isotherm_parameters.pop('_parse_units', False))
    return raw_dict, markers


def _is_provenance_marker(lkey: str, value, markers: dict) -> bool:
    """Handle the pyGAPS provenance markers, returning whether one matched."""
    # Drop our own generated audit fields, but keep foreign audit metadata.
    if lkey in ('_audit_creation_method',
                'audit_creation_method') and value in (_PYGAPS_CREATION_METHOD, 'pyGAPS'):
        markers['created_with_pygaps'] = True
        return True
    if markers['created_with_pygaps'] and lkey in ('_audit_creation_software', 'audit_creation_software') \
            and str(value).startswith('pyGAPS'):
        return True
    if markers['created_with_pygaps'] and lkey in ('audit_creation_date', '_audit_creation_date'):
        return True
    return False


def _split_pygaps_key(key: str, value, raw_dict: dict, markers: dict):
    """Handle a `_pygaps_` key, which the writer uses for lossless hints."""
    name = key[8:]
    if name == 'reserved_properties':
        marker = _try_json_decode(value)
        if isinstance(marker, dict) and '__pygaps_reserved_properties_v1__' in marker:
            properties = marker['__pygaps_reserved_properties_v1__']
            if len(marker) != 1 or not isinstance(properties, dict) \
                    or not all(isinstance(item, str) for item in properties):
                raise ParsingError(
                    "Invalid _pygaps_reserved_properties marker: expected a property object."
                )
            markers['reserved_properties'].update(properties)
            return
    if name == 'json_columns':
        if not isinstance(value, list) or not all(isinstance(column, str) for column in value):
            raise ParsingError(
                "Invalid _pygaps_json_columns marker: expected a list of column names."
            )
        markers['json_columns'] = value
        return
    if name in _UNIT_HINTS:
        markers['unit_hints'][name] = _try_json_decode(value)
        return
    if markers['model'] and (
        name in (
            'model_name', 'model_rmse', 'model_pressure_range_min', 'model_pressure_range_max',
            'model_loading_range_min', 'model_loading_range_max', 'model_fit_info'
        ) or name.startswith('model_param_')
    ):
        markers['model_data'][name] = _try_json_decode(value)
        return
    raw_dict[name] = _try_json_decode(value)


def _split_namespaced_key(key: str, value, raw_dict: dict, aliases: dict):
    """Handle a parser-namespaced key, which carries unknown metadata."""
    name = key[len(_PARSER_NAMESPACE):]
    if name in _META_ALIASES:
        aliases[_META_ALIASES[name]] = value
        return
    # Keep these distinct until folding so their existing precedence is preserved.
    if name.startswith('material_') and name not in BaseIsotherm._unit_params:
        raw_dict[key] = value
        return
    raw_dict[name] = value


def _convert_aif_units(raw_dict: dict, data: dict, adsorbate_molar_mass_unit: str) -> dict:
    """Validate AIF units and convert intrinsically dimensioned pyGAPS values."""
    data = dict(data or {})
    if not raw_dict.get('units_temperature'):
        raise ParsingError("AIF experimental temperature requires units_temperature.")
    if data:
        for unit in ('units_pressure', 'units_sorbed_amount'):
            if not raw_dict.get(unit):
                raise ParsingError(f"AIF isotherm data requires {unit}.")

    fields = {
        'units_density': ('material_density', ),
        'units_molar_mass': ('material_molar_mass', ),
        'units_kinetic_diameter': ('adsorbate_kinetic_diameter', ),
    }
    fields[adsorbate_molar_mass_unit] = (
        *fields.get(adsorbate_molar_mass_unit, ()), 'adsorbate_molar_mass'
    )
    for unit_tag, names in fields.items():
        present = [name for name in names if raw_dict.get(name) is not None]
        present.extend(
            f'_{name}' for name in names
            if name.startswith('material_') and raw_dict.get(f'_{name}') is not None
        )
        if not present:
            continue
        unit = raw_dict.get(unit_tag)
        if not unit:
            raise ParsingError(f"AIF values require {unit_tag}.")
        factor = _unit_factor(unit_tag, unit)
        for name in present:
            raw_dict[name] *= factor
        # The value now uses pyGAPS' intrinsic unit, so the input unit is no
        # longer needed as separate metadata.
        raw_dict.pop(unit_tag, None)

    if raw_dict.get('adsorbate_quadrupole_moment') is not None:
        # Store this quantity internally in Debye Å, irrespective of AIF units.
        unit = raw_dict.get('units_quadrupole_moment')
        if not unit:
            raise ParsingError("AIF values require units_quadrupole_moment.")
        raw_dict['adsorbate_quadrupole_moment'] *= _unit_factor('units_quadrupole_moment', unit)
        raw_dict['units_quadrupole_moment'] = 'Debye·Å'

    enthalpy_columns = [
        key for key in data if key in ('enthalpy', 'enthalpy_integral') or any(
            key == f'{base}{suffix}'
            for base in ('enthalpy', 'enthalpy_integral')
            for suffix in ('_uncertainty', '_su')
        )
    ]
    if enthalpy_columns:
        unit = raw_dict.get('units_enthalpy')
        if not unit:
            raise ParsingError("AIF enthalpy data requires units_enthalpy.")
        factor = _unit_factor('units_enthalpy', unit)
        for key in enthalpy_columns:
            data[key] = [value * factor if value is not None else None for value in data[key]]
        raw_dict.pop('units_enthalpy', None)

    # Unlike density or enthalpy, these values retain their explicit unit
    # metadata; validate that the unit exists and is supported.
    dependent = {
        'units_mass': ('sample_mass', 'material_sample_mass'),
        'units_time': ('material_activation_time', ),
        'units_quadrupole_moment': ('adsorbate_quadrupole_moment', ),
        'units_surface_area': ('analysis_bet_area', 'analysis_langmuir_area'),
        'units_pore_volume': ('analysis_total_pore_volume', 'analysis_psd_dv_dd'),
        'units_pore_size': ('analysis_psd_dimension', 'analysis_psd_dv_dd'),
    }
    for unit_tag, names in dependent.items():
        present = any(raw_dict.get(name) is not None for name in names)
        present |= any(
            raw_dict.get(f'_{name}') is not None for name in names if name.startswith('material_')
        )
        if unit_tag == 'units_time' and 'time_elapsed' in data:
            present = True
        if not present:
            continue
        unit = raw_dict.get(unit_tag)
        if not unit:
            raise ParsingError(f"AIF values require {unit_tag}.")
        if unit_tag != 'units_quadrupole_moment':
            _validate_dependent_unit(unit_tag, unit)
    return data


def _restore_units(raw_dict: dict, markers: dict, aif: bool):
    """Restore the isotherm units from the pyGAPS hints and AIF unit strings."""
    _parse_aif_units(raw_dict, markers['unit_hints'], markers['force_units'], aif)

    # The AIF unit strings are the unit metadata; the parser derives the basis
    # from them, so they are not carried as isotherm properties.
    for unit in _DERIVED_UNITS:
        raw_dict.pop(unit, None)


def _parse_aif_units(raw_dict: dict, unit_hints: dict, force: bool, aif: bool):
    """Translate AFP unit metadata to pyGAPS units."""
    if not force:
        raw_dict.update(unit_hints)
    # AIF unit tags take precedence over duplicate metadata. _parse_units=True
    # also ignores the liquid-volume hint.
    prefer_standard = force or aif
    pressure_units = raw_dict.pop('units_pressure', None)
    loading_material_units = raw_dict.pop('units_sorbed_amount', None)
    temperature_units = raw_dict.pop('units_temperature', None)

    if pressure_units and (
        prefer_standard or 'pressure_mode' not in raw_dict or 'pressure_unit' not in raw_dict
    ):
        normalized = {
            'megpa': 'MPa',
            'kilopa': 'kPa'
        }.get(str(pressure_units).strip().lower(), pressure_units)
        normalized = next(
            (unit for unit in _PRESSURE_UNITS if unit.lower() == str(normalized).lower()),
            normalized
        )
        parsed = cast(dict, parse_pressure_string(normalized))
        if aif and parsed.get('pressure_mode') != 'absolute':
            raise ParsingError("AIF pressure must use an absolute pressure unit.")
        for source, target in (('pressure_mode', 'pressure_mode'),
                               ('units_pressure', 'pressure_unit')):
            if prefer_standard or target not in raw_dict:
                raw_dict[target] = parsed[source]

    if (loading_material_units or raw_dict.get('sorbed_amount_basis')) and (
        prefer_standard or any(
            key not in raw_dict
            for key in ('loading_basis', 'loading_unit', 'material_basis', 'material_unit')
        )
    ):
        basis = raw_dict.get('sorbed_amount_basis')
        split_units = basis and (
            loading_material_units is None
            or loading_material_units in (_LOADING_MODE.get(basis) or {})
        )
        if split_units:
            # Some parser inputs supply the basis and amount unit separately.
            parsed = {
                'sorbed_amount_basis': basis,
                'units_sorbed_amount': loading_material_units,
                'adsnt_basis': raw_dict.get('adsnt_basis'),
                'units_mass': raw_dict.get('units_mass'),
            }
        else:
            parsed = cast(dict, parse_loading_string(loading_material_units))
        # A volume unit alone cannot distinguish gas from liquid volume:
        # AFP may parse it as gas, so restore the liquid hint unless forced.
        liquid_hint = raw_dict.get('loading_basis') == 'volume_liquid' and not force
        for source, target in (
            ('sorbed_amount_basis', 'loading_basis'),
            ('units_sorbed_amount', 'loading_unit'),
            ('adsnt_basis', 'material_basis'),
            ('units_mass', 'material_unit'),
        ):
            # Percent/fraction bases carry no separate loading or material
            # unit; overwrite old unit hints even when the parsed unit is None.
            fractional_unit = source in ('units_sorbed_amount', 'units_mass') \
                and parsed.get('sorbed_amount_basis') in ('percent', 'fraction')
            if (parsed.get(source) is not None
                or fractional_unit) and (prefer_standard or target not in raw_dict):
                raw_dict[target] = parsed[source]
        if liquid_hint and parsed.get('sorbed_amount_basis') == 'volume_gas':
            raw_dict['loading_basis'] = 'volume_liquid'

    if temperature_units and (prefer_standard or 'temperature_unit' not in raw_dict):
        source_unit = parse_temperature_string(temperature_units)
        # Use the AIF unit, or kelvin if pyGAPS does not support that unit.
        target_unit = 'K' if aif and source_unit not in ('K', '°C') else source_unit
        if aif:
            raw_dict['temperature'] = _temperature_from_aif(
                raw_dict['temperature'], temperature_units, target_unit
            )
        else:
            raw_dict['temperature'] = c_temperature(
                raw_dict['temperature'], source_unit, target_unit
            )
        raw_dict['temperature_unit'] = target_unit


def _validate_model_unit_hints(raw_dict: dict, hints: dict):
    """Do not reinterpret private model parameters in different units."""
    if 'pressure_mode' in hints and 'pressure_mode' in raw_dict \
            and hints['pressure_mode'] != raw_dict['pressure_mode']:
        raise ParsingError("AIF pressure mode conflicts with the stored model parameters.")
    if raw_dict.get('pressure_mode') in ('relative', 'relative%') \
            and 'pressure_unit' in hints and 'pressure_unit' in raw_dict \
            and hints['pressure_unit'] != raw_dict['pressure_unit']:
        raise ParsingError("AIF pressure unit conflicts with the stored model parameters.")
    if raw_dict.get('pressure_mode') == 'absolute' and 'pressure_unit' in hints \
            and 'pressure_unit' in raw_dict:
        hint, standard = hints['pressure_unit'], raw_dict['pressure_unit']
        if not isinstance(hint, str) or not isinstance(standard, str) \
                or hint not in _PRESSURE_UNITS or standard not in _PRESSURE_UNITS \
                or _PRESSURE_UNITS[hint] != _PRESSURE_UNITS[standard]:
            raise ParsingError("AIF pressure unit conflicts with the stored model parameters.")

    ratios = []
    for basis, unit, scales in (
        ('loading_basis', 'loading_unit', _LOADING_MODE),
        ('material_basis', 'material_unit', _MATERIAL_MODE),
    ):
        if basis in hints and basis in raw_dict and hints[basis] != raw_dict[basis]:
            raise ParsingError(f"AIF {basis} conflicts with the stored model parameters.")
        if unit not in hints or unit not in raw_dict:
            ratios.append(None)
            continue
        if hints[unit] == raw_dict[unit]:
            ratios.append(1.0)
            continue
        basis_value = raw_dict.get(basis)
        if not isinstance(basis_value, str):
            raise ParsingError(f"AIF {basis} conflicts with the stored model parameters.")
        units = scales.get(basis_value)
        if units is None or not isinstance(hints[unit], str) or not isinstance(raw_dict[unit], str) \
                or hints[unit] not in units or raw_dict[unit] not in units:
            raise ParsingError(f"AIF {unit} conflicts with the stored model parameters.")
        ratios.append(units[hints[unit]] / units[raw_dict[unit]])
    if any(ratio is not None and ratio != 1 for ratio in ratios):
        loading_ratio, material_ratio = ratios
        if loading_ratio is None or material_ratio is None \
                or not math.isclose(loading_ratio, material_ratio, rel_tol=1e-12):
            raise ParsingError("AIF sorbed-amount units conflict with the stored model parameters.")


def _restore_relative_pressure(isotherm: PointIsotherm, mode: str):
    """Convert standard absolute pressure data back to its hinted mode."""
    unsupported = [
        key for key in isotherm.other_keys
        if key.lower().startswith(('pressure_saturation', 'fugacity'))
    ]
    if unsupported:
        raise ParsingError(
            "Cannot restore relative pressure with absolute saturation-pressure or fugacity columns; "
            "read with _parse_units=True to retain the AIF units."
        )
    pressure_unit = isotherm.pressure_unit
    if not isinstance(pressure_unit, str):
        raise ParsingError(
            "Cannot restore relative pressure without an absolute AIF pressure unit."
        )
    try:
        absolute_factor = c_pressure(
            1.0,
            mode_from=mode,
            mode_to='absolute',
            unit_from='',
            unit_to=pressure_unit,
            adsorbate=isotherm.adsorbate,
            temp=isotherm.temperature,
        )
    except pgError as err:
        raise ParsingError("Cannot restore relative pressure from the AIF data.") from err
    if not math.isfinite(absolute_factor) or absolute_factor <= 0:
        raise ParsingError(
            "Relative-pressure conversion requires a finite positive saturation pressure."
        )
    for name in isotherm.data_raw:
        if name == isotherm.pressure_key or (
            isinstance(name, str) and name.lower() in ('pressure_uncertainty', 'pressure_su')
        ):
            isotherm.data_raw[name] /= absolute_factor
    isotherm.pressure_mode = mode
    isotherm.pressure_unit = None
    isotherm.reset_interpolators()


def _fold_material(raw_dict: dict):
    """Fold the material properties into a single material dictionary."""
    namespaced = {}
    for key in list(raw_dict):
        if key.startswith('_material_'):
            name = key[len('_material_'):]
            value = raw_dict.pop(key)
            if name not in _MATERIAL_NAMED_PROPERTIES or f'material_{name}' not in raw_dict:
                namespaced[name] = value
    _parse_subsection(raw_dict, 'material', namespaced)


def _fold_adsorbate(raw_dict: dict):
    """Fold the adsorbate properties into a single adsorbate dictionary."""
    _parse_subsection(raw_dict, 'adsorbate')
    adsorbate_props = {}
    for key in list(raw_dict):
        if key.startswith('adsorbate_'):
            adsorbate_props[key[len('adsorbate_'):]] = raw_dict.pop(key)
        elif key.startswith('adsorptive_') and key != 'adsorptive_component':
            adsorbate_props[key[len('adsorptive_'):]] = raw_dict.pop(key)
    if adsorbate_props:
        existing = raw_dict.get('adsorbate')
        if isinstance(existing, dict):
            existing.update(adsorbate_props)
        else:
            raw_dict['adsorbate'] = {'name': existing, **adsorbate_props}
    if 'adsorbate' in raw_dict:
        raw_dict['adsorbate'] = _build_adsorbate(raw_dict['adsorbate'])


def _parse_subsection(raw_dict, subsection, legacy_properties=None):
    """Fold flat properties, followed by any prefiltered legacy properties."""
    name = raw_dict.pop(subsection, None)
    if name is None and legacy_properties is None:
        return

    properties = {}
    for key in list(raw_dict):
        # e.g. `material_unit` is an isotherm unit, not a material property
        if key in BaseIsotherm._unit_params:
            continue
        if key.startswith(f'{subsection}_'):
            properties[key[len(subsection) + 1:]] = raw_dict.pop(key)

    if legacy_properties is not None:
        properties.update(legacy_properties)

    if isinstance(name, dict):
        subdict = {**name, **properties}
        if legacy_properties is None:
            raw_dict[subsection] = subdict if len(subdict) > 1 else subdict['name']
        else:
            raw_dict[subsection] = subdict['name'] if len(subdict) == 1 else subdict
    elif legacy_properties is not None:
        if properties:
            raw_dict[subsection] = {'name': name, **properties}
        elif name is not None:
            raw_dict[subsection] = name
    else:
        subdict = {'name': name, **properties}
        raw_dict[subsection] = subdict if len(subdict) > 1 else subdict['name']


def _build_adsorbate(value):
    """Create an Adsorbate carrying the AIF adsorptive details.

    If the name resolves to a known adsorbate, its properties (e.g. the
    thermodynamic backend name) are kept and extended with the AIF details.
    A new instance is returned so the global adsorbate list is not modified.
    """
    if not isinstance(value, dict):
        return value

    details = dict(value)
    name = details.pop('name')
    try:
        known = Adsorbate.find(name)
    except ParameterError:
        logger.warning(
            f"Adsorbate '{name}' is not in internal list "
            "(or name cannot be resolved to an existing one). "
            "Thermodynamic backend disabled for this gas/vapour."
        )
        return Adsorbate(name, **details)

    # Override registry defaults on a new instance, not on the shared registry.
    return Adsorbate(known.name, alias=known.alias, **{**known.properties, **details})


def _dataframe_from_parser(data: dict, json_columns: list) -> pandas.DataFrame:
    """Build the isotherm dataframe from the parser data dictionary."""
    data_df = pandas.DataFrame(data).apply(try_numeric)
    for column in json_columns:
        if column not in data_df:
            raise ParsingError(f"Encoded AIF data column {column!r} is missing.")

        def decode_cell(value):
            # Reverse the one-item list written by _isotherm_data: for
            # example, '["001"]' becomes the string '001', not the number 1.
            if value is None:
                return None
            try:
                decoded = json.loads(value)
            except (TypeError, ValueError) as err:
                raise ParsingError(f"Invalid JSON value in AIF data column {column!r}.") from err
            if not isinstance(decoded, list) or len(decoded) != 1:
                raise ParsingError(f"Invalid JSON value in AIF data column {column!r}.")
            return decoded[0]

        data_df[column] = data_df[column].map(decode_cell)
    data_df = data_df.drop(columns=[column for column in _DATA_DROP if column in data_df])
    # dynamic aliases for per-component amounts
    data_df = data_df.rename(
        columns={
            col: col.replace('amount_component_', 'loading_component_')
            for col in data_df.columns
            if col.startswith('amount_component_')
        }
    )
    # Apply the same alias translation to uncertainty columns as to base columns.
    aliases = dict(_DATA_ALIASES)
    for column in data_df.columns:
        for suffix in ('_uncertainty', '_su'):
            if column.endswith(suffix) and column[:-len(suffix)] in _DATA_ALIASES:
                aliases[column] = _DATA_ALIASES[column[:-len(suffix)]] + suffix
    data_df = data_df.rename(columns=aliases)
    # PointIsotherm represents adsorption/desorption branches with integers.
    if 'branch' in data_df:
        data_df['branch'] = data_df.pop('branch').astype(int)
    return data_df


def _build_model_isotherm(raw_dict: dict, model_data: dict) -> ModelIsotherm:
    """Rebuild the model of a ModelIsotherm from the pyGAPS model metadata."""
    raw_dict.pop('no_data', None)
    model = {}

    required = (
        'model_name',
        'model_pressure_range_min',
        'model_pressure_range_max',
        'model_loading_range_min',
        'model_loading_range_max',
    )
    missing = [f'_pygaps_{key}' for key in required if key not in model_data]
    if missing:
        raise ParsingError(f"AIF model metadata is missing required tags: {', '.join(missing)}.")

    model['name'] = model_data.pop("model_name")
    model['rmse'] = model_data.pop("model_rmse", None)
    if model['rmse'] is None:
        model.pop('rmse')
    model['pressure_range'] = [
        model_data.pop("model_pressure_range_min"),
        model_data.pop("model_pressure_range_max"),
    ]
    model['loading_range'] = [
        model_data.pop("model_loading_range_min"),
        model_data.pop("model_loading_range_max"),
    ]
    model_parameters = {}
    # _pygaps_model_param_K becomes the model parameter {'K': ...}.
    keys = [key for key in model_data if key.startswith("model_param_")]
    for key in keys:
        model_parameters[key[12:]] = model_data.pop(key)
    model["parameters"] = model_parameters

    # the fit info is stored as a JSON object
    fit_info = model_data.pop("model_fit_info", None)
    if fit_info:
        model["fit_info"] = json.loads(fit_info) if isinstance(fit_info, str) else fit_info

    try:
        model_instance = model_from_dict(model)
    except KeyError as err:
        raise ParsingError(f"AIF model is missing a required parameter: {err}") from err
    missing_parameters = [
        name for name in model_instance.param_names if name not in model_parameters
    ]
    if missing_parameters:
        raise ParsingError(
            "AIF model is missing required parameters: " +
            ', '.join(f'_pygaps_model_param_{name}' for name in missing_parameters) + '.'
        )
    return ModelIsotherm(model=model_instance, **raw_dict)


# Shared helpers


def _unit_factor(unit_tag: str, unit: str) -> float:
    """Return the multiplier from an AIF unit to the intrinsic pyGAPS unit."""
    unit = str(unit).strip()
    if unit_tag == 'units_kinetic_diameter':
        factors = {'nm': 1.0, 'angstrom': 0.1, 'Å': 0.1}
        if unit in factors:
            return factors[unit]
    elif unit_tag == 'units_quadrupole_moment':
        factors = {
            'Debye·Å': 1.0,
            'Debye Å': 1.0,
            'D·Å': 1.0,
            'D Å': 1.0,
            '10^-26 esu cm^2': 1.0,
            '1e-26 esu cm^2': 1.0,
            'esu cm^2': 1e26,
            'C m^2': 299792458 / 1e-31,
            'e Å^2': 1.602176634e-39 * 299792458 / 1e-31,
        }
        if unit in factors:
            return factors[unit]
    elif unit_tag == 'units_enthalpy':
        parts = unit.split('/')
        if len(parts) == 2 and parts[0] in ('J', 'kJ') and parts[1] in ('mol', 'mmol', 'kmol'):
            energy = 0.001 if parts[0] == 'J' else 1.0
            return energy / _MOLAR_UNITS[parts[1]]
    elif unit_tag in ('units_density', 'units_molar_mass', 'units_molecular_weight'):
        parts = unit.split('/')
        # A ratio's conversion factor is the numerator factor divided by the
        # denominator factor, e.g. kg/m3 to g/cm3.
        denominator_units = (
            _VOLUME_UNITS if unit_tag == 'units_density' else {
                key: _MOLAR_UNITS[key]
                for key in ('mmol', 'mol', 'kmol')
            }
        )
        denominator_target = 'cm3' if unit_tag == 'units_density' else 'mol'
        if len(parts) == 2 and parts[0] in _MASS_UNITS and parts[1] in denominator_units:
            return c_unit(_MASS_UNITS, 1, parts[0],
                          'g') / c_unit(denominator_units, 1, parts[1], denominator_target)
    raise ParsingError(f"Unsupported {unit_tag} unit {unit!r}.")


def _validate_dependent_unit(unit_tag: str, unit: str):
    """Validate explicit units of quantities retained as metadata."""
    if unit_tag == 'units_time':
        try:
            time_scale(unit)
        except AFPParsingError as err:
            raise ParsingError(str(err)) from err
        return
    valid = True
    if unit_tag == 'units_mass':
        valid = unit in _MASS_UNITS
    elif unit_tag == 'units_pore_size':
        valid = unit in ('nm', 'angstrom', 'Å', 'um', 'µm', 'mm', 'cm', 'm')
    elif unit_tag in ('units_surface_area', 'units_pore_volume'):
        parts = str(unit).split('/')
        numerators = (
            'm2', 'cm2', 'mm2', 'nm2', 'Å2'
        ) if unit_tag == 'units_surface_area' else _VOLUME_UNITS
        denominators = set(_MASS_UNITS) | set(_VOLUME_UNITS) | {'mmol', 'mol', 'kmol'}
        valid = len(parts) == 2 and parts[0] in numerators and parts[1] in denominators
    if not valid:
        raise ParsingError(f"Unsupported {unit_tag} unit {unit!r}.")


def _temperature_from_aif(value, source_unit: str, target_unit: str):
    """Convert an AIF temperature to a pyGAPS temperature unit."""
    if parse_temperature_string(source_unit) == target_unit:
        return value
    # AFP provides a scale and offset to K, including units pyGAPS cannot store
    # directly, such as Fahrenheit. Then pyGAPS converts K to the target unit.
    scale, offset = temperature_scale(source_unit)
    return c_temperature(value * scale + offset, 'K', target_unit)


def _try_json_decode(value):
    """Decode a JSON-encoded string, returning the original value on failure."""
    if isinstance(value, str):
        try:
            return json.loads(value)
        except (json.JSONDecodeError, ValueError):
            # legacy pyGAPS wrote lists as space-separated values
            if value.startswith('[') and value.endswith(']'):
                try:
                    return [float(v) for v in value[1:-1].split()]
                except ValueError:
                    pass
            return value
    return value
