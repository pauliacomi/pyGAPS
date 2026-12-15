"""The sql interface for data manipulation."""

import functools
import inspect
import json
import sqlite3

import numpy
import pandas

from pygaps import logger
from pygaps.core.adsorbate import Adsorbate
from pygaps.core.baseisotherm import BaseIsotherm
from pygaps.core.material import Material
from pygaps.core.modelisotherm import ModelIsotherm
from pygaps.core.pointisotherm import PointIsotherm
from pygaps.data import ADSORBATE_LIST
from pygaps.data import DATABASE
from pygaps.data import MATERIAL_LIST
from pygaps.modelling import model_from_dict
from pygaps.utilities.exceptions import ParsingError
from pygaps.utilities.hashgen import isotherm_to_hash
from pygaps.utilities.python_utilities import grouped
from pygaps.utilities.python_utilities import numpy_json_default
from pygaps.utilities.sqlite_utilities import build_delete
from pygaps.utilities.sqlite_utilities import build_insert
from pygaps.utilities.sqlite_utilities import build_select
from pygaps.utilities.sqlite_utilities import build_update
from pygaps.utilities.sqlite_utilities import check_SQL_bool
from pygaps.utilities.sqlite_utilities import find_SQL_python_type


def with_connection(func):
    """Contextmanager for sqlite connection."""
    signature = inspect.signature(func)

    @functools.wraps(func)
    def wrapper(*args, **kwargs):

        # If cursor exists we just move on
        if kwargs.get('cursor'):
            return func(*args, **kwargs)

        arguments = signature.bind(*args, **kwargs)
        db_path = arguments.arguments.get('db_path', DATABASE)
        db_path = db_path if db_path else DATABASE
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        post_commit = []

        try:
            # Get a cursor object
            cursor = conn.cursor()
            cursor.execute('PRAGMA foreign_keys = ON')
            ret = func(*args, **kwargs, cursor=cursor, _post_commit=post_commit)

        except sqlite3.IntegrityError as err:
            conn.rollback()
            raise ParsingError(err) from err

        except sqlite3.InterfaceError as err:
            conn.rollback()
            raise ParsingError(err) from err

        else:
            conn.commit()
            for registry, entity, mode in post_commit:
                if mode == 'overwrite' and entity in registry:
                    registry.remove(entity)
                if mode != 'if_missing' or entity not in registry:
                    registry.append(entity)

        finally:
            conn.close()

        return ret

    return wrapper


def _atomic_isotherm_insert(func):
    """Keep isotherm and referenced-record inserts in one transaction."""
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        cursor = kwargs['cursor']
        if not cursor.connection.in_transaction:
            cursor.execute('BEGIN')
        cursor.execute('SAVEPOINT pygaps_isotherm_insert')
        try:
            result = func(*args, **kwargs)
        except BaseException:
            cursor.execute('ROLLBACK TO SAVEPOINT pygaps_isotherm_insert')
            cursor.execute('RELEASE SAVEPOINT pygaps_isotherm_insert')
            raise
        cursor.execute('RELEASE SAVEPOINT pygaps_isotherm_insert')
        return result

    return wrapper


# ---------------------- General functions


def _has_isotherm_value_json(cursor: sqlite3.Cursor) -> bool:
    return any(row[1] == 'value_json' for row in cursor.execute('PRAGMA table_info(isotherm_properties)'))


@with_connection
def migrate_db(db_path: str = None, **kwargs: dict):
    """Migrate the database schema and point-isotherm IDs.

    Add JSON metadata storage without changing existing values, whose original
    types may already be lost. Migrate reproducible legacy point-isotherm IDs
    and retain aliases for old lookups. Both steps are atomic: an unreproducible
    or colliding ID rolls back the migration. A supplied cursor leaves commit
    or rollback to the caller.
    """
    cursor = kwargs['cursor']
    if not cursor.connection.in_transaction:
        cursor.execute('BEGIN')
    # Keep both migrations atomic without discarding earlier caller changes.
    cursor.execute('SAVEPOINT pygaps_db_migration')
    try:
        # Add typed metadata storage; legacy rows remain unchanged.
        if not _has_isotherm_value_json(cursor):
            cursor.execute('ALTER TABLE isotherm_properties ADD COLUMN value_json TEXT')
        # Upgrade point IDs and preserve legacy ID aliases.
        migrate_isotherm_ids(cursor=cursor)
        cursor.execute('RELEASE SAVEPOINT pygaps_db_migration')
    except BaseException:
        cursor.execute('ROLLBACK TO SAVEPOINT pygaps_db_migration')
        cursor.execute('RELEASE SAVEPOINT pygaps_db_migration')
        raise


def _resolve_isotherm_id(cursor: sqlite3.Cursor, iso_id: str) -> str:
    if cursor.execute('SELECT 1 FROM isotherms WHERE id = ?', (iso_id,)).fetchone():
        return iso_id
    if cursor.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'isotherm_id_aliases'"
    ).fetchone():
        row = cursor.execute('SELECT iso_id FROM isotherm_id_aliases WHERE old_id = ?', (iso_id,)).fetchone()
        if row:
            return row[0]
    return iso_id


