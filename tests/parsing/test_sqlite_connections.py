"""Independent regression tests for SQLite connection routing."""

import re
import shutil
import sqlite3

import numpy
import pandas
import pytest

import pygaps
from pygaps.parsing import sqlite as pgsql
from pygaps.utilities import sqlite_db_creator
from pygaps.utilities.exceptions import ParsingError
from pygaps.utilities.hashgen import isotherm_to_hash


@pytest.fixture
def database_copies(tmp_path, monkeypatch):
    default = tmp_path / 'default.db'
    external = tmp_path / 'external.db'
    for path in (default, external):
        shutil.copyfile(pygaps.DATABASE, path)
    monkeypatch.setattr(pgsql, 'DATABASE', default)
    return default, external


@pytest.fixture
def legacy_child_database(tmp_path):
    path = tmp_path / 'legacy-child.db'
    sqlite_db_creator.db_create(path)
    with sqlite3.connect(path) as connection:
        for table in ('isotherm_properties', 'isotherm_data'):
            sql = connection.execute(
                "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?",
                (table,),
            ).fetchone()[0]
            legacy_sql, replacements = re.subn(r'(`iso_id`\s+)(TEXT|INTEGER)', r'\1INTEGER', sql, count=1)
            assert replacements == 1
            connection.execute(f'DROP TABLE "{table}"')
            connection.execute(legacy_sql)
    return path


def _assert_isotherm_child_schema(connection):
    for table in ('isotherm_properties', 'isotherm_data'):
        columns = {row[1]: row[2] for row in connection.execute(f'PRAGMA table_info("{table}")')}
        assert columns['iso_id'] == 'TEXT'
        plan = connection.execute(f'EXPLAIN QUERY PLAN SELECT * FROM "{table}" WHERE iso_id = ?', ('test',)).fetchall()
        assert any('SEARCH' in row[3] and 'INDEX' in row[3] for row in plan)


@pytest.mark.parsing
def test_packaged_database_uses_text_isotherm_references_and_indexes():
    with sqlite3.connect(pygaps.DATABASE.resolve().as_uri() + '?mode=ro', uri=True) as connection:
        _assert_isotherm_child_schema(connection)


@pytest.mark.parsing
@pytest.mark.parametrize('migrated', [False, True])
def test_database_uses_text_isotherm_references_and_indexes(tmp_path, legacy_child_database, migrated):
    if migrated:
        path = legacy_child_database
        pgsql.migrate_db(db_path=path)
    else:
        path = tmp_path / 'new-child-schema.db'
        sqlite_db_creator.db_create(path)
    with sqlite3.connect(path) as connection:
        connection.execute('PRAGMA foreign_keys = ON')
        _assert_isotherm_child_schema(connection)
        connection.execute("INSERT INTO materials (name) VALUES ('schema-material')")
        adsorbate = connection.execute('SELECT name FROM adsorbates LIMIT 1').fetchone()[0]
        iso_id = '00000000000000000000000000000001'
        connection.execute(
            'INSERT INTO isotherms (id, iso_type, material, adsorbate, temperature) VALUES (?, ?, ?, ?, ?)',
            (iso_id, 'pointisotherm', 'schema-material', adsorbate, 77),
        )
        connection.execute(
            "INSERT INTO isotherm_properties (iso_id, type, value) VALUES (?, 'test', 'value')",
            (iso_id,),
        )
        connection.execute(
            "INSERT INTO isotherm_data (iso_id, type, dtype, data) VALUES (?, 'pressure', 'float', '[1]')",
            (iso_id,),
        )
        assert connection.execute('PRAGMA foreign_key_check').fetchall() == []


@pytest.mark.parsing
def test_migrate_child_schema_preserves_data_and_schema_objects(legacy_child_database):
    path = legacy_child_database
    isotherm = pygaps.PointIsotherm(
        pressure=[1, 2],
        loading=[2, 3],
        material='schema-migration',
        adsorbate='nitrogen',
        temperature=77,
        branch='ads',
    )
    pgsql.isotherm_to_db(isotherm, db_path=path, verbose=False)
    with sqlite3.connect(path) as connection:
        connection.execute("ALTER TABLE isotherm_data ADD COLUMN note TEXT DEFAULT 'kept'")
        connection.execute('CREATE INDEX custom_data_type ON isotherm_data(type)')
        connection.execute('CREATE TABLE data_audit (iso_id TEXT)')
        connection.execute(
            'CREATE TRIGGER custom_data_trigger AFTER INSERT ON isotherm_data BEGIN INSERT INTO data_audit VALUES (NEW.iso_id); END'
        )
        connection.execute('CREATE VIEW custom_data_view AS SELECT iso_id, note FROM isotherm_data')
        connection.execute(
            "INSERT INTO isotherm_data (id, iso_id, type, dtype, data) VALUES (500, ?, 'temporary', 'int', '[]')",
            (isotherm.iso_id,),
        )
        connection.execute('DELETE FROM isotherm_data WHERE id = 500')
        connection.execute(
            "INSERT INTO isotherm_properties (id, iso_id, type, value) VALUES (700, ?, 'temporary', 1)",
            (isotherm.iso_id,),
        )
        connection.execute('DELETE FROM isotherm_properties WHERE id = 700')
        before = {
            table: connection.execute(f'SELECT * FROM "{table}" ORDER BY id').fetchall()
            for table in ('isotherm_properties', 'isotherm_data')
        }
    pgsql.migrate_db(db_path=path)
    pgsql.migrate_db(db_path=path)
    assert pgsql.isotherms_from_db(criteria={'id': isotherm.iso_id}, db_path=path, verbose=False)
    with sqlite3.connect(path) as connection:
        connection.execute('PRAGMA foreign_keys = ON')
        _assert_isotherm_child_schema(connection)
        for table, rows in before.items():
            assert connection.execute(f'SELECT * FROM "{table}" ORDER BY id').fetchall() == rows
        assert connection.execute("SELECT name FROM sqlite_master WHERE name = 'custom_data_type'").fetchone()
        assert connection.execute('SELECT COUNT(*) FROM custom_data_view').fetchone()[0] == len(before['isotherm_data'])
        connection.execute(
            "INSERT INTO isotherm_data (iso_id, type, dtype, data) VALUES (?, 'new', 'int', '[]')",
            (isotherm.iso_id,),
        )
        connection.execute(
            "INSERT INTO isotherm_properties (iso_id, type, value) VALUES (?, 'new', 1)",
            (isotherm.iso_id,),
        )
        assert connection.execute('SELECT MAX(id) FROM isotherm_data').fetchone()[0] > 500
        assert connection.execute('SELECT MAX(id) FROM isotherm_properties').fetchone()[0] > 700
        assert connection.execute('SELECT COUNT(*) FROM data_audit').fetchone()[0] == 2
        assert connection.execute('PRAGMA foreign_key_check').fetchall() == []


