"""Tests csv interaction."""

import csv
import json
from io import StringIO

import numpy
import pandas
import pytest

import pygaps
import pygaps.parsing as pgp
from pygaps.utilities.exceptions import ParsingError
from pygaps.utilities.string_utilities import _to_string

from .conftest import DATA_CSV
from .conftest import DATA_JSON


@pytest.mark.parsing
class TestCSV:
    """All testing of CSV interface"""

    def test_csv_model_format_version(self, basic_modelisotherm, caplog):
        text = pgp.isotherm_to_csv(basic_modelisotherm)
        assert 'file_version,5.0\n' in text
        assert '\nfit_info,' in text
        assert '\nrmse,' not in text
        restored = pgp.isotherm_from_csv(text)
        assert restored.model.fit_info == basic_modelisotherm.model.fit_info

        metadata, model = text.split('model:[name and parameters]\n', 1)
        legacy_metadata = []
        for key, value in csv.reader(metadata.splitlines()):
            legacy_metadata.append(f'{key},{_to_string(json.loads(value))}' if key != 'file_version' else 'file_version,3.0')
        legacy = '\n'.join(legacy_metadata) + '\nmodel:[name and parameters]\n'
        legacy += '\n'.join(line for line in model.splitlines() if not line.startswith('fit_info,'))
        legacy = legacy.replace('pressure range,', 'rmse,0.125\npressure range,', 1)
        caplog.clear()
        restored = pgp.isotherm_from_csv(legacy)
        assert restored.model.fit_info['rmse'] == 0.125
        assert 'deprecated' in caplog.text
        assert 'Strange things might happen' not in caplog.text
        assert 'file_version,5.0\n' in pgp.isotherm_to_csv(restored)

    @pytest.mark.parametrize('version', ['5.1', '6.0'])
    def test_csv_future_version(self, version):
        text = f'material,test\nadsorbate,test\ntemperature,303\nfile_version,{version}\n'
        with pytest.raises(ParsingError, match='newer than supported'):
            pgp.isotherm_from_csv(text)

    @pytest.mark.parametrize('version', ['invalid', 'nan', 'inf'])
    def test_csv_invalid_version(self, version):
        text = f'material,test\nadsorbate,test\ntemperature,303\nfile_version,{version}\n'
        with pytest.raises(ParsingError, match='Invalid CSV file version'):
            pgp.isotherm_from_csv(text)

    def test_csv_isotherm_checks(self):
        """Sanity checks for the CSV parser."""

        # basic from string
        text = "material,test\nadsorbate,test\ntemperature,303\n"
        assert pgp.isotherm_from_csv(text)

        # empty value
        text = "material,test\nadsorbate,test\ntemperature,303\nnew,"
        assert pgp.isotherm_from_csv(text).properties['new'] is None

        # multiple value errors
        text = "material,test\nadsorbate,test\ntemperature,303\nnew,1,2"
        with pytest.raises(ParsingError):
            pgp.isotherm_from_csv(text)

        # bool in csv
        text = "material,test\nadsorbate,test\ntemperature,303\nnew,True"
        assert pgp.isotherm_from_csv(text).properties['new'] is True

        # list in csv
        text = "material,test\nadsorbate,test\ntemperature,303\nnew,[1 2 3]"
        assert pgp.isotherm_from_csv(text).properties['new'] == [1, 2, 3]

    @pytest.mark.parametrize('fixture', ['basic_isotherm', 'basic_pointisotherm', 'basic_modelisotherm'])
    @pytest.mark.parametrize('separator', [',', ';'])
    def test_csv_metadata_types(self, request, fixture, separator):
        isotherm = request.getfixturevalue(fixture)
        metadata = {
            'sample_code': '001', 'text_bool': 'TRUE', 'flag': True, 'count': 1,
            'measurement': 1.0, 'empty': '', 'missing': None,
            'data_source': 'comma, semicolon; "quotes"\nand newline',
            'details': {'codes': ['001', 'TRUE'], 'enabled': False},
            'multiline\nkey': 'value',
        }
        isotherm.properties.update(metadata)
        text = pgp.isotherm_to_csv(isotherm, separator=separator)
        if separator == ',':
            assert 'sample_code,"""001"""\n' in text
            assert 'text_bool,"""TRUE"""\n' in text
            assert 'flag,true\n' in text
        restored = pgp.isotherm_from_csv(text, separator=separator)
        for key, value in metadata.items():
            assert restored.properties[key] == value
            assert type(restored.properties[key]) is type(value)
        assert restored.iso_id == isotherm.iso_id

    def test_csv_v5_version_after_metadata(self, basic_isotherm):
        text = pgp.isotherm_to_csv(basic_isotherm)
        lines = text.splitlines(keepends=True)
        version = next(line for line in lines if line.startswith('file_version,'))
        lines.remove(version)
        lines.append(version)
        assert pgp.isotherm_from_csv(''.join(lines)).iso_id == basic_isotherm.iso_id

    def test_csv_v5_last_metadata_key_starts_with_data(self, basic_isotherm):
        basic_isotherm.properties['data_source'] = '001'
        text = pgp.isotherm_to_csv(basic_isotherm)
        assert pgp.isotherm_from_csv(text).properties['data_source'] == '001'

    def test_csv_material_property_types(self, basic_isotherm):
        basic_isotherm.material = {'name': 'csv-material', 'sample_code': '001', 'label': 'TRUE'}
        restored = pgp.isotherm_from_csv(pgp.isotherm_to_csv(basic_isotherm))
        assert restored.material.properties['sample_code'] == '001'
        assert restored.material.properties['label'] == 'TRUE'
        assert restored.iso_id == basic_isotherm.iso_id

    def test_csv_v5_invalid_json(self):
        text = 'file_version,5.0\nmaterial,not-json\n'
        with pytest.raises(ParsingError, match='material'):
            pgp.isotherm_from_csv(text)

    def test_csv_long_metadata(self, basic_isotherm):
        basic_isotherm.properties['note'] = 'x' * 140000
        text = pgp.isotherm_to_csv(basic_isotherm)
        limit = csv.field_size_limit()
        assert pgp.isotherm_from_csv(text).properties['note'] == basic_isotherm.properties['note']

        legacy = 'file_version,4.0\nmaterial,test\nadsorbate,test\ntemperature,303\nnote,' + 'x' * 140000 + '\n'
        assert pgp.isotherm_from_csv(legacy).properties['note'] == 'x' * 140000
        assert csv.field_size_limit() == limit

    @pytest.mark.parametrize('separator', [',', ';'])
    def test_csv_supplementary_data_types(self, separator):
        data = pandas.DataFrame({
            'pressure': [1, 2, 3, 4],
            'loading': [2, 3, 4, 5],
            'sample_code': pandas.Series(['001', '', 'NA', 'TRUE'], dtype=object),
            'mixed': pandas.Series(['001', 1, True, None], dtype=object),
            'missing': pandas.Series([None, float('nan'), pandas.NA, 'None'], dtype=object),
            'count': pandas.Series([1, None, 3, 4], dtype='Int64'),
            'flag': pandas.Series([True, False, None, True], dtype='boolean'),
        })
        isotherm = pygaps.PointIsotherm(
            isotherm_data=data, pressure_key='pressure', loading_key='loading',
            material='carbon', adsorbate='nitrogen', temperature=77, branch='ads',
        )
        before = isotherm.data_raw.copy(deep=True)
        text = pgp.isotherm_to_csv(isotherm, separator=separator)
        assert '"""001"""' in text
        restored = pgp.isotherm_from_csv(text, separator=separator)
        pandas.testing.assert_frame_equal(restored.data_raw, before)
        pandas.testing.assert_frame_equal(isotherm.data_raw, before)
        assert restored.data_raw['mixed'].tolist() == ['001', 1, True, None]
        assert restored.data_raw['missing'][0] is None
        assert numpy.isnan(restored.data_raw['missing'][1])
        assert restored.data_raw['missing'][2] is pandas.NA
        assert restored.iso_id == isotherm.iso_id

    def test_csv_supplementary_dtypes_and_nested_data(self):
        data = pandas.DataFrame({
            'pressure': [1, 2, 3], 'loading': [2, 3, 4],
            'category': pandas.Categorical(['low', 'high', None], categories=['low', 'high', 'unused'], ordered=True),
            'float32': pandas.Series([0.5, 1.0, 1.5], dtype='float32'),
            'numpy_values': pandas.Series([numpy.int32(1), numpy.float32('nan'), '001'], dtype=object),
            'nested': pandas.Series([['001', 1], {'label': 'TRUE'}, None], dtype=object),
            'text': pandas.Series(['001', None, 'TRUE'], dtype='string'),
            'date': pandas.to_datetime(['2024-01-01', None, '2024-03-01']),
        })
        isotherm = pygaps.PointIsotherm(
            isotherm_data=data, pressure_key='pressure', loading_key='loading',
            material='carbon', adsorbate='nitrogen', temperature=77, branch='ads',
        )
        restored = pgp.isotherm_from_csv(pgp.isotherm_to_csv(isotherm))
        pandas.testing.assert_frame_equal(restored.data_raw, isotherm.data_raw)
        assert isinstance(restored.data_raw['numpy_values'][0], numpy.int32)
        assert isinstance(restored.data_raw['numpy_values'][1], numpy.float32)
        assert restored.iso_id == isotherm.iso_id

    def test_csv_supplementary_data_invalid_json(self, basic_pointisotherm):
        basic_pointisotherm.data_raw['sample_code'] = ['001'] * len(basic_pointisotherm.data_raw)
        text = pgp.isotherm_to_csv(basic_pointisotherm)
        text = text.replace('"""001"""', 'not-json', 1)
        with pytest.raises(ParsingError, match='sample_code'):
            pgp.isotherm_from_csv(text)

    def test_csv_supplementary_data_invalid_schema(self, basic_pointisotherm):
        basic_pointisotherm.data_raw['sample_code'] = ['001'] * len(basic_pointisotherm.data_raw)
        text = pgp.isotherm_to_csv(basic_pointisotherm)
        prefix, remainder = text.split('_pygaps_data_json:1\n', 1)
        _, body = remainder.split('\n', 1)
        with pytest.raises(ParsingError, match='schema'):
            pgp.isotherm_from_csv(prefix + '_pygaps_data_json:1\n{}\n' + body)

    def test_csv_supplementary_data_invalid_dtype_value(self, basic_pointisotherm):
        basic_pointisotherm.data_raw['count'] = 1
        text = pgp.isotherm_to_csv(basic_pointisotherm)
        prefix, remainder = text.split('_pygaps_data_json:1\n', 1)
        schema, body = remainder.split('\n', 1)
        rows = list(csv.reader(StringIO(body)))
        rows[1][rows[0].index('count')] = '1.5'
        output = StringIO()
        csv.writer(output, lineterminator='\n').writerows(rows)
        with pytest.raises(ParsingError, match='count'):
            pgp.isotherm_from_csv(prefix + '_pygaps_data_json:1\n' + schema + '\n' + output.getvalue())

    def test_csv_supplementary_data_unsupported_value(self, basic_pointisotherm):
        basic_pointisotherm.data_raw['tuples'] = [(1, 2)] * len(basic_pointisotherm.data_raw)
        with pytest.raises(ParsingError, match='tuples'):
            pgp.isotherm_to_csv(basic_pointisotherm)

    def test_csv_v5_without_data_schema_remains_readable(self):
        text = (
            'file_version,5.0\nmaterial,"""carbon"""\nadsorbate,"""nitrogen"""\n'
            'temperature,77\ndata:[pressure,loading,branch,(otherdata)]\n'
            'pressure,loading,branch,sample_code\n1,2,ads,001\n2,3,ads,002\n'
        )
        assert pgp.isotherm_from_csv(text).data_raw['sample_code'].tolist() == [1, 2]

    def test_csv_isotherm(self, basic_isotherm, tmp_path_factory):
        """Test creation of the Isotherm CSV."""
        path = tmp_path_factory.mktemp('csv') / 'baseisotherm.csv'
        pgp.isotherm_to_csv(basic_isotherm, path)
        isotherm = pgp.isotherm_from_csv(path)
        assert isotherm == basic_isotherm

    def test_csv_iso_material(self, basic_isotherm, basic_material, tmp_path_factory):
        """Test the parsing of an isotherm that has a special material to json."""
        path = tmp_path_factory.mktemp('csv') / 'isotherm_mat.csv'
        basic_isotherm.material = basic_material
        pgp.isotherm_to_csv(basic_isotherm, path)
        isotherm = pgp.isotherm_from_csv(path)
        assert isotherm == basic_isotherm

    def test_csv_pointisotherm(self, basic_pointisotherm, tmp_path_factory):
        """Test creation of the PointIsotherm CSV."""
        path = tmp_path_factory.mktemp('csv') / 'pointisotherm.csv'
        pgp.isotherm_to_csv(basic_pointisotherm, path)
        isotherm = pgp.isotherm_from_csv(path)
        assert isotherm == basic_pointisotherm

    def test_csv_modelisotherm(self, basic_modelisotherm, tmp_path_factory):
        """Test creation of the ModelIsotherm CSV."""
        path = tmp_path_factory.mktemp('csv') / 'modelisotherm.csv'
        pgp.isotherm_to_csv(basic_modelisotherm, path)
        isotherm = pgp.isotherm_from_csv(path)
        assert isotherm.to_dict() == basic_modelisotherm.to_dict()

    def test_csv_isotherm_self(self, basic_isotherm):
        """Test creation of class 'to_csv' function."""
        isotherm_json_std = pgp.isotherm_to_csv(basic_isotherm)
        new_isotherm_cls = basic_isotherm.to_csv()
        assert isotherm_json_std == new_isotherm_cls

    @pytest.mark.parametrize("path", DATA_CSV)
    def test_csv_read(self, path):
        """Test reading of some CSVs."""
        isotherm = pgp.isotherm_from_csv(path)
        assert isotherm

    @pytest.mark.parametrize("path_json", DATA_JSON)
    def test_csv_write_read(self, path_json, tmp_path_factory):
        """Test various parsings in CSV files."""
        isotherm = pgp.isotherm_from_json(path_json)

        # round the iso dataframe to the parser precision
        isotherm.data_raw = isotherm.data_raw.round(pgp._PARSER_PRECISION)

        path = tmp_path_factory.mktemp('csv') / path_json.with_suffix(".csv").name
        pgp.isotherm_to_csv(isotherm, path)
        isotherm2 = pgp.isotherm_from_csv(path)
        assert isotherm.to_dict() == isotherm2.to_dict()
        assert isotherm == isotherm2