@with_connection
def migrate_isotherm_ids(db_path: str = None, **kwargs: dict):
    """Migrate reproducible legacy point-isotherm IDs, retaining aliases.

    Records whose original IDs cannot be reproduced cause the entire migration
    to fail. A supplied cursor leaves commit or rollback to the caller.
    """
    cursor = kwargs['cursor'].connection.cursor()
    cursor.row_factory = sqlite3.Row
    if not cursor.connection.in_transaction:
        cursor.execute('BEGIN')
    cursor.execute('SAVEPOINT pygaps_id_migration')
    try:
        cursor.execute(
            'CREATE TABLE IF NOT EXISTS isotherm_id_aliases '
            '(old_id TEXT PRIMARY KEY, iso_id TEXT NOT NULL REFERENCES isotherms(id))'
        )
        rows = cursor.execute("SELECT id FROM isotherms WHERE iso_type = 'pointisotherm'").fetchall()
        existing_ids = {row['id'] for row in cursor.execute('SELECT id FROM isotherms')}
        aliases = {row['old_id'] for row in cursor.execute('SELECT old_id FROM isotherm_id_aliases')}
        changes = []
        targets = set()
        for row in rows:
            old_id = row['id']
            isotherm = isotherms_from_db(criteria={'id': old_id}, cursor=cursor, verbose=False)[0]
            new_id = isotherm.iso_id
            if old_id == new_id:
                continue
            if old_id != isotherm_to_hash(isotherm, version=1):
                raise ParsingError(f"Cannot reproduce legacy isotherm ID '{old_id}'; migration aborted.")
            if new_id in existing_ids or new_id in aliases or new_id in targets or old_id in aliases:
                raise ParsingError(f"Isotherm ID collision while migrating '{old_id}' to '{new_id}'.")
            changes.append((old_id, new_id))
            targets.add(new_id)

        cursor.execute('PRAGMA defer_foreign_keys = ON')
        for old_id, new_id in changes:
            cursor.execute('UPDATE isotherms SET id = ? WHERE id = ?', (new_id, old_id))
            cursor.execute('UPDATE isotherm_properties SET iso_id = ? WHERE iso_id = ?', (new_id, old_id))
            cursor.execute('UPDATE isotherm_data SET iso_id = ? WHERE iso_id = ?', (new_id, old_id))
            cursor.execute('INSERT INTO isotherm_id_aliases (old_id, iso_id) VALUES (?, ?)', (old_id, new_id))
        cursor.execute('RELEASE SAVEPOINT pygaps_id_migration')
    except BaseException:
        cursor.execute('ROLLBACK TO SAVEPOINT pygaps_id_migration')
        cursor.execute('RELEASE SAVEPOINT pygaps_id_migration')
        raise


def _upload_one_all_columns(
    cursor: sqlite3.Cursor,
    table_name: str,
    table_id: str,
    columns: str,
    input_dict: dict,
    overwrite: bool,
    print_string: bool,
    verbose: bool,
    **kwargs: dict,
):
    """Insert or overwrite a list of things in a table."""
    to_insert = [table_id] + columns

    if overwrite:
        sql_com = build_update(table=table_name, to_set=columns, where=[table_id])
    else:
        sql_com = build_insert(table=table_name, to_insert=to_insert)

    # Upload or modify data
    insert_dict = {key: input_dict.get(key) for key in to_insert}
    try:
        cursor.execute(sql_com, insert_dict)
    except sqlite3.Error as err:
        raise ParsingError(f"Error inserting dict {insert_dict}. Original error:\n {err}") from err

    if verbose:
        # Print success
        logger.info(f"{print_string} uploaded '{insert_dict.get(table_id)}'")


def _get_all_no_id(
    cursor: sqlite3.Cursor,
    table_name: str,
    table_id: str,
    print_string: bool,
    verbose: bool,
    **kwargs: dict,
):
    """Get all elements from a table as a dictionary, excluding id."""
    try:
        cursor.execute("""SELECT * FROM """ + table_name)
    except sqlite3.Error as err:
        raise ParsingError(f"Error getting data from {table_name}. Original error:\n {err}") from err

    values = []
    for row in cursor:
        val = dict(zip(row.keys(), row))
        val.pop(table_id)
        values.append(val)

    return values


def _delete_by_id(
    cursor: sqlite3.Cursor,
    table_name: str,
    table_id: str,
    element_id: str,
    print_string: bool,
    verbose: bool,
    **kwargs: dict,
):
    """Delete elements in a table by using their ID."""
    # Check if exists
    ids = cursor.execute(build_select(table=table_name, to_select=[table_id], where=[table_id]), {table_id: element_id}).fetchone()

    if ids is None:
        raise sqlite3.IntegrityError(f"Element to delete ({element_id}) does not exist in table {table_name}.")

    try:
        cursor.execute(build_delete(table=table_name, where=[table_id]), {table_id: element_id})
    except sqlite3.Error as err:
        raise ParsingError(f"Error deleting {element_id} from {table_name}. Original error:\n {err}") from err

    if verbose:
        # Print success
        logger.info(f"Success, deleted {print_string}: {element_id}")


# ---------------------- Adsorbates