@pytest.mark.parsing
@pytest.mark.parametrize('legacy_alter', [0, 1])
def test_migrate_child_schema_cursor_can_roll_back(legacy_child_database, legacy_alter):
    with sqlite3.connect(legacy_child_database) as connection:
        connection.execute('PRAGMA foreign_keys = ON')
        connection.execute(f'PRAGMA legacy_alter_table = {legacy_alter}')
        pgsql.migrate_db(cursor=connection.cursor())
        _assert_isotherm_child_schema(connection)
        assert connection.execute('PRAGMA legacy_alter_table').fetchone()[0] == legacy_alter
        connection.rollback()
        for table in ('isotherm_properties', 'isotherm_data'):
            assert dict((row[1], row[2]) for row in connection.execute(f'PRAGMA table_info("{table}")'))['iso_id'] == 'INTEGER'
            indexes = [row[1] for row in connection.execute(f'PRAGMA index_list("{table}")')]
            assert f'idx_{table}_iso_id' not in indexes


@pytest.mark.parsing
def test_migrate_child_schema_recovers_exact_numeric_reference(legacy_child_database):
    with sqlite3.connect(legacy_child_database) as connection:
        connection.execute("INSERT INTO materials (name) VALUES ('numeric-reference')")
        adsorbate = connection.execute('SELECT name FROM adsorbates LIMIT 1').fetchone()[0]
        connection.execute(
            'INSERT INTO isotherms (id, iso_type, material, adsorbate, temperature) VALUES (?, ?, ?, ?, ?)',
            ('1', 'isotherm', 'numeric-reference', adsorbate, 77),
        )
        connection.execute(
            "INSERT INTO isotherm_data (iso_id, type, dtype, data) VALUES ('1', 'pressure', 'int', '[]')",
        )
        assert connection.execute('SELECT iso_id FROM isotherm_data').fetchone()[0] == 1
    pgsql.migrate_db(db_path=legacy_child_database)
    with sqlite3.connect(legacy_child_database) as connection:
        assert connection.execute('SELECT iso_id, typeof(iso_id) FROM isotherm_data').fetchone() == ('1', 'text')
        assert connection.execute('PRAGMA foreign_key_check').fetchall() == []


@pytest.mark.parsing
def test_migrate_child_schema_rejects_unrecoverable_reference(legacy_child_database):
    with sqlite3.connect(legacy_child_database) as connection:
        connection.execute("INSERT INTO materials (name) VALUES ('unrecoverable')")
        adsorbate = connection.execute('SELECT name FROM adsorbates LIMIT 1').fetchone()[0]
        iso_id = '00000000000000000000000000000001'
        connection.execute(
            'INSERT INTO isotherms (id, iso_type, material, adsorbate, temperature) VALUES (?, ?, ?, ?, ?)',
            (iso_id, 'isotherm', 'unrecoverable', adsorbate, 77),
        )
        connection.execute(
            "INSERT INTO isotherm_data (iso_id, type, dtype, data) VALUES (?, 'pressure', 'int', '[]')",
            (iso_id,),
        )
    with pytest.raises(ParsingError, match='reference'):
        pgsql.migrate_db(db_path=legacy_child_database)
    with sqlite3.connect(legacy_child_database) as connection:
        assert connection.execute('SELECT iso_id FROM isotherm_data').fetchone()[0] == 1
        assert dict((row[1], row[2]) for row in connection.execute('PRAGMA table_info(isotherm_data)'))['iso_id'] == 'INTEGER'


@pytest.mark.parsing
def test_migrate_child_schema_rejects_incoming_foreign_keys(legacy_child_database):
    with sqlite3.connect(legacy_child_database) as connection:
        connection.execute('CREATE TABLE dependent (data_id INTEGER REFERENCES isotherm_data(id) ON DELETE CASCADE)')
    with pytest.raises(ParsingError, match='dependent'):
        pgsql.migrate_db(db_path=legacy_child_database)
    with sqlite3.connect(legacy_child_database) as connection:
        assert dict((row[1], row[2]) for row in connection.execute('PRAGMA table_info(isotherm_data)'))['iso_id'] == 'INTEGER'


@pytest.mark.parsing
@pytest.mark.parametrize('definition', ['type', 'iso_id COLLATE NOCASE'])
def test_migrate_child_schema_rejects_conflicting_index(legacy_child_database, definition):
    with sqlite3.connect(legacy_child_database) as connection:
        connection.execute(f'CREATE INDEX idx_isotherm_data_iso_id ON isotherm_data({definition})')
    with pytest.raises(ParsingError, match='does not'):
        pgsql.migrate_db(db_path=legacy_child_database)
    with sqlite3.connect(legacy_child_database) as connection:
        assert connection.execute("SELECT 1 FROM sqlite_master WHERE name = 'idx_isotherm_data_iso_id'").fetchone()
        assert dict((row[1], row[2]) for row in connection.execute('PRAGMA table_info(isotherm_data)'))['iso_id'] == 'INTEGER'


@pytest.mark.parsing
def test_migrate_child_schema_rejects_temporary_trigger(legacy_child_database):
    with sqlite3.connect(legacy_child_database) as connection:
        connection.execute('CREATE TEMP TRIGGER temp_data_trigger AFTER INSERT ON main.isotherm_data BEGIN SELECT 1; END')
        with pytest.raises(ParsingError, match='temp_data_trigger'):
            pgsql.migrate_db(cursor=connection.cursor())
        assert connection.execute("SELECT 1 FROM sqlite_temp_master WHERE name = 'temp_data_trigger'").fetchone()
        assert dict((row[1], row[2]) for row in connection.execute('PRAGMA table_info(isotherm_data)'))['iso_id'] == 'INTEGER'


@pytest.mark.parsing
def test_db_create_refuses_existing_path(tmp_path):
    path = tmp_path / 'existing.db'
    with sqlite3.connect(path) as connection:
        connection.execute('CREATE TABLE saved (value TEXT)')
        connection.execute("INSERT INTO saved VALUES ('keep')")
    with pytest.raises(FileExistsError):
        sqlite_db_creator.db_create(path)
    with sqlite3.connect(path) as connection:
        assert connection.execute('SELECT value FROM saved').fetchall() == [('keep',)]
        assert connection.execute("SELECT COUNT(*) FROM sqlite_master WHERE name = 'adsorbates'").fetchone()[0] == 0


@pytest.mark.parsing
def test_db_create_refuses_existing_empty_file(tmp_path):
    path = tmp_path / 'empty.db'
    path.touch()
    with pytest.raises(FileExistsError):
        sqlite_db_creator.db_create(path)
    assert path.stat().st_size == 0


