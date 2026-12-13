"""
Parse to and from a CSV string/file format for isotherms.

The _parser_version variable documents any changes to the format,
and is used to check for any deprecations.

"""

import csv
import json
import math
import threading
from io import StringIO

import numpy
import pandas

from pygaps import logger
from pygaps.core.baseisotherm import BaseIsotherm
from pygaps.core.modelisotherm import ModelIsotherm
from pygaps.core.pointisotherm import PointIsotherm
from pygaps.modelling import model_from_dict
from pygaps.parsing import _PARSER_PRECISION
from pygaps.utilities.exceptions import ParsingError
from pygaps.utilities.string_utilities import _from_list
from pygaps.utilities.string_utilities import _to_string
from pygaps.utilities.string_utilities import cast_string

_parser_version = "5.0"
_csv_field_limit_lock = threading.Lock()
_data_schema_marker = '_pygaps_data_json:1'


def _json_data_value(value):
    """Convert supported point-data values to JSON without losing their types."""
    if isinstance(value, numpy.generic):
        value = value.item()
    if value is None or type(value) in (str, bool, int, float):
        return value
    if isinstance(value, list):
        return [_json_data_value(item) for item in value]
    if isinstance(value, dict) and all(isinstance(key, str) for key in value):
        return {key: _json_data_value(item) for key, item in value.items()}
    raise TypeError(f"unsupported value of type {type(value).__name__}")


def _dtype_name(dtype):
    if isinstance(dtype, pandas.StringDtype) and str(dtype) == 'string':
        return f'string[{dtype.storage}]'
    return str(dtype)


def _encode_supplementary_data(data, keys):
    schema = {}
    for key in keys:
        if not isinstance(key, str):
            raise ParsingError(f"CSV supplementary column names must be strings: {key!r}")
        column = data[key]
        dtype = column.dtype
        spec = {'dtype': _dtype_name(dtype), 'special': []}
        if isinstance(dtype, pandas.CategoricalDtype):
            try:
                spec['categories'] = _json_data_value(dtype.categories.tolist())
                spec['categories_dtype'] = _dtype_name(dtype.categories.dtype)
                spec['ordered'] = dtype.ordered
                json.dumps(spec['categories'], allow_nan=False)
            except (TypeError, ValueError) as err:
                raise ParsingError(f"Cannot serialize categories for CSV column '{key}': {err}") from err
        encoded = []
        for index, value in enumerate(column):
            try:
                special = None
                if value is pandas.NA:
                    special = ('pandas.NA', None)
                elif value is pandas.NaT:
                    special = ('pandas.NaT', None)
                elif isinstance(value, pandas.Timestamp):
                    special = ('timestamp', value.isoformat())
                elif isinstance(value, pandas.Timedelta):
                    special = ('timedelta', value.isoformat())
                elif isinstance(value, numpy.generic) and dtype == object:
                    scalar = _json_data_value(value)
                    if isinstance(scalar, float) and not math.isfinite(scalar):
                        scalar = 'nan' if math.isnan(scalar) else ('inf' if scalar > 0 else '-inf')
                    special = ('numpy', [value.dtype.str, scalar])
                elif isinstance(value, (float, numpy.floating)) and not math.isfinite(value):
                    special = ('float', 'nan' if math.isnan(value) else ('inf' if value > 0 else '-inf'))
                if special is not None:
                    spec['special'].append([index, *special])
                    value = None
                encoded.append(json.dumps(_json_data_value(value), allow_nan=False))
            except (TypeError, ValueError) as err:
                raise ParsingError(f"Cannot serialize CSV column '{key}' at row {index}: {err}") from err
        schema[key] = spec
        data[key] = encoded
    return schema


def _same_data_value(left, right):
    if type(left) is not type(right):
        return False
    if isinstance(left, (float, numpy.floating)) and math.isnan(left):
        return math.isnan(right)
    if isinstance(left, list):
        return len(left) == len(right) and all(_same_data_value(a, b) for a, b in zip(left, right))
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(_same_data_value(left[key], right[key]) for key in left)
    return left is right if left is pandas.NA or left is pandas.NaT else left == right