@with_connection
def adsorbate_to_db(
    adsorbate: Adsorbate,
    db_path: str = None,
    autoinsert_properties: bool = True,
    overwrite: bool = False,
    verbose: bool = True,
    **kwargs: dict,
):
    """
    Upload an adsorbate to the database.

    If overwrite is set to true, the adsorbate is overwritten.
    Overwrite is done based on adsorbate.name

    Parameters
    ----------
    adsorbate : Adsorbate
        Adsorbate class to upload to the database.
    db_path : str, None
        Path to the database. If none is specified, internal database is used.
    overwrite : bool
        Whether to upload the adsorbate or overwrite it.
        WARNING: Overwrite is done on ALL fields.
    verbose : bool
        Extra information printed to console.

    """
    cursor = kwargs['cursor']

    # If we need to overwrite, we find the id of existing adsorbate.
    if overwrite:
        ids = cursor.execute(build_select(table='adsorbates', to_select=['id'], where=['name']), {'name': adsorbate.name}).fetchone()
        if ids is None:
            raise sqlite3.IntegrityError(f"Adsorbate to overwrite ({adsorbate.name}) does not exist in database.")
        ads_id = ids[0]

        # Delete existing properties
        try:
            _delete_by_id(
                cursor,
                'adsorbate_properties',
                'ads_id',
                ads_id,
                'adsorbate properties',
                verbose,
            )
        except sqlite3.IntegrityError:
            pass
    # If overwrite is not specified, we upload it to the adsorbates table
    else:
        cursor.execute(build_insert(table="adsorbates", to_insert=['name']), {'name': adsorbate.name})
        ads_id = cursor.lastrowid

    # Upload or modify data in the associated tables
    properties = adsorbate.to_dict()
    del properties['name']  # no need for this

    # Upload property types if needed
    if autoinsert_properties:
        prop_types = [
            p['type']
            for p in adsorbate_property_types_from_db(
                db_path=db_path,
                cursor=cursor,
            )
        ]
        for prop in properties.keys():
            if prop not in prop_types:
                adsorbate_property_type_to_db(
                    {'type': prop},
                    db_path=db_path,
                    cursor=cursor,
                )

    if properties:
        for prop, val in properties.items():
            sql_insert = build_insert(
                table='adsorbate_properties',
                to_insert=['ads_id', 'type', 'value'],
            )

            if not isinstance(val, (list, set, tuple)):
                val = [val]

            for vl in val:
                if isinstance(vl, numpy.generic):
                    vl = numpy_json_default(vl)
                try:
                    cursor.execute(sql_insert, {'ads_id': ads_id, 'type': prop, 'value': vl})
                except sqlite3.InterfaceError as err:
                    raise ParsingError(f"Cannot process property {prop}: {vl}. Original error:\n{err}") from err

    # Add to existing list
    if kwargs.get('_register', True) and '_post_commit' in kwargs:
        kwargs['_post_commit'].append((ADSORBATE_LIST, adsorbate, 'overwrite' if overwrite else 'append'))

    if verbose:
        # Print success
        logger.info(f"Adsorbate uploaded: '{adsorbate.name}'")


@with_connection
def adsorbates_from_db(
    db_path: str = None,
    verbose: bool = True,
    **kwargs: dict,
) -> "list[Adsorbate]":
    """
    Get database adsorbates and their properties.

    The number of adsorbates is usually small, so all can be
    loaded in memory at once.

    Parameters
    ----------
    db_path : str, None
        Path to the database. If none is specified, internal database is used.
    verbose : bool
        Extra information printed to console.

    Returns
    -------
    list
        list of Adsorbates
    """
    cursor = kwargs['cursor']

    # Execute the query
    cursor.execute("""SELECT * FROM 'adsorbates'""")
    rows = cursor.fetchall()

    # Get other data and create adsorbates
    adsorbates = []
    for row in rows:
        # Get all properties
        props = cursor.execute(
            build_select(table='adsorbate_properties', to_select=['type', 'value'], where=['ads_id']), {'ads_id': row['id']}
        ).fetchall()

        # Iterate for props
        adsorbate_params = {}
        for prop in props:
            if prop[0] in adsorbate_params:
                o = adsorbate_params[prop[0]]
                adsorbate_params[prop[0]] = (o if isinstance(o, list) else [o]) + [prop[1]]
            else:
                adsorbate_params[prop[0]] = prop[1]

        # Build adsorbate objects
        adsorbates.append(Adsorbate(row['name'], **adsorbate_params))

    # Print success
    if verbose:
        logger.info(f"Selected {len(adsorbates)} adsorbates")

    return adsorbates


@with_connection
def adsorbate_delete_db(
    adsorbate: Adsorbate,
    db_path: str = None,
    verbose: bool = True,
    **kwargs: dict,
):
    """
    Delete adsorbate from the database.

    Parameters
    ----------
    adsorbate : Adsorbate or str
        The Adsorbate class to delete or its name.
    db_path : str, None
        Path to the database. If none is specified, internal database is used.
    verbose : bool
        Extra information printed to console.
    """
    cursor = kwargs['cursor']

    # Get id of adsorbate
    ids = cursor.execute(
        build_select(table='adsorbates', to_select=['id'], where=['name']),
        {'name': adsorbate.name if isinstance(adsorbate, Adsorbate) else adsorbate},
    ).fetchone()
    if ids is None:
        raise sqlite3.IntegrityError("Adsorbate to delete does not exist in database.")
    ads_id = ids[0]

    try:
        # Delete data from adsorbate_properties table
        cursor.execute(build_delete(table='adsorbate_properties', where=['ads_id']), {'ads_id': ads_id})

        # Delete original name in adsorbates table
        cursor.execute(build_delete(table='adsorbates', where=['id']), {'id': ads_id})
    except sqlite3.Error as err:
        raise ParsingError("Could not delete adsorbate, are there still isotherms referencing it?") from err

    # Remove from existing list
    if adsorbate in ADSORBATE_LIST:
        ADSORBATE_LIST.remove(adsorbate)

    if verbose:
        # Print success
        logger.info(f"Adsorbate deleted: '{adsorbate}'")