@pytest.mark.parsing
def test_db_create_seeds_database_and_registers_after_commit(tmp_path):
    path = tmp_path / 'new.db'
    adsorbates_before = list(pygaps.ADSORBATE_LIST)
    sqlite_db_creator.db_create(path)
    with sqlite3.connect(path) as connection:
        names = {row[0] for row in connection.execute('SELECT name FROM adsorbates')}
        types = {row[0] for row in connection.execute('SELECT type FROM isotherm_type')}
    assert names
    assert types == {'isotherm', 'pointisotherm', 'modelisotherm'}
    added = pygaps.ADSORBATE_LIST[len(adsorbates_before):]
    assert {item.name for item in added} == names
    assert [id(item) for item in pygaps.ADSORBATE_LIST[:len(adsorbates_before)]] == [id(item) for item in adsorbates_before]


@pytest.mark.parsing
@pytest.mark.parametrize('stage', ['schema', 'seed', 'commit'])
def test_db_create_failure_rolls_back(tmp_path, monkeypatch, stage):
    path = tmp_path / 'failed.db'
    adsorbates_before = list(pygaps.ADSORBATE_LIST)
    if stage == 'schema':
        monkeypatch.setattr(sqlite_db_creator, 'PRAGMAS', [sqlite_db_creator.PRAGMAS[0], 'INVALID SQL'])
    elif stage == 'seed':
        def fail_seed(*args, **kwargs):
            assert [id(item) for item in pygaps.ADSORBATE_LIST] == [id(item) for item in adsorbates_before]
            raise ParsingError('seed failure')

        monkeypatch.setattr(pgsql, 'isotherm_type_to_db', fail_seed)
    else:
        insert_type = pgsql.isotherm_type_to_db

        def fail_commit(*args, **kwargs):
            insert_type(*args, **kwargs)
            cursor = kwargs['cursor']
            cursor.execute('PRAGMA defer_foreign_keys = ON')
            cursor.execute(
                "INSERT INTO isotherm_properties (iso_id, type, value) VALUES ('missing', 'test', 'test')"
            )

        monkeypatch.setattr(pgsql, 'isotherm_type_to_db', fail_commit)
    with pytest.raises(ParsingError):
        sqlite_db_creator.db_create(path)
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall() == []
    assert [id(item) for item in pygaps.ADSORBATE_LIST] == [id(item) for item in adsorbates_before]


@pytest.mark.parsing
@pytest.mark.parametrize('positional', [True, False])
def test_database_path_routes_all_operations(database_copies, positional):
    default, external = database_copies
    material = pygaps.Material('connection-routing-test')
    args, kwargs = ((external,), {}) if positional else ((), {'db_path': external})

    pgsql.material_to_db(material, *args, **kwargs)
    assert material in pgsql.materials_from_db(*args, **kwargs)
    assert material not in pgsql.materials_from_db(db_path=default)
    pgsql.material_delete_db(material, *args, **kwargs)
    assert material not in pgsql.materials_from_db(*args, **kwargs)


@pytest.mark.parsing
def test_supplied_cursor_does_not_open_another_connection(database_copies, monkeypatch):
    _, external = database_copies
    with sqlite3.connect(external) as connection:
        connection.row_factory = sqlite3.Row
        cursor = connection.cursor()

        def unexpected_connection(*args, **kwargs):
            pytest.fail('A supplied cursor must be reused.')

        monkeypatch.setattr(pgsql.sqlite3, 'connect', unexpected_connection)
        material = pygaps.Material('cursor-routing-test')
        pgsql.material_to_db(material, external, cursor=cursor)
        assert material in pgsql.materials_from_db(external, cursor=cursor)


@pytest.mark.parsing
@pytest.mark.parametrize('key', ['unknown', 'type', 'material OR 1 = 1 -- ', 'material; DROP TABLE isotherms; --', 1])
def test_isotherm_filter_rejects_invalid_keys(database_copies, key):
    _, external = database_copies
    with pytest.raises(ParsingError, match='Invalid isotherm filter'):
        pgsql.isotherms_from_db(criteria={key: 'missing'}, db_path=external, verbose=False)


@pytest.mark.parsing
def test_isotherm_filter_accepts_supported_columns_and_parameterizes_values(database_copies):
    _, external = database_copies
    isotherm = pygaps.PointIsotherm(
        pressure=[1, 2], loading=[1, 2], material='filter-material',
        adsorbate='filter-adsorbate', temperature=77, branch='ads',
    )
    pgsql.isotherm_to_db(isotherm, db_path=external, verbose=False)
    criteria = {
        'id': isotherm.iso_id, 'iso_type': 'pointisotherm', 'material': 'filter-material',
        'adsorbate': 'filter-adsorbate', 'temperature': 77,
    }
    results = pgsql.isotherms_from_db(criteria=criteria, db_path=external, verbose=False)
    assert [result.iso_id for result in results] == [isotherm.iso_id]
    assert not pgsql.isotherms_from_db(
        criteria={'material': "filter-material' OR 1 = 1 --"}, db_path=external, verbose=False,
    )


@pytest.mark.parsing
@pytest.mark.parametrize('registered, present', [(True, False), (False, True), (False, False)])
def test_isotherm_autoinsert_uses_target_database(database_copies, registered, present):
    _, external = database_copies
    material = pygaps.Material('autoinsert-material', store=registered)
    adsorbate = pygaps.Adsorbate('autoinsert-adsorbate', store=registered)
    isotherm = pygaps.PointIsotherm(
        pressure=[1, 2], loading=[1, 2], material=material,
        adsorbate=adsorbate, temperature=77, branch='ads',
    )
    if present:
        with sqlite3.connect(external) as connection:
            connection.execute('INSERT INTO materials (name) VALUES (?)', (material.name,))
            connection.execute('INSERT INTO adsorbates (name) VALUES (?)', (adsorbate.name,))
    materials_before = list(pygaps.MATERIAL_LIST)
    adsorbates_before = list(pygaps.ADSORBATE_LIST)

    pgsql.isotherm_to_db(isotherm, db_path=external, verbose=False)
    with sqlite3.connect(external) as connection:
        for table, name in [('materials', material.name), ('adsorbates', adsorbate.name)]:
            assert connection.execute(f'SELECT COUNT(*) FROM {table} WHERE name = ?', (name,)).fetchone()[0] == 1
        assert connection.execute('SELECT COUNT(*) FROM isotherms WHERE id = ?', (isotherm.iso_id,)).fetchone()[0] == 1
    expected_materials = materials_before + ([isotherm.material] if not registered and not present else [])
    expected_adsorbates = adsorbates_before + ([isotherm.adsorbate] if not registered and not present else [])
    assert [id(item) for item in pygaps.MATERIAL_LIST] == [id(item) for item in expected_materials]
    assert [id(item) for item in pygaps.ADSORBATE_LIST] == [id(item) for item in expected_adsorbates]