def _restore_supplementary_data(data, schema):
    expected = set(data.columns[2:]) - {'branch'}
    if not isinstance(schema, dict) or set(schema) != expected:
        raise ParsingError("CSV supplementary data schema does not match the data columns.")
    for key, spec in schema.items():
        if not isinstance(spec, dict) or not isinstance(spec.get('dtype'), str) or not isinstance(spec.get('special'), list):
            raise ParsingError(f"Invalid CSV data schema for column '{key}'.")
        try:
            values = [json.loads(value) for value in data[key]]
            seen = set()
            for entry in spec['special']:
                if not isinstance(entry, list) or len(entry) != 3:
                    raise ValueError("invalid special value")
                index, kind, payload = entry
                if type(index) is not int or index < 0 or index >= len(values) or index in seen or values[index] is not None:
                    raise ValueError("invalid special value position")
                seen.add(index)
                if kind == 'pandas.NA' and payload is None:
                    values[index] = pandas.NA
                elif kind == 'pandas.NaT' and payload is None:
                    values[index] = pandas.NaT
                elif kind == 'float' and payload in ('nan', 'inf', '-inf'):
                    values[index] = float(payload)
                elif kind == 'timestamp' and isinstance(payload, str):
                    values[index] = pandas.Timestamp(payload)
                elif kind == 'timedelta' and isinstance(payload, str):
                    values[index] = pandas.Timedelta(payload)
                elif kind == 'numpy' and isinstance(payload, list) and len(payload) == 2:
                    values[index] = numpy.dtype(payload[0]).type(payload[1])
                else:
                    raise ValueError("unknown special value")
            dtype = spec['dtype']
            if dtype == 'category':
                if type(spec['ordered']) is not bool:
                    raise ValueError("invalid categorical ordering")
                categories = pandas.Index(spec['categories'], dtype=spec['categories_dtype'])
                dtype = pandas.CategoricalDtype(categories=categories, ordered=spec['ordered'])
                if any(not pandas.isna(value) and value not in categories for value in values):
                    raise ValueError("value not present in categories")
            restored = pandas.Series(values, dtype=dtype)
            if not all(_same_data_value(a, b) for a, b in zip(values, restored.tolist())):
                raise ValueError("values cannot be represented without changing their types or contents")
            data[key] = restored
        except (KeyError, TypeError, ValueError, OverflowError) as err:
            raise ParsingError(f"Cannot parse CSV supplementary column '{key}': {err}") from err


def _read_metadata_records(raw_csv, separator):
    """Read metadata records and leave the stream after the section marker."""
    records = []
    line = ''
    # csv.field_size_limit is process-wide; restore it after parsing.
    with _csv_field_limit_lock:
        old_limit = csv.field_size_limit()
        limit = max(old_limit, len(raw_csv.getvalue()))
        if limit != old_limit:
            csv.field_size_limit(limit)
        try:
            reader = csv.reader(raw_csv, delimiter=separator)
            while True:
                start = raw_csv.tell()
                try:
                    record = next(reader)
                except StopIteration:
                    line = ''
                    break
                line = raw_csv.getvalue()[start:raw_csv.tell()].rstrip('\r\n')
                if line in ('', 'data:[pressure,loading,branch,(otherdata)]', 'model:[name and parameters]'):
                    break
                records.append(record)
        except csv.Error as err:
            raise ParsingError(f"Could not read CSV metadata: {err}") from err
        finally:
            if limit != old_limit and csv.field_size_limit() == limit:
                csv.field_size_limit(old_limit)
    return records, line