@with_connection
def adsorbate_property_type_to_db(
    type_dict,
    db_path: str = None,
    overwrite: bool = False,
    verbose: bool = True,
    **kwargs: dict,
):
    """
    Upload an adsorbate property type.

    The type_dict takes the form of::

        {
            'type' : 'the_type',
            'unit': 'the_unit',
            'description': 'the_description'
        }

    Parameters
    ----------
    type_dict : dict
        A dictionary that contains property type.
    db_path : str, None
        Path to the database. If none is specified, internal database is used.
    overwrite : bool
        Whether to upload the property type or overwrite it.
        WARNING: Overwrite is done on ALL fields.
    verbose : bool
        Extra information printed to console.
    """
    _upload_one_all_columns(
        kwargs['cursor'],
        'adsorbate_properties_type',
        'type',
        ['unit', 'description'],
        type_dict,
        overwrite,
        'Property type',
        verbose,
    )


@with_connection
def adsorbate_property_types_from_db(
    db_path: str = None,
    verbose: bool = True,
    **kwargs: dict,
) -> "list[dict]":
    """
    Get all adsorbate property types.

    Parameters
    ----------
    db_path : str, None
        Path to the database. If none is specified, internal database is used.
    verbose : bool
        Extra information printed to console.

    Returns
    -------
    dict
        dict of property types
    """
    return _get_all_no_id(
        kwargs['cursor'],
        'adsorbate_properties_type',
        'id',
        'adsorbate property types',
        verbose,
    )


@with_connection
def adsorbate_property_type_delete_db(
    property_type,
    db_path: str = None,
    verbose: bool = True,
    **kwargs: dict,
):
    """
    Delete property type in the database.

    Parameters
    ----------
    property_type : str
        Name of the property type to delete.
    db_path : str, None
        Path to the database. If none is specified, internal database is used.
    verbose : bool
        Extra information printed to console.
    """
    _delete_by_id(
        kwargs['cursor'],
        'adsorbate_properties_type',
        'type',
        property_type,
        'adsorbate property types',
        verbose,
    )


# ---------------------- Materials


@with_connection
def material_to_db(
    material: Material,
    db_path: str = None,
    autoinsert_properties: bool = True,
    overwrite: bool = False,
    verbose: bool = True,
    **kwargs: dict,
):
    """
    Upload a material to the database.

    If overwrite is set to true, the material is overwritten.
    Overwrite is done based on material.name

    Parameters
    ----------
    material : Material
        Material class to upload to the database.
    db_path : str, None
        Path to the database. If none is specified, internal database is used.
    overwrite : bool
        Whether to upload the material or overwrite it.
        WARNING: Overwrite is done on ALL fields.
    verbose : bool
        Extra information printed to console.

    """
    cursor = kwargs['cursor']

    # If we need to overwrite, we find the id of existing adsorbate.
    if overwrite:
        ids = cursor.execute(
            build_select(
                table='materials',
                to_select=['id'],
                where=['name'],
            ),
            {'name': material.name},
        ).fetchone()
        if ids is None:
            raise sqlite3.IntegrityError(f"Material to overwrite ({material.name}) does not exist in database.")
        mat_id = ids[0]
        # Delete existing properties
        try:
            _delete_by_id(
                cursor,
                'material_properties',
                'mat_id',
                mat_id,
                'material properties',
                verbose,
            )
        except sqlite3.IntegrityError:
            pass
    # If overwrite is not specified, we upload it to the adsorbates table
    else:
        cursor.execute(build_insert(table="materials", to_insert=['name']), {'name': material.name})
        mat_id = cursor.lastrowid

    # Upload or modify data in material_properties table
    properties = material.to_dict()
    del properties['name']  # no need for this

    # Upload property types if needed
    if autoinsert_properties:
        prop_types = [
            p['type']
            for p in material_property_types_from_db(
                db_path=db_path,
                cursor=cursor,
            )
        ]
        for prop in properties.keys():
            if prop not in prop_types:
                material_property_type_to_db(
                    {'type': prop},
                    db_path=db_path,
                    cursor=cursor,
                )

    if properties:
        for prop, val in properties.items():
            sql_insert = build_insert(
                table='material_properties',
                to_insert=['mat_id', 'type', 'value'],
            )

            if not isinstance(val, (list, set, tuple)):
                val = [val]

            for vl in val:
                if isinstance(vl, numpy.generic):
                    vl = numpy_json_default(vl)
                try:
                    cursor.execute(sql_insert, {'mat_id': mat_id, 'type': prop, 'value': vl})
                except sqlite3.InterfaceError as err:
                    raise ParsingError(f"Cannot process property {prop}: {vl}. Original error:\n{err}") from err

    # Add to existing list
    if kwargs.get('_register', True) and '_post_commit' in kwargs:
        kwargs['_post_commit'].append((MATERIAL_LIST, material, 'overwrite' if overwrite else 'append'))

    if verbose:
        # Print success
        logger.info(f"Material uploaded: '{material.name}'")