@pytest.mark.parsing
@pytest.mark.parametrize('disabled', ['material', 'adsorbate'])
def test_isotherm_autoinsert_disabled_rolls_back(database_copies, disabled):
    _, external = database_copies
    isotherm = pygaps.PointIsotherm(
        pressure=[1, 2], loading=[1, 2], material='disabled-material',
        adsorbate='disabled-adsorbate', temperature=77, branch='ads',
    )
    materials_before = list(pygaps.MATERIAL_LIST)
    adsorbates_before = list(pygaps.ADSORBATE_LIST)
    with pytest.raises(ParsingError, match=disabled):
        pgsql.isotherm_to_db(
            isotherm, db_path=external,
            autoinsert_material=disabled != 'material', autoinsert_adsorbate=disabled != 'adsorbate',
        )
    with sqlite3.connect(external) as connection:
        assert connection.execute('SELECT COUNT(*) FROM materials WHERE name = ?', ('disabled-material',)).fetchone()[0] == 0
        assert connection.execute('SELECT COUNT(*) FROM adsorbates WHERE name = ?', ('disabled-adsorbate',)).fetchone()[0] == 0
    assert [id(item) for item in pygaps.MATERIAL_LIST] == [id(item) for item in materials_before]
    assert [id(item) for item in pygaps.ADSORBATE_LIST] == [id(item) for item in adsorbates_before]


@pytest.mark.parsing
def test_isotherm_autoinsert_disabled_with_existing_records(database_copies):
    _, external = database_copies
    with sqlite3.connect(external) as connection:
        connection.execute("INSERT INTO materials (name) VALUES ('existing-material')")
        connection.execute("INSERT INTO adsorbates (name) VALUES ('existing-adsorbate')")
    isotherm = pygaps.PointIsotherm(
        pressure=[1, 2], loading=[1, 2], material='existing-material',
        adsorbate='existing-adsorbate', temperature=77, branch='ads',
    )
    pgsql.isotherm_to_db(isotherm, db_path=external, autoinsert_material=False, autoinsert_adsorbate=False)
    with sqlite3.connect(external) as connection:
        assert connection.execute('SELECT COUNT(*) FROM isotherms WHERE id = ?', (isotherm.iso_id,)).fetchone()[0] == 1


@pytest.mark.parsing
@pytest.mark.parametrize('supplied_cursor', [False, True])
def test_isotherm_failure_rolls_back_autoinserts(database_copies, supplied_cursor):
    _, external = database_copies
    with sqlite3.connect(external) as connection:
        connection.execute("""
            CREATE TRIGGER reject_bad_value BEFORE INSERT ON isotherm_properties
            WHEN NEW.type = 'bad_value'
            BEGIN SELECT RAISE(ABORT, 'rejected test property'); END
        """)
    isotherm = pygaps.PointIsotherm(
        pressure=[1, 2], loading=[1, 2], material='rollback-material',
        adsorbate='rollback-adsorbate', temperature=77, branch='ads', bad_value='failure',
    )
    materials_before = list(pygaps.MATERIAL_LIST)
    adsorbates_before = list(pygaps.ADSORBATE_LIST)
    if supplied_cursor:
        with sqlite3.connect(external) as connection:
            connection.row_factory = sqlite3.Row
            connection.execute('PRAGMA foreign_keys = ON')
            connection.execute("INSERT INTO materials (name) VALUES ('earlier-material')")
            with pytest.raises(sqlite3.IntegrityError):
                pgsql.isotherm_to_db(isotherm, db_path=external, cursor=connection.cursor())
            connection.commit()
    else:
        with pytest.raises(ParsingError):
            pgsql.isotherm_to_db(isotherm, db_path=external)
    with sqlite3.connect(external) as connection:
        assert connection.execute('SELECT COUNT(*) FROM materials WHERE name = ?', ('rollback-material',)).fetchone()[0] == 0
        assert connection.execute('SELECT COUNT(*) FROM adsorbates WHERE name = ?', ('rollback-adsorbate',)).fetchone()[0] == 0
        assert connection.execute('SELECT COUNT(*) FROM isotherms WHERE id = ?', (isotherm.iso_id,)).fetchone()[0] == 0
        if supplied_cursor:
            assert connection.execute("SELECT COUNT(*) FROM materials WHERE name = 'earlier-material'").fetchone()[0] == 1
    assert [id(item) for item in pygaps.MATERIAL_LIST] == [id(item) for item in materials_before]
    assert [id(item) for item in pygaps.ADSORBATE_LIST] == [id(item) for item in adsorbates_before]


@pytest.mark.parsing
@pytest.mark.parametrize('commit', [False, True])
def test_isotherm_cursor_success_remains_caller_transaction(database_copies, commit):
    _, external = database_copies
    isotherm = pygaps.PointIsotherm(
        pressure=[1, 2], loading=[1, 2], material='cursor-material',
        adsorbate='cursor-adsorbate', temperature=77, branch='ads',
    )
    materials_before = list(pygaps.MATERIAL_LIST)
    adsorbates_before = list(pygaps.ADSORBATE_LIST)
    with sqlite3.connect(external) as connection:
        connection.row_factory = sqlite3.Row
        connection.execute('PRAGMA foreign_keys = ON')
        pgsql.isotherm_to_db(isotherm, db_path=external, cursor=connection.cursor())
        assert connection.in_transaction
        if commit:
            connection.commit()
        else:
            connection.rollback()
    with sqlite3.connect(external) as connection:
        assert connection.execute('SELECT COUNT(*) FROM materials WHERE name = ?', ('cursor-material',)).fetchone()[0] == int(commit)
        assert connection.execute('SELECT COUNT(*) FROM adsorbates WHERE name = ?', ('cursor-adsorbate',)).fetchone()[0] == int(commit)
        assert connection.execute('SELECT COUNT(*) FROM isotherms WHERE id = ?', (isotherm.iso_id,)).fetchone()[0] == int(commit)
    assert [id(item) for item in pygaps.MATERIAL_LIST] == [id(item) for item in materials_before]
    assert [id(item) for item in pygaps.ADSORBATE_LIST] == [id(item) for item in adsorbates_before]


@pytest.mark.parsing
def test_isotherm_commit_failure_does_not_register(database_copies, monkeypatch):
    _, external = database_copies
    isotherm = pygaps.PointIsotherm(
        pressure=[1, 2], loading=[1, 2], material='commit-failure-material',
        adsorbate='commit-failure-adsorbate', temperature=77, branch='ads',
    )
    materials_before = list(pygaps.MATERIAL_LIST)
    adsorbates_before = list(pygaps.ADSORBATE_LIST)
    connect = sqlite3.connect

    class FailingCommitConnection(sqlite3.Connection):
        def commit(self):
            raise sqlite3.OperationalError('commit failed')

    monkeypatch.setattr(pgsql.sqlite3, 'connect', lambda path: connect(path, factory=FailingCommitConnection))
    with pytest.raises(sqlite3.OperationalError, match='commit failed'):
        pgsql.isotherm_to_db(isotherm, db_path=external, verbose=False)
    with connect(external) as connection:
        assert connection.execute('SELECT COUNT(*) FROM isotherms WHERE id = ?', (isotherm.iso_id,)).fetchone()[0] == 0
    assert [id(item) for item in pygaps.MATERIAL_LIST] == [id(item) for item in materials_before]
    assert [id(item) for item in pygaps.ADSORBATE_LIST] == [id(item) for item in adsorbates_before]


