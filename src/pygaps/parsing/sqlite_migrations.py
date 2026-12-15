"""Compatibility and migration helpers for pyGAPS SQLite databases."""

import re
import sqlite3

from pygaps.utilities.exceptions import ParsingError
from pygaps.utilities.hashgen import isotherm_to_hash


def _has_isotherm_value_json(cursor: sqlite3.Cursor) -> bool:
    return any(row[1] == 'value_json' for row in cursor.execute('PRAGMA table_info(isotherm_properties)'))


def _quote_sql_identifier(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _migrate_isotherm_child_tables(cursor: sqlite3.Cursor):
    tables = ('isotherm_properties', 'isotherm_data')
    reserved = {'isotherms', *tables}
    reserved.update(f'_pygaps_migrate_{table}' for table in tables)
    reserved.update(f'idx_{table}_iso_id' for table in tables)
    for row in cursor.execute('SELECT name, tbl_name, type FROM sqlite_temp_master').fetchall():
        if row[0].lower() in reserved or (row[2] == 'trigger' and row[1].lower() in tables):
            raise ParsingError(f"Temporary schema object '{row[0]}' conflicts with database migration.")

    legacy = []
    for table in tables:
        columns = cursor.execute(f'PRAGMA table_xinfo({_quote_sql_identifier(table)})').fetchall()
        iso_columns = [row for row in columns if row[1] == 'iso_id']
        if len(iso_columns) != 1 or iso_columns[0][2].upper() not in ('TEXT', 'INTEGER'):
            raise ParsingError(f"Unsupported iso_id column in '{table}'; migration aborted.")
        if iso_columns[0][2].upper() == 'INTEGER':
            legacy.append(table)

    # DROP TABLE can cascade through incoming foreign keys, even inside a transaction.
    for row in cursor.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall():
        source = row[0]
        for foreign_key in cursor.execute(f'PRAGMA foreign_key_list({_quote_sql_identifier(source)})').fetchall():
            target = foreign_key[2].lower()
            if target in legacy or target in {f'_pygaps_migrate_{table}' for table in legacy}:
                raise ParsingError(f"Table '{source}' references '{foreign_key[2]}'; child schema migration aborted.")

    for table in legacy:
        quoted_table = _quote_sql_identifier(table)
        column_info = cursor.execute(f'PRAGMA table_xinfo({quoted_table})').fetchall()
        primary_key = [row for row in column_info if row[5]]
        indexes = cursor.execute(f'PRAGMA index_list({quoted_table})').fetchall()
        if (
            len(primary_key) != 1
            or primary_key[0][1] != 'id'
            or primary_key[0][2].upper() != 'INTEGER'
            or any(row[3] == 'pk' for row in indexes)
        ):
            raise ParsingError(f"Unsupported primary key in '{table}'; migration aborted.")
        invalid = cursor.execute(
            f'SELECT 1 FROM {quoted_table} AS child WHERE NOT EXISTS '
            '(SELECT 1 FROM isotherms AS parent '
            'WHERE parent.id COLLATE BINARY = CAST(child.iso_id AS TEXT) COLLATE BINARY) LIMIT 1'
        ).fetchone()
        if invalid:
            raise ParsingError(f"Cannot recover an isotherm reference in '{table}'; migration aborted.")

        schema = cursor.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?",
            (table,),
        ).fetchone()[0]
        schema, count = re.subn(
            r'(?i)([(,]\s*(?:`iso_id`|"iso_id"|\[iso_id\]|iso_id)\s+)INTEGER(?=\s|,|\))',
            r'\1TEXT',
            schema,
        )
        if count != 1:
            raise ParsingError(f"Unsupported table definition for '{table}'; migration aborted.")

        temporary = f'_pygaps_migrate_{table}'
        if cursor.execute('SELECT 1 FROM sqlite_master WHERE name = ?', (temporary,)).fetchone():
            raise ParsingError(f"Migration table '{temporary}' already exists.")
        schema, count = re.subn(
            r'(?i)^\s*CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?'
            r'(?:"(?:[^"]|"")*"|`(?:[^`]|``)*`|\[[^\]]+\]|[^\s(]+)\s*(?=\()',
            f'CREATE TABLE {_quote_sql_identifier(temporary)} ',
            schema,
            count=1,
        )
        if count != 1:
            raise ParsingError(f"Unsupported table definition for '{table}'; migration aborted.")

        objects = cursor.execute(
            "SELECT sql FROM sqlite_master WHERE tbl_name = ? AND type IN ('index', 'trigger') AND sql IS NOT NULL ORDER BY type, name",
            (table,),
        ).fetchall()
        sequence = cursor.execute('SELECT seq FROM main.sqlite_sequence WHERE name = ?', (table,)).fetchone()
        columns = [row[1] for row in column_info if row[6] == 0]
        column_list = ', '.join(_quote_sql_identifier(column) for column in columns)
        expressions = ', '.join('CAST("iso_id" AS TEXT)' if column == 'iso_id' else _quote_sql_identifier(column) for column in columns)
        cursor.execute(schema)
        cursor.execute(f'INSERT INTO {_quote_sql_identifier(temporary)} ({column_list}) SELECT {expressions} FROM {quoted_table}')
        cursor.execute(f'DROP TABLE {quoted_table}')
        # A view referring to the original name is temporarily invalid between
        # DROP and RENAME; legacy mode avoids rewriting or rejecting that view.
        legacy_alter = cursor.execute('PRAGMA legacy_alter_table').fetchone()[0]
        try:
            cursor.execute('PRAGMA legacy_alter_table = ON')
            cursor.execute(f'ALTER TABLE {_quote_sql_identifier(temporary)} RENAME TO {quoted_table}')
        finally:
            cursor.execute(f'PRAGMA legacy_alter_table = {int(legacy_alter)}')
        for obj in objects:
            cursor.execute(obj[0])
        if sequence:
            if cursor.execute('SELECT 1 FROM main.sqlite_sequence WHERE name = ?', (table,)).fetchone():
                cursor.execute('UPDATE main.sqlite_sequence SET seq = ? WHERE name = ?', (sequence[0], table))
            else:
                cursor.execute('INSERT INTO main.sqlite_sequence (name, seq) VALUES (?, ?)', (table, sequence[0]))

    for table in tables:
        index = f'idx_{table}_iso_id'
        cursor.execute(f'CREATE INDEX IF NOT EXISTS {_quote_sql_identifier(index)} ON {_quote_sql_identifier(table)} (iso_id)')
        indexes = cursor.execute(f'PRAGMA index_list({_quote_sql_identifier(table)})').fetchall()
        info = cursor.execute(f'PRAGMA index_info({_quote_sql_identifier(index)})').fetchall()
        if not any(row[1] == index and not row[4] for row in indexes) or not info or info[0][2] != 'iso_id':
            raise ParsingError(f"Index '{index}' does not index '{table}.iso_id'; migration aborted.")
        plan = cursor.execute(
            f'EXPLAIN QUERY PLAN SELECT 1 FROM {_quote_sql_identifier(table)} INDEXED BY {_quote_sql_identifier(index)} WHERE iso_id = ?',
            ('',),
        ).fetchall()
        if not any('SEARCH' in row[3] for row in plan):
            raise ParsingError(f"Index '{index}' does not support '{table}.iso_id' lookups; migration aborted.")


