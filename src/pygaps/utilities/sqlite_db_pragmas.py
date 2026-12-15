"""All sql pragmas to generate the sqlite database."""

# Pragmas relating to adsorbates

PRAGMA_ADSORBATES = """
    CREATE TABLE "adsorbates" (
        `id`            INTEGER     NOT NULL PRIMARY KEY AUTOINCREMENT UNIQUE,
        `name`          TEXT        NOT NULL UNIQUE
    );
"""

PRAGMA_ADSORBATE_PROPERTIES = """
    CREATE TABLE `adsorbate_properties` (
        `id`            INTEGER     NOT NULL PRIMARY KEY AUTOINCREMENT UNIQUE,
        `ads_id`        INTEGER     NOT NULL,
        `type`          TEXT        NOT NULL,
        `value`         REAL        NOT NULL,

        FOREIGN KEY(`ads_id`) REFERENCES `adsorbates`(`id`),
        FOREIGN KEY(`type`) REFERENCES `adsorbate_properties_type`(`type`)
    );
"""

PRAGMA_ADSORBATE_PROPERTIES_TYPE = """
    CREATE TABLE `adsorbate_properties_type` (
        `id`            INTEGER     NOT NULL PRIMARY KEY AUTOINCREMENT UNIQUE,
        `type`          TEXT        NOT NULL UNIQUE,
        `unit`          TEXT,
        `description`   TEXT
    );
"""

# Pragmas relating to materials

PRAGMA_MATERIALS = """
    CREATE TABLE "materials" (
        `id`            INTEGER     NOT NULL PRIMARY KEY AUTOINCREMENT UNIQUE,
        `name`          TEXT        NOT NULL UNIQUE
    );
"""

PRAGMA_MATERIAL_PROPERTIES = """
    CREATE TABLE "material_properties" (
        `id`            INTEGER     NOT NULL PRIMARY KEY AUTOINCREMENT UNIQUE,
        `mat_id`        INTEGER     NOT NULL,
        `type`          TEXT        NOT NULL,
        `value`         REAL        NOT NULL,

        FOREIGN KEY(`mat_id`)       REFERENCES `materials`(`id`),
        FOREIGN KEY(`type`)         REFERENCES 'material_properties_type'('type')
    );
"""

PRAGMA_MATERIAL_PROPERTY_TYPE = """
    CREATE TABLE "material_properties_type" (
        `id`            INTEGER     NOT NULL PRIMARY KEY AUTOINCREMENT UNIQUE,
        `type`          TEXT        NOT NULL UNIQUE,
        `unit`          TEXT,
        `description`   TEXT
    );
"""

# Pragmas relating to isotherms

PRAGMA_ISOTHERMS = """
    CREATE TABLE "isotherms" (
        `id`              TEXT      NOT NULL PRIMARY KEY UNIQUE,
        `iso_type`        TEXT      NOT NULL,
        `material`        TEXT      NOT NULL,
        `adsorbate`       TEXT      NOT NULL,
        `temperature`     REAL      NOT NULL,

        FOREIGN KEY(`iso_type`)     REFERENCES `isotherm_type`(`type`),
        FOREIGN KEY(`material`)     REFERENCES `materials`(`name`),
        FOREIGN KEY(`adsorbate`)    REFERENCES `adsorbates`(`name`)
    );
"""

PRAGMA_ISOTHERM_TYPE = """
    CREATE TABLE "isotherm_type" (
        `id`            INTEGER     NOT NULL PRIMARY KEY AUTOINCREMENT UNIQUE,
        `type`          TEXT        NOT NULL UNIQUE,
        `description`   TEXT
    );
"""

PRAGMA_ISOTHERM_PROPERTIES = """
    CREATE TABLE "isotherm_properties" (
        `id`            INTEGER     NOT NULL PRIMARY KEY AUTOINCREMENT UNIQUE,
        `iso_id`        TEXT        NOT NULL,
        `type`          TEXT        NOT NULL,
        `value`         REAL        NOT NULL,
        `value_json`    TEXT,

        FOREIGN KEY(`iso_id`)       REFERENCES `isotherms`(`id`)
    );
"""

PRAGMA_ISOTHERM_DATA = """
    CREATE TABLE "isotherm_data" (
        `id`            INTEGER     NOT NULL PRIMARY KEY AUTOINCREMENT UNIQUE,
        `iso_id`        TEXT        NOT NULL,
        `type`          TEXT        NOT NULL,
        `dtype`         TEXT        NOT NULL,
        `data`          BLOB        NOT NULL,

        FOREIGN KEY(`iso_id`)       REFERENCES `isotherms`(`id`)
    );
"""

# List of pragmas

PRAGMAS = [
    PRAGMA_ADSORBATES,
    PRAGMA_ADSORBATE_PROPERTIES_TYPE,
    PRAGMA_ADSORBATE_PROPERTIES,
    PRAGMA_MATERIALS,
    PRAGMA_MATERIAL_PROPERTY_TYPE,
    PRAGMA_MATERIAL_PROPERTIES,
    PRAGMA_ISOTHERM_TYPE,
    PRAGMA_ISOTHERMS,
    PRAGMA_ISOTHERM_PROPERTIES,
    PRAGMA_ISOTHERM_DATA,
    'CREATE INDEX idx_isotherm_properties_iso_id ON isotherm_properties(iso_id)',
    'CREATE INDEX idx_isotherm_data_iso_id ON isotherm_data(iso_id)',
]