@pytest.mark.parsing
@pytest.mark.parametrize('fixture', ['basic_isotherm', 'basic_pointisotherm', 'basic_modelisotherm'])
@pytest.mark.parametrize('has_properties', [False, True])
def test_isotherm_material_snapshot_ignores_later_defaults(database_copies, request, fixture, has_properties):
    _, external = database_copies
    registered = pygaps.Material('snapshot-material', store=True, original='value')
    isotherm = request.getfixturevalue(fixture)
    isotherm.material = pygaps.Material(registered.name, **({'original': 'saved'} if has_properties else {}))
    expected = isotherm.material.to_dict()
    iso_id = isotherm.iso_id
    pgsql.isotherm_to_db(isotherm, db_path=external, verbose=False)
    registered.properties['later'] = 'new'
    restored = pgsql.isotherms_from_db(criteria={'id': iso_id}, db_path=external, verbose=False)[0]
    assert restored.material.to_dict() == expected
    assert restored.iso_id == iso_id


@pytest.mark.parsing
def test_material_snapshot_preserves_store_property_without_registration(database_copies):
    _, external = database_copies
    material = pygaps.Material('snapshot-store')
    material.properties['store'] = True
    isotherm = pygaps.core.baseisotherm.BaseIsotherm(material=material, adsorbate='nitrogen', temperature=77)
    pgsql.isotherm_to_db(isotherm, db_path=external, verbose=False)
    pygaps.MATERIAL_LIST.remove(material)
    restored = pgsql.isotherms_from_db(criteria={'id': isotherm.iso_id}, db_path=external, verbose=False)[0]
    assert restored.material.properties == {'store': True}
    assert material not in pygaps.MATERIAL_LIST


@pytest.mark.parsing
@pytest.mark.parametrize('kind', ['material', 'adsorbate'])
@pytest.mark.parametrize('overwrite', [False, True])
@pytest.mark.parametrize('outcome', ['commit', 'failure', 'cursor_commit', 'cursor_rollback'])
def test_direct_insert_registry_follows_owned_commit(database_copies, monkeypatch, kind, overwrite, outcome):
    _, external = database_copies
    cls, registry, insert = (
        (pygaps.Material, pygaps.MATERIAL_LIST, pgsql.material_to_db)
        if kind == 'material' else (pygaps.Adsorbate, pygaps.ADSORBATE_LIST, pgsql.adsorbate_to_db)
    )
    old = cls(f'direct-{kind}', store=True, marker='old')
    entity = cls(old.name, marker='new')
    if overwrite:
        with sqlite3.connect(external) as connection:
            connection.execute(f'INSERT INTO {kind}s (name) VALUES (?)', (old.name,))
    before = list(registry)
    connect = sqlite3.connect
    if outcome == 'failure':
        class FailingCommitConnection(sqlite3.Connection):
            def commit(self):
                raise sqlite3.OperationalError('commit failed')

        monkeypatch.setattr(pgsql.sqlite3, 'connect', lambda path: connect(path, factory=FailingCommitConnection))
        with pytest.raises(sqlite3.OperationalError, match='commit failed'):
            insert(entity, db_path=external, overwrite=overwrite, verbose=False)
    elif outcome.startswith('cursor'):
        with connect(external) as connection:
            connection.row_factory = sqlite3.Row
            insert(entity, cursor=connection.cursor(), overwrite=overwrite, verbose=False)
            assert [id(item) for item in registry] == [id(item) for item in before]
            if outcome == 'cursor_commit':
                connection.commit()
            else:
                connection.rollback()
    else:
        insert(entity, db_path=external, overwrite=overwrite, verbose=False)
    expected = before
    if outcome == 'commit':
        expected = [item for item in before if not (overwrite and item == entity)] + [entity]
    assert [id(item) for item in registry] == [id(item) for item in expected]
    with connect(external) as connection:
        count = connection.execute(f'SELECT COUNT(*) FROM {kind}s WHERE name = ?', (entity.name,)).fetchone()[0]
        assert count == int(overwrite or outcome in ('commit', 'cursor_commit'))


@pytest.mark.parsing
def test_point_identity_migration_and_legacy_lookup(database_copies):
    _, external = database_copies
    isotherm = pygaps.PointIsotherm(
        isotherm_data=pandas.DataFrame({'pressure': [1, 2], 'loading': [2, 3], 'sensor_a': [4, 5]}),
        pressure_key='pressure', loading_key='loading', material='migration-material',
        adsorbate='migration-adsorbate', temperature=77, branch='ads',
    )
    pgsql.isotherm_to_db(isotherm, db_path=external, verbose=False)
    new_id = isotherm.iso_id
    old_id = isotherm_to_hash(isotherm, version=1)
    assert old_id != new_id
    with sqlite3.connect(external) as connection:
        for table, field in [('isotherms', 'id'), ('isotherm_data', 'iso_id'), ('isotherm_properties', 'iso_id')]:
            connection.execute(f'UPDATE {table} SET {field} = ? WHERE {field} = ?', (old_id, new_id))
    with pytest.raises(ParsingError, match='migrate_db'):
        pgsql.isotherm_to_db(isotherm, db_path=external, verbose=False)
    with sqlite3.connect(external) as connection:
        connection.execute('ALTER TABLE isotherm_properties DROP COLUMN value_json')
    pgsql.migrate_db(db_path=external)
    pgsql.migrate_db(db_path=external)
    with sqlite3.connect(external) as connection:
        assert 'value_json' in [row[1] for row in connection.execute('PRAGMA table_info(isotherm_properties)')]
    assert pgsql.isotherms_from_db(criteria={'id': old_id}, db_path=external, verbose=False)[0].iso_id == new_id
    distinct = pygaps.PointIsotherm(
        isotherm_data=isotherm.data_raw.rename(columns={'sensor_a': 'sensor_b'}),
        pressure_key='pressure', loading_key='loading', material=isotherm.material,
        adsorbate=isotherm.adsorbate, temperature=77,
    )
    pgsql.isotherm_to_db(distinct, db_path=external, verbose=False)
    pgsql.isotherm_delete_db(old_id, db_path=external, verbose=False)
    assert not pgsql.isotherms_from_db(criteria={'id': new_id}, db_path=external, verbose=False)
    assert pgsql.isotherms_from_db(criteria={'id': distinct.iso_id}, db_path=external, verbose=False)


