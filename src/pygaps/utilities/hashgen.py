"""Isotherm hashing function."""

import hashlib
import json

from pandas.util import hash_pandas_object

import pygaps
from pygaps.utilities.python_utilities import numpy_json_default


def isotherm_to_hash(isotherm, version=2):
    """
    Convert an isotherm object to a unique hash.

    Parameters
    ----------
    isotherm : PointIsotherm
        Isotherm to be hashed.
    version : int
        Point-isotherm hash version. Version 1 is pre v5.0.

    Returns
    -------
    str
        A string with the Isotherm hash.
    """
    if version not in (1, 2):
        raise ValueError(f"Unknown isotherm hash version: {version}")

    # Isotherm properties
    raw_dict = isotherm.to_dict()

    # Isotherm data or model
    if isinstance(isotherm, pygaps.PointIsotherm):
        data = isotherm.data_raw.round(8)
        has_nested_data = False
        for column in data:
            values = data[column]
            if values.dtype == object and values.map(lambda value: isinstance(value, (list, dict))).any():
                has_nested_data = True
                # Encode strings as well, so they cannot collide with encoded lists or dictionaries.
                data[column] = values.map(
                    lambda value: json.dumps([value], sort_keys=True, allow_nan=False)
                    if isinstance(value, (list, dict, str)) else value
                )
        data_hash = str(hash_pandas_object(data).sum())
        raw_dict["data_hash"] = f'nested:{data_hash}' if has_nested_data else data_hash
        if version == 2:
            raw_dict["data_hash"] = {
                "version": 2,
                "values": raw_dict["data_hash"],
                "columns": [
                    'pressure' if column == isotherm.pressure_key else
                    'loading' if column == isotherm.loading_key else column
                    for column in data.columns
                ],
            }
    elif isinstance(isotherm, pygaps.ModelIsotherm):
        raw_dict["data_hash"] = isotherm.model.to_dict()

    md_hasher = hashlib.md5(json.dumps(raw_dict, sort_keys=True, default=numpy_json_default).encode('utf-8'))

    return md_hasher.hexdigest()