@with_connection
def materials_from_db(
    db_path: str = None,
    verbose: bool = True,
    **kwargs: dict,
) -> "list[Material]":
    """
    Get all materials and their properties.

    The number of materials is usually small, so all can be loaded in memory at once.

    Parameters
    ----------
    db_path : str, None
        Path to the database. If none is specified, internal database is used.
    verbose : bool
        Extra information printed to console.

    Returns
    -------
    list
        list of Materials
    """
    cursor = kwargs['cursor']

    # Execute the query
    cursor.execute("""SELECT * FROM materials""")
    rows = cursor.fetchall()

    # Get other data and create materials
    materials = []
    for row in rows:
        material_params = dict(zip(row.keys(), row))

        # Get the extra data from the material_properties table
        cursor.execute(
            build_select(table='material_properties', to_select=['type', 'value'], where=['mat_id']), {'mat_id': material_params.pop('id')}
        )

        material_params.update({row[0]: row[1] for row in cursor})

        # Build material objects
        materials.append(Material(**material_params))

    if verbose:
        # Print success
        logger.info(f"Selected {len(materials)} materials")

    return materials


@with_connection
def material_delete_db(
    material: Material,
    db_path: str = None,
    verbose: bool = True,
    **kwargs: dict,
):
    """
    Delete material from the database.

    Parameters
    ----------
    material : Material or str
        Material class to upload to the database.
    db_path : str, None
        Path to the database. If none is specified, internal database is used.
    verbose : bool
        Extra information printed to console.
    """
    cursor = kwargs['cursor']

    # Get id of material
    mat_id = cursor.execute(
        build_select(table='materials', to_select=['id'], where=['name']),
        {
            'name': material.name if isinstance(material, Material) else material,
        },
    ).fetchone()
    if mat_id is None:
        raise sqlite3.IntegrityError("Material to delete does not exist in database.") from None
    mat_id = mat_id[0]

    # Delete data from material_properties table
    cursor.execute(build_delete(table='material_properties', where=['mat_id']), {'mat_id': mat_id})

    try:
        # Delete material info in materials table
        cursor.execute(build_delete(table='materials', where=['id']), {'id': mat_id})
    except sqlite3.Error as err:
        raise ParsingError("Could not delete material, are there still isotherms referencing it?") from err

    # Remove from existing list
    if material in MATERIAL_LIST:
        MATERIAL_LIST.remove(material)

    if verbose:
        # Print success
        logger.info(f"Material deleted: '{material.name if isinstance(material, Material) else material}'")


@with_connection
def material_property_type_to_db(
    type_dict: dict,
    db_path: str = None,
    overwrite: bool = False,
    verbose: bool = True,
    **kwargs: dict,
):
    """
    Upload a material property type.

    The type_dict takes the form of::

        {
            'type' : 'the_type',
            'unit': 'the_unit',
            'description': 'the_description'
        }

    Parameters
    ----------
    type_dict : dict
        A dictionary that contains property type.
    db_path : str, None
        Path to the database. If none is specified, internal database is used.
    overwrite : bool
        Whether to upload the property type or overwrite it.
        WARNING: Overwrite is done on ALL fields.
    verbose : bool
        Extra information printed to console.
    """
    _upload_one_all_columns(
        kwargs['cursor'],
        'material_properties_type',
        'type',
        ['unit', 'description'],
        type_dict,
        overwrite,
        'Material properties type',
        verbose,
    )


@with_connection
def material_property_types_from_db(
    db_path: str = None,
    verbose: bool = True,
    **kwargs: dict,
) -> "list[dict]":
    """
    Get all material property types.

    Parameters
    ----------
    db_path : str, None
        Path to the database. If none is specified, internal database is used.
    verbose : bool
        Extra information printed to console.

    Returns
    -------
    dict
        dict of property types
    """
    return _get_all_no_id(
        kwargs['cursor'],
        'material_properties_type',
        'id',
        'material property types',
        verbose,
    )


@with_connection
def material_property_type_delete_db(
    material_prop_type: dict,
    db_path: str = None,
    verbose: bool = True,
    **kwargs: dict,
):
    """
    Delete material property type in the database.

    Parameters
    ----------
    material_prop_type : str
        The type to delete.
    db_path : str, None
        Path to the database. If none is specified, internal database is used.
    verbose : bool
        Extra information printed to console.
    """
    _delete_by_id(
        kwargs['cursor'],
        'material_properties_type',
        'type',
        material_prop_type,
        'material property types',
        verbose,
    )


# ---------------------- Isotherms