def isotherm_to_csv(isotherm, path=None, separator=','):
    """
    Convert isotherm into a CSV representation.

    If the path is specified, the isotherm is saved as a file,
    otherwise it is returned as a string.

    Parameters
    ----------
    isotherm : Isotherm
        Isotherm to be written to csv.
    path : str, None
        Path to the file to be written.
    separator : str, optional
        Separator used int the csv file. Defaults to '',''.

    Returns
    -------
    str: optional
        String representation of the CSV, if path not provided.

    """
    output = StringIO()

    iso_dict = isotherm.to_dict()

    # Parse material
    material = iso_dict['material']
    if isinstance(material, dict):
        iso_dict['material'] = material.pop('name')
        iso_dict.update({f"_material_{key}": val for key, val in material.items()})

    writer = csv.writer(output, delimiter=separator, lineterminator='\n')

    # version
    iso_dict.pop('file_version', None)
    writer.writerow(['file_version', _parser_version])

    # dictionary items
    for key, value in iso_dict.items():
        try:
            encoded = json.dumps(value)
        except (TypeError, ValueError) as err:
            raise ParsingError(f"Cannot serialize CSV metadata '{key}' as JSON: {err}") from err
        writer.writerow([key, encoded])

    if isinstance(isotherm, PointIsotherm):
        # We get data and replace adsorption terminology
        data = isotherm.data_raw.round(_PARSER_PRECISION).copy()
        schema = _encode_supplementary_data(data, isotherm.other_keys)
        data['branch'] = data['branch'].replace(0, 'ads').replace(1, 'des')

        output.write('data:[pressure,loading,branch,(otherdata)]\n')
        output.write(_data_schema_marker + '\n')
        output.write(json.dumps(schema, allow_nan=False) + '\n')
        data.to_csv(output, sep=separator, index=False, header=True)

    elif isinstance(isotherm, ModelIsotherm):
        output.write('model:[name and parameters]\n')
        output.write(('name' + separator + isotherm.model.name + '\n'))
        output.write(('pressure range' + separator + _to_string(isotherm.model.pressure_range) + '\n'))
        output.write(('loading range' + separator + _to_string(isotherm.model.loading_range) + '\n'))
        if isotherm.model.fit_info is not None:
            output.write('fit_info' + separator + json.dumps(isotherm.model.fit_info) + '\n')
        output.writelines([param + separator + str(isotherm.model.params[param]) + '\n' for param in isotherm.model.params])

    if path:
        with open(path, mode='w', newline='\n', encoding='utf-8') as file:
            file.write(output.getvalue())
    else:
        return output.getvalue()


