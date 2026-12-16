"""Tests JSON parsing."""

import json

import numpy
import pandas
import pytest

import pygaps
import pygaps.parsing as pgp
from pygaps.utilities.exceptions import ParameterError

from .conftest import DATA_JSON
from .conftest import DATA_JSON_NIST


@pytest.mark.parsing
class TestJson:
    """All testing of JSON interface"""

    @pytest.mark.parametrize('definition', [None, 'absolute', 'excess', 'net'])
    @pytest.mark.parametrize('kind', ['point', 'model'])
    @pytest.mark.parametrize('format_name', ['json', 'csv', 'aif', 'xl'])
    def test_loading_definition_round_trip(self, tmp_path, definition, kind, format_name):
        point = pygaps.PointIsotherm(
            pressure=[1, 2, 3], loading=[1, 2, 3], branch='ads',
            material='M', adsorbate='nitrogen', temperature=77, loading_definition=definition,
        )
        original = point if kind == 'point' else pygaps.ModelIsotherm.from_pointisotherm(point, model='Henry')
        writer = getattr(pgp, f'isotherm_to_{format_name}')
        reader = getattr(pgp, f'isotherm_from_{format_name}')
        if format_name == 'xl':
            path = tmp_path / 'isotherm.xlsx'
            writer(original, path)
            restored = reader(path)
        else:
            serialized = writer(original)
            restored = reader(serialized)
            if format_name == 'aif' and definition is not None:
                assert '_exptl_isotherm_type' in serialized
        assert restored.loading_definition == definition
        if format_name in ('json', 'csv'):
            assert restored.iso_id == original.iso_id

    @pytest.mark.parametrize('format_name', ['json', 'csv', 'aif', 'xl'])
    @pytest.mark.parametrize('definition', [None, 'absolute'])
    def test_serialized_model_loading_definition_cannot_be_overridden(self, tmp_path, format_name, definition):
        point = pygaps.PointIsotherm(
            pressure=[1, 2, 3], loading=[1, 2, 3], branch='ads',
            material='M', adsorbate='nitrogen', temperature=77, loading_definition=definition,
        )
        model = pygaps.ModelIsotherm.from_pointisotherm(point, model='Henry')
        writer = getattr(pgp, f'isotherm_to_{format_name}')
        reader = getattr(pgp, f'isotherm_from_{format_name}')
        if format_name == 'xl':
            source = tmp_path / 'isotherm.xlsx'
            writer(model, source)
        else:
            source = writer(model)
        assert reader(source, loading_definition=definition).loading_definition == definition
        with pytest.raises(ParameterError, match='cannot be changed'):
            reader(source, loading_definition='excess')

    def test_json_isotherm(self, basic_isotherm):
        """Test the parsing of an isotherm to json."""
        test_isotherm_json = pgp.isotherm_to_json(basic_isotherm)
        new_isotherm = pgp.isotherm_from_json(test_isotherm_json)
        assert basic_isotherm == new_isotherm

    @pytest.mark.parametrize('format_name', ['json', 'csv', 'aif'])
    def test_numpy_metadata_round_trip(self, format_name):
        isotherm = pygaps.PointIsotherm(
            pressure=[1, 2], loading=[2, 3], material='numpy-export',
            adsorbate='nitrogen', temperature=77, branch='ads',
            sample_count=numpy.int64(42),
            large_count=numpy.uint64(2**63 + 5),
            details={'enabled': numpy.bool_(True), 'values': [numpy.float32(0.1)]},
        )
        writer = getattr(pgp, f'isotherm_to_{format_name}')
        reader = getattr(pgp, f'isotherm_from_{format_name}')
        restored = reader(writer(isotherm))
        assert restored.properties['sample_count'] == 42
        assert restored.properties['large_count'] == 2**63 + 5
        assert restored.properties['details'] == {'enabled': True, 'values': [float(numpy.float32(0.1))]}
        if format_name != 'aif':
            assert restored.iso_id == isotherm.iso_id

    def test_json_key_order(self, basic_pointisotherm):
        """File version comes first, followed by metadata, units, and data."""
        serialized = pgp.isotherm_to_json(basic_pointisotherm, sort_keys=True)
        document = json.loads(serialized)
        keys = list(document)
        data_keys = {'isotherm_data', 'isotherm_model'} & document.keys()
        unit_keys = {key for key in document if key.endswith(('_unit', '_basis')) or key.startswith('units_') or key == 'pressure_mode'}
        metadata_keys = document.keys() - data_keys - unit_keys - {'file_version'}

        assert keys == [
            'file_version',
            *sorted(metadata_keys),
            *sorted(unit_keys),
            *sorted(data_keys),
        ]
        assert list(document['isotherm_data'][0]) == sorted(document['isotherm_data'][0])

    def test_json_iso_material(self, basic_isotherm, basic_material):
        """Test the parsing of an isotherm that has a special material to json."""
        basic_isotherm.material = basic_material
        test_isotherm_json = pgp.isotherm_to_json(basic_isotherm)
        new_isotherm = pgp.isotherm_from_json(test_isotherm_json)
        assert basic_isotherm == new_isotherm

    def test_json_pointisotherm(self, basic_pointisotherm):
        """Test the parsing of a PointIsotherm to json."""
        test_isotherm_json = pgp.isotherm_to_json(basic_pointisotherm)
        new_isotherm = pgp.isotherm_from_json(test_isotherm_json)
        assert basic_pointisotherm == new_isotherm

    @pytest.mark.parametrize('index', [[10, 20, 30], [10, 10, 30]])
    def test_json_custom_columns_and_indexes(self, index, isotherm_parameters):
        data = pandas.DataFrame(
            {'p': [3.0, 2.0, 1.0], 'q': [0.3, 0.2, 0.1], 'branch': [0, 1, 1], 'point_id': ['a', 'b', 'c']},
            index=index,
        )
        before = data.copy(deep=True)
        isotherm = pygaps.PointIsotherm(isotherm_data=data, pressure_key='p', loading_key='q', **isotherm_parameters)
        isotherm_before = isotherm.data_raw.copy(deep=True)
        document = pgp.isotherm_to_json(isotherm)
        assert 'isotherm_data_layout' not in json.loads(document)
        with pytest.raises(ParameterError, match='Could not find columns'):
            pgp.isotherm_from_json(document)
        restored = pgp.isotherm_from_json(document, pressure_key='p', loading_key='q')
        assert (restored.pressure_key, restored.loading_key) == ('p', 'q')
        # JSON does not preserve pandas dtypes, which can vary across platforms.
        pandas.testing.assert_frame_equal(restored.data_raw, isotherm_before, check_dtype=False)
        pandas.testing.assert_frame_equal(data, before)
        pandas.testing.assert_frame_equal(isotherm.data_raw, isotherm_before)
        assert restored.iso_id == isotherm.iso_id

    def test_json_modelisotherm(self, basic_modelisotherm):
        """Test the parsing of an ModelIsotherm to json."""
        test_isotherm_json = pgp.isotherm_to_json(basic_modelisotherm)
        assert list(json.loads(test_isotherm_json))[-1] == 'isotherm_model'
        new_isotherm = pgp.isotherm_from_json(test_isotherm_json)
        assert basic_modelisotherm.to_dict() == new_isotherm.to_dict()

    def test_json_isotherm_file(self, basic_pointisotherm, tmp_path_factory):
        """Test the parsing of an isotherm to a json file."""
        path = tmp_path_factory.mktemp('json') / 'pointisotherm.json'
        pgp.isotherm_to_json(basic_pointisotherm, path)
        isotherm = pgp.isotherm_from_json(path)
        assert isotherm == basic_pointisotherm

    def test_json_isotherm_self(self, basic_isotherm):
        """Test the parsing of an isotherm 'to_json' class function."""
        isotherm_json_std = pgp.isotherm_to_json(basic_isotherm)
        new_isotherm_cls = basic_isotherm.to_json()
        assert isotherm_json_std == new_isotherm_cls

    @pytest.mark.parametrize("path", DATA_JSON)
    def test_json_read(self, path):
        """Test read json files."""
        isotherm = pgp.isotherm_from_json(path)
        assert isotherm

    @pytest.mark.parametrize("path", DATA_JSON_NIST)
    def test_json_nistisotherm(self, path):
        """Test the parsing of an isotherm from a NIST json."""
        pgp.isotherm_from_json(path, fmt='NIST')

    @pytest.mark.parametrize(
        'branch, pressure, loading',
        [
            ('ads', [3.0, 2.0, 1.0], [0.3, 0.2, 0.1]),
            ('des', [1.0, 2.0, 3.0], [0.1, 0.2, 0.3]),
            ([0, 0, 0, 1, 1], [1.0, 2.0, 3.0, 2.5, 1.5], [0.1, 0.2, 0.3, 0.25, 0.15]),
        ],
        ids=['adsorption-descending', 'desorption-ascending', 'mixed'],
    )
    def test_json_branch_round_trip(self, branch, pressure, loading):
        """Explicit branch assignments must survive a JSON round trip (C10)."""
        isotherm = pygaps.PointIsotherm(
            pressure=pressure, loading=loading, branch=branch,
            material='TEST', adsorbate='TA', temperature=100.0,
        )
        restored = pgp.isotherm_from_json(pgp.isotherm_to_json(isotherm))
        assert restored.data_raw['branch'].tolist() == isotherm.data_raw['branch'].tolist()
        assert restored.iso_id == isotherm.iso_id

    def test_json_legacy_missing_branch_guesses(self):
        """Legacy files without branch markers still load via the guesser."""
        legacy = {
            'file_version': '3.0',
            'material': 'TEST',
            'adsorbate': 'TA',
            'temperature': 100.0,
            'isotherm_data': [
                {'pressure': 1.0, 'loading': 0.1},
                {'pressure': 2.0, 'loading': 0.2},
                {'pressure': 3.0, 'loading': 0.3},
            ],
        }
        isotherm = pgp.isotherm_from_json(json.dumps(legacy))
        assert isotherm.data_raw['branch'].tolist() == [0, 0, 0]
