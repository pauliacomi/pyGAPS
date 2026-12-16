"""Generate the default sqlite database."""

import json
import sqlite3
from contextlib import closing
from importlib.resources import files as ir_files

import pygaps
from pygaps.parsing import sqlite as pgp_sqlite
from pygaps.utilities.exceptions import ParsingError
from pygaps.utilities.sqlite_db_pragmas import PRAGMAS
from pygaps.utilities.sqlite_utilities import db_execute_general as db_execute_general


def db_create(path: str, verbose: bool = False):
    """
    Create a database at a new path, atomically initializing its contents.

    An existing path is not overwritten.

    Parameters
    ----------
    path : str
        Path where the database is created.
    verbose : bool
        Print out extra information.

    """
    with open(path, 'xb'):
        pass

    seeded_adsorbates = []
    try:
        with closing(sqlite3.connect(path)) as connection, connection:
            connection.row_factory = sqlite3.Row
            cursor = connection.cursor()
            cursor.execute('PRAGMA foreign_keys = ON')
            cursor.execute('BEGIN')
            for pragma in PRAGMAS:
                cursor.execute(pragma)

            ads_props_json = ir_files('pygaps.data').joinpath('adsorbate_props.json').read_text(encoding='utf8')
            for ap_type in json.loads(ads_props_json):
                pgp_sqlite.adsorbate_property_type_to_db(ap_type, cursor=cursor, verbose=verbose)

            ads_json = ir_files('pygaps.data').joinpath('adsorbates.json').read_text(encoding='utf8')
            for ads in json.loads(ads_json):
                adsorbate = pygaps.Adsorbate(**ads)
                pgp_sqlite.adsorbate_to_db(adsorbate, cursor=cursor, verbose=verbose, _register=False)
                seeded_adsorbates.append(adsorbate)

            for iso_type in ('isotherm', 'pointisotherm', 'modelisotherm'):
                pgp_sqlite.isotherm_type_to_db({'type': iso_type}, cursor=cursor, verbose=verbose)
    except sqlite3.Error as err:
        raise ParsingError(f"Could not create database '{path}': {err}") from err

    pygaps.ADSORBATE_LIST.extend(seeded_adsorbates)