@with_connection
@_atomic_isotherm_insert
def isotherm_to_db(
    isotherm: "BaseIsotherm | PointIsotherm | ModelIsotherm",
    db_path: str = None,
    autoinsert_material: bool = True,
    autoinsert_adsorbate: bool = True,
    verbose: bool = True,
    **kwargs: dict,
):
    """
    Upload isotherm to the database.

    If overwrite is set to true, the isotherm is overwritten.
    Overwrite is done based on isotherm.iso_id

    Parameters
    ----------
    isotherm : Isotherm
        Isotherm, PointIsotherm or ModelIsotherm to upload to the database.
    db_path : str, None
        Path to the database. If none is specified, internal database is used.
    autoinsert_material: bool, True
        Whether to automatically insert an isotherm material if it is not found
        in the database.
    autoinsert_adsorbate: bool, True
        Whether to automatically insert an isotherm adsorbate if it is not found
        in the database.
    verbose : bool, True
        Extra information printed to console.
    """
    cursor = kwargs['cursor']
    if not _has_isotherm_value_json(cursor):
        raise ParsingError(
            "The database needs an isotherm metadata migration. "
            "Call pygaps.parsing.sqlite.migrate_db(db_path=...) before writing isotherms."
        )
    for table, entity, enabled, insert, registry in (
        ('materials', isotherm.material, autoinsert_material, material_to_db, MATERIAL_LIST),
        ('adsorbates', isotherm.adsorbate, autoinsert_adsorbate, adsorbate_to_db, ADSORBATE_LIST),
    ):
        existing = cursor.execute(
            build_select(table=table, to_select=['id'], where=['name']), {'name': entity.name},
        ).fetchone()
        if existing is None:
            if not enabled:
                raise ParsingError(f"{table[:-1].capitalize()} '{entity.name}' is not in the target database and autoinsert is disabled.")
            insert(entity, db_path=db_path, cursor=cursor, verbose=False, _register=False)
            if '_post_commit' in kwargs:
                kwargs['_post_commit'].append((registry, entity, 'if_missing'))

    # The isotherm is going to be inserted into the database
    # Build upload dict
    iso_id = isotherm.iso_id
    if _resolve_isotherm_id(cursor, iso_id) != iso_id:
        raise ParsingError(f"Isotherm ID '{iso_id}' conflicts with a legacy ID alias.")
    if isinstance(isotherm, PointIsotherm):
        legacy_id = isotherm_to_hash(isotherm, version=1)
        if cursor.execute('SELECT 1 FROM isotherms WHERE id = ?', (legacy_id,)).fetchone():
            raise ParsingError(
                f"A legacy isotherm ID '{legacy_id}' may refer to this data. "
                "Call pygaps.parsing.sqlite.migrate_db(db_path=...) before inserting it."
            )
    upload_dict = {'id': iso_id}

    if isinstance(isotherm, PointIsotherm):
        upload_dict['iso_type'] = 'pointisotherm'
    elif isinstance(isotherm, ModelIsotherm):
        upload_dict['iso_type'] = 'modelisotherm'
    elif isinstance(isotherm, BaseIsotherm):
        upload_dict['iso_type'] = 'isotherm'
    else:
        raise ParsingError("Unknown isotherm type.")

    iso_dict = isotherm.to_dict()

    # attributes which are kept in the database
    upload_dict.update({param: iso_dict.pop(param, None) for param in BaseIsotherm._required_params})

    # Ensure material is correct
    material = upload_dict['material']
    if isinstance(material, dict):
        upload_dict['material'] = material['name']

    # Upload isotherm info to database
    db_columns = ["id", "iso_type"] + BaseIsotherm._required_params
    try:
        cursor.execute(build_insert(table='isotherms', to_insert=db_columns), upload_dict)
    except sqlite3.Error as err:
        raise ParsingError(
            f"""Error inserting isotherm "{upload_dict["id"]}" base properties. """
            f"""Ensure material "{upload_dict["material"]}", and adsorbate "{upload_dict["adsorbate"]}" """
            f"""exist in the database. Original error:\n {err}"""
        ) from err

    cursor.execute(
        build_insert(
            table='isotherm_properties',
            to_insert=['iso_id', 'type', 'value'],
        ),
        {'iso_id': iso_id, 'type': '_material', 'value': json.dumps(isotherm.material.to_dict(), default=numpy_json_default)},
    )

    # TODO insert multiple
    # Upload the other isotherm parameters
    for key in iso_dict:
        # Deal with bools
        val = iso_dict[key]
        if key == 'pressure_unit' and val is None and isotherm.pressure_mode.startswith('relative'):
            continue
        try:
            value_json = json.dumps(val, default=numpy_json_default)
        except (TypeError, ValueError) as err:
            raise ParsingError(f"Cannot serialize isotherm property '{key}' as JSON: {err}") from err
        val = json.loads(value_json)
        if val is None:
            val = 'null'  # Legacy value is NOT NULL; value_json retains the type.
        elif isinstance(val, bool):
            val = 'TRUE' if val else 'FALSE'
        elif isinstance(val, (dict, list)):
            val = value_json
        elif isinstance(val, int) and not -(2**63) <= val < 2**63:
            val = f'json:{value_json}'
        cursor.execute(
            build_insert(
                table='isotherm_properties',
                to_insert=['iso_id', 'type', 'value', 'value_json'],
            ),
            {'iso_id': iso_id, 'type': key, 'value': val, 'value_json': value_json},
        )

    # Then, the isotherm data/model will be uploaded into the data table

    # Build sql request
    sql_insert = build_insert(table='isotherm_data', to_insert=['iso_id', 'type', 'dtype', 'data'])

    if isinstance(isotherm, PointIsotherm):
        # Insert standard data fields:
        cursor.execute(
            sql_insert, {'iso_id': iso_id, 'type': 'pressure', 'dtype': 'float', 'data': json.dumps(isotherm.pressure().tolist())}
        )
        cursor.execute(sql_insert, {'iso_id': iso_id, 'type': 'loading', 'dtype': 'float', 'data': json.dumps(isotherm.loading().tolist())})
        # Persist the branch marker so the assignment survives the round trip.
        cursor.execute(
            sql_insert,
            {'iso_id': iso_id, 'type': 'branch', 'dtype': 'int', 'data': json.dumps(isotherm.data_raw['branch'].astype(int).tolist())},
        )
        # Update or insert other fields:
        for key in isotherm.other_keys:
            column = isotherm.other_data(key)
            values = column.tolist()
            values = [value.item() if isinstance(value, numpy.generic) else value for value in values]
            representative = next((value for value in values if value is not None), None)
            if representative is None:
                raise ParsingError(f"Cannot determine the type of empty or all-None supplementary column '{key}'.")
            try:
                dtype = find_SQL_python_type(representative)
                data = json.dumps(values)
            except (ParsingError, TypeError, ValueError, OverflowError) as err:
                raise ParsingError(f"Cannot serialize supplementary column '{key}': {err}") from err
            if isinstance(column, numpy.ndarray) and column.dtype.kind in 'biuf':
                dtype = f'numpy:{column.dtype.str}'
            cursor.execute(sql_insert, {'iso_id': iso_id, 'type': key, 'dtype': dtype, 'data': data})

    elif isinstance(isotherm, ModelIsotherm):
        # Insert model parameters
        cursor.execute(sql_insert, {'iso_id': iso_id, 'type': 'model', 'dtype': "dict", 'data': json.dumps(isotherm.model.to_dict())})

    if verbose:
        # Print success
        logger.info(f"Isotherm uploaded: '{isotherm.iso_id}'")