def _migrate_db(cursor, migrate_isotherm_ids):
    if not cursor.connection.in_transaction:
        cursor.execute('BEGIN')
    # Keep migrations atomic without discarding earlier caller changes.
    cursor.execute('SAVEPOINT pygaps_db_migration')
    try:
        # Add typed metadata storage; legacy rows remain unchanged.
        if not _has_isotherm_value_json(cursor):
            cursor.execute('ALTER TABLE isotherm_properties ADD COLUMN value_json TEXT')
        # Align references and index child lookups.
        _migrate_isotherm_child_tables(cursor)
        # Upgrade point IDs and preserve legacy ID aliases.
        migrate_isotherm_ids(cursor=cursor)
        cursor.execute('RELEASE SAVEPOINT pygaps_db_migration')
    except BaseException:
        cursor.execute('ROLLBACK TO SAVEPOINT pygaps_db_migration')
        cursor.execute('RELEASE SAVEPOINT pygaps_db_migration')
        raise


def _migrate_isotherm_ids(cursor, isotherms_from_db):
    cursor = cursor.connection.cursor()
    cursor.row_factory = sqlite3.Row
    if not cursor.connection.in_transaction:
        cursor.execute('BEGIN')
    cursor.execute('SAVEPOINT pygaps_id_migration')
    try:
        cursor.execute(
            'CREATE TABLE IF NOT EXISTS isotherm_id_aliases (old_id TEXT PRIMARY KEY, iso_id TEXT NOT NULL REFERENCES isotherms(id))'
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