@pytest.mark.parsing
@pytest.mark.parametrize('bad_id', ['unreproducible', 'collision'])
def test_point_identity_migration_failure_is_atomic(database_copies, bad_id):
    _, external = database_copies
    isotherm = pygaps.PointIsotherm(
        pressure=[1, 2], loading=[2, 3], material='migration-error-material',
        adsorbate='migration-error-adsorbate', temperature=77, branch='ads',
    )
    pgsql.isotherm_to_db(isotherm, db_path=external, verbose=False)
    old_id = isotherm_to_hash(isotherm, version=1)
    with sqlite3.connect(external) as connection:
        for table, field in [('isotherms', 'id'), ('isotherm_data', 'iso_id'), ('isotherm_properties', 'iso_id')]:
            connection.execute(f'UPDATE {table} SET {field} = ? WHERE {field} = ?', (old_id, isotherm.iso_id))
        if bad_id == 'collision':
            connection.execute(
                'INSERT INTO isotherms (id, iso_type, material, adsorbate, temperature) '
                'SELECT ?, iso_type, material, adsorbate, temperature FROM isotherms WHERE id = ?',
                (isotherm.iso_id, old_id),
            )
        else:
            connection.execute("UPDATE isotherms SET temperature = 78 WHERE id = ?", (old_id,))
    with pytest.raises(ParsingError, match='collision|Cannot reproduce'):
        pgsql.migrate_db(db_path=external)
    with sqlite3.connect(external) as connection:
        assert connection.execute('SELECT COUNT(*) FROM isotherms WHERE id = ?', (old_id,)).fetchone()[0] == 1
        assert connection.execute('SELECT COUNT(*) FROM isotherm_data WHERE iso_id = ?', (old_id,)).fetchone()[0] == 3
        assert not connection.execute(
            "SELECT 1 FROM sqlite_master WHERE name = 'isotherm_id_aliases'"
        ).fetchone()


@pytest.mark.parsing
@pytest.mark.parametrize('migration', ['migrate_db', 'migrate_isotherm_ids'])
def test_point_identity_migration_cursor_can_roll_back(database_copies, migration):
    _, external = database_copies
    isotherm = pygaps.PointIsotherm(
        pressure=[1, 2], loading=[2, 3], material='migration-rollback-material',
        adsorbate='migration-rollback-adsorbate', temperature=77, branch='ads',
    )
    pgsql.isotherm_to_db(isotherm, db_path=external, verbose=False)
    old_id = isotherm_to_hash(isotherm, version=1)
    with sqlite3.connect(external) as connection:
        for table, field in [('isotherms', 'id'), ('isotherm_data', 'iso_id'), ('isotherm_properties', 'iso_id')]:
            connection.execute(f'UPDATE {table} SET {field} = ? WHERE {field} = ?', (old_id, isotherm.iso_id))
    with sqlite3.connect(external) as connection:
        connection.execute('PRAGMA foreign_keys = ON')
        getattr(pgsql, migration)(cursor=connection.cursor())
        assert connection.in_transaction
        connection.rollback()
        assert connection.execute('SELECT id FROM isotherms').fetchone()[0] == old_id
    getattr(pgsql, migration)(db_path=external)
    assert pgsql.isotherms_from_db(criteria={'id': old_id}, db_path=external, verbose=False)[0].iso_id == isotherm.iso_id


@pytest.mark.parsing
def test_point_identity_migration_failure_preserves_caller_transaction(legacy_child_database):
    external = legacy_child_database
    isotherm = pygaps.PointIsotherm(
        pressure=[1, 2], loading=[2, 3], material='migration-savepoint-material',
        adsorbate='migration-savepoint-adsorbate', temperature=77, branch='ads',
    )
    pgsql.isotherm_to_db(isotherm, db_path=external, verbose=False)
    old_id = isotherm_to_hash(isotherm, version=1)
    with sqlite3.connect(external) as connection:
        for table, field in [('isotherms', 'id'), ('isotherm_data', 'iso_id'), ('isotherm_properties', 'iso_id')]:
            connection.execute(f'UPDATE {table} SET {field} = ? WHERE {field} = ?', (old_id, isotherm.iso_id))
        connection.execute('ALTER TABLE isotherm_properties DROP COLUMN value_json')
        connection.execute(
            "CREATE TRIGGER reject_id_update BEFORE UPDATE OF iso_id ON isotherm_data "
            "BEGIN SELECT RAISE(ABORT, 'reject migration'); END"
        )
    with sqlite3.connect(external) as connection:
        connection.execute('PRAGMA foreign_keys = ON')
        connection.execute("INSERT INTO materials (name) VALUES ('before-migration')")
        with pytest.raises(sqlite3.IntegrityError, match='reject migration'):
            pgsql.migrate_db(cursor=connection.cursor())
        assert connection.execute('SELECT id FROM isotherms').fetchone()[0] == old_id
        assert 'value_json' not in [row[1] for row in connection.execute('PRAGMA table_info(isotherm_properties)')]
        for table in ('isotherm_properties', 'isotherm_data'):
            assert dict((row[1], row[2]) for row in connection.execute(f'PRAGMA table_info("{table}")'))['iso_id'] == 'INTEGER'
        assert not connection.execute(
            "SELECT 1 FROM sqlite_master WHERE name = 'isotherm_id_aliases'"
        ).fetchone()
        connection.commit()
    with sqlite3.connect(external) as connection:
        assert connection.execute("SELECT COUNT(*) FROM materials WHERE name = 'before-migration'").fetchone()[0] == 1


@pytest.mark.parsing
@pytest.mark.parametrize('kind', ['point', 'model'])
def test_loading_definition_round_trip_database(database_copies, kind):
    _, external = database_copies
    point = pygaps.PointIsotherm(
        pressure=[1, 2, 3], loading=[1, 2, 3], material='definition-material',
        adsorbate='nitrogen', temperature=77, branch='ads', loading_definition='excess',
    )
    original = point if kind == 'point' else pygaps.ModelIsotherm.from_pointisotherm(point, model='Henry')
    pgsql.isotherm_to_db(original, db_path=external, verbose=False)
    restored, = pgsql.isotherms_from_db(criteria={'id': original.iso_id}, db_path=external, verbose=False)
    assert restored.loading_definition == 'excess'
    assert restored.iso_id == original.iso_id


@pytest.mark.parsing
@pytest.mark.parametrize(
    'pressure_mode, pressure',
    [('relative', [0.2, 0.65]), ('relative%', [20.0, 65.0])],
)
def test_isotherm_relative_pressure_round_trip(database_copies, pressure_mode, pressure):
    _, external = database_copies
    original = pygaps.PointIsotherm(
        pressure=pressure, loading=[1.0, 2.0], material='relative-pressure-material',
        adsorbate='nitrogen', temperature=77, pressure_mode=pressure_mode, branch='ads',
    )
    assert original.pressure_unit is None
    pgsql.isotherm_to_db(original, db_path=external, verbose=False)
    restored, = pgsql.isotherms_from_db(criteria={'id': original.iso_id}, db_path=external, verbose=False)
    assert restored.pressure_mode == pressure_mode
    assert restored.pressure_unit is None
    pandas.testing.assert_frame_equal(restored.data_raw, original.data_raw)
    assert restored.iso_id == original.iso_id


@pytest.mark.parsing
def test_isotherm_metadata_round_trips_types(database_copies):
    _, external = database_copies
    metadata = {
        'sample_code': '001', 'text_bool': 'TRUE', 'text_false': 'FALSE',
        'flag': True, 'disabled': False, 'count': 1, 'measurement': 1.0,
        'missing': None, 'literal_null': 'null',
    }
    isotherm = pygaps.PointIsotherm(
        pressure=[1, 2], loading=[1, 2], material='metadata-material',
        adsorbate='metadata-adsorbate', temperature=77, branch='ads', **metadata,
    )
    pgsql.isotherm_to_db(isotherm, db_path=external, verbose=False)
    with sqlite3.connect(external) as connection:
        rows = connection.execute(
            "SELECT type, value, value_json FROM isotherm_properties "
            "WHERE iso_id = ? AND type IN ('missing', 'literal_null')",
            (isotherm.iso_id,),
        ).fetchall()
    assert {key: (value, encoded) for key, value, encoded in rows} == {
        'missing': ('null', 'null'), 'literal_null': ('null', '"null"'),
    }
    restored = pgsql.isotherms_from_db(criteria={'id': isotherm.iso_id}, db_path=external, verbose=False)[0]
    for key, value in metadata.items():
        assert restored.properties[key] == value
        assert type(restored.properties[key]) is type(value)
    assert restored.iso_id == isotherm.iso_id


@pytest.mark.parsing
@pytest.mark.parametrize('fixture', ['basic_isotherm', 'basic_pointisotherm', 'basic_modelisotherm'])
def test_isotherm_numpy_metadata_round_trip(database_copies, request, fixture):
    _, external = database_copies
    isotherm = request.getfixturevalue(fixture)
    isotherm.properties.update({
        'sample_count': numpy.int64(42),
        'large_count': numpy.uint64(2**63 + 5),
        'enabled': numpy.bool_(True),
        'measurement': numpy.float32(0.1),
        'details': {'counts': [numpy.int32(2), numpy.uint64(3)], 'enabled': numpy.bool_(False)},
    })
    iso_id = isotherm.iso_id
    pgsql.isotherm_to_db(isotherm, db_path=external, verbose=False)
    restored = pgsql.isotherms_from_db(criteria={'id': iso_id}, db_path=external, verbose=False)[0]
    assert restored.properties['sample_count'] == 42
    assert type(restored.properties['sample_count']) is int
    assert restored.properties['large_count'] == 2**63 + 5
    assert restored.properties['enabled'] is True
    assert restored.properties['measurement'] == float(numpy.float32(0.1))
    assert restored.properties['details'] == {'counts': [2, 3], 'enabled': False}
    assert restored.iso_id == iso_id


@pytest.mark.parsing
@pytest.mark.parametrize('kind', ['material', 'adsorbate'])
def test_autoinsert_numpy_entity_property(database_copies, kind):
    _, external = database_copies
    material = pygaps.Material('numpy-property-material')
    adsorbate = pygaps.Adsorbate('numpy-property-adsorbate')
    entity = material if kind == 'material' else adsorbate
    entity.properties['sample_count'] = numpy.int64(42)
    isotherm = pygaps.PointIsotherm(
        pressure=[1, 2], loading=[2, 3], material=material,
        adsorbate=adsorbate, temperature=77, branch='ads',
    )
    pgsql.isotherm_to_db(isotherm, db_path=external, verbose=False)
    reader = pgsql.materials_from_db if kind == 'material' else pgsql.adsorbates_from_db
    restored_entity = next(item for item in reader(db_path=external, verbose=False) if item.name == entity.name)
    assert restored_entity.properties['sample_count'] == 42
    restored = pgsql.isotherms_from_db(criteria={'id': isotherm.iso_id}, db_path=external, verbose=False)[0]
    assert restored.iso_id == isotherm.iso_id


@pytest.mark.parsing
def test_isotherm_numpy_supplementary_data_round_trip(database_copies):
    _, external = database_copies
    data = pandas.DataFrame({
        'pressure': [1, 2, 3], 'loading': [2, 3, 4],
        'count': numpy.array([1, 2, 3], dtype=numpy.int64),
        'measurement': numpy.array([0.1, 1.5, 2.5], dtype=numpy.float32),
        'enabled': numpy.array([True, False, True], dtype=numpy.bool_),
        'object_values': pandas.Series([numpy.int64(1), None, numpy.int64(3)], dtype=object),
    })
    isotherm = pygaps.PointIsotherm(
        isotherm_data=data, pressure_key='pressure', loading_key='loading',
        material='numpy-material', adsorbate='numpy-adsorbate', temperature=77, branch='ads',
    )
    pgsql.isotherm_to_db(isotherm, db_path=external, verbose=False)
    restored = pgsql.isotherms_from_db(criteria={'id': isotherm.iso_id}, db_path=external, verbose=False)[0]
    assert restored.data_raw['count'].tolist() == [1, 2, 3]
    assert restored.data_raw['enabled'].tolist() == [True, False, True]
    assert restored.data_raw['measurement'].tolist() == data['measurement'].tolist()
    assert restored.data_raw['object_values'][0] == 1
    assert pandas.isna(restored.data_raw['object_values'][1])
    assert restored.data_raw['object_values'][2] == 3


@pytest.mark.parsing
@pytest.mark.parametrize(
    'dtype, values',
    [
        (numpy.int32, [1, 2]), (numpy.int64, [1, 2]), (numpy.uint32, [1, 2]),
        (numpy.float32, [0.1, 0.2]), (numpy.float64, [0.1, 0.2]),
        (numpy.bool_, [True, False]),
    ],
)
def test_isotherm_numpy_supplementary_dtype_preserves_identity(database_copies, dtype, values):
    _, external = database_copies
    data = pandas.DataFrame({
        'pressure': [1, 2], 'loading': [2, 3], 'measurement': numpy.array(values, dtype=dtype),
    })
    isotherm = pygaps.PointIsotherm(
        isotherm_data=data, pressure_key='pressure', loading_key='loading',
        material='numpy-dtype-material', adsorbate='numpy-dtype-adsorbate', temperature=77, branch='ads',
    )
    pgsql.isotherm_to_db(isotherm, db_path=external, verbose=False)
    restored = pgsql.isotherms_from_db(criteria={'id': isotherm.iso_id}, db_path=external, verbose=False)[0]
    pandas.testing.assert_frame_equal(restored.data_raw, isotherm.data_raw)
    assert restored.iso_id == isotherm.iso_id