@with_connection
def isotherms_from_db(
    criteria: dict = None,
    db_path: str = None,
    verbose: bool = True,
    **kwargs: dict,
) -> "list[BaseIsotherm | PointIsotherm | ModelIsotherm]":
    """
    Get isotherms with the selected criteria from the database.

    Parameters
    ----------
    criteria : dict, None
        Equality filters for the isotherms table. Supported keys are 'id',
        'iso_type', 'material', 'adsorbate', and 'temperature'. For example,
        {'material': 'm1', 'temperature': 77}. Unknown keys raise ParsingError.
    db_path : str, None
        Path to the database. If none is specified, internal database is used.
    verbose : bool
        Extra information printed to console.

    Returns
    -------
    list
        list of Isotherms
    """
    cursor = kwargs['cursor']

    # Default value
    criteria = dict(criteria) if criteria else {}
    allowed_criteria = {'id', 'iso_type', *BaseIsotherm._required_params}
    for key in criteria:
        if key not in allowed_criteria:
            raise ParsingError(f"Invalid isotherm filter {key!r}. Supported filters: {', '.join(sorted(allowed_criteria))}.")
    if 'id' in criteria:
        criteria['id'] = _resolve_isotherm_id(cursor, criteria['id'])

    # Get isotherm info from database
    cursor.execute(build_select(table='isotherms', to_select="*", where=criteria.keys()), criteria)

    isotherms = []
    alldata = cursor.fetchall()
    has_value_json = _has_isotherm_value_json(cursor)

    for rows in grouped(alldata, 100):  # we are taking 100 isotherms at a time
        ids = tuple(row['id'] for row in rows)

        # Get isotherm properties from database
        cursor.execute(
            f"""SELECT iso_id, type, value{', value_json' if has_value_json else ''} FROM "isotherm_properties"
                WHERE iso_id IN ({','.join('?' * len(ids))});""",
            ids,
        )
        isotherm_props = cursor.fetchall()

        # Get the properties from the data table
        cursor.execute(
            f"""SELECT iso_id, type, dtype, data FROM "isotherm_data"
                WHERE iso_id IN ({','.join('?' * len(ids))});""",
            ids,
        )
        isotherm_data = cursor.fetchall()

        for row in rows:
            # Generate the isotherm parameters dictionary
            iso_params = dict(zip(row.keys(), row))
            iso_params.update({
                prop['type']: json.loads(prop['value_json']) if has_value_json and prop['value_json'] is not None
                else check_SQL_bool(prop['value'])
                for prop in isotherm_props if prop['iso_id'] == row['id']
            })
            iso_params.pop('id')
            iso_params.pop('iso_type')
            material = iso_params.pop('_material', None)
            if material is not None:
                snapshot = json.loads(material)
                iso_params['material'] = Material(snapshot.pop('name'))
                iso_params['material'].properties = snapshot

            # Generate the isotherm data/model
            if row['iso_type'] == 'pointisotherm':
                iso_data = pandas.DataFrame(
                    {data["type"]: json.loads(data["data"]) for data in isotherm_data if data["iso_id"] == row['id']}
                )
                for data in isotherm_data:
                    if data['iso_id'] != row['id'] or not data['dtype'].startswith('numpy:'):
                        continue
                    try:
                        dtype = numpy.dtype(data['dtype'][len('numpy:'):])
                        if dtype.kind not in 'biuf':
                            raise ValueError(f"Unsupported NumPy dtype {dtype}")
                        iso_data[data['type']] = iso_data[data['type']].astype(dtype)
                    except (TypeError, ValueError, OverflowError) as err:
                        raise ParsingError(f"Cannot restore supplementary column '{data['type']}': {err}") from err

                # build isotherm object
                isotherms.append(PointIsotherm(isotherm_data=iso_data, pressure_key="pressure", loading_key="loading", **iso_params))

            elif row['iso_type'] == 'modelisotherm':
                iso_model = model_from_dict(next(json.loads(data['data']) for data in isotherm_data if data["iso_id"] == row['id']))

                # build isotherm object
                isotherms.append(ModelIsotherm(model=iso_model, **iso_params))

            else:
                # build isotherm object
                isotherms.append(BaseIsotherm(**iso_params))

    if verbose:
        # Print success
        logger.info(f"Selected {len(isotherms)} isotherms")

    return isotherms


