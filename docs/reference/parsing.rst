.. _parsing-ref:

Parsing and interfaces
======================

JSON
----
.. automodule:: pygaps.parsing.json
    :members:

AIF
---
.. automodule:: pygaps.parsing.aif
    :members:

CSV
---
.. automodule:: pygaps.parsing.csv
    :members:

Excel
-----
.. automodule:: pygaps.parsing.excel
    :members:

Apparatus files
---------------

.. automodule:: pygaps.parsing.commercial

.. py:currentmodule:: pygaps.parsing

.. py:function:: isotherm_from_commercial(path, manufacturer='guess', fmt='guess', **options)

    Parse a supported commercial apparatus file, AIF or NIST JSON file.

    :param path: Path to the apparatus file.
    :param manufacturer: Manufacturer code, or ``guess`` to detect it.
    :param fmt: File format, or ``guess`` to detect it.
    :param options: Additional format-specific options passed to the commercial
        file parser.
    :returns: The parsed isotherm.

    Supported manufacturer and format combinations:

    * ``bel``: ``csv``, ``xl``, or ``dat`` (BEL)
    * ``mic``: ``xl`` (Micromeritics)
    * ``3p``: ``xl`` (3P Instruments)
    * ``qnt``: ``txt-raw`` (Quantachrome)
    * ``smsdvs``: ``xlsx`` (SMS DVS)
    * ``generic``: ``csv`` or ``xls``
    * ``nist``: ``json``
    * ``aif``: ``aif``

Sqlite
------
.. automodule:: pygaps.parsing.sqlite
    :members:

NIST ISODB
----------
.. automodule:: pygaps.parsing.isodb
    :members:
