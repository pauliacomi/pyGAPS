# pylint: disable=W0614,W0611,W0622
# isort:skip_file
"""Import and export of isotherms in various file formats and databases."""

from pygaps.utilities.exceptions import ParsingError

_PARSER_PRECISION = 8

from .csv import isotherm_from_csv
from .csv import isotherm_to_csv
from .aif import isotherm_from_aif
from .aif import isotherm_to_aif
from .commercial import isotherm_from_commercial
from .excel import isotherm_from_xl
from .excel import isotherm_to_xl
from .isodb import isotherm_from_isodb
from .json import isotherm_from_json
from .json import isotherm_to_json
from .sqlite import isotherms_from_db
from .sqlite import isotherm_delete_db
from .sqlite import isotherm_to_db
from .sqlite import adsorbates_from_db
from .sqlite import adsorbate_delete_db
from .sqlite import adsorbate_to_db
from .sqlite import materials_from_db
from .sqlite import material_delete_db
from .sqlite import material_to_db
