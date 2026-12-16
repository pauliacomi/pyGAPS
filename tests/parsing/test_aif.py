"""Tests AIF interaction."""

import re
import subprocess
import sys
import textwrap
from copy import deepcopy

import pandas
import pytest
import requests
from gemmi import cif

import pygaps
import pygaps.parsing as pgp
from pygaps.core.baseisotherm import BaseIsotherm
from pygaps.parsing.afp import _namespace_custom_metadata
from pygaps.units.converter_mode import c_pressure
from pygaps.units.converter_mode import c_temperature
from pygaps.utilities.exceptions import ParameterError
from pygaps.utilities.exceptions import ParsingError

from .conftest import DATA_AIF
from .conftest import DATA_JSON
from .conftest import PARSING_PATH

DATA_AIF_PATH = PARSING_PATH / 'aif'
AIF_DICTIONARY_URL = (
    'https://raw.githubusercontent.com/AIF-development-team/adsorptioninformationformat/'
    'e8bc51c2e710c907a5ff679a0b21cc17e53a7f0d/aif_dictionary.json'
)
AIF_FIXTURES = {path.name: path for path in DATA_AIF}
JSON_FIXTURES = {path.name: path for path in DATA_JSON}


@pytest.fixture(scope='module')
def aif_dictionary():
    """Fetch the official AIF v1.0.0 dictionary once for the schema tests."""
    response = requests.get(AIF_DICTIONARY_URL, timeout=10)
    response.raise_for_status()
    return response.json()


def _foreign_aif(loading_unit='mmol/g', pressure_unit='bar'):
    return textwrap.dedent(
        f"""
        data_example
        _audit_aif_version 1.0.0
        _audit_creation_method 'Lab method'
        _audit_creation_software 'Instrument software'
        _audit_creation_date '2020-01-01T00:00:00Z'
        _exptl_method volumetric
        _exptl_temperature 298.15
        _adsnt_material_name M
        _adsorptive_name nitrogen
        _units_temperature K
        _units_pressure '{pressure_unit}'
        _units_sorbed_amount '{loading_unit}'
        loop_
        _adsorp_pressure
        _adsorp_amount
        1 2
        """
    ).strip()


def _strip_serialized_aif_fields(data_dict):
    data_dict = deepcopy(data_dict)
    for key in [
        'audit_aif_version',
        'audit_creation_method',
        'audit_creation_software',
        'exptl_method',
        'exptl_isotherm_type',
        'units_composition_type',
        'units_concentration',
        'material_unit',
        'loading_unit',
        'branch',
        'text_data',
        'model_name',
        'model_rmse',
        'model_pressure_range_min',
        'model_pressure_range_max',
        'model_loading_range_min',
        'model_loading_range_max',
    ]:
        data_dict.pop(key, None)
    # model parameters are stored as model_param_<name>
    for key in list(data_dict):
        if key.startswith('model_param_'):
            data_dict.pop(key)

    for section in ('material', 'adsorbate'):
        section_dict = data_dict.get(section)
        if not isinstance(section_dict, dict):
            continue
        section_dict = section_dict.copy()
        name = section_dict.pop('name', None)
        if name is not None:
            data_dict[section] = name
        else:
            data_dict.pop(section)
        for key, value in section_dict.items():
            data_dict[f'{section}_{key}'] = value

    def remove_none_values(value):
        if isinstance(value, dict):
            return {key: remove_none_values(item) for key, item in value.items() if item is not None}
        if isinstance(value, list):
            return [remove_none_values(item) for item in value if item is not None]
        return value

    data_dict = remove_none_values(data_dict)
    return data_dict


