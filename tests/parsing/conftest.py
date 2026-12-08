"""This module provides fixtures and paths for parsing tests."""

from ..conftest import DATA_PATH
from ..conftest import SHARED_DATA_PATH

PARSING_PATH = DATA_PATH / 'parsing'
SHARED_PARSING_PATH = SHARED_DATA_PATH / 'parsing'

DATA_XL = tuple((PARSING_PATH / 'excel').glob("*.xls"))
DATA_JSON = (
    *(PARSING_PATH / 'json').glob("*.json"),
    *(SHARED_PARSING_PATH / 'json').glob("*.json"),
)
DATA_CSV = (
    *(PARSING_PATH / 'csv').glob("*.csv"),
    *(SHARED_PARSING_PATH / 'csv').glob("*.csv"),
)
# TODO: multicomponent AIFs (07, 08) carry a list of adsorptive components, which
# pyGAPS PointIsotherm cannot represent yet; leave them out until it can.
DATA_AIF = (
    *(path for path in (PARSING_PATH / 'aif').glob("*.aif") if not path.name.startswith(('07_', '08_'))),
    *(SHARED_PARSING_PATH / 'aif').glob("*.aif"),
)
DATA_JSON_NIST = tuple((PARSING_PATH / 'nist').glob("*.json"))