def isotherm_from_csv(str_or_path, separator=',', **isotherm_parameters):
    """
    Load an isotherm from a CSV file.

    Parameters
    ----------
    str_or_path : str
        The isotherm in a CSV string format or a path
        to where one can be read.
    separator : str, optional
        Separator used int the csv file. Defaults to `,`.
    isotherm_parameters :
        Any other options to be overridden in the isotherm creation.

    Returns
    -------
    Isotherm
        The isotherm contained in the csv string or file.

    """
    try:
        with open(str_or_path, encoding='utf-8') as f:
            raw_csv = StringIO(f.read())
    except OSError:
        try:
            raw_csv = StringIO(str_or_path)
        except Exception as err:
            raise ParsingError("Could not parse CSV isotherm. The `str_or_path` is invalid or does not exist. ") from err

    # Inspect CSV records to identify version 5 without changing legacy parsing.
    records, line = _read_metadata_records(raw_csv, separator)

    version_value = next((record[1] for record in reversed(records) if len(record) == 2 and record[0] == 'file_version'), None)
    try:
        detected_version = float(version_value) if version_value is not None else None
    except ValueError:
        detected_version = None
    if detected_version is not None and not math.isfinite(detected_version):
        raise ParsingError(f"Invalid CSV file version: {version_value!r}.")
    if detected_version is not None and detected_version > float(_parser_version):
        raise ParsingError(
            f"CSV file version {version_value} is newer than supported version {_parser_version}; "
            "upgrade pyGAPS to read this file."
        )
    json_metadata = detected_version is not None and detected_version >= 5.0

    raw_dict = {}
    if json_metadata:
        for record in records:
            if len(record) != 2:
                raise ParsingError(f"CSV metadata must contain a key and value: {record!r}")
            key, val = record
            if key == 'file_version':
                raw_dict[key] = val
                continue
            try:
                raw_dict[key] = json.loads(val)
            except (TypeError, ValueError) as err:
                raise ParsingError(f"Invalid JSON for CSV metadata '{key}': {err}") from err
    else:
        raw_csv.seek(0)
        line = raw_csv.readline().rstrip()
        try:
            while not (line.startswith('data') or line.startswith('model') or line == ""):
                values = line.strip().split(sep=separator)

                if len(values) > 2:
                    raise ParsingError(f"The isotherm metadata {values} contains more than two values.")
                key, val = values
                raw_dict[key] = cast_string(val)
                line = raw_csv.readline().rstrip()
        except Exception as err:
            raise ParsingError(f"Could not parse CSV isotherm. The format may be wrong, check for errors in line {line}.") from err

    # version check
    version = raw_dict.pop("file_version", None)
    if version is not None:
        try:
            numeric_version = float(version)
        except (TypeError, ValueError) as err:
            raise ParsingError(f"Invalid CSV file version: {version!r}.") from err
        if not math.isfinite(numeric_version):
            raise ParsingError(f"Invalid CSV file version: {version!r}.")
        if numeric_version > float(_parser_version):
            raise ParsingError(
                f"CSV file version {version} is newer than supported version {_parser_version}; "
                "upgrade pyGAPS to read this file."
            )
    if version is None or numeric_version < 3.0:
        logger.warning(
            f"The file version is {version} while the parser uses version {_parser_version}. "
            "Strange things might happen, so double check your data."
        )

    # check if material needs parsing
    material = {}
    for key, val in raw_dict.items():
        if key.startswith("_material_"):
            material[key.replace("_material_", "")] = val
    if material:
        for key in material:
            raw_dict.pop("_material_" + key)
        material['name'] = raw_dict['material']
        raw_dict['material'] = material

    # Update dictionary with any user parameters
    raw_dict.update(isotherm_parameters)

    # Now read specific type of isotherm (Point, Model, Base)
    if line.startswith('data'):
        schema = None
        data_start = raw_csv.tell()
        if json_metadata and raw_csv.readline().rstrip('\r\n') == _data_schema_marker:
            try:
                schema = json.loads(raw_csv.readline())
            except ValueError as err:
                raise ParsingError(f"Invalid CSV supplementary data schema: {err}") from err
            if not isinstance(schema, dict) or not all(isinstance(key, str) for key in schema):
                raise ParsingError("Invalid CSV supplementary data schema.")
        else:
            raw_csv.seek(data_start)
        if schema is None:
            data = pandas.read_csv(raw_csv, sep=separator)
        else:
            data = pandas.read_csv(raw_csv, sep=separator, converters={key: str for key in schema})
            _restore_supplementary_data(data, schema)

        # process isotherm branches if they exist
        if 'branch' in data.columns:
            data['branch'] = data['branch'].apply(lambda x: 0 if x == 'ads' else 1)
        else:
            raw_dict['branch'] = 'guess'

        isotherm = PointIsotherm(isotherm_data=data, pressure_key=data.columns[0], loading_key=data.columns[1], **raw_dict)

    elif line.startswith('model'):
        model = {}
        line = raw_csv.readline().rstrip()
        model['name'] = line.split(sep=separator)[1]
        line = raw_csv.readline().rstrip()
        if line.split(sep=separator, maxsplit=1)[0] == 'rmse':
            model['rmse'] = float(line.split(sep=separator, maxsplit=1)[1])
            line = raw_csv.readline().rstrip()
        model['pressure_range'] = _from_list(line.split(sep=separator)[1])
        line = raw_csv.readline().rstrip()
        model['loading_range'] = _from_list(line.split(sep=separator)[1])
        line = raw_csv.readline().rstrip()
        model['parameters'] = {}
        while line != "":
            key, value = line.split(sep=separator, maxsplit=1)
            if key == 'fit_info':
                model['fit_info'] = json.loads(value)
            else:
                model['parameters'][key] = float(value)
            line = raw_csv.readline().rstrip()

        isotherm = ModelIsotherm(
            model=model_from_dict(model),
            **raw_dict,
        )

    else:
        isotherm = BaseIsotherm(**raw_dict)

    return isotherm