@pytest.mark.parsing
class TestAIF:
    """Test AIF-related functionality."""

    @pytest.mark.parametrize('definition', ['absolute', 'excess', 'net'])
    def test_standard_loading_definition(self, definition):
        source = _foreign_aif().replace('_exptl_method volumetric', f'_exptl_method volumetric\n_exptl_isotherm_type {definition}')
        isotherm = pgp.isotherm_from_aif(source)
        assert isotherm.loading_definition == definition
        assert cif.as_string(cif.read_string(pgp.isotherm_to_aif(isotherm)).sole_block().find_value('_exptl_isotherm_type')) == definition

    def test_auxiliary_loading_does_not_determine_primary_definition(self):
        source = _foreign_aif().replace('_adsorp_amount\n1 2', '_adsorp_amount\n_adsorp_amount_excess\n1 2 3')
        isotherm = pgp.isotherm_from_aif(source)
        assert isotherm.loading_definition is None
        assert 'loading_excess' in isotherm.other_keys

    def test_conflicting_loading_definitions_are_rejected(self, basic_pointisotherm):
        basic_pointisotherm.loading_definition = 'absolute'
        basic_pointisotherm.properties['isotherm_type'] = 'excess'
        with pytest.raises(ParsingError, match='conflicts with loading_definition'):
            pgp.isotherm_to_aif(basic_pointisotherm)

        source = _foreign_aif().replace(
            '_exptl_method volumetric',
            '_exptl_method volumetric\n_exptl_isotherm_type excess\n_pygaps_loading_definition absolute',
        )
        with pytest.raises(ParsingError, match='conflicts with loading_definition'):
            pgp.isotherm_from_aif(source)

        source = _foreign_aif().replace(
            '_exptl_method volumetric',
            '_exptl_method volumetric\n_exptl_isotherm_type excess\n'
            """_pygaps_reserved_properties '{"__pygaps_reserved_properties_v1__":{"loading_definition":"absolute"}}'""",
        )
        with pytest.raises(ParsingError, match='conflicts with loading_definition'):
            pgp.isotherm_from_aif(source)

    # Core round trips and file handling

    @pytest.mark.parametrize('fixture', ['basic_isotherm', 'basic_pointisotherm', 'basic_modelisotherm'])
    def test_aif_data_block_uses_isotherm_id(self, fixture, request, tmp_path):
        isotherm = request.getfixturevalue(fixture)
        text = pgp.isotherm_to_aif(isotherm)
        assert cif.read_string(text).sole_block().name == isotherm.iso_id

        path = tmp_path / 'isotherm.aif'
        pgp.isotherm_to_aif(isotherm, path)
        assert cif.read_file(str(path)).sole_block().name == isotherm.iso_id

    def test_aif_base_isotherm_roundtrip(self, basic_isotherm, tmp_path_factory):
        """Test creation/read of BaseIsotherm AIF"""
        path = tmp_path_factory.mktemp('aif') / 'baseisotherm.aif'
        pgp.isotherm_to_aif(basic_isotherm, path)
        isotherm = pgp.isotherm_from_aif(path)
        assert _strip_serialized_aif_fields(isotherm.to_dict()) == _strip_serialized_aif_fields(basic_isotherm.to_dict())

    def test_aif_point_isotherm_roundtrip(self, basic_pointisotherm, tmp_path_factory):
        """Test creation of the PointIsotherm AIF."""
        path = tmp_path_factory.mktemp('aif') / 'pointisotherm.aif'
        pgp.isotherm_to_aif(basic_pointisotherm, path)
        isotherm = pgp.isotherm_from_aif(path)
        assert _strip_serialized_aif_fields(isotherm.to_dict()) == _strip_serialized_aif_fields(basic_pointisotherm.to_dict())

    def test_aif_model_isotherm_roundtrip(self, basic_modelisotherm, tmp_path_factory):
        """Test creation/read of ModelIsotherm AIF."""
        path = tmp_path_factory.mktemp('aif') / 'modelisotherm.aif'
        pgp.isotherm_to_aif(basic_modelisotherm, path)
        assert 'loop_' not in path.read_text(encoding='utf-8')
        isotherm = pgp.isotherm_from_aif(path)
        assert _strip_serialized_aif_fields(isotherm.to_dict()) == _strip_serialized_aif_fields(basic_modelisotherm.to_dict())

    def test_aif_material_isotherm_roundtrip(self, basic_pointisotherm, basic_material, tmp_path_factory):
        """Test serialisation of material properties into AIF."""
        path = tmp_path_factory.mktemp('aif') / 'isotherm_mat.aif'
        basic_pointisotherm.material = basic_material
        pgp.isotherm_to_aif(basic_pointisotherm, path)
        isotherm = pgp.isotherm_from_aif(path)
        assert _strip_serialized_aif_fields(isotherm.to_dict()) == _strip_serialized_aif_fields(basic_pointisotherm.to_dict())

    def test_aif_write_read_base_isotherm_without_data(self, tmp_path_factory):
        """An isotherm with no data is written without a fabricated loop."""
        isotherm = BaseIsotherm(material='M', adsorbate='nitrogen', temperature=77)
        path = tmp_path_factory.mktemp('aif') / 'nodata.aif'
        pgp.isotherm_to_aif(isotherm, path)
        assert 'loop_' not in path.read_text(encoding='utf-8')
        restored = pgp.isotherm_from_aif(path)

        assert type(restored) is BaseIsotherm
        assert restored.material == 'M'
        assert restored.temperature == pytest.approx(77.0)

    @pytest.mark.parametrize(
        'filename, expected_filename',
        [('sample.aif', 'sample.aif'), ('sample', 'sample.aif'), ('sample.v1.txt', 'sample.v1.aif')],
    )
    @pytest.mark.parametrize('as_string', [False, True])
    def test_aif_file_output_path(self, basic_isotherm, tmp_path, monkeypatch, filename, expected_filename, as_string):
        path = tmp_path / filename
        target = tmp_path / expected_filename
        with monkeypatch.context() as patch:
            patch.setattr('pygaps.parsing.aif.tempfile.TemporaryDirectory', lambda: pytest.fail('Unexpected temporary file'))
            result = pgp.isotherm_to_aif(basic_isotherm, str(path) if as_string else path)

        assert result is None
        assert target.is_file()
        if target != path:
            assert not path.exists()
        restored = pgp.isotherm_from_aif(target)
        assert _strip_serialized_aif_fields(restored.to_dict()) == _strip_serialized_aif_fields(basic_isotherm.to_dict())

    @pytest.mark.parametrize("version", ["1.0.0"])
    @pytest.mark.parametrize("property_name", ["dataset_id", "data0", "model_name", "model_note", "model_parameter_notes"])
    @pytest.mark.parametrize("fixture_name", ["basic_isotherm", "basic_pointisotherm", "basic_modelisotherm"])
    def test_aif_type_detection_ignores_metadata(self, request, fixture_name, version, property_name):
        """Only actual data loops or a model name should select a specialised isotherm."""
        isotherm = request.getfixturevalue(fixture_name)
        isotherm.properties[property_name] = 'keep-me'
        restored = pgp.isotherm_from_aif(pgp.isotherm_to_aif(isotherm, version=version))

        assert type(restored) is type(isotherm)
        assert restored.properties[property_name] == 'keep-me'

    @pytest.mark.parametrize("from_file", [False, True])
    @pytest.mark.parametrize("block_count", [0, 2])
    def test_aif_requires_single_block(self, tmp_path, from_file, block_count):
        """Empty and multi-block documents should raise an actionable parsing error."""
        source = "\n".join(f"data_block_{index}\n_tag value" for index in range(block_count))
        if from_file:
            path = tmp_path / 'blocks.aif'
            path.write_text(source)
            source = path

        with pytest.raises(ParsingError, match=f"AIF file should have a single block; found {block_count}"):
            pgp.isotherm_from_aif(source)

    def test_aif_writes_v1_fields(self, basic_pointisotherm):
        """Test that the writer emits v1.0 fields alongside pyGAPS extras."""
        aif_text = pgp.isotherm_to_aif(basic_pointisotherm)

        assert "_audit_aif_version" in aif_text
        assert "1.0.0" in aif_text
        assert "_adsorptive_name" in aif_text
        assert "_adsnt_material_name" in aif_text
        assert "_units_sorbed_amount" in aif_text
        block = cif.read_string(aif_text).sole_block()
        for name in ('loading_basis', 'loading_unit', 'pressure_mode', 'material_basis', 'material_unit'):
            assert cif.as_string(block.find_value(f'_pygaps_{name}')) == getattr(basic_pointisotherm, name)
        assert "_exptl_method" in aif_text
        assert "unspecified" in aif_text

    @pytest.mark.network
    @pytest.mark.parametrize("name", [None, *sorted(AIF_FIXTURES)])
    def test_aif_write_schema(self, name, basic_pointisotherm, aif_dictionary):
        """Test that written v1.0 files satisfy the AIF dictionary."""
        jsonschema = pytest.importorskip('jsonschema')

        types = {}
        for definition in aif_dictionary['definitions'].values():
            types.update({tag: info.get('type') for tag, info in definition.get('properties', {}).items()})
        # tags the dictionary types by pattern, such as `*_uncertainty` and `*_su`
        patterns = [
            (re.compile(pattern), info.get('type'))
            for pattern, info in aif_dictionary.get('patternProperties', {}).items()
        ]

        def typed(tag, value):
            if cif.is_null(value):
                return None
            value = cif.as_string(value)
            tag_type = types.get(tag)
            if tag_type is None:
                tag_type = next((kind for pattern, kind in patterns if pattern.match(tag)), None)
            if tag_type in ('number', 'integer'):
                return float(value)
            return value

        isotherm = pgp.isotherm_from_aif(AIF_FIXTURES[name]) if name else basic_pointisotherm
        isotherm.material.properties.update({'density': 1.2, 'activation_time': 2, 'sample_mass': 0.1})
        isotherm.material.properties.setdefault('sample_mass_unit', 'g')
        isotherm.properties.setdefault('units_mass', isotherm.material.properties['sample_mass_unit'])
        isotherm.properties.setdefault('units_time', 'h')
        block = cif.read_string(pgp.isotherm_to_aif(isotherm)).sole_block()

        # loops are validated through their first value
        document = {}
        for item in block:
            if item.pair is not None:
                document[item.pair[0]] = typed(*item.pair)
            elif item.loop is not None:
                for tag in item.loop.tags:
                    document[tag] = typed(tag, block.find_values(tag)[0])
        document = {tag: value for tag, value in document.items() if value is not None}

        errors = list(jsonschema.Draft201909Validator(aif_dictionary).iter_errors(document))
        unexpected = []
        for error in errors:
            if error.validator == 'enum' and list(error.path) == ['_exptl_method'] and error.instance == 'unspecified':
                continue
            if (
                error.validator == 'dependentRequired'
                and error.message == "'_units_molecular_weight' is a dependency of '_adsnt_molar_mass'"
                and '_units_molar_mass' in document
            ):
                continue
            unexpected.append(error.message)
        assert unexpected == []
        if errors:
            pytest.xfail('Known AIF writer differences from v1.0.0: ' + '; '.join(error.message for error in errors))

    def test_aif_read_versions(self):
        """Test explicit, unprefixed and unknown version handling."""
        path = DATA_AIF_PATH / "01_basic_n2_77K.aif"
        assert pgp.isotherm_from_aif(path, version='1.0')
        assert pgp.isotherm_from_aif(path, version='v1.0')
        assert pgp.isotherm_from_aif(path, version='unknown-version')

    @pytest.mark.parametrize("version", ["d546195", "v1.0", "2.0.0"])
    def test_aif_write_rejects_unknown_version(self, basic_pointisotherm, version):
        """Only the version the parser emits can be written."""
        with pytest.raises(ParameterError, match="Unknown AIF schema version"):
            pgp.isotherm_to_aif(basic_pointisotherm, version=version)

    @pytest.mark.parametrize("path", DATA_AIF)
    def test_aif_read_fixture(self, path):
        """Test reading of some AIFs."""
        isotherm = pgp.isotherm_from_aif(path)
        assert isotherm

    @pytest.mark.parametrize(
        "name, material, adsorbate, temperature, columns",
        [
            ("01_basic_n2_77K.aif", "Zeolite-13X", "nitrogen", 77.35, ["pressure_saturation"]),
            ("02_full_featured.aif", "UiO-66-NH2", "carbon dioxide", 298.15, ["pressure_saturation", "loading_excess", "enthalpy"]),
            ("03_high_pressure_ch4.aif", "AX-21", "methane", 298.15, ["loading_excess", "loading_absolute"]),
            ("04_water_vapor.aif", "Silica-Gel-Type-A", "water", 298.15, ["pressure_saturation"]),
            ("05_simulation_gcmc.aif", "MOF-5", "carbon dioxide", 298.15, []),
            ("06_co2_calorimetry.aif", "MIL-53(Al)", "carbon dioxide", 298.15, ["enthalpy", "enthalpy_integral"]),
            ("ar_test_77k.aif", "unknown", "argon", 87.0, ["pressure_saturation"]),
            ("dmof_C2H6_298k.aif", "DMOF", "ethane", 298.15, ["pressure_saturation"]),
        ],
    )
    def test_aif_read_fixture_values(self, name, material, adsorbate, temperature, columns):
        """Test that v1.0 and legacy AIFs are read into the expected values."""
        isotherm = pgp.isotherm_from_aif(AIF_FIXTURES[name])

        assert str(isotherm.material) == material
        assert isotherm.adsorbate == adsorbate
        assert isotherm.temperature == pytest.approx(temperature)
        assert set(columns) <= set(isotherm.other_keys)
        for unit in ('material_basis', 'material_unit', 'loading_unit'):
            assert unit not in isotherm.material.properties

    def test_aif_read_v1_details(self):
        """Test adsorbent/adsorptive details, ordering and extra loops of a v1.0 file."""
        isotherm = pgp.isotherm_from_aif(DATA_AIF_PATH / "02_full_featured.aif")

        # adsorbent
        assert isotherm.material.properties['sample_name'] == 'UiO66NH2-full-01'
        assert isotherm.material.properties['molar_mass'] == pytest.approx(1746.23)
        assert isotherm.material.properties['activation_time'] == pytest.approx(16.0)
        assert isotherm.material.properties['activation_temperature'] == pytest.approx(120.0)

        # adsorptive details are passed to the adsorbate, the internal one is untouched
        assert isotherm.adsorbate.properties['cas'] == '124-38-9'
        assert isotherm.adsorbate.properties['smiles'] == 'O=C=O'
        assert isotherm.adsorbate.backend_name == pygaps.Adsorbate.find('CO2').backend_name
        assert 'cas' not in pygaps.Adsorbate.find('CO2').properties

        # units
        assert isotherm.pressure_unit == 'Pa'
        assert isotherm.loading_unit == 'mmol'
        assert isotherm.material_unit == 'g'

        # branches
        assert isotherm.has_branch('ads') and isotherm.has_branch('des')
        assert list(isotherm.pressure(branch='ads', indexed=True)) == sorted(isotherm.pressure(branch='ads', indexed=True))

        # analysis loops are kept as rows
        fits = isotherm.properties['analysis_fit']
        assert [fit['model'] for fit in fits] == ['Langmuir', 'DSL', 'Toth']
        params = isotherm.properties['analysis_fit_param']
        assert params[0] == {'index': 1, 'name': 'q_max', 'value': 5.67, 'uncertainty': 0.12, 'unit': 'mmol/g'}
        assert isotherm.properties['analysis_bet_area'] == pytest.approx(1045.0)

    def test_aif_reads_v1_hybrid_with_extra_fields(self):
        """Test that v1.0 files still accept legacy aliases and keep unknown data."""
        aif_text = textwrap.dedent(
            """
            data_example
            _audit_aif_version 1.0
            _audit_creation_method pyGAPS
            _exptl_adsorptive N2
            _exptl_temperature 77.0
            _sample_material_id 'UiO-66(Zr)'
            _exptl_operator 'PI'
            _units_temperature 'K'
            _units_pressure bar
            _units_loading 'mmol/g'
            _pygaps_pressure_mode 'absolute'
            _pygaps_pressure_unit 'bar'
            _pygaps_material_basis 'mass'
            _pygaps_material_unit 'g'
            _pygaps_loading_basis 'molar'
            _pygaps_loading_unit 'mmol'
            _pygaps_temperature_unit 'K'
            _pygaps_extra_meta 'keep-me'

            loop_
            _adsorp_pressure
            _adsorp_amount
            _adsorp_p0
            _adsorp_fugacity_component_1
            1.0 2.0 3.0 4.0
            """
        ).strip()

        isotherm = pgp.isotherm_from_aif(aif_text)

        assert isotherm.material == 'UiO-66(Zr)'
        assert isotherm.adsorbate == 'N2'
        assert isotherm.properties['extra_meta'] == 'keep-me'
        assert 'pressure_saturation' in isotherm.data_raw.columns
        assert 'fugacity_component_1' in isotherm.data_raw.columns

        round_tripped = pgp.isotherm_to_aif(isotherm)
        assert '_adsorp_p0' in round_tripped
        assert '_adsorp_fugacity_component_1' in round_tripped

    def test_aif_read_v1_loops_and_values(self):
        """Test STAR quoting, null values, index ordering and non-isotherm loops."""
        aif_text = textwrap.dedent(
            """
            data_example
            _audit_aif_version 1.0
            _exptl_method "volumetric"
            _exptl_temperature 298.0
            _exptl_operator ?
            _adsnt_material_name "MOF 5"
            _adsorptive_name "Carbon Dioxide"
            _units_temperature K
            _units_pressure "kPa"
            _units_sorbed_amount "mmol/g"

            loop_
            _adsorptive_component_index
            _adsorptive_component_name
            1 "Carbon Dioxide"

            loop_
            _adsorp_index
            _adsorp_pressure
            _adsorp_amount
            _adsorp_amount_uncertainty
            _adsorp_amount_component_1
            2 20.0 2.0 0.2 2.0
            1 10.0 1.0 0.1 1.0
            3 30.0 ? 0.3 3.0

            loop_
            _adsorp_transient_point_index
            _adsorp_transient_elapsed_time
            1 0.0
            1 5.0
            """
        ).strip()

        isotherm = pgp.isotherm_from_aif(aif_text)

        assert str(isotherm.material) == 'MOF 5'
        assert 'experimental_operator' not in isotherm.properties
        assert isotherm.pressure_unit == 'kPa'

        data = isotherm.data_raw
        assert list(data['pressure']) == [10.0, 20.0, 30.0]
        assert 'index' not in data.columns
        assert list(data['loading_uncertainty']) == [0.1, 0.2, 0.3]
        assert list(data['loading_component_1']) == [1.0, 2.0, 3.0]
        assert data['loading'].isna().sum() == 1

        assert isotherm.properties['adsorptive_component'] == [{'index': 1, 'name': 'Carbon Dioxide'}]
        assert 'components' not in isotherm.adsorbate.properties
        assert isotherm.properties['adsorp_transient'] == [
            {'point_index': 1, 'elapsed_time': 0.0},
            {'point_index': 1, 'elapsed_time': 5.0},
        ]

    @pytest.mark.parametrize(
        "loop, missing",
        [
            ("_adsorp_index\n_adsorp_fugacity\n_adsorp_amount\n1 1.0 1.0", "_adsorp_pressure"),
            ("_adsorp_index\n_adsorp_pressure\n_adsorp_amount_excess\n1 1.0 1.0", "_adsorp_amount"),
            ("_desorp_index\n_desorp_pressure\n_desorp_amount_component_1\n1 1.0 1.0", "_desorp_amount"),
        ],
    )
    def test_aif_read_unsupported_data(self, loop, missing):
        """Test that data loops without pressure or total amount raise a specific error."""
        aif_text = (
            textwrap.dedent(
                """
            data_example
            _audit_aif_version v1.0
            _exptl_method volumetric
            _exptl_temperature 298.0
            _adsnt_material_name M
            _adsorptive_name nitrogen
            _units_temperature K
            _units_pressure bar
            _units_sorbed_amount mmol/g
            loop_
            """
            ).strip()
            + "\n"
            + loop
        )

        with pytest.raises((ParsingError, ParameterError), match=f"missing the required column\\(s\\) {missing}|Could not find columns"):
            pgp.isotherm_from_aif(aif_text)

    @pytest.mark.parametrize("use_pygaps_units", [True, False])
    @pytest.mark.parametrize("path_json", DATA_JSON)
    def test_aif_json_fixture_roundtrip(self, use_pygaps_units, path_json, tmp_path_factory):
        """Test various parsings in AIF files."""
        isotherm = pgp.isotherm_from_json(path_json)

        # round the iso dataframe to the parser precision
        isotherm.data_raw = isotherm.data_raw.round(pgp._PARSER_PRECISION)

        path = tmp_path_factory.mktemp('aif') / path_json.with_suffix(".aif").name
        pgp.isotherm_to_aif(isotherm, path)
        if use_pygaps_units:
            isotherm2 = pgp.isotherm_from_aif(path)
        else:
            isotherm2 = pgp.isotherm_from_aif(path, _parse_units=True)
            assert isotherm2.temperature == pytest.approx(isotherm.temperature)
            assert isotherm2.loading_unit == isotherm.loading_unit
            assert isotherm2.material_unit == isotherm.material_unit
            if isotherm.loading_basis == 'volume_liquid':
                # The AIF unit alone does not distinguish liquid from gas volume.
                assert isotherm2.loading_basis == 'volume_gas'
        actual = _strip_serialized_aif_fields(isotherm2.to_dict())
        expected = _strip_serialized_aif_fields(isotherm.to_dict())
        if isotherm.pressure_mode != 'absolute':
            assert 'pressure_saturation' not in isotherm2.data_raw
            factor = 1.0
            if not use_pygaps_units:
                expected['pressure_mode'] = 'absolute'
                expected['pressure_unit'] = 'bar'
                mode = isotherm.pressure_mode
                assert isinstance(mode, str)
                factor = c_pressure(
                    1.0, mode, 'absolute', '', 'bar', adsorbate=isotherm.adsorbate, temp=isotherm.temperature,
                )
            assert list(isotherm2.data_raw['pressure']) == pytest.approx(
                list(isotherm.data_raw[isotherm.pressure_key] * factor)
            )
        if not use_pygaps_units:
            for key in ('temperature', 'temperature_unit'):
                actual.pop(key, None)
                expected.pop(key, None)
            if 'material_activation_temperature' in expected:
                expected['material_activation_temperature'] = c_temperature(
                    expected['material_activation_temperature'],
                    isotherm.temperature_unit, isotherm2.temperature_unit,
                )
            if isotherm.loading_basis == 'volume_liquid':
                expected['loading_basis'] = 'volume_gas'
        assert actual == expected

    @pytest.mark.parametrize(
        'source,fixture',
        [
            ('AC Ar 77K.json', 'pygaps_ac_argon.aif'),
            ('AC BAX1500 butane 298K.json', 'pygaps_ac_butane.aif'),
            ('HKUST-1(Cu) CO2 303K.json', 'pygaps_hkust_co2.aif'),
            ('MCM-41 N2 77K.json', 'pygaps_mcm41_n2.aif'),
            ('UiO-66(Zr) N2 77K.json', 'pygaps_uio66_n2.aif'),
        ],
    )
    def test_aif_generated_fixture_matches_json(self, source, fixture):
        original = pgp.isotherm_from_json(JSON_FIXTURES[source])
        restored = pgp.isotherm_from_aif(DATA_AIF_PATH / fixture)
        expected = original.data_raw.copy()
        expected.columns = [column.lower() for column in expected.columns]
        pandas.testing.assert_frame_equal(
            restored.data_raw[expected.columns], expected, check_dtype=False, check_exact=False,
        )
        # Historical block names reflect the pandas version used during export.
        block = cif.read_string((DATA_AIF_PATH / fixture).read_text(encoding='utf-8')).sole_block()
        for name in ('loading_basis', 'loading_unit', 'pressure_mode', 'material_basis', 'material_unit'):
            assert block.find_value(f'_pygaps_{name}') is not None
            assert getattr(restored, name) == getattr(original, name)
        for name in ('experimental_operator', 'experimental_date', 'experimental_instrument', 'experimental_info'):
            if name in original.properties:
                assert restored.properties[name] == original.properties[name]
        assert restored.material.name == original.material.name
        if 'sample_name' in original.material.properties:
            assert restored.material.properties['sample_name'] == original.material.properties['sample_name']
        if 'activation_temperature' in original.material.properties:
            assert restored.material.properties['activation_temperature'] == pytest.approx(
                original.material.properties['activation_temperature']
            )
        if 'sample_mass' in original.material.properties:
            assert restored.material.properties['sample_mass'] == pytest.approx(original.material.properties['sample_mass'])
        if 'sample_mass_unit' in original.material.properties:
            assert restored.material.properties['sample_mass_unit'] == original.material.properties['sample_mass_unit']
        assert restored.adsorbate.name == original.adsorbate.name
        assert restored.temperature == pytest.approx(original.temperature)

    def test_aif_documentation_example_matches_json(self):
        examples = PARSING_PATH.parents[2] / 'docs' / 'files'
        original = pgp.isotherm_from_json(examples / 'isotherm.json')
        restored = pgp.isotherm_from_aif(examples / 'isotherm.aif')
        assert restored.to_dict() == original.to_dict()
        pandas.testing.assert_frame_equal(restored.data_raw, original.data_raw, check_dtype=False)

    # Isotherm metadata and provenance

    def test_aif_isotherm_temperature_overrides_duplicate_experimental_metadata(self):
        isotherm = pygaps.PointIsotherm(
            pressure=[1], loading=[2], material='M', adsorbate='nitrogen', temperature=77,
            exptl_temperature=88,
        )
        block = cif.read_string(pgp.isotherm_to_aif(isotherm)).sole_block()
        assert float(block.find_value('_exptl_temperature')) == 77

    def test_aif_write_read_experimental_details(self, tmp_path_factory):
        """The `exptl_` details are written under their AIF tags and read back."""
        isotherm = pygaps.PointIsotherm(
            pressure=[1.0],
            loading=[1.0],
            material='M',
            adsorbate='nitrogen',
            temperature=77,
            experimental_operator='OP',
            experimental_instrument='IN',
            experimental_date='2020-01-01',
        )
        path = tmp_path_factory.mktemp('aif') / 'exptl.aif'
        pgp.isotherm_to_aif(isotherm, path)
        aif_text = path.read_text()
        restored = pgp.isotherm_from_aif(path)

        for tag in ('_exptl_operator', '_exptl_instrument', '_exptl_date'):
            assert tag in aif_text
        assert restored.properties['experimental_operator'] == 'OP'
        assert restored.properties['experimental_instrument'] == 'IN'
        assert restored.properties['experimental_date'] == '2020-01-01'

    @pytest.mark.parametrize("fixture_name", ["basic_isotherm", "basic_pointisotherm", "basic_modelisotherm"])
    @pytest.mark.parametrize(
        "method",
        [
            {},
            {"experimental_method": "unspecified"},
            {"experimental_method": "volumetric"},
            {"experimental_method": None},
            {"experimental_method": ""},
        ],
    )
    def test_aif_method_roundtrip(self, request, fixture_name, method):
        isotherm = request.getfixturevalue(fixture_name)
        isotherm.properties.update(method)
        original = deepcopy(isotherm.to_dict())
        aif_text = pgp.isotherm_to_aif(isotherm)
        restored = pgp.isotherm_from_aif(aif_text)

        expected = deepcopy(original)
        if expected.get('experimental_method') in (None, '', 'unspecified'):
            expected.pop('experimental_method', None)
        assert _strip_serialized_aif_fields(restored.to_dict()) == _strip_serialized_aif_fields(expected)
        assert isotherm.to_dict() == original
        restored_again = pgp.isotherm_from_aif(pgp.isotherm_to_aif(restored))
        assert _strip_serialized_aif_fields(restored_again.to_dict()) == _strip_serialized_aif_fields(expected)

    def test_aif_foreign_unspecified_method_is_ignored(self):
        text = _foreign_aif().replace('_exptl_method volumetric', '_exptl_method unspecified')
        assert 'experimental_method' not in pgp.isotherm_from_aif(text).properties

    def test_aif_generated_method_override(self, basic_isotherm):
        """Explicit reader overrides take precedence over the restored method."""
        text = pgp.isotherm_to_aif(basic_isotherm)
        restored = pgp.isotherm_from_aif(text, experimental_method='simulation')
        assert restored.properties['experimental_method'] == 'simulation'

    def test_aif_generated_method_edited(self, basic_isotherm):
        """A method edited after export should not be replaced by the saved state."""
        text = pgp.isotherm_to_aif(basic_isotherm)
        text = text.replace("'unspecified'", "'simulation'")
        restored = pgp.isotherm_from_aif(text)
        assert restored.properties['experimental_method'] == 'simulation'
        assert 'original_experimental_method' not in restored.properties

    @pytest.mark.parametrize("method", ['unspecified', 'simulation'])
    def test_aif_legacy_method_marker_is_preserved(self, method):
        text = _foreign_aif().replace(
            '_exptl_method volumetric',
            f'_exptl_method {method}\n_pygaps_original_experimental_method \'{{"value": ""}}\'',
        )
        restored = pgp.isotherm_from_aif(text)
        assert restored.properties['original_experimental_method'] == {'value': ''}
        if method == 'unspecified':
            assert 'experimental_method' not in restored.properties
        else:
            assert restored.properties['experimental_method'] == method

    def test_aif_foreign_audit_provenance_roundtrip(self):
        expected = {
            'audit_creation_method': 'Lab method',
            'audit_creation_software': 'Instrument software',
            'audit_creation_date': '2020-01-01T00:00:00Z',
        }
        isotherm = pgp.isotherm_from_aif(_foreign_aif())
        assert {key: isotherm.properties[key] for key in expected} == expected
        restored = pgp.isotherm_from_aif(pgp.isotherm_to_aif(isotherm))
        assert {key: restored.properties[key] for key in expected} == expected

    def test_aif_previous_audit_marker_name_roundtrips_as_custom_metadata(self, basic_pointisotherm):
        basic_pointisotherm.properties['audit_creation_method'] = 'Lab method'
        basic_pointisotherm.properties['audit_previous_creation_method'] = 'custom'
        restored = pgp.isotherm_from_aif(pgp.isotherm_to_aif(basic_pointisotherm))
        assert restored.properties['audit_creation_method'] == 'Lab method'
        assert restored.properties['audit_previous_creation_method'] == 'custom'

    def test_aif_custom_metadata_is_namespaced_but_standard_metadata_is_not(self):
        isotherm = pygaps.PointIsotherm(
            pressure=[1], loading=[2],
            material={'name': 'M', 'colour': 'blue'},
            adsorbate=pygaps.Adsorbate('custom gas', colour='amber', inchikey='ABC', EOS='Peng-Robinson'),
            temperature=77, created_on_time='noon', citation_doi='example',
            analysis_bet_c_constant=10, analysis_bet_c_constant_su=0.5,
        )
        text = pgp.isotherm_to_aif(isotherm)
        block = cif.read_string(text).sole_block()
        assert cif.as_string(block.find_value('_pygaps_created_on_time')) == 'noon'
        assert cif.as_string(block.find_value('_pygaps_material_colour')) == 'blue'
        assert cif.as_string(block.find_value('_pygaps_adsorbate_colour')) == 'amber'
        assert block.find_value('_created_on_time') is None
        assert block.find_value('_adsorptive_colour') is None
        assert cif.as_string(block.find_value('_citation_doi')) == 'example'
        assert cif.as_string(block.find_value('_adsorptive_inchikey')) == 'ABC'
        assert cif.as_string(block.find_value('_adsorptive_EOS')) == 'Peng-Robinson'
        assert float(block.find_value('_analysis_bet_c_constant')) == 10
        assert float(block.find_value('_analysis_bet_c_constant_su')) == 0.5
        restored = pgp.isotherm_from_aif(text)
        assert restored.properties['created_on_time'] == 'noon'
        assert restored.material.properties['colour'] == 'blue'
        assert restored.adsorbate.properties['colour'] == 'amber'
        assert restored.adsorbate.properties['inchikey'] == 'ABC'
        assert restored.adsorbate.properties['EOS'] == 'Peng-Robinson'

    @pytest.mark.parametrize('value', ['false', 'null', '001', '"text"', '', '  spaced  ', None])
    def test_aif_custom_metadata_preserves_its_type_and_whitespace(self, value):
        isotherm = pygaps.PointIsotherm(
            pressure=[1], loading=[2], material={'name': 'M', 'note': value},
            adsorbate=pygaps.Adsorbate('custom gas', note=value),
            temperature=77, created_on_time=value,
        )
        restored = pgp.isotherm_from_aif(pgp.isotherm_to_aif(isotherm))
        assert restored.properties['created_on_time'] == value
        assert restored.material.properties['note'] == value
        assert restored.adsorbate.properties['note'] == value

    def test_aif_legacy_custom_metadata_is_still_read(self):
        text = _foreign_aif().replace(
            'loop_', '_created_on_time noon\n_adsorptive_colour amber\nloop_', 1,
        )
        restored = pgp.isotherm_from_aif(text)
        assert restored.properties['created_on_time'] == 'noon'
        assert restored.adsorbate.properties['colour'] == 'amber'
        block = cif.read_string(pgp.isotherm_to_aif(restored)).sole_block()
        assert cif.as_string(block.find_value('_pygaps_created_on_time')) == 'noon'
        assert cif.as_string(block.find_value('_pygaps_adsorbate_colour')) == 'amber'

    def test_aif_write_list_properties(self):
        """Test that list and dict properties survive a round-trip."""
        properties = {
            'numbers': [1, 2.5],
            'strings': ['a b', "it's", 'say "hi"'],
            'mapping': {'a': 1, 'b': [1, 2], 'c': None},
            'empty': [],
            'bracket_text': '[not a list',
        }
        isotherm = pygaps.PointIsotherm(pressure=[1, 2], loading=[1, 2], material='M', adsorbate='nitrogen', temperature=77, **properties)
        round_tripped = pgp.isotherm_from_aif(pgp.isotherm_to_aif(isotherm))

        for key, value in properties.items():
            assert round_tripped.properties[key] == value

    def test_aif_read_legacy_list_properties(self):
        """Test that lists written by older pyGAPS versions are still read."""
        aif_text = pgp.isotherm_to_aif(
            pygaps.PointIsotherm(pressure=[1, 2], loading=[1, 2], material='M', adsorbate='nitrogen', temperature=77)
        )
        aif_text += "\n_pygaps_old '[1 2]'\n"
        assert pgp.isotherm_from_aif(aif_text).properties['old'] == [1, 2]

    def test_aif_row_loops_preserved_as_metadata(self):
        """Test that AIF loops read as rows are written back as metadata."""
        isotherm = pgp.isotherm_from_aif(DATA_AIF_PATH / "02_full_featured.aif")
        aif_text = pgp.isotherm_to_aif(isotherm)

        # the parser has no AIF category for analysis results, so rows travel
        # as JSON metadata rather than as loops
        assert "_pygaps_analysis_fit" in aif_text
        assert "_analysis_fit_model" not in aif_text
        assert "_analysis_bet_area" in aif_text

        round_tripped = pgp.isotherm_from_aif(aif_text)
        for key in ('analysis_fit', 'analysis_fit_param', 'analysis_bet_area'):
            assert round_tripped.properties[key] == isotherm.properties[key]

    def test_aif_custom_row_lists_as_metadata(self):
        """Test that pyGAPS row lists are written as namespaced metadata."""
        rows = [{'Step': 1, 'note': 'a b', 'value_1': 1.5}, {'Step': 2, 'note': None, 'value_1': 2.5}]
        isotherm = pygaps.PointIsotherm(pressure=[1, 2], loading=[1, 2], material='M', adsorbate='nitrogen', temperature=77, my_Rows=rows)
        aif_text = pgp.isotherm_to_aif(isotherm)
        assert "_pygaps_my_Rows" in aif_text
        assert "_pygaps_my_Rows.Step" not in aif_text

        round_tripped = pgp.isotherm_from_aif(aif_text)
        assert round_tripped.properties['my_Rows'] == rows

    def test_aif_reserved_custom_metadata_does_not_override_model_markers(self, basic_modelisotherm):
        basic_modelisotherm.properties.update({
            'model_name': 'a note', 'model_param_K': 123, 'json_columns': ['a note'],
            'original_experimental_method': 'custom note',
        })
        text = pgp.isotherm_to_aif(basic_modelisotherm)
        restored = pgp.isotherm_from_aif(text)
        assert restored.properties['model_name'] == 'a note'
        assert restored.properties['model_param_K'] == 123
        assert restored.properties['json_columns'] == ['a note']
        assert restored.properties['original_experimental_method'] == 'custom note'
        assert restored.model.params == basic_modelisotherm.model.params

    def test_aif_legacy_reserved_properties_name_remains_metadata(self):
        text = _foreign_aif().replace(
            'loop_', '_pygaps_reserved_properties \'{"note": "old"}\'\nloop_', 1,
        )
        assert pgp.isotherm_from_aif(text).properties['reserved_properties'] == {'note': 'old'}

    def test_aif_custom_metadata_namespace_collision_is_rejected(self, basic_pointisotherm):
        basic_pointisotherm.properties.update({
            'created_on_time': 'noon', '_pygaps_created_on_time': 'midnight',
        })
        with pytest.raises(ParsingError, match='conflicts'):
            pgp.isotherm_to_aif(basic_pointisotherm)

    @pytest.mark.parametrize(
        'key',
        [
            '_pygaps_model_name', '_PYGAPS_MODEL_PARAM_K', '_pygaps_pressure_mode',
            '_pygaps_json_columns', '_pygaps_reserved_properties',
            '_pygaps_audit_previous_creation_method',
        ],
    )
    def test_aif_rejects_user_supplied_internal_marker(self, basic_pointisotherm, key):
        basic_pointisotherm.properties[key] = 'user value'
        with pytest.raises(ParsingError, match='reserved.*marker'):
            pgp.isotherm_to_aif(basic_pointisotherm)

    @pytest.mark.parametrize('keys', [('colour', 'COLOUR'), ('COLOUR', 'colour')])
    def test_aif_rejects_case_insensitive_custom_metadata_collision(self, basic_pointisotherm, keys):
        basic_pointisotherm.properties.update({keys[0]: 'blue', keys[1]: 'red'})
        with pytest.raises(ParsingError, match='conflict'):
            pgp.isotherm_to_aif(basic_pointisotherm)

    def test_aif_rejects_encoded_custom_metadata_collision(self, basic_pointisotherm):
        basic_pointisotherm.properties.update({'a-b': 'first', 'a_u002D_b': 'second'})
        with pytest.raises(ParsingError, match='conflict'):
            pgp.isotherm_to_aif(basic_pointisotherm)

    def test_aif_standard_uncertainty_alias_precedence(self, basic_pointisotherm):
        basic_pointisotherm.properties.update({
            'isotherm_type_su': 0.1, 'exptl_isotherm_type_su': 0.2,
        })
        block = cif.read_string(pgp.isotherm_to_aif(basic_pointisotherm)).sole_block()
        assert float(cif.as_string(block.find_value('_exptl_isotherm_type_su'))) == pytest.approx(0.1)

    # Material and adsorbate metadata

    def test_aif_material_properties_are_standard_aif_metadata(self):
        from adsorption_file_parser.aif import read_aif

        isotherm = pygaps.PointIsotherm(
            pressure=[1], loading=[2], material={
                'name': 'M', 'density': 1.2, 'molar_mass': 100,
                'activation_temperature': 150, 'activation_time': 12,
                'sample_mass': 0.1, 'sample_mass_unit': 'g',
            }, adsorbate='nitrogen', temperature=25, temperature_unit='°C',
            units_time='h',
        )
        text = pgp.isotherm_to_aif(isotherm)
        block = cif.read_string(text).sole_block()
        assert float(block.find_value('_adsnt_sample_mass')) == pytest.approx(0.1)
        assert float(block.find_value('_adsnt_sample_density')) == pytest.approx(1.2)
        assert float(block.find_value('_adsnt_molar_mass')) == pytest.approx(100)
        assert float(block.find_value('_adsnt_degas_temperature')) == pytest.approx(150)
        assert float(block.find_value('_adsnt_degas_time')) == pytest.approx(12)
        metadata, _ = read_aif(text)
        assert metadata['adsnt_sample_mass'] == pytest.approx(0.1)
        assert metadata['adsnt_degas_temperature'] == pytest.approx(150)
        restored = pgp.isotherm_from_aif(text)
        assert restored.material.properties['activation_temperature'] == pytest.approx(150)

    def test_aif_flattened_properties_override_duplicate_aif_metadata(self):
        isotherm = pygaps.PointIsotherm(
            pressure=[1], loading=[2],
            material={'name': 'M', 'sample_name': 'sample', 'colour': 'blue'},
            adsorbate=pygaps.Adsorbate('custom gas', cas='74-84-0', colour='amber'),
            temperature=77, adsnt_material_name='duplicate', adsnt_sample_name='duplicate',
            adsorbate_cas='duplicate', adsorptive_cas='duplicate',
        )

        text = pgp.isotherm_to_aif(isotherm)
        block = cif.read_string(text).sole_block()
        assert cif.as_string(block.find_value('_adsnt_material_name')) == 'M'
        assert cif.as_string(block.find_value('_adsnt_sample_name')) == 'sample'
        assert cif.as_string(block.find_value('_adsorptive_cas')) == '74-84-0'
        restored = pgp.isotherm_from_aif(text)
        assert restored.material.properties['colour'] == 'blue'
        assert restored.material.properties['sample_name'] == 'sample'
        assert restored.adsorbate.properties['cas'] == '74-84-0'
        assert restored.adsorbate.properties['colour'] == 'amber'

    def test_aif_material_aliases_keep_existing_precedence(self):
        text = _foreign_aif().replace(
            'loop_',
            '_adsnt_info standard\n_material_info legacy\n'
            '_adsnt_sample_name standard\n_material_sample_name legacy\n'
            '_pygaps_material_sample_name old\nloop_',
            1,
        )
        material = pgp.isotherm_from_aif(text).material
        assert material.properties['info'] == 'legacy'
        assert material.properties['sample_name'] == 'standard'

    def test_aif_legacy_material_unit_property_does_not_override_isotherm_unit(self):
        isotherm = pgp.isotherm_from_aif(_foreign_aif(), _material_unit='custom')
        assert isotherm.material_unit == 'g'
        assert isotherm.material.properties['unit'] == 'custom'

    def test_aif_custom_material_row_list_is_namespaced_once(self):
        rows = [{'step': 1}, {'step': 2}]
        isotherm = pygaps.PointIsotherm(
            pressure=[1], loading=[2], material={'name': 'M', 'steps': rows},
            adsorbate=pygaps.Adsorbate('custom gas', steps=rows), temperature=77,
        )
        text = pgp.isotherm_to_aif(isotherm)
        assert '_pygaps_material_steps' in text
        assert '_pygaps_adsorbate_steps' in text
        assert '_pygaps__pygaps_material_steps' not in text
        restored = pgp.isotherm_from_aif(text)
        assert restored.material.properties['steps'] == rows
        assert restored.adsorbate.properties['steps'] == rows

    @pytest.mark.parametrize('key,value', [
        ('sample_name', 'Sample 1'),
        ('activation_temperature', 150),
    ])
    def test_aif_top_level_named_properties_do_not_block_export(self, key, value):
        isotherm = pygaps.PointIsotherm(
            pressure=[1], loading=[2], material='M', adsorbate='nitrogen', temperature=77,
            **{key: value},
        )
        pgp.isotherm_to_aif(isotherm)

    @pytest.mark.parametrize('key,value', [
        ('sample_name', 'Sample 1'),
        ('activation_temperature', 150),
    ])
    def test_aif_top_level_named_properties_do_not_block_import(self, key, value):
        isotherm = pgp.isotherm_from_aif(_foreign_aif(), **{key: value})
        assert isotherm.material.properties[key] == value

    def test_aif_material_dictionary_import_override(self):
        text = _foreign_aif().replace(
            'loop_', '_adsnt_sample_name original\n_adsnt_degas_temperature 150\n_adsnt_info details\n'
            "_adsnt_sample_mass 0.1\n_units_mass 'mg'\nloop_", 1,
        )
        restored = pgp.isotherm_from_aif(
            text,
            material={
                'name': 'M2', 'sample_name': 'override', 'activation_temperature': 200.0,
                'sample_mass': 0.2, 'sample_mass_unit': 'g',
            },
        )
        assert restored.material.name == 'M2'
        assert restored.material.properties['sample_name'] == 'override'
        assert restored.material.properties['activation_temperature'] == pytest.approx(200.0)
        assert restored.material.properties['sample_mass'] == pytest.approx(0.2)
        assert restored.material.properties['sample_mass_unit'] == 'g'
        assert restored.material.properties['info'] == 'details'
        block = cif.read_string(pgp.isotherm_to_aif(restored)).sole_block()
        assert float(block.find_value('_adsnt_sample_mass')) == pytest.approx(0.2)
        assert cif.as_string(block.find_value('_units_mass')) == 'g'

    def test_aif_sample_name_uses_standard_aif_tag(self):
        isotherm = pygaps.PointIsotherm(
            pressure=[1.0], loading=[2.0],
            material={
                'name': 'M', 'sample_name': 'Sample 1', 'activation_temperature': 150.0,
                'me': 'first', 'n_temperature': 'second',
            },
            adsorbate='nitrogen', temperature=77,
        )

        text = pgp.isotherm_to_aif(isotherm)
        block = cif.read_string(text).sole_block()
        assert cif.as_string(block.find_value('_adsnt_sample_name')) == 'Sample 1'
        assert block.find_value('_pygaps_sample_name') is None
        assert float(block.find_value('_adsnt_degas_temperature')) == pytest.approx(150.0)
        restored = pgp.isotherm_from_aif(text)
        assert restored.material.properties == isotherm.material.properties
        assert 'sample_name' not in restored.properties
        assert restored.iso_id == isotherm.iso_id

    @pytest.mark.parametrize('sample_mass', [0.0, 0.1])
    def test_aif_sample_mass_roundtrip_stays_on_material(self, sample_mass):
        isotherm = pygaps.PointIsotherm(
            pressure=[1], loading=[2],
            material={'name': 'M', 'sample_name': 'Sample 1', 'sample_mass': sample_mass, 'sample_mass_unit': 'mg'},
            adsorbate='nitrogen', temperature=77,
            material_basis='mass', material_unit='g',
        )
        text = pgp.isotherm_to_aif(isotherm)
        block = cif.read_string(text).sole_block()
        assert float(block.find_value('_adsnt_sample_mass')) == pytest.approx(sample_mass)
        assert cif.as_string(block.find_value('_units_mass')) == 'mg'
        assert block.find_value('_pygaps_material_sample_mass_unit') is None
        assert cif.as_string(block.find_value('_units_sorbed_amount')) == 'mmol/g'
        restored = pgp.isotherm_from_aif(text)
        assert restored.material.properties == isotherm.material.properties
        assert restored.properties == isotherm.properties

    def test_aif_foreign_sample_mass_stays_on_material(self):
        text = _foreign_aif().replace('loop_', "_adsnt_sample_mass 0.5\n_units_mass 'mg'\nloop_", 1)
        restored = pgp.isotherm_from_aif(text)
        assert restored.material.properties['sample_mass'] == pytest.approx(0.5)
        assert restored.material.properties['sample_mass_unit'] == 'mg'
        assert 'sample_mass' not in restored.properties
        assert 'sample_mass_unit' not in restored.properties
        assert 'units_mass' not in restored.properties

    def test_aif_mass_unit_without_sample_mass_stays_as_metadata(self):
        text = _foreign_aif().replace('loop_', "_units_mass 'mg'\nloop_", 1)
        restored = pgp.isotherm_from_aif(text)
        assert 'sample_mass_unit' not in restored.material.properties
        assert restored.properties['units_mass'] == 'mg'
        block = cif.read_string(pgp.isotherm_to_aif(restored)).sole_block()
        assert cif.as_string(block.find_value('_units_mass')) == 'mg'

    def test_aif_sample_mass_override_uses_standard_mass_unit(self):
        text = _foreign_aif().replace('loop_', "_units_mass 'mg'\nloop_", 1)
        restored = pgp.isotherm_from_aif(text, material={'name': 'M', 'sample_mass': 0})
        assert restored.material.properties['sample_mass'] == 0
        assert restored.material.properties['sample_mass_unit'] == 'mg'
        assert 'units_mass' not in restored.properties

    def test_aif_conflicting_mass_unit_import_overrides_are_rejected(self):
        text = _foreign_aif().replace('loop_', "_units_mass 'mg'\nloop_", 1)
        with pytest.raises(ParsingError, match='mass units conflict'):
            pgp.isotherm_from_aif(
                text, material={'name': 'M', 'sample_mass': 1, 'sample_mass_unit': 'g'}, units_mass='mg',
            )

    def test_aif_sample_mass_uses_edited_standard_unit(self):
        isotherm = pygaps.PointIsotherm(
            pressure=[1], loading=[2], material={'name': 'M', 'sample_mass': 0.5, 'sample_mass_unit': 'mg'},
            adsorbate='nitrogen', temperature=77,
        )
        document = cif.read_string(pgp.isotherm_to_aif(isotherm))
        document.sole_block().set_pair('_units_mass', "'g'")
        restored = pgp.isotherm_from_aif(document.as_string())
        assert restored.material.properties['sample_mass_unit'] == 'g'
        assert cif.as_string(cif.read_string(pgp.isotherm_to_aif(restored)).sole_block().find_value('_units_mass')) == 'g'

    def test_aif_conflicting_mass_units_are_rejected(self):
        isotherm = pygaps.PointIsotherm(
            pressure=[1], loading=[2], material={'name': 'M', 'sample_mass': 1, 'sample_mass_unit': 'g'},
            adsorbate='nitrogen', temperature=77, units_mass='mg',
        )
        with pytest.raises(ParsingError, match='mass units conflict'):
            pgp.isotherm_to_aif(isotherm)

    @pytest.mark.parametrize('temperature_unit, temperature', [('K', 298.15), ('°C', 25)])
    @pytest.mark.parametrize('parse_units', [False, True])
    def test_aif_activation_temperature_standard_tag_and_roundtrip(self, temperature_unit, temperature, parse_units):
        isotherm = pygaps.PointIsotherm(
            pressure=[1], loading=[2], material={'name': 'M', 'activation_temperature': 150},
            adsorbate='nitrogen', temperature=temperature, temperature_unit=temperature_unit,
        )

        text = pgp.isotherm_to_aif(isotherm)
        block = cif.read_string(text).sole_block()
        assert cif.as_string(block.find_value('_units_temperature')) == temperature_unit
        assert float(block.find_value('_exptl_temperature')) == pytest.approx(temperature)
        assert float(block.find_value('_adsnt_degas_temperature')) == pytest.approx(150)
        assert block.find_value('_activation_temperature') is None
        assert block.find_value('_pygaps_temperature_unit') is None

        restored = pgp.isotherm_from_aif(text, _parse_units=parse_units)
        assert restored.temperature_unit == temperature_unit
        assert restored.to_dict()['temperature'] == pytest.approx(temperature)
        assert 'activation_temperature' not in restored.properties
        assert restored.material.properties['activation_temperature'] == pytest.approx(150)

    def test_aif_activation_temperature_uses_edited_standard_tag(self):
        isotherm = pygaps.PointIsotherm(
            pressure=[1], loading=[2], material={'name': 'M', 'activation_temperature': 150},
            adsorbate='nitrogen', temperature=25, temperature_unit='°C',
        )
        document = cif.read_string(pgp.isotherm_to_aif(isotherm))
        document.sole_block().set_pair('_adsnt_degas_temperature', '200')
        restored = pgp.isotherm_from_aif(document.as_string())
        assert restored.material.properties['activation_temperature'] == pytest.approx(200)

    def test_aif_activation_temperature_respects_forced_temperature_units(self):
        isotherm = pygaps.PointIsotherm(
            pressure=[1], loading=[2], material={'name': 'M', 'activation_temperature': 150},
            adsorbate='nitrogen', temperature=25, temperature_unit='°C',
        )
        restored = pgp.isotherm_from_aif(pgp.isotherm_to_aif(isotherm), _parse_units=True)
        assert restored.temperature_unit == '°C'
        assert restored.material.properties['activation_temperature'] == pytest.approx(150)

    def test_aif_roundtrips_adsorbate_details(self, basic_pointisotherm):
        """The v1.0 writer preserves supported Adsorbate properties."""
        details = {
            'info': 'ethane',
            'inchi': 'InChI=1S/C2H6',
            'cas': '74-84-0',
            'smiles': 'CC',
            'formula': 'C2H6',
            'molar_mass': 30.07,
            'kinetic_diameter': 0.44,
            'quadrupole_moment': 0.1,
        }
        basic_pointisotherm.adsorbate = pygaps.Adsorbate('Custom adsorptive', **details)
        basic_pointisotherm.properties['units_quadrupole_moment'] = 'Debye·Å'

        aif_text = pgp.isotherm_to_aif(basic_pointisotherm)
        restored = pgp.isotherm_from_aif(aif_text)

        quadrupole_units = cif.read_string(aif_text).sole_block().find_value('_units_quadrupole_moment')
        assert quadrupole_units == "'Debye·Å'"
        for key, value in details.items():
            tag = f"_adsorptive_{key}"
            assert tag in aif_text
            assert restored.adsorbate.properties[key] == value

    def test_aif_registry_adsorbate_properties_are_not_repeated(self):
        registry = pygaps.Adsorbate.find('nitrogen')
        adsorbate = pygaps.Adsorbate('nitrogen', **{**registry.properties, 'kinetic_diameter': 0.5})
        isotherm = pygaps.PointIsotherm(
            pressure=[1], loading=[2], material='M', adsorbate=adsorbate, temperature=77,
        )
        text = pgp.isotherm_to_aif(isotherm)
        assert '_adsorptive_molar_mass' not in text
        assert '_adsorptive_quadrupole_moment' not in text
        assert float(cif.read_string(text).sole_block().find_value('_adsorptive_kinetic_diameter')) == pytest.approx(0.5)

    def test_aif_conflicting_custom_adsorbate_metadata_is_rejected(self):
        isotherm = pygaps.PointIsotherm(
            pressure=[1], loading=[2], material='M', adsorbate=pygaps.Adsorbate('custom gas', colour='amber'),
            temperature=77, adsorptive_colour='blue',
        )
        with pytest.raises(ParsingError, match='Custom adsorbate metadata.*conflicts'):
            pgp.isotherm_to_aif(isotherm)

    @pytest.mark.parametrize('reverse', [False, True])
    def test_aif_custom_adsorbate_collision_is_independent_of_order_and_value_type(self, reverse):
        entries = [
            ('adsorbate_colour', pandas.Series([1, 2])),
            ('adsorptive_colour', pandas.Series([3, 4])),
        ]
        if reverse:
            entries.reverse()
        with pytest.raises(ParsingError, match='Custom adsorbate metadata.*conflicts'):
            _namespace_custom_metadata(dict(entries))

    def test_aif_molecular_weight_alias_uses_its_own_units(self):
        text = _foreign_aif().replace(
            'loop_',
            "_adsnt_molar_mass 100\n_units_molar_mass 'g/mol'\n"
            "_adsorptive_molecular_weight 0.028\n_units_molecular_weight 'kg/mol'\nloop_",
            1,
        )
        isotherm = pgp.isotherm_from_aif(text)
        assert isotherm.material.properties['molar_mass'] == pytest.approx(100)
        assert isotherm.adsorbate.properties['molar_mass'] == pytest.approx(28)

    def test_aif_rejects_quadrupole_without_units(self, basic_pointisotherm):
        basic_pointisotherm.adsorbate = pygaps.Adsorbate('Custom adsorptive', quadrupole_moment=1.52)
        with pytest.raises(ParsingError, match='units_quadrupole_moment'):
            pgp.isotherm_to_aif(basic_pointisotherm)

    def test_aif_write_read_quadrupole_with_unit(self, tmp_path_factory):
        """A quadrupole moment is written, and read back, when its unit is set."""
        isotherm = pygaps.PointIsotherm(
            pressure=[1.0],
            loading=[1.0],
            material='M',
            adsorbate=pygaps.Adsorbate('Custom adsorptive', quadrupole_moment=1.52),
            temperature=77,
            units_quadrupole_moment='Debye·Å',
        )
        path = tmp_path_factory.mktemp('aif') / 'quad.aif'
        pgp.isotherm_to_aif(isotherm, path)
        restored = pgp.isotherm_from_aif(path)

        assert '_adsorptive_quadrupole_moment' in path.read_text()
        assert restored.adsorbate.properties['quadrupole_moment'] == pytest.approx(1.52)
        assert restored.properties['units_quadrupole_moment'] == 'Debye·Å'

    @pytest.mark.parametrize(
        'unit,factor',
        [
            ('Debye·Å', 1), ('10^-26 esu cm^2', 1), ('esu cm^2', 1e26),
            ('C m^2', 299792458 / 1e-31), ('e Å^2', 1.602176634e-39 * 299792458 / 1e-31),
        ],
    )
    def test_aif_quadrupole_converts_to_registry_units(self, unit, factor):
        isotherm = pygaps.PointIsotherm(
            pressure=[1], loading=[2], material='M',
            adsorbate=pygaps.Adsorbate('custom', quadrupole_moment=1.52),
            temperature=77, units_quadrupole_moment=unit,
        )
        text = pgp.isotherm_to_aif(isotherm)
        block = cif.read_string(text).sole_block()
        assert float(block.find_value('_adsorptive_quadrupole_moment')) == pytest.approx(1.52 / factor)
        restored = pgp.isotherm_from_aif(text)
        assert restored.adsorbate.properties['quadrupole_moment'] == pytest.approx(1.52)
        assert restored.properties['units_quadrupole_moment'] == 'Debye·Å'
        again = pgp.isotherm_from_aif(pgp.isotherm_to_aif(restored))
        assert again.adsorbate.properties['quadrupole_moment'] == pytest.approx(1.52)

    @pytest.mark.parametrize('unit', ['Debye', 'unknown'])
    def test_aif_quadrupole_rejects_unsupported_units(self, unit):
        isotherm = pygaps.PointIsotherm(
            pressure=[1], loading=[2], material='M',
            adsorbate=pygaps.Adsorbate('custom', quadrupole_moment=1.52),
            temperature=77, units_quadrupole_moment=unit,
        )
        with pytest.raises(ParsingError, match='Unsupported units_quadrupole_moment'):
            pgp.isotherm_to_aif(isotherm)
        text = _foreign_aif().replace(
            'loop_', f"_adsorptive_quadrupole_moment 1.52\n_units_quadrupole_moment '{unit}'\nloop_", 1,
        )
        with pytest.raises(ParsingError, match='Unsupported units_quadrupole_moment'):
            pgp.isotherm_from_aif(text)

    # Units and dimensional values

    @pytest.mark.parametrize(
        'unit, loading_basis, loading_unit, material_basis, material_unit',
        [
            ('mmol/kg', 'molar', 'mmol', 'mass', 'kg'),
            ('mmol/cm3', 'molar', 'mmol', 'volume', 'cm3'),
            ('mg/g', 'mass', 'mg', 'mass', 'g'),
            ('% mass', 'percent', None, 'mass', None),
        ],
    )
    def test_aif_foreign_loading_units(self, unit, loading_basis, loading_unit, material_basis, material_unit):
        isotherm = pgp.isotherm_from_aif(_foreign_aif(loading_unit=unit))
        assert isotherm.loading_basis == loading_basis
        assert isotherm.material_basis == material_basis
        if loading_unit is not None:
            assert isotherm.loading_unit == loading_unit
            assert isotherm.material_unit == material_unit
        assert isotherm.data_raw['loading'].iloc[0] == 2

    @pytest.mark.parametrize('unit, expected', [('MegPA', 'MPa'), ('KiloPa', 'kPa')])
    def test_aif_pressure_unit_spellings_without_afp_mutation(self, unit, expected):
        assert pgp.isotherm_from_aif(_foreign_aif(pressure_unit=unit)).pressure_unit == expected

    def test_aif_import_does_not_mutate_afp_pressure_units(self):
        subprocess.run(
            [sys.executable, '-c', textwrap.dedent(
                """
                from copy import deepcopy
                from adsorption_file_parser.utils.unit_parsing import ALIAS_PRESSURE_UNIT
                before = deepcopy(ALIAS_PRESSURE_UNIT)
                import pygaps
                assert ALIAS_PRESSURE_UNIT == before
                """
            )],
            check=True,
        )

    def test_aif_rejects_relative_pressure_unit(self):
        with pytest.raises(ParsingError, match='absolute pressure unit'):
            pgp.isotherm_from_aif(_foreign_aif(pressure_unit='relative'))

    def test_aif_force_parse_units_overrides_hints(self, basic_pointisotherm):
        document = cif.read_string(pgp.isotherm_to_aif(basic_pointisotherm))
        block = document.sole_block()
        block.set_pair('_units_pressure', 'kPa')
        block.set_pair('_units_sorbed_amount', "'mol/kg'")
        block.set_pair('_units_temperature', "'°C'")
        block.set_pair('_exptl_temperature', '25')
        text = document.as_string()
        standard = pgp.isotherm_from_aif(text)
        assert (standard.pressure_unit, standard.loading_unit, standard.material_unit) == ('kPa', 'mol', 'kg')
        assert list(standard.data_raw['loading']) == pytest.approx(list(basic_pointisotherm.data_raw['loading']))
        restored = pgp.isotherm_from_aif(text, _parse_units=True)
        assert (restored.pressure_unit, restored.loading_unit, restored.material_unit) == ('kPa', 'mol', 'kg')
        assert restored.temperature_unit == '°C'
        assert restored.temperature == pytest.approx(298.15)

    def test_aif_force_parse_units_overrides_percent_hints(self):
        isotherm = pygaps.PointIsotherm(
            pressure=[1], loading=[2], material='M', adsorbate='nitrogen', temperature=77,
            loading_basis='percent', material_basis='mass', loading_unit=None, material_unit=None,
        )
        document = cif.read_string(pgp.isotherm_to_aif(isotherm))
        document.sole_block().set_pair('_units_sorbed_amount', "'mol/kg'")
        restored = pgp.isotherm_from_aif(document.as_string(), _parse_units=True)
        assert (restored.loading_basis, restored.loading_unit) == ('molar', 'mol')
        assert (restored.material_basis, restored.material_unit) == ('mass', 'kg')

    def test_aif_force_parse_percent_units_clears_previous_units(self, basic_pointisotherm):
        document = cif.read_string(pgp.isotherm_to_aif(basic_pointisotherm))
        document.sole_block().set_pair('_units_sorbed_amount', "'% mass'")
        restored = pgp.isotherm_from_aif(document.as_string(), _parse_units=True)
        assert restored.loading_basis == 'percent'
        assert restored.loading_unit is None
        assert restored.material_unit is None

    @pytest.mark.parametrize('unit_property', ['units_pressure', 'units_temperature', 'units_sorbed_amount'])
    def test_aif_unit_attributes_override_duplicate_properties(self, basic_pointisotherm, unit_property):
        basic_pointisotherm.properties[unit_property] = 'duplicate'
        text = pgp.isotherm_to_aif(basic_pointisotherm)
        assert 'duplicate' not in text
        assert pgp.isotherm_from_aif(text).units == basic_pointisotherm.units

    def test_aif_point_unit_override_remains_supported(self, basic_pointisotherm):
        restored = pgp.isotherm_from_aif(pgp.isotherm_to_aif(basic_pointisotherm), pressure_unit='kPa')
        assert restored.pressure_unit == 'kPa'

    @pytest.mark.parametrize('pressure_mode', ['relative', 'relative%'])
    @pytest.mark.parametrize('loading_basis', ['fraction', 'percent'])
    @pytest.mark.parametrize('material_basis', ['mass', 'molar'])
    def test_aif_dimensionless_units_without_implied_markers(self, pressure_mode, loading_basis, material_basis):
        isotherm = pygaps.PointIsotherm(
            pressure=[0.1, 0.3], loading=[0.1, 0.2],
            material='M', adsorbate='nitrogen', temperature=77,
            pressure_mode=pressure_mode, loading_basis=loading_basis, loading_unit=None,
            material_basis=material_basis, material_unit=None,
        )
        text = pgp.isotherm_to_aif(isotherm)
        assert '_pygaps_implied_units_' not in text
        block = cif.read_string(text).sole_block()
        assert cif.as_string(block.find_value('_pygaps_loading_unit')) == 'null'
        assert cif.as_string(block.find_value('_pygaps_material_unit')) == 'null'
        restored = pgp.isotherm_from_aif(text)
        assert (restored.pressure_mode, restored.pressure_unit) == (pressure_mode, None)
        assert (restored.loading_basis, restored.loading_unit) == (loading_basis, None)
        assert (restored.material_basis, restored.material_unit) == (material_basis, None)

    def test_aif_celsius_temperature_roundtrip_preserves_precision(self):
        temperature = 25.1234567890123
        activation_temperature = 150.1234567890123
        isotherm = pygaps.PointIsotherm(
            pressure=[1], loading=[2], material={'name': 'M', 'activation_temperature': activation_temperature},
            adsorbate='nitrogen', temperature=temperature, temperature_unit='°C',
        )
        restored = pgp.isotherm_from_aif(pgp.isotherm_to_aif(isotherm))
        assert restored.to_dict()['temperature'] == temperature
        assert restored.material.properties['activation_temperature'] == activation_temperature

    @pytest.mark.parametrize('fixture_name', ['basic_isotherm', 'basic_pointisotherm', 'basic_modelisotherm'])
    def test_aif_celsius_temperature_for_all_isotherm_types(self, request, fixture_name):
        isotherm = request.getfixturevalue(fixture_name)
        isotherm.convert_temperature('°C')
        temperature = isotherm.to_dict()['temperature']

        text = pgp.isotherm_to_aif(isotherm)
        block = cif.read_string(text).sole_block()
        assert cif.as_string(block.find_value('_units_temperature')) == '°C'
        assert float(block.find_value('_exptl_temperature')) == temperature
        restored = pgp.isotherm_from_aif(text)
        assert type(restored) is type(isotherm)
        assert restored.temperature_unit == '°C'
        assert restored.to_dict()['temperature'] == temperature

    def test_aif_foreign_fahrenheit_is_converted_to_kelvin(self):
        text = _foreign_aif().replace('_units_temperature K', '_units_temperature F')
        text = text.replace('_exptl_temperature 298.15', '_exptl_temperature 77')
        restored = pgp.isotherm_from_aif(text)
        assert restored.temperature_unit == 'K'
        assert restored.temperature == pytest.approx(298.15)

    def test_aif_write_dependent_units(self):
        """Test that units required by dimensional values are written."""
        isotherm = pygaps.PointIsotherm(
            isotherm_data=pandas.DataFrame(
                {
                    'pressure': [1, 2],
                    'loading': [1, 2],
                    'enthalpy': [30, 25],
                }
            ),
            pressure_key='pressure',
            loading_key='loading',
            material={'name': 'M', 'density': 1.2, 'molar_mass': 100, 'activation_time': 12, 'sample_mass': 0.1},
            adsorbate='nitrogen',
            temperature=77,
            units_mass='mg', units_time='h',
        )
        aif_text = pgp.isotherm_to_aif(isotherm)
        block = cif.read_string(aif_text).sole_block()

        def unit_of(tag):
            value = block.find_value(tag)
            return cif.as_string(value) if value is not None else None

        assert unit_of('_units_mass') == 'mg'
        assert unit_of('_units_density') == 'g/cm3'
        assert unit_of('_units_molar_mass') == 'g/mol'
        assert unit_of('_units_time') == 'h'
        assert unit_of('_units_enthalpy') == 'kJ/mol'
        assert aif_text.index("_units_enthalpy") < aif_text.index("loop_")

        # Intrinsic units are not read back as metadata; explicit units are.
        round_tripped = pgp.isotherm_from_aif(aif_text)
        assert round_tripped.properties['units_time'] == 'h'
        for key in ('units_density', 'units_molar_mass', 'units_molecular_weight', 'units_enthalpy'):
            assert key not in round_tripped.properties

    def test_aif_write_dependent_units_not_read_back(self, tmp_path_factory):
        """Intrinsic units are converted; sample mass units belong to the material."""
        isotherm = pygaps.PointIsotherm(
            isotherm_data=pandas.DataFrame({'pressure': [1.0], 'loading': [1.0], 'enthalpy': [30.0]}),
            pressure_key='pressure',
            loading_key='loading',
            material={'name': 'M', 'density': 1.2, 'molar_mass': 100, 'activation_time': 12, 'sample_mass': 0.1},
            adsorbate='nitrogen',
            temperature=77,
            units_mass='mg', units_time='h',
        )
        path = tmp_path_factory.mktemp('aif') / 'units.aif'
        pgp.isotherm_to_aif(isotherm, path)
        restored = pgp.isotherm_from_aif(path)

        assert restored.material.properties['sample_mass_unit'] == 'mg'
        assert 'units_mass' not in restored.properties
        # These only echo the pyGAPS defaults, so they are not properties.
        assert restored.properties['units_time'] == 'h'
        for key in ('units_density', 'units_molar_mass', 'units_molecular_weight', 'units_enthalpy'):
            assert key not in restored.properties

    def test_aif_read_legacy_dependent_units_are_metadata(self):
        """A foreign file's unit tags are kept, since no marker says they are defaults."""
        aif_text = textwrap.dedent(
            """
            data_x
            _audit_aif_version 1.0
            _exptl_method volumetric
            _exptl_temperature 298.0
            _adsnt_material_name M
            _adsorptive_name nitrogen
            _units_temperature K
            _units_pressure bar
            _units_sorbed_amount mmol/g
            _units_enthalpy kJ/mol
            loop_
            _adsorp_pressure
            _adsorp_amount
            1.0 1.0
            """
        ).strip()

        isotherm = pgp.isotherm_from_aif(aif_text)
        assert isotherm.properties['units_enthalpy'] == 'kJ/mol'

    def test_aif_foreign_density_and_molar_mass_units_are_converted(self):
        text = _foreign_aif().replace(
            'loop_', "_adsnt_sample_density 1000\n_units_density 'kg/m3'\n"
            "_adsnt_molar_mass 0.1\n_units_molar_mass 'kg/mol'\nloop_", 1,
        )
        restored = pgp.isotherm_from_aif(text)
        assert restored.material.properties['density'] == pytest.approx(1)
        assert restored.material.properties['molar_mass'] == pytest.approx(100)

    def test_aif_analysis_units_must_be_supported(self):
        text = _foreign_aif().replace(
            'loop_', "_analysis_bet_area 100\n_units_surface_area 'invalid'\nloop_", 1,
        )
        with pytest.raises(ParsingError, match='units_surface_area'):
            pgp.isotherm_from_aif(text)

    @pytest.mark.parametrize('unit', [None, 'furlong/fortnight'])
    def test_aif_density_requires_supported_unit(self, unit):
        value = '_adsnt_sample_density 1\n'
        if unit is not None:
            value += f"_units_density '{unit}'\n"
        with pytest.raises(ParsingError, match='units_density'):
            pgp.isotherm_from_aif(_foreign_aif().replace('loop_', value + 'loop_', 1))

    # Relative pressure

    def test_aif_write_read_relative_pressure_fraction_basis(self, tmp_path_factory):
        """Relative pressure is restored from its hint; fraction basis is retained."""
        isotherm = pygaps.PointIsotherm(
            pressure=[0.1, 0.3, 0.8],
            loading=[0.1, 0.2, 0.3],
            material='M',
            adsorbate='nitrogen',
            temperature=77,
            pressure_mode='relative',
            loading_basis='fraction',
            material_basis='molar',
        )
        path = tmp_path_factory.mktemp('aif') / 'relative.aif'
        pgp.isotherm_to_aif(isotherm, path)
        restored = pgp.isotherm_from_aif(path)

        assert restored.pressure_mode == 'relative'
        assert restored.pressure_unit is None
        assert restored.loading_basis == 'fraction'
        assert restored.material_basis == 'molar'
        assert list(restored.data_raw['pressure']) == pytest.approx(list(isotherm.data_raw['pressure']))

    @pytest.mark.parametrize('mode, pressure', [('relative', 0.25), ('relative%', 25)])
    @pytest.mark.parametrize('suffix', ['_su', '_uncertainty'])
    def test_aif_relative_pressure_uncertainty_roundtrip(self, mode, pressure, suffix):
        column = f'pressure{suffix}'
        isotherm = pygaps.PointIsotherm(
            isotherm_data=pandas.DataFrame({
                'pressure': [pressure], 'loading': [2], column: [pressure / 10],
            }), pressure_key='pressure', loading_key='loading',
            material='M', adsorbate='nitrogen', temperature=77, pressure_mode=mode,
        )
        text = pgp.isotherm_to_aif(isotherm)
        factor = c_pressure(1.0, mode, 'absolute', '', 'bar', adsorbate=isotherm.adsorbate, temp=77)
        block = cif.read_string(text).sole_block()
        assert float(block.find_values(f'_adsorp_{column}')[0]) == pytest.approx(pressure / 10 * factor)

        restored = pgp.isotherm_from_aif(text)
        assert restored.pressure_mode == mode
        assert restored.data_raw['pressure'].iloc[0] == pytest.approx(pressure)
        assert restored.data_raw[column].iloc[0] == pytest.approx(pressure / 10)

        absolute = pgp.isotherm_from_aif(text, _parse_units=True)
        assert (absolute.pressure_mode, absolute.pressure_unit) == ('absolute', 'bar')
        assert absolute.data_raw['pressure'].iloc[0] == pytest.approx(pressure * factor)
        assert absolute.data_raw[column].iloc[0] == pytest.approx(pressure / 10 * factor)

    def test_aif_relative_pressure_hint_uses_edited_standard_unit(self):
        isotherm = pygaps.PointIsotherm(
            pressure=[0.25], loading=[2], material='M', adsorbate='nitrogen',
            temperature=77, pressure_mode='relative',
        )
        document = cif.read_string(pgp.isotherm_to_aif(isotherm))
        block = document.sole_block()
        pressure = float(block.find_values('_adsorp_pressure')[0])
        block.set_pair('_units_pressure', 'kPa')
        block.find_values('_adsorp_pressure')[0] = str(pressure * 100)
        restored = pgp.isotherm_from_aif(document.as_string())
        assert restored.pressure_mode == 'relative'
        assert restored.data_raw['pressure'].iloc[0] == pytest.approx(0.25)

    @pytest.mark.parametrize('column', ['p0', 'fugacity', 'fugacity_component_1'])
    def test_aif_relative_hint_rejects_absolute_supplementary_pressure(self, column):
        text = _foreign_aif().replace(
            '_units_sorbed_amount', '_pygaps_pressure_mode relative\n_units_sorbed_amount', 1,
        ).replace('_adsorp_amount\n1 2', f'_adsorp_amount\n_adsorp_{column}\n1 2 3')
        with pytest.raises(ParsingError, match='read with _parse_units=True'):
            pgp.isotherm_from_aif(text)
        restored = pgp.isotherm_from_aif(text, _parse_units=True)
        assert restored.pressure_mode == 'absolute'
        assert restored.data_raw['pressure_saturation' if column == 'p0' else column].iloc[0] == 3

    def test_aif_relative_pressure_fugacity_without_unit_is_rejected_on_export(self):
        isotherm = pygaps.PointIsotherm(
            isotherm_data=pandas.DataFrame({'pressure': [0.2], 'loading': [1], 'fugacity': [0.1]}),
            pressure_key='pressure', loading_key='loading', material='M', adsorbate='nitrogen',
            temperature=77, pressure_mode='relative',
        )
        with pytest.raises(ParsingError, match='fugacity.*unit is not tracked'):
            pgp.isotherm_to_aif(isotherm)

    def test_aif_relative_pressure_hint_without_backend_fails_explicitly(self):
        text = _foreign_aif().replace('_adsorptive_name nitrogen', '_adsorptive_name unknown')
        text = text.replace('_units_pressure', '_pygaps_pressure_mode relative\n_units_pressure', 1)
        with pytest.raises(ParsingError, match='Cannot restore relative pressure'):
            pgp.isotherm_from_aif(text)
        assert pgp.isotherm_from_aif(text, _parse_units=True).pressure_mode == 'absolute'

    def test_aif_relative_pressure_hint_rejects_zero_saturation(self, monkeypatch):
        isotherm = pygaps.PointIsotherm(
            pressure=[0.25], loading=[2], material='M', adsorbate='nitrogen',
            temperature=77, pressure_mode='relative',
        )
        text = pgp.isotherm_to_aif(isotherm)
        monkeypatch.setattr(pygaps.Adsorbate, 'saturation_pressure', lambda *args, **kwargs: 0.0)
        with pytest.raises(ParsingError, match='finite positive saturation pressure'):
            pgp.isotherm_from_aif(text)
        with pytest.raises(ParsingError, match='finite positive saturation pressure'):
            pgp.isotherm_to_aif(isotherm)

    def test_aif_relative_pressure_rejects_duplicate_primary_pressure(self):
        isotherm = pygaps.PointIsotherm(
            isotherm_data=pandas.DataFrame({
                'pressure': [0.2], 'loading': [1], 'pressure_relative': [0.2],
                'pressure_saturation': [1],
            }),
            pressure_key='pressure', loading_key='loading',
            material='M', adsorbate='nitrogen', temperature=77, pressure_mode='relative',
        )
        with pytest.raises(ParsingError, match='Relative pressure is already the primary'):
            pgp.isotherm_to_aif(isotherm)

    @pytest.mark.parametrize('mode,pressure', [('relative', 0.25), ('relative%', 25)])
    @pytest.mark.parametrize('column', ['pressure_saturation', 'saturation_pressure', 'p0'])
    def test_aif_relative_pressure_omits_saturation(self, mode, pressure, column, caplog):
        isotherm = pygaps.PointIsotherm(
            isotherm_data=pandas.DataFrame({
                'pressure': [pressure], 'loading': [2], column: [200], f'{column}_su': [3],
            }), pressure_key='pressure', loading_key='loading',
            material='M', adsorbate='nitrogen', temperature=77, pressure_mode=mode,
            pressure_saturation_unit='kPa',
        )
        text = pgp.isotherm_to_aif(isotherm)
        block = cif.read_string(text).sole_block()
        assert len(block.find_values('_adsorp_p0')) == 0
        assert len(block.find_values('_adsorp_p0_su')) == 0
        assert block.find_value('_pressure_saturation_unit') is None
        assert 'Per-point saturation pressures are omitted' in caplog.text
        assert 'pressure_saturation_unit is ignored' in caplog.text
        restored = pgp.isotherm_from_aif(text)
        assert restored.pressure_mode == mode
        assert restored.pressure_unit is None
        assert restored.data_raw['pressure'].iloc[0] == pytest.approx(pressure)
        assert 'pressure_saturation' not in restored.data_raw
        assert isotherm.data_raw[column].iloc[0] == 200

    def test_aif_relative_pressure_without_reference_or_backend_fails(self):
        isotherm = pygaps.PointIsotherm(
            pressure=[0.1], loading=[1], material='M', adsorbate=pygaps.Adsorbate('unknown'),
            temperature=77, pressure_mode='relative',
        )
        with pytest.raises(ParsingError, match='Cannot convert relative pressure'):
            pgp.isotherm_to_aif(isotherm)

    def test_aif_relative_saturation_without_backend_warns_and_fails(self, caplog):
        isotherm = pygaps.PointIsotherm(
            isotherm_data=pandas.DataFrame({'pressure': [0.2], 'loading': [2], 'saturation_pressure': [7.7]}),
            pressure_key='pressure', loading_key='loading', material='M', adsorbate=pygaps.Adsorbate('unknown'),
            temperature=77, pressure_mode='relative',
        )
        with pytest.raises(ParsingError, match='Cannot convert relative pressure'):
            pgp.isotherm_to_aif(isotherm)
        assert 'Per-point saturation pressures are omitted' in caplog.text

    @pytest.mark.parametrize('column', ['pressure_saturation', 'saturation_pressure', 'p0'])
    def test_aif_absolute_saturation_pressure_is_preserved_with_warning(self, column, caplog):
        isotherm = pygaps.PointIsotherm(
            isotherm_data=pandas.DataFrame({'pressure': [0.5], 'loading': [2], column: [2]}),
            pressure_key='pressure', loading_key='loading', material='M', adsorbate='nitrogen',
            temperature=77, pressure_unit='bar', pressure_saturation_unit='kPa',
        )
        restored = pgp.isotherm_from_aif(pgp.isotherm_to_aif(isotherm))
        assert restored.data_raw['pressure_saturation'].iloc[0] == pytest.approx(2)
        assert restored.pressure_unit == 'bar'
        assert 'AIF export assumes' in caplog.text
        assert 'pressure_saturation_unit is ignored' in caplog.text
        assert 'pressure_saturation_unit' not in restored.properties

    # Model reconstruction and unit validation

    def test_aif_model_rejects_edited_loading_units(self, basic_modelisotherm):
        document = cif.read_string(pgp.isotherm_to_aif(basic_modelisotherm))
        document.sole_block().set_pair('_units_sorbed_amount', "'mol/g'")
        with pytest.raises(ParsingError, match='conflict.*with the stored model parameters'):
            pgp.isotherm_from_aif(document.as_string())

    def test_aif_model_rejects_edited_pressure_units(self, basic_modelisotherm):
        document = cif.read_string(pgp.isotherm_to_aif(basic_modelisotherm))
        block = document.sole_block()
        assert cif.as_string(block.find_value('_pygaps_pressure_unit')) == basic_modelisotherm.pressure_unit
        block.set_pair('_units_pressure', 'kPa')
        with pytest.raises(ParsingError, match='pressure unit conflicts with the stored model parameters'):
            pgp.isotherm_from_aif(document.as_string())

    def test_aif_model_accepts_equivalent_loading_units(self, basic_modelisotherm):
        document = cif.read_string(pgp.isotherm_to_aif(basic_modelisotherm))
        document.sole_block().set_pair('_units_sorbed_amount', "'mol/kg'")
        restored = pgp.isotherm_from_aif(document.as_string())
        assert (restored.loading_unit, restored.material_unit) == ('mol', 'kg')
        assert restored.loading_at(1) == pytest.approx(basic_modelisotherm.loading_at(1))

    @pytest.mark.parametrize(
        'override',
        [
            {'pressure_unit': 'kPa'},
            {'pressure_mode': 'relative'},
            {'loading_unit': 'mol'},
            {'material_unit': 'kg'},
        ],
    )
    @pytest.mark.parametrize('legacy', [False, True])
    def test_aif_model_rejects_incompatible_unit_overrides(self, basic_modelisotherm, override, legacy):
        text = pgp.isotherm_to_aif(basic_modelisotherm)
        if legacy:
            text = '\n'.join(
                line for line in text.splitlines()
                if not line.startswith(('_pygaps_pressure_', '_pygaps_loading_', '_pygaps_material_'))
                or line.startswith(('_pygaps_model_', '_pygaps_material_activation_'))
            )
        with pytest.raises(ParsingError, match='stored model parameters'):
            pgp.isotherm_from_aif(text, **override)

    def test_aif_model_accepts_equivalent_loading_unit_overrides(self, basic_modelisotherm):
        restored = pgp.isotherm_from_aif(
            pgp.isotherm_to_aif(basic_modelisotherm), loading_unit='mol', material_unit='kg',
        )
        assert (restored.loading_unit, restored.material_unit) == ('mol', 'kg')
        assert restored.loading_at(1) == pytest.approx(basic_modelisotherm.loading_at(1))

    def test_aif_model_override_does_not_hide_edited_unit(self, basic_modelisotherm):
        document = cif.read_string(pgp.isotherm_to_aif(basic_modelisotherm))
        document.sole_block().set_pair('_units_pressure', 'kPa')
        with pytest.raises(ParsingError, match='stored model parameters'):
            pgp.isotherm_from_aif(document.as_string(), pressure_unit='bar')

    def test_aif_relative_model_requires_its_pressure_hint(self, basic_modelisotherm):
        basic_modelisotherm.pressure_mode = 'relative'
        basic_modelisotherm.pressure_unit = None
        text = pgp.isotherm_to_aif(basic_modelisotherm)
        assert pgp.isotherm_from_aif(text).pressure_mode == 'relative'
        with pytest.raises(ParsingError, match='Cannot ignore the relative-pressure hint'):
            pgp.isotherm_from_aif(text, _parse_units=True)
        document = cif.read_string(text)
        document.sole_block().set_pair('_units_pressure', 'bar')
        with pytest.raises(ParsingError, match='model parameters conflict'):
            pgp.isotherm_from_aif(document.as_string())

    def test_aif_relative_model_rejects_pressure_mode_override(self, basic_modelisotherm):
        basic_modelisotherm.pressure_mode = 'relative'
        basic_modelisotherm.pressure_unit = None
        with pytest.raises(ParsingError, match='stored model parameters'):
            pgp.isotherm_from_aif(pgp.isotherm_to_aif(basic_modelisotherm), pressure_mode='relative%')

    @pytest.mark.parametrize('field', ['pressure_range_min', 'loading_range_max'])
    def test_aif_model_rejects_missing_range(self, basic_modelisotherm, field):
        text = pgp.isotherm_to_aif(basic_modelisotherm)
        text = '\n'.join(line for line in text.splitlines() if not line.startswith(f'_pygaps_model_{field} '))
        with pytest.raises(ParsingError, match=f'_pygaps_model_{field}'):
            pgp.isotherm_from_aif(text)

    def test_aif_model_rejects_missing_parameters(self, basic_modelisotherm):
        text = pgp.isotherm_to_aif(basic_modelisotherm)
        text = '\n'.join(line for line in text.splitlines() if not line.startswith('_pygaps_model_param_'))
        with pytest.raises(ParsingError, match='model.*parameter'):
            pgp.isotherm_from_aif(text)

    def test_aif_model_rejects_partially_missing_parameters(self, basic_modelisotherm):
        document = cif.read_string(pgp.isotherm_to_aif(basic_modelisotherm))
        document.sole_block().set_pair('_pygaps_model_name', 'Langmuir')
        with pytest.raises(ParsingError, match='model.*parameter'):
            pgp.isotherm_from_aif(document.as_string())

    # Data columns

    def test_aif_custom_primary_columns(self):
        isotherm = pygaps.PointIsotherm(
            isotherm_data=pandas.DataFrame({'P': [1.0, 2.0], 'Q': [3.0, 4.0]}),
            pressure_key='P', loading_key='Q', material='M', adsorbate='nitrogen', temperature=77,
        )
        restored = pgp.isotherm_from_aif(pgp.isotherm_to_aif(isotherm))
        assert list(restored.data_raw['pressure']) == [1, 2]
        assert list(restored.data_raw['loading']) == [3, 4]

    def test_aif_custom_primary_column_collision_is_rejected(self):
        isotherm = pygaps.PointIsotherm(
            isotherm_data=pandas.DataFrame({'P': [1.0], 'Q': [3.0], 'pressure': [9.0]}),
            pressure_key='P', loading_key='Q', material='M', adsorbate='nitrogen', temperature=77,
        )
        with pytest.raises(ParsingError, match='Multiple isotherm columns map to AIF column'):
            pgp.isotherm_to_aif(isotherm)

    def test_aif_write_precision(self):
        """Test that full floating-point precision survives a round trip."""
        isotherm = pygaps.PointIsotherm(
            pressure=[1e-12, 1.23456789012e-9, 100.0, 1.5e7],
            loading=[2e-11, 0.123456789, 1.0, 12345678.9],
            material='M',
            adsorbate='nitrogen',
            temperature=77,
        )
        aif_text = pgp.isotherm_to_aif(isotherm)
        data = pgp.isotherm_from_aif(aif_text).data_raw

        # the parser writes full float precision, so no digits are lost
        assert list(data['pressure']) == pytest.approx([1e-12, 1.23456789012e-9, 100.0, 1.5e7], rel=1e-12)
        assert list(data['loading']) == pytest.approx([2e-11, 0.123456789, 1.0, 12345678.9], rel=1e-12)
        assert data['pressure'].dtype == float

    def test_aif_write_read_supplementary_columns(self, tmp_path_factory):
        """Numeric supplementary data columns survive a round-trip."""
        isotherm = pygaps.PointIsotherm(
            isotherm_data=pandas.DataFrame(
                {
                    'pressure': [1.0, 2.0],
                    'loading': [1.0, 2.0],
                    'enthalpy': [30.0, 25.0],
                    'time_elapsed': [0.0, 5.0],
                }
            ),
            pressure_key='pressure',
            loading_key='loading',
            material='M',
            adsorbate='nitrogen',
            temperature=77,
            units_time='h',
        )
        path = tmp_path_factory.mktemp('aif') / 'columns.aif'
        pgp.isotherm_to_aif(isotherm, path)
        restored = pgp.isotherm_from_aif(path)

        assert sorted(restored.other_keys) == ['enthalpy', 'time_elapsed']
        assert list(restored.data_raw['enthalpy']) == pytest.approx([30.0, 25.0])

    def test_aif_write_read_text_columns(self, tmp_path_factory):
        """Text columns remain aligned with points across both branches."""
        isotherm = pygaps.PointIsotherm(
            isotherm_data=pandas.DataFrame(
                {
                    'pressure': [1.0, 2.0, 1.5],
                    'loading': [1.0, 2.0, 1.5],
                    'note': ['stable', None, 'noisy'],
                    'date_step': ['2024-01-01T00:00:00Z', '2024-01-01T01:00:00Z', '2024-01-01T02:00:00Z'],
                    'branch': [0, 0, 1],
                }
            ),
            pressure_key='pressure',
            loading_key='loading',
            material='M',
            adsorbate='nitrogen',
            temperature=77,
        )
        path = tmp_path_factory.mktemp('aif') / 'text.aif'
        pgp.isotherm_to_aif(isotherm, path)
        text = path.read_text(encoding='utf-8')
        assert '_adsorp_note' in text
        assert '_desorp_note' in text
        assert '_pygaps_note' not in text
        assert '_pygaps_json_columns' not in text
        first = pgp.isotherm_from_aif(path)

        assert first.data_raw['note'].iloc[0] == 'stable'
        assert pandas.isna(first.data_raw['note'].iloc[1])
        assert first.data_raw['note'].iloc[2] == 'noisy'
        assert list(first.data_raw['date_step']) == list(isotherm.data_raw['date_step'])

        pgp.isotherm_to_aif(first, path)
        second = pgp.isotherm_from_aif(path)
        assert second.data_raw['note'].iloc[0] == 'stable'
        assert pandas.isna(second.data_raw['note'].iloc[1])
        assert second.data_raw['note'].iloc[2] == 'noisy'

    def test_aif_text_data_column_roundtrip(self, basic_pointisotherm):
        values = list(basic_pointisotherm.data_raw['text_data'])
        restored = pgp.isotherm_from_aif(pgp.isotherm_to_aif(basic_pointisotherm))
        assert list(restored.data_raw['text_data']) == values
        assert 'text_data' not in restored.properties
        restored_again = pgp.isotherm_from_aif(pgp.isotherm_to_aif(restored))
        assert list(restored_again.data_raw['text_data']) == values

    def test_aif_text_data_property_roundtrip(self):
        isotherm = pygaps.PointIsotherm(
            pressure=[1.0], loading=[2.0], material='M', adsorbate='nitrogen',
            temperature=77, text_data='user metadata',
        )
        restored = pgp.isotherm_from_aif(pgp.isotherm_to_aif(isotherm))
        assert restored.properties['text_data'] == 'user metadata'

    def test_aif_reads_foreign_text_data_metadata(self):
        text = _foreign_aif().replace('loop_', "_text_data 'external information'\nloop_", 1)
        assert pgp.isotherm_from_aif(text).properties['text_data'] == 'external information'

    @pytest.mark.parametrize(
        'values',
        [
            [['a', 'b'], {'note': 'c'}, '["ordinary text"]', None],
            ['001', '', '  ', 'ordinary text'],
        ],
    )
    def test_aif_encoded_data_column_roundtrip(self, values):
        isotherm = pygaps.PointIsotherm(
            isotherm_data=pandas.DataFrame({
                'pressure': [1.0, 2.0, 1.5, 1.0],
                'loading': [1.0, 2.0, 1.5, 1.0],
                'notes': values,
                'branch': [0, 0, 1, 1],
            }),
            pressure_key='pressure', loading_key='loading',
            material='M', adsorbate='nitrogen', temperature=77,
        )
        text = pgp.isotherm_to_aif(isotherm)
        assert '_pygaps_json_columns' in text
        assert '_adsorp_notes' in text and '_desorp_notes' in text
        assert cif.read_string(text).sole_block().name == isotherm.iso_id
        restored = pgp.isotherm_from_aif(text)
        assert list(restored.data_raw['notes']) == values
        assert restored.iso_id == isotherm.iso_id
        assert 'notes' not in restored.properties
        restored_again = pgp.isotherm_from_aif(pgp.isotherm_to_aif(restored))
        assert list(restored_again.data_raw['notes']) == values

    def test_aif_encoded_date_step_roundtrip(self):
        isotherm = pygaps.PointIsotherm(
            isotherm_data=pandas.DataFrame({
                'pressure': [1.0, 2.0], 'loading': [1.0, 2.0],
                'date_step': ['001', ''],
            }),
            pressure_key='pressure', loading_key='loading',
            material='M', adsorbate='nitrogen', temperature=77,
        )
        restored = pgp.isotherm_from_aif(pgp.isotherm_to_aif(isotherm))
        assert list(restored.data_raw['date_step']) == ['001', '']

    def test_aif_rejects_non_numeric_standard_column(self):
        isotherm = pygaps.PointIsotherm(
            isotherm_data=pandas.DataFrame({
                'pressure': [1.0], 'loading': [2.0], 'enthalpy': ['not numeric'],
            }),
            pressure_key='pressure', loading_key='loading',
            material='M', adsorbate='nitrogen', temperature=77,
        )
        with pytest.raises(ParsingError, match="enthalpy.*numeric"):
            pgp.isotherm_to_aif(isotherm)

    def test_aif_rejects_invalid_json_column_marker(self, basic_pointisotherm):
        document = cif.read_string(pgp.isotherm_to_aif(basic_pointisotherm))
        document.sole_block().set_pair('_pygaps_json_columns', cif.quote('["missing"]'))
        with pytest.raises(ParsingError, match="Encoded AIF data column 'missing' is missing"):
            pgp.isotherm_from_aif(document.as_string())

    @pytest.mark.parametrize('value', ['not-json', '[1, 2]', '{"item": 1}'])
    def test_aif_rejects_invalid_json_column_cell(self, value):
        isotherm = pygaps.PointIsotherm(
            isotherm_data=pandas.DataFrame({'pressure': [1], 'loading': [2], 'notes': ['001']}),
            pressure_key='pressure', loading_key='loading',
            material='M', adsorbate='nitrogen', temperature=77,
        )
        document = cif.read_string(pgp.isotherm_to_aif(isotherm))
        document.sole_block().find_values('_adsorp_notes')[0] = cif.quote(value)
        with pytest.raises(ParsingError, match="Invalid JSON value in AIF data column 'notes'"):
            pgp.isotherm_from_aif(document.as_string())

    def test_aif_loading_uncertainty_retains_standard_tag(self):
        isotherm = pygaps.PointIsotherm(
            isotherm_data=pandas.DataFrame({'pressure': [1], 'loading': [2], 'loading_uncertainty': [0.1]}),
            pressure_key='pressure', loading_key='loading', material='M', adsorbate='nitrogen', temperature=77,
        )
        text = pgp.isotherm_to_aif(isotherm)
        assert '_adsorp_amount_uncertainty' in text
        assert pgp.isotherm_from_aif(text).data_raw['loading_uncertainty'].iloc[0] == pytest.approx(0.1)

    # Commercial parser integration

    def test_commercial_public_import(self):
        from pygaps.parsing.commercial import isotherm_from_commercial

        assert pgp.isotherm_from_commercial is isotherm_from_commercial

    @pytest.mark.parametrize('manufacturer,fmt', [('guess', 'guess'), ('aif', 'guess'), ('aif', 'aif')])
    @pytest.mark.parametrize('string_path', [True, False])
    def test_commercial_aif(self, manufacturer, fmt, string_path):
        path = DATA_AIF_PATH / '01_basic_n2_77K.aif'
        isotherm = pgp.isotherm_from_commercial(str(path) if string_path else path, manufacturer, fmt)
        assert str(isotherm.material) == 'Zeolite-13X'
        assert isotherm.adsorbate == 'nitrogen'
        assert not isotherm.data_raw.empty

    def test_commercial_nist_units(self):
        path = PARSING_PATH / 'nist' / 'nist_iso.json'
        isotherm = pgp.isotherm_from_commercial(str(path), 'nist', 'json')
        assert str(isotherm.material) == 'Ni2(dobdc)'
        assert (isotherm.loading_basis, isotherm.loading_unit) == ('molar', 'mol')
        assert (isotherm.material_basis, isotherm.material_unit) == ('molar', 'mol')
        assert not isotherm.data_raw.empty

    def test_commercial_generic_csv_units(self, tmp_path):
        path = tmp_path / 'sample.csv'
        path.write_text(textwrap.dedent(
            """\
            _adsnt_material_name,M
            _adsorptive_name,nitrogen
            _exptl_temperature,77
            _units_temperature,K
            _units_pressure,bar
            _units_sorbed_amount,mmol/kg
            data
            pressure,amount
            1,2
            """
        ))
        isotherm = pgp.isotherm_from_commercial(str(path), 'generic', 'csv')
        assert (isotherm.loading_unit, isotherm.material_unit) == ('mmol', 'kg')
        assert list(isotherm.data_raw['loading']) == [2]

    def test_commercial_quantachrome_loading_per_sample_mass(self, monkeypatch):
        import adsorption_file_parser

        def read(path, manufacturer, fmt, **options):
            return {
                'filetype': 'qnt', 'adsnt_material_name': 'M', 'adsorptive_name': 'nitrogen',
                'exptl_temperature': 77, 'units_temperature': 'K', 'units_pressure': 'bar',
                'adsnt_sample_mass': 0.5, 'units_mass': 'g', 'adsnt_basis': 'mass',
                'sorbed_amount_basis': 'molar', 'units_sorbed_amount': 'cc(STP)',
            }, {'pressure': [1.0, 2.0], 'amount': [3.0, 4.0]}

        monkeypatch.setattr(adsorption_file_parser, 'read', read)
        isotherm = pgp.isotherm_from_commercial('sample.txt', 'qnt', 'txt-raw')
        assert list(isotherm.data_raw['loading']) == [6.0, 8.0]
        assert (isotherm.loading_unit, isotherm.material_unit) == ('cc(STP)', 'g')
        assert isotherm.material.properties['sample_mass'] == pytest.approx(0.5)
        assert isotherm.material.properties['sample_mass_unit'] == 'g'

    def test_commercial_percent_basis_without_loading_unit(self, monkeypatch):
        import adsorption_file_parser

        def read(path, manufacturer, fmt, **options):
            return {
                'filetype': 'smsdvs', 'adsnt_material_name': 'M', 'adsorptive_name': 'water',
                'exptl_temperature': 298, 'units_temperature': 'K', 'pressure_mode': 'relative%',
                'sorbed_amount_basis': 'percent', 'adsnt_basis': 'mass', 'units_mass': 'mg',
            }, {'pressure_relative': [10.0, 20.0], 'amount': [3.0, 4.0]}

        monkeypatch.setattr(adsorption_file_parser, 'read', read)
        isotherm = pgp.isotherm_from_commercial('sample.xlsx', 'smsdvs', 'xlsx')
        assert isotherm.loading_basis == 'percent'
        assert isotherm.pressure_mode == 'relative%'
        assert list(isotherm.data_raw['loading']) == [3.0, 4.0]
