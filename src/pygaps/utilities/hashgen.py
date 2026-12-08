"""Isotherm hashing function."""

import hashlib
import json

from pandas.util import hash_pandas_object

import pygaps


def isotherm_to_hash(isotherm):
    """
    Convert an isotherm object to a unique hash.

    Parameters
    ----------
    isotherm : PointIsotherm
        Isotherm to be hashed.

    Returns
    -------
    str
        A string with the Isotherm hash.
    """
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
    elif isinstance(isotherm, pygaps.ModelIsotherm):
        raw_dict["data_hash"] = isotherm.model.to_dict()

    md_hasher = hashlib.md5(json.dumps(raw_dict, sort_keys=True).encode('utf-8'))

    return md_hasher.hexdigest()
