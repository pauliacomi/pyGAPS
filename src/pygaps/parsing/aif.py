"""
An AIF (adsorption information file) parsing implementation.

The AIF schema, its metadata aliases and the STAR file plumbing all live in
the `adsorption-file-parser` package.

Format developed in this publication:

Evans, Jack D., Volodymyr Bon, Irena Senkovska, and Stefan Kaskel.
‘A Universal Standard Archive File for Adsorption Data’. Langmuir, 2 April 2021,
acs.langmuir.1c00122. https://doi.org/10.1021/acs.langmuir.1c00122.

"""

import tempfile
from pathlib import Path
from typing import Optional

from adsorption_file_parser import ParsingError as AFPParsingError
from adsorption_file_parser.aif import make_aif
from adsorption_file_parser.aif import read_aif

from pygaps.core.baseisotherm import BaseIsotherm
from pygaps.parsing.afp import _AIF_VERSION_LATEST
from pygaps.parsing.afp import _isotherm_to_parser
from pygaps.parsing.afp import _parser_to_isotherm
from pygaps.utilities.exceptions import ParsingError


def isotherm_to_aif(isotherm: BaseIsotherm, path: Optional[str] = None, version: str = _AIF_VERSION_LATEST) -> Optional[str]:
    """
    Convert isotherm into an AIF representation [#]_.

    If the path is specified, the isotherm is saved as a file,
    otherwise it is returned as a string.

    Parameters
    ----------
    isotherm : Isotherm
        Isotherm to be written to AIF.
    path : str, None
        Path to the file to be written. Its final extension is replaced with
        ``.aif``, or ``.aif`` is appended if there is no extension.
    version : str
        Which AIF schema version to write. Defaults to the latest version
        known to the parser (`_AIF_VERSION_LATEST`), which is the only
        version the parser can emit; any other value raises
        :class:`~pygaps.utilities.exceptions.ParameterError`.

    Returns
    -------
    str: optional
        String representation of the AIF, if path not provided.

    Notes
    -----
    The AIF schema, metadata aliases and data loop columns are handled by
    `adsorption-file-parser`; pyGAPS only converts the isotherm into the
    parser's metadata and data dictionaries. The data block is named using the
    isotherm's ID at export time.

    Custom metadata is written with a ``_pygaps_`` prefix. List and dictionary
    properties, as well as strings that would otherwise be misinterpreted,
    are JSON-encoded. Lists of row dictionaries (e.g. ``analysis_fit`` read
    from an AIF) are preserved as metadata. Columns containing nested values,
    numeric-looking text or empty strings use JSON-encoded cells and a pyGAPS
    marker to preserve their values.
    Names reserved for pyGAPS reconstruction markers and conflicting metadata
    names that would map to the same case-insensitive CIF tag cannot be
    exported; known standard aliases retain their normal precedence.

    Dimensional values whose units are intrinsic to pyGAPS are written in
    those units. Other dimensional values require an explicit unit. Relative
    pressure is converted to absolute pressure using the adsorbate and isotherm
    temperature. Per-point saturation pressures are omitted with a warning
    for relative-pressure isotherms; for absolute pressure, their units are
    assumed to match the isotherm pressure unit, with a warning.
    Fugacity columns cannot be exported with relative pressure because their
    absolute unit is not tracked.

    Custom quadrupole moments require ``units_quadrupole_moment``. Values are
    interpreted in pyGAPS units (10^-26 esu cm^2) and converted to the specified
    supported AIF unit. AIF imports normalize them back to pyGAPS units.

    A missing or empty experimental method is exported as ``unspecified``.
    On import, ``unspecified`` is treated as an absent method.

    References
    ----------
    .. [#] Evans, Jack D., Volodymyr Bon, Irena Senkovska, and Stefan Kaskel.
       ‘A Universal Standard Archive File for Adsorption Data’. Langmuir, 2 April 2021,
       acs.langmuir.1c00122. https://doi.org/10.1021/acs.langmuir.1c00122.

    """
    meta, data = _isotherm_to_parser(isotherm, version)
    try:
        if path:
            make_aif(path, meta, data, data_id=isotherm.iso_id)
            return None

        # The parser writes to a file, so a string is produced through a temporary one.
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "isotherm.aif"
            make_aif(target, meta, data, data_id=isotherm.iso_id)
            return target.read_text(encoding='utf-8')
    except AFPParsingError as ex:
        raise ParsingError(str(ex)) from ex


def isotherm_from_aif(str_or_path: str, version: Optional[str] = None, **isotherm_parameters: dict):
    """
    Parse an isotherm from an AIF format (file or raw string) [#]_.

    Parameters
    ----------
    str_or_path : str
        The isotherm in a AIF string format or a path
        to where one can be read.
    version : str, optional
        The version of the AIF format to use for parsing.
    isotherm_parameters :
        Any other options to be overridden in the isotherm creation.

    Returns
    -------
    Isotherm
        The isotherm contained in the AIF file or string.

    Raises
    ------
    ParsingError
        If the AIF document does not contain exactly one data block, or a
        data loop lacks the pressure or total amount column needed by pyGAPS.

    Notes
    -----
    Standard AIF units take precedence over pyGAPS unit hints. A relative
    pressure hint restores point pressures using the adsorbate and temperature;
    pass ``_parse_units=True`` to retain the absolute AIF values. Restoring
    relative pressure fails if the conversion is unavailable or if absolute
    saturation-pressure or fugacity columns are present.
    Model imports reject missing model fields or parameters and unit overrides
    that would reinterpret the stored parameters or ranges. Equivalent
    sorbed-amount unit ratios are allowed; parameters are not converted.

    References
    ----------
    .. [#] Evans, Jack D., Volodymyr Bon, Irena Senkovska, and Stefan Kaskel.
       ‘A Universal Standard Archive File for Adsorption Data’. Langmuir, 2 April 2021,
       acs.langmuir.1c00122. https://doi.org/10.1021/acs.langmuir.1c00122.

    """
    # get internal representation from AFP / AIF file
    try:
        meta, data = read_aif(str_or_path, version=version)
        return _parser_to_isotherm(meta, data, isotherm_parameters, aif=True)
    except (AFPParsingError, OSError, RuntimeError, ValueError) as ex:
        raise ParsingError(str(ex)) from ex