@pytest.mark.parsing
def test_isotherm_invalid_numpy_dtype_is_rejected(database_copies):
    _, external = database_copies
    isotherm = pygaps.PointIsotherm(
        pressure=[1, 2], loading=[2, 3], material='invalid-dtype-material',
        adsorbate='invalid-dtype-adsorbate', temperature=77, branch='ads',
    )
    isotherm.data_raw['measurement'] = numpy.array([1, 2], dtype=numpy.int32)
    pgsql.isotherm_to_db(isotherm, db_path=external, verbose=False)
    with sqlite3.connect(external) as connection:
        connection.execute(
            "UPDATE isotherm_data SET dtype = 'numpy:object' WHERE iso_id = ? AND type = 'measurement'",
            (isotherm.iso_id,),
        )
    with pytest.raises(ParsingError, match='measurement'):
        pgsql.isotherms_from_db(criteria={'id': isotherm.iso_id}, db_path=external, verbose=False)


@pytest.mark.parsing
def test_isotherm_legacy_supplementary_dtype_remains_readable(database_copies):
    _, external = database_copies
    isotherm = pygaps.PointIsotherm(
        pressure=[1, 2], loading=[2, 3], material='legacy-dtype-material',
        adsorbate='legacy-dtype-adsorbate', temperature=77, branch='ads',
    )
    isotherm.data_raw['measurement'] = [0.1, 0.2]
    pgsql.isotherm_to_db(isotherm, db_path=external, verbose=False)
    with sqlite3.connect(external) as connection:
        connection.execute(
            "UPDATE isotherm_data SET dtype = 'float' WHERE iso_id = ? AND type = 'measurement'",
            (isotherm.iso_id,),
        )
    restored = pgsql.isotherms_from_db(criteria={'id': isotherm.iso_id}, db_path=external, verbose=False)[0]
    assert restored.data_raw['measurement'].tolist() == [0.1, 0.2]
    assert restored.iso_id == isotherm.iso_id


@pytest.mark.parsing
@pytest.mark.parametrize('values', [[None, numpy.int64(2)], [numpy.nan, 2.0]])
def test_isotherm_supplementary_data_with_missing_first_value(database_copies, values):
    _, external = database_copies
    data = pandas.DataFrame({
        'pressure': [1, 2], 'loading': [2, 3],
        'measurement': pandas.Series(values, dtype=object),
    })
    isotherm = pygaps.PointIsotherm(
        isotherm_data=data, pressure_key='pressure', loading_key='loading',
        material='missing-data-material', adsorbate='missing-data-adsorbate', temperature=77, branch='ads',
    )
    pgsql.isotherm_to_db(isotherm, db_path=external, verbose=False)
    restored = pgsql.isotherms_from_db(criteria={'id': isotherm.iso_id}, db_path=external, verbose=False)[0]
    assert pandas.isna(restored.data_raw['measurement'][0])
    assert restored.data_raw['measurement'][1] == 2


@pytest.mark.parsing
@pytest.mark.parametrize('values', [[None, None], [1, pandas.NA]])
def test_isotherm_supplementary_data_rejects_unsupported_values(database_copies, values):
    _, external = database_copies
    data = pandas.DataFrame({
        'pressure': [1, 2], 'loading': [2, 3],
        'measurement': pandas.Series(values, dtype=object),
    })
    isotherm = pygaps.PointIsotherm(
        isotherm_data=data, pressure_key='pressure', loading_key='loading',
        material='invalid-data-material', adsorbate='invalid-data-adsorbate', temperature=77, branch='ads',
    )
    with pytest.raises(ParsingError, match='measurement'):
        pgsql.isotherm_to_db(isotherm, db_path=external, verbose=False)
    with sqlite3.connect(external) as connection:
        assert connection.execute("SELECT COUNT(*) FROM materials WHERE name = 'invalid-data-material'").fetchone()[0] == 0
        assert connection.execute("SELECT COUNT(*) FROM adsorbates WHERE name = 'invalid-data-adsorbate'").fetchone()[0] == 0


@pytest.mark.parsing
@pytest.mark.parametrize('fixture', ['basic_isotherm', 'basic_modelisotherm'])
def test_isotherm_none_metadata_round_trip(database_copies, request, fixture):
    _, external = database_copies
    isotherm = request.getfixturevalue(fixture)
    isotherm.properties['missing'] = None
    pgsql.isotherm_to_db(isotherm, db_path=external, verbose=False)
    restored = pgsql.isotherms_from_db(criteria={'id': isotherm.iso_id}, db_path=external, verbose=False)[0]
    assert 'missing' in restored.properties
    assert restored.properties['missing'] is None
    assert restored.iso_id == isotherm.iso_id


@pytest.mark.parsing
def test_legacy_isotherm_metadata_migration(database_copies):
    _, external = database_copies
    legacy = pygaps.core.baseisotherm.BaseIsotherm(
        material='legacy-material', adsorbate='legacy-adsorbate',
        temperature=77, sample_code='001', label='TRUE',
    )
    pgsql.isotherm_to_db(legacy, db_path=external, verbose=False)
    with sqlite3.connect(external) as connection:
        connection.execute('ALTER TABLE isotherm_properties DROP COLUMN value_json')

    def read_legacy():
        return pgsql.isotherms_from_db(criteria={'id': legacy.iso_id}, db_path=external, verbose=False)[0]

    assert read_legacy().properties['sample_code'] == 1.0
    assert read_legacy().properties['label'] is True
    new = pygaps.PointIsotherm(
        pressure=[1, 2], loading=[1, 2], material='legacy-material',
        adsorbate='legacy-adsorbate', temperature=78, branch='ads', sample_code='001', label='TRUE', missing=None,
    )
    with pytest.raises(ParsingError, match='migration'):
        pgsql.isotherm_to_db(new, db_path=external, verbose=False)

    pgsql.migrate_db(db_path=external)
    pgsql.migrate_db(db_path=external)
    assert read_legacy().properties['sample_code'] == 1.0
    assert read_legacy().properties['label'] is True
    pgsql.isotherm_to_db(new, db_path=external, verbose=False)
    restored = pgsql.isotherms_from_db(criteria={'id': new.iso_id}, db_path=external, verbose=False)[0]
    assert restored.properties['sample_code'] == '001'
    assert restored.properties['label'] == 'TRUE'
    assert 'missing' in restored.properties and restored.properties['missing'] is None
    assert restored.iso_id == new.iso_id


@pytest.mark.parsing
def test_isotherm_metadata_migration_with_cursor_can_roll_back(database_copies):
    _, external = database_copies
    with sqlite3.connect(external) as connection:
        connection.execute('ALTER TABLE isotherm_properties DROP COLUMN value_json')
        pgsql.migrate_db(cursor=connection.cursor())
        assert connection.in_transaction
        connection.rollback()
        assert 'value_json' not in [row[1] for row in connection.execute('PRAGMA table_info(isotherm_properties)')]