@with_connection
def isotherm_delete_db(
    iso_id: "str | BaseIsotherm | PointIsotherm | ModelIsotherm",
    db_path: str = None,
    verbose: bool = True,
    **kwargs: dict,
):
    """
    Delete isotherm in the database.

    Parameters
    ----------
    isotherm : Isotherm or Isotherm.iso_id
        The Isotherm object to delete from the database or its ID.
    db_path : str, None
        Path to the database. If none is specified, internal database is used.
    verbose : bool
        Extra information printed to console.
    """
    if isinstance(iso_id, BaseIsotherm):
        iso_id = iso_id.iso_id

    cursor = kwargs['cursor']
    iso_id = _resolve_isotherm_id(cursor, iso_id)

    # Check if isotherm exists
    ids = cursor.execute(build_select(table='isotherms', to_select=['id'], where=['id']), {'id': iso_id}).fetchone()

    if ids is None:
        raise sqlite3.IntegrityError("Isotherm to delete does not exist in database. Did you modify any parameters?")

    # Delete data from isotherm_data table
    cursor.execute(build_delete(table='isotherm_data', where=['iso_id']), {'iso_id': iso_id})

    # Delete properties from isotherm_properties table
    cursor.execute(build_delete(table='isotherm_properties', where=['iso_id']), {'iso_id': iso_id})

    if cursor.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'isotherm_id_aliases'"
    ).fetchone():
        cursor.execute('DELETE FROM isotherm_id_aliases WHERE iso_id = ?', (iso_id,))

    # Delete isotherm in isotherms table
    cursor.execute(build_delete(table='isotherms', where=['id']), {'id': iso_id})

    if verbose:
        # Print success
        logger.info(f"Isotherm deleted: '{iso_id}'")


@with_connection
def isotherm_type_to_db(
    type_dict: dict,
    db_path: str = None,
    overwrite: bool = False,
    verbose: bool = True,
    **kwargs: dict,
):
    """
    Upload an isotherm type.

    The type_dict takes the form of::

        {
            'type' : 'the_type',
            'unit': 'the_unit',
            'description': 'the_description'
        }

    Parameters
    ----------
    type_dict : dict
        A dictionary that contains isotherm type.
    db_path : str, None
        Path to the database. If none is specified, internal database is used.
    overwrite : bool
        Whether to upload the isotherm type or overwrite it.
        WARNING: Overwrite is done on ALL fields.
    verbose : bool
        Extra information printed to console.
    """
    _upload_one_all_columns(
        kwargs['cursor'],
        'isotherm_type',
        'type',
        ['description'],
        type_dict,
        overwrite,
        'Experiment type',
        verbose,
    )


@with_connection
def isotherm_types_from_db(
    db_path: str = None,
    verbose: bool = True,
    **kwargs: dict,
) -> "list[dict]":
    """
    Get all isotherm types.

    Parameters
    ----------
    db_path : str, None
        Path to the database. If none is specified, internal database is used.
    verbose : bool
        Extra information printed to console.

    Returns
    -------
    dict
        dict of isotherm types
    """
    return _get_all_no_id(
        kwargs['cursor'],
        'isotherm_type',
        'id',
        'isotherm types',
        verbose,
    )


@with_connection
def isotherm_type_delete_db(
    iso_type: str,
    db_path: str = None,
    verbose: bool = True,
    **kwargs: dict,
):
    """
    Delete isotherm type in the database.

    Parameters
    ----------
    iso_type : str
        The type to delete.
    db_path : str, None
        Path to the database. If none is specified, internal database is used.
    verbose : bool
        Extra information printed to console.
    """
    _delete_by_id(
        kwargs['cursor'],
        'isotherm_type',
        'type',
        iso_type,
        'isotherm types',
        verbose,
    )


@with_connection
def isotherm_property_type_to_db(
    type_dict: dict,
    db_path: str = None,
    overwrite: bool = False,
    verbose: bool = True,
    **kwargs: dict,
):
    """
    Upload a property type.

    The type_dict takes the form of::

        {
            'type' : 'the_type',
            'unit': 'the_unit',
            'description': 'the_description'
        }

    Parameters
    ----------
    type_dict : dict
        A dictionary that contains property type.
    db_path : str, None
        Path to the database. If none is specified, internal database is used.
    overwrite : bool
        Whether to upload the property type or overwrite it.
        WARNING: Overwrite is done on ALL fields.
    verbose : bool
        Extra information printed to console.
    """
    _upload_one_all_columns(
        kwargs['cursor'],
        'isotherm_properties_type',
        'type',
        ['unit', 'description'],
        type_dict,
        overwrite,
        'Experiment property type',
        verbose,
    )


@with_connection
def isotherm_property_types_from_db(
    db_path: str = None,
    verbose: bool = True,
    **kwargs: dict,
) -> "list[dict]":
    """
    Get all isotherm property types.

    Parameters
    ----------
    db_path : str, None
        Path to the database. If none is specified, internal database is used.
    verbose : bool
        Extra information printed to console.

    Returns
    -------
    dict
        dict of property types
    """
    return _get_all_no_id(
        kwargs['cursor'],
        'isotherm_properties_type',
        'id',
        'isotherm property types',
        verbose,
    )


@with_connection
def isotherm_property_type_delete_db(
    property_type: str,
    db_path: str = None,
    verbose: bool = True,
    **kwargs: dict,
):
    """
    Delete isotherm property type in the database.

    Parameters
    ----------
    property_type : str
        Property type to delete.
    db_path : str, None
        Path to the database. If none is specified, internal database is used.
    verbose : bool
        Extra information printed to console.
    """
    _delete_by_id(
        kwargs['cursor'],
        'isotherm_properties_type',
        'type',
        property_type,
        'isotherm property types',
        verbose,
    )
