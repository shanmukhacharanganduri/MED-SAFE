PRAGMA foreign_keys = ON;

CREATE TABLE ingredients (
    id INTEGER PRIMARY KEY,
    name_normalized TEXT NOT NULL UNIQUE,
    name_display TEXT NOT NULL,
    atc_code TEXT
);

CREATE TABLE brands (
    id INTEGER PRIMARY KEY,
    brand_name TEXT NOT NULL,
    brand_normalized TEXT NOT NULL,
    manufacturer TEXT NOT NULL,
    form TEXT NOT NULL,
    strength_text TEXT NOT NULL,
    pack TEXT NOT NULL,
    source TEXT NOT NULL,
    source_file TEXT NOT NULL,
    imported_on TEXT NOT NULL,
    verified_by TEXT,
    verified_on TEXT,
    confidence TEXT NOT NULL CHECK (confidence IN ('official', 'verified', 'unverified')),
    missing_ingredient_evidence TEXT NOT NULL DEFAULT '',
    suspect_strength TEXT NOT NULL DEFAULT ''
);
CREATE INDEX brands_by_name ON brands (brand_normalized);

CREATE TABLE brand_ingredients (
    brand_id INTEGER NOT NULL REFERENCES brands(id),
    ingredient_id INTEGER NOT NULL REFERENCES ingredients(id),
    strength_value REAL,
    strength_unit TEXT,
    PRIMARY KEY (brand_id, ingredient_id)
);

CREATE TABLE brand_names (
    name_normalized TEXT NOT NULL,
    brand_id INTEGER NOT NULL REFERENCES brands(id),
    PRIMARY KEY (name_normalized, brand_id)
) WITHOUT ROWID;

CREATE TABLE ingredient_names (
    name_normalized TEXT NOT NULL,
    ingredient_id INTEGER NOT NULL REFERENCES ingredients(id),
    PRIMARY KEY (name_normalized, ingredient_id)
) WITHOUT ROWID;

CREATE TABLE ingredient_details (
    ingredient_id INTEGER PRIMARY KEY REFERENCES ingredients(id),
    strength_text TEXT NOT NULL,
    form TEXT NOT NULL,
    source TEXT NOT NULL,
    source_file TEXT NOT NULL,
    imported_on TEXT NOT NULL,
    verified_by TEXT,
    verified_on TEXT,
    confidence TEXT NOT NULL CHECK (confidence IN ('official', 'verified', 'unverified'))
);

CREATE TABLE catalog_metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
