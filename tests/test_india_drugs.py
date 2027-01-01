import csv
import json
import shutil
import sqlite3
import unittest
from contextlib import ExitStack, closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from api.index import app
from backend import interactions
from backend.drug_catalog import DATA_PATH, DrugCatalog
from scripts.coverage_report import report
from scripts.import_drugs import MAPPING_PATH, build_catalog

FIXTURE = Path(__file__).parent / "fixtures" / "synthetic-india-import.csv"
MAPPING = """sources:
  Synthetic fixture:
    files: ["synthetic-*"]
    confidence: {confidence}
    columns:
      brand: Brand
      composition: Composition
      strength: Strength
      form: Form
      aliases: Aliases
      manufacturer: Manufacturer
      pack: Pack
      atc_code: ATC
      verified_by: Verified by
      verified_on: Verified on
"""


def write_az_audit(raw, rows):
    qa = raw / "qa"
    qa.mkdir(exist_ok=True)
    with (qa / "az-composition-screen.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(("archive_line", "brand", "pack", "source_composition",
                         "three_name_parts", "three_strengths_in_name", "pack_signal"))
        writer.writerows(rows)


class ImportTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.raw = self.root / "raw"
        self.raw.mkdir()
        shutil.copyfile(FIXTURE, self.raw / FIXTURE.name)
        self.output = self.root / "drugs.sqlite"
        self.rejects = self.raw / "rejects.csv"
        self.mapping = self.root / "mapping.yaml"

    def build(self, confidence="official", include_unverified=False):
        self.mapping.write_text(MAPPING.format(confidence=confidence), encoding="utf-8")
        stats = build_catalog(self.raw, self.mapping, self.output, self.rejects, include_unverified)
        return DrugCatalog(self.output), stats

    def test_az_only_flags_rows_supported_by_the_audit_or_a_verified_product_label(self):
        az = self.raw / "A_Z_medicines_dataset_of_India.csv"
        az.write_text("name,short_composition1,short_composition2\n"
                      "Fixture Brand 4mg/1g/2mg Tablet,Fixture Alpha (4mg),Fixture Beta (1g)\n"
                      "Fixture Gold Tablet,Fixture Alpha (4mg),Fixture Beta (1g)\n"
                      "Fixture + + Cream,Fixture Alpha (4mg),Fixture Beta (1g)\n"
                      "Ecosprin Gold 20 Capsule,Aspirin (75mg),Atorvastatin (20mg)\n", encoding="utf-8")
        write_az_audit(self.raw, [
            (2, "Fixture Brand 4mg/1g/2mg Tablet", "", "Fixture Alpha (4mg)+Fixture Beta (1g)", False, True, False),
            (3, "Fixture Gold Tablet", "", "Wrong Ingredient+Fixture Beta (1g)", False, True, False),
            (4, "Fixture + + Cream", "", "Fixture Alpha (4mg)+Fixture Beta (1g)", True, False, False),
        ])
        stats = build_catalog(self.raw, MAPPING_PATH, self.output, self.rejects, include_unverified=True)
        self.assertEqual(stats["sources"]["A-Z Medicines dataset"], 4)
        catalog = DrugCatalog(self.output)
        audited = catalog.resolve_details("Fixture Brand 4mg/1g/2mg Tablet")
        self.assertEqual(audited.ingredients, ("Fixture Alpha", "Fixture Beta"))
        self.assertTrue(audited.incomplete)
        ecosprin = catalog.search("Ecosprin Gold 20 Capsule", 1)[0]
        self.assertEqual(ecosprin["ingredients"], ["Aspirin", "Atorvastatin"])
        self.assertTrue(ecosprin["ingredientListIncomplete"])
        for brand in ("Fixture Gold Tablet", "Fixture + + Cream"):
            match = catalog.resolve_details(brand)
            self.assertEqual(match.ingredients, ("Fixture Alpha", "Fixture Beta"))
            self.assertFalse(match.incomplete)
            self.assertNotIn("ingredientListIncomplete", catalog.search(brand, 1)[0])
        self.assertEqual(report(catalog)["brands_with_resolved_ingredient"], 2)

    def test_exact_slash_alias_recovers_a_combination_without_splitting_an_ingredient(self):
        az = self.raw / "A_Z_medicines_dataset_of_India.csv"
        az.write_text("name,short_composition1,short_composition2\n"
                      "Fixture Brand,Paracetamol/Acetaminophen (325mg),Tramadol (37.5mg)\n"
                      "Fixture Ambiguous,Fixture Alpha/Fixture Beta (100mg),\n", encoding="utf-8")
        stats = build_catalog(self.raw, MAPPING_PATH, self.output, self.rejects, include_unverified=True)
        self.assertEqual(stats["sources"].get("A-Z Medicines dataset"), 1)
        results = DrugCatalog(self.output).search("Fixture Brand", 10)
        brand = next(row for row in results if row["type"] == "brand")
        self.assertEqual(brand["ingredients"], ["Paracetamol", "Tramadol"])
        self.assertIn("Fixture Ambiguous", self.rejects.read_text(encoding="utf-8"))

    def test_nlem_footnotes_and_cotrimoxazole_components(self):
        nlem = self.raw / "nlem-fixture.csv"
        nlem.write_text("Ingredient,Source file,Section\n"
                        "Doxycycline**#,fixture,6.10.2.1\n"
                        "Mefloquine#,fixture,6.10.2.2\n"
                        "Co-trimoxazole* [Sulphamethoxazole (A) + Trimethoprim (B)]****,fixture,6.9.3.2\n",
                        encoding="utf-8")
        stats = build_catalog(self.raw, MAPPING_PATH, self.output, self.rejects)
        self.assertEqual(stats["sources"].get("NLEM 2022"), 3)
        with closing(sqlite3.connect(self.output)) as db:
            names = {row[0] for row in db.execute("SELECT name_display FROM ingredients")}
        self.assertEqual(names, {"Doxycycline", "Mefloquine", "Sulphamethoxazole", "Trimethoprim"})

    def test_suspect_source_strength_is_flagged_without_storing_a_correction(self):
        az = self.raw / "A_Z_medicines_dataset_of_India.csv"
        az.write_text("name,short_composition1,short_composition2\n"
                      "Fixture Injection,Piperacillin (4mg),Tazobactum (0.5gm)\n", encoding="utf-8")
        build_catalog(self.raw, MAPPING_PATH, self.output, self.rejects, include_unverified=True)
        result = DrugCatalog(self.output).search("Fixture Injection", 1)[0]
        self.assertIn("Piperacillin (4mg)", result["suspectStrength"])
        self.assertEqual(result["strength"], "")
        with closing(sqlite3.connect(self.output)) as db:
            self.assertEqual(db.execute("SELECT COUNT(strength_value) FROM brand_ingredients").fetchone()[0], 0)

    def test_csv_build_splits_strengths_and_preserves_provenance(self):
        catalog, stats = self.build()
        self.assertEqual(stats["rows"], 4)
        self.assertEqual(stats["rejected"], 1)
        with closing(catalog.connect()) as db:
            duo = db.execute("SELECT * FROM brands WHERE brand_name = 'Fixture Duo'").fetchone()
            links = db.execute("""SELECT i.name_display, bi.strength_value, bi.strength_unit
                FROM brand_ingredients bi JOIN ingredients i ON i.id = bi.ingredient_id
                WHERE bi.brand_id = ? ORDER BY bi.rowid""", (duo["id"],)).fetchall()
            self.assertEqual([tuple(row) for row in links], [("Fixture Alpha", 10, "mg"), ("Fixture Beta", 20, "mg")])
            self.assertEqual(db.execute("SELECT atc_code FROM ingredients WHERE name_display = 'Fixture Alpha'").fetchone()[0], "Z99ZZ99")
        self.assertEqual(duo["strength_text"], "10 mg + 20 mg")
        self.assertEqual(duo["form"], "Tablet")
        self.assertEqual((duo["manufacturer"], duo["pack"]), ("Fixture maker", "Fixture pack"))
        self.assertEqual(duo["source"], "Synthetic fixture")
        self.assertEqual(duo["source_file"], FIXTURE.name)
        self.assertEqual(duo["confidence"], "official")
        self.assertRegex(duo["imported_on"], r"^\d{4}-\d{2}-\d{2}$")
        self.assertEqual(catalog.resolve("  fixture-DUOO  "), ("Fixture Alpha", "Fixture Beta"))
        self.assertEqual(catalog.resolve("FIXTURE ALFFA"), ("Fixture Alpha",))
        self.assertIsNone(catalog.resolve("Fixture Dou"))
        self.assertEqual(catalog.search("Fixture Dou", 10)[0]["name"], "Fixture Duo")
        with self.rejects.open(encoding="utf-8", newline="") as stream:
            rejects = list(csv.DictReader(stream))
        self.assertEqual([entry["brand"] for entry in rejects], ["Fixture Invalid"])

    def test_unverified_rows_require_explicit_opt_in(self):
        catalog, stats = self.build("unverified")
        self.assertEqual(catalog.search("fixture", 10), [])
        self.assertEqual(stats["excluded_unverified"], 5)
        catalog, stats = self.build("unverified", include_unverified=True)
        self.assertEqual(stats["rows"], 4)
        self.assertEqual({row["confidence"] for row in catalog.search("fixture", 10)}, {"unverified"})
        self.assertEqual(stats["rejected"], 1)

    def test_csv_row_with_extra_column_is_rejected_instead_of_truncated(self):
        raw = self.raw / FIXTURE.name
        raw.write_text(raw.read_text(encoding="utf-8").replace("Fixture Duoo", "Fixture Duoo,extra"), encoding="utf-8")
        catalog, stats = self.build()
        self.assertEqual((stats["rows"], stats["rejected"]), (3, 2))
        self.assertIsNone(catalog.resolve("Fixture Duo"))
        self.assertIn("Unexpected number of columns", self.rejects.read_text(encoding="utf-8"))

    def test_verified_rows_without_a_reviewer_are_rejected(self):
        raw = self.raw / FIXTURE.name
        raw.write_text(raw.read_text(encoding="utf-8").replace("Fixture reviewer", ""), encoding="utf-8")
        catalog, stats = self.build("verified")
        self.assertEqual((stats["rows"], stats["rejected"]), (0, 5))
        self.assertEqual(catalog.search("fixture", 10), [])

    def test_explicit_percent_basis_is_preserved(self):
        raw = self.raw / FIXTURE.name
        raw.write_text(raw.read_text(encoding="utf-8").replace("Fixture Gamma 5mg/mL", "Fixture Gamma (2% w/w)"),
                       encoding="utf-8")
        catalog, _ = self.build()
        with closing(catalog.connect()) as db:
            strength = db.execute("""SELECT bi.strength_value, bi.strength_unit FROM brand_ingredients bi
                JOIN brands b ON b.id = bi.brand_id WHERE b.brand_name = 'Fixture Solo'""").fetchone()
        self.assertEqual(tuple(strength), (2, "% w/w"))

    def test_gram_spellings_are_parsed_as_grams(self):
        raw = self.raw / FIXTURE.name
        raw.write_text(raw.read_text(encoding="utf-8").replace("Fixture Alpha (10mg) + Fixture Beta 20mg",
                       "Fixture Alpha (4gm) + Fixture Beta 0.5gms"), encoding="utf-8")
        catalog, _ = self.build()
        self.assertEqual(catalog.resolve("Fixture Duo"), ("Fixture Alpha", "Fixture Beta"))
        with closing(catalog.connect()) as db:
            strengths = db.execute("""
                SELECT bi.strength_value, bi.strength_unit FROM brand_ingredients bi
                JOIN brands b ON b.id = bi.brand_id WHERE b.brand_name = 'Fixture Duo' ORDER BY bi.rowid
            """).fetchall()
        self.assertEqual([tuple(row) for row in strengths], [(4, "g"), (0.5, "g")])

    def test_copack_separator_only_applies_to_the_reviewed_source_row(self):
        (self.raw / FIXTURE.name).unlink()
        (self.raw / "synthetic-copack.csv").write_text(
            'Section,Ingredient\n6.10.1.3,Fixture Alpha (A) + Fixture Beta - Fixture Gamma (B)\n'
            '6.10.1.4,Fixture Delta - Fixture Epsilon\n', encoding="utf-8")
        self.mapping.write_text('''sources:
  Synthetic copack:
    files: ["synthetic-copack.csv"]
    confidence: official
    component_markers: true
    row_separators:
      "6.10.1.3": [" - "]
    columns:
      composition: Ingredient
      source_row: Section
''', encoding="utf-8")
        build_catalog(self.raw, self.mapping, self.output, self.rejects)
        with closing(DrugCatalog(self.output).connect()) as db:
            ingredients = {row[0] for row in db.execute("SELECT name_display FROM ingredients")}
        self.assertEqual(ingredients, {"Fixture Alpha", "Fixture Beta", "Fixture Gamma", "Fixture Delta - Fixture Epsilon"})

    def test_ampersand_is_only_enabled_for_the_mapped_source(self):
        raw = self.raw / FIXTURE.name
        raw.write_text(raw.read_text(encoding="utf-8").replace("Fixture Alpha (10mg) + Fixture Beta 20mg",
                       "Fixture Alpha & Fixture Beta"), encoding="utf-8")
        catalog, _ = self.build()
        self.assertIsNone(catalog.resolve("Fixture Duo"))
        mapping = MAPPING.format(confidence="official").replace("    columns:", "    extra_separators: ['&']\n    columns:")
        self.mapping.write_text(mapping, encoding="utf-8")
        build_catalog(self.raw, self.mapping, self.output, self.rejects)
        self.assertEqual(DrugCatalog(self.output).resolve("Fixture Duo"), ("Fixture Alpha", "Fixture Beta"))

    def test_names_only_source_keeps_combinations_and_omits_product_details(self):
        mapping = MAPPING.format(confidence="official").replace("    columns:", "    names_only: true\n    columns:")
        self.mapping.write_text(mapping, encoding="utf-8")
        build_catalog(self.raw, self.mapping, self.output, self.rejects)
        catalog = DrugCatalog(self.output)
        self.assertEqual(catalog.resolve("Fixture Duo"), ("Fixture Alpha", "Fixture Beta"))
        with closing(catalog.connect()) as db:
            brand = db.execute("SELECT manufacturer, form, strength_text, pack, source FROM brands WHERE brand_name = ?",
                               ("Fixture Duo",)).fetchone()
            self.assertEqual(tuple(brand), ("", "", "", "", "Synthetic fixture"))
            self.assertEqual(db.execute("SELECT COUNT(*) FROM brand_ingredients WHERE strength_value IS NOT NULL OR strength_unit IS NOT NULL").fetchone()[0], 0)

    def test_xlsx_uses_mapping_and_same_five_fixture_rows(self):
        from openpyxl import Workbook

        workbook = Workbook()
        workbook.create_sheet("Products")
        sheet = workbook["Products"]
        sheet.append(["Fixture title"])
        with FIXTURE.open(encoding="utf-8", newline="") as stream:
            for row in csv.reader(stream):
                sheet.append(row)
        workbook.save(self.raw / "synthetic-products.xlsx")
        (self.raw / FIXTURE.name).unlink()
        self.mapping.write_text(MAPPING.format(confidence="verified").replace(
            "    columns:", "    sheet: Products\n    header_row: 2\n    columns:"), encoding="utf-8")
        stats = build_catalog(self.raw, self.mapping, self.output, self.rejects)
        self.assertEqual((stats["rows"], stats["rejected"]), (4, 1))
        catalog = DrugCatalog(self.output)
        self.assertEqual(catalog.resolve("Fixture Solo"), ("Fixture Gamma",))
        with closing(catalog.connect()) as db:
            row = db.execute("SELECT confidence, verified_by, verified_on FROM brands WHERE brand_name = ?",
                             ("Fixture Solo",)).fetchone()
            self.assertEqual(tuple(row), ("verified", "Fixture reviewer", "2020-01-01"))

    def test_coverage_counts_queries_and_normalizes_unresolved_names(self):
        catalog, _ = self.build()
        result = report(catalog, ["Fixture Duo", "Missing", " MISSING ", "Fixture Alpha"])
        self.assertEqual((result["total_brands"], result["total_ingredients"]), (3, 3))
        self.assertEqual(result["brands_by_confidence"]["official"], 3)
        self.assertEqual(result["percent_brands_resolved"], 100)
        self.assertEqual(result["percent_resolved"], 50)
        self.assertEqual(result["top_unresolved"], [{"name": "missing", "count": 2}])


class IndiaApiTests(unittest.TestCase):
    def setUp(self):
        stack = self.enterContext(ExitStack())
        root = Path(stack.enter_context(TemporaryDirectory()))
        shutil.copyfile(FIXTURE, root / FIXTURE.name)
        mapping = root / "mapping.yaml"
        mapping.write_text(MAPPING.format(confidence="verified"), encoding="utf-8")
        lookup = root / "drugs.sqlite"
        build_catalog(root, mapping, lookup, root / "rejects.csv")
        self.catalog = DrugCatalog(lookup)
        stack.enter_context(patch.object(interactions, "drug_catalog", self.catalog))
        for state in (interactions.cache, interactions.request_times):
            state.clear()
            self.addCleanup(state.clear)
        self.client = stack.enter_context(TestClient(app))
        self.calls = []
        self.labels = {}

        def respond(request):
            name = request.url.params["search"].split('"')[1]
            self.calls.append(name)
            record = self.labels.get(name)
            if record is None:
                return httpx.Response(404, json={"error": {"code": "NOT_FOUND"}})
            return httpx.Response(200, json={"results": [record]})

        stack.enter_context(patch.object(interactions, "openfda_client",
                                          lambda: httpx.AsyncClient(transport=httpx.MockTransport(respond))))

    def label(self, ingredient, interaction="", substances=None):
        self.labels[ingredient] = {
            "openfda": {"generic_name": [ingredient], "substance_name": substances or [ingredient]},
            "drug_interactions": [interaction],
            "set_id": ingredient,
        }

    def check(self, *names, **params):
        response = self.client.post("/api/interactions/check", params=params, json={"drugs": names})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def preview_az(self):
        root = self.catalog.path.parent
        (root / "A_Z_medicines_dataset_of_India.csv").write_text(
            "name,short_composition1,short_composition2\n"
            "Fixture Brand 4mg/1g/2mg Tablet,Fixture Alpha (4mg),Fixture Beta (1g)\n"
            "Ultracet Tablet,Paracetamol/Acetaminophen (325mg),Tramadol (37.5mg)\n"
            "Fixture Duo Tablet,Fixture Alpha (4mg),Fixture Beta (1g)\n",
            encoding="utf-8")
        write_az_audit(root, [
            (2, "Fixture Brand 4mg/1g/2mg Tablet", "", "Fixture Alpha (4mg)+Fixture Beta (1g)", False, True, False),
        ])
        build_catalog(root, MAPPING_PATH, self.catalog.path, root / "rejects.csv", include_unverified=True)

    def test_incomplete_brand_shows_warnings_from_both_available_components(self):
        self.preview_az()
        self.label("Fixture Alpha")
        self.label("Fixture Beta", "Monitor Fixture Other when combining these medicines.")
        self.label("Fixture Other", "Fixture Alpha is contraindicated.")
        pair = self.check("Fixture Brand 4mg/1g/2mg Tablet", "Fixture Other")["pairs"][0]
        self.assertEqual((pair["status"], pair["verdict"]), ("label_mention", "do_not_combine"))
        self.assertTrue(pair["missingIngredient"])
        self.assertCountEqual(pair["ingredientsA"], ["Fixture Alpha", "Fixture Beta"])
        self.assertCountEqual(pair["labelDrug"], ["Fixture Beta", "Fixture Other"])
        self.assertCountEqual(self.calls, ["Fixture Alpha", "Fixture Beta", "Fixture Other"])

    def test_incomplete_brand_without_a_mention_has_an_explicit_partial_check_verdict(self):
        self.preview_az()
        for name in ("Fixture Alpha", "Fixture Beta", "Fixture Other"):
            self.label(name)
        pair = self.check("Fixture Brand 4mg/1g/2mg Tablet", "Fixture Other")["pairs"][0]
        self.assertEqual((pair["status"], pair["verdict"]), ("ingredient_list_incomplete", "cannot_check"))
        self.assertEqual(pair["verdictText"], "Couldn't fully check")
        self.assertTrue(pair["missingIngredient"])
        self.assertNotIn("safe", pair["verdictText"].lower())

    def test_other_az_brands_get_only_the_source_note_and_the_normal_verdict(self):
        self.preview_az()
        for name in ("Fixture Alpha", "Fixture Beta", "Acetaminophen", "Tramadol", "Fixture Other"):
            self.label(name)
        self.label("Tramadol", "Monitor Fixture Other.")
        ultracet = self.check("Ultracet Tablet", "Fixture Other")["pairs"][0]
        duo = self.check("Fixture Duo Tablet", "Fixture Other")["pairs"][0]
        self.assertEqual(ultracet["verdict"], "ask_doctor")
        self.assertEqual(duo["verdict"], "none_found")
        for pair in (ultracet, duo):
            self.assertNotIn("missingIngredient", pair)
            self.assertEqual(pair["sourceNote"], "Source may omit ingredients. Check the pack.")

    def test_reviewed_combination_name_and_exact_slash_alias_use_fda_ingredient_names(self):
        for ingredient in ("Sulfamethoxazole", "Trimethoprim", "Acetaminophen"):
            self.label(ingredient)
        pair = self.check("Co-trimoxazole", "Paracetamol/Acetaminophen")["pairs"][0]
        self.assertEqual(pair["status"], "not_found_in_labels")
        self.assertCountEqual(self.calls, ["Sulfamethoxazole", "Trimethoprim", "Acetaminophen"])

    def test_search_ranks_brands_before_ingredients_with_required_metadata(self):
        response = self.client.get("/api/drugs/search", params={"q": "fixture"})
        self.assertEqual(response.status_code, 200)
        results = response.json()["results"]
        self.assertEqual([row["type"] for row in results], ["brand"] * 3 + ["ingredient"] * 3)
        self.assertEqual(results[0], {
            "name": "Fixture Duo", "type": "brand", "ingredients": ["Fixture Alpha", "Fixture Beta"],
            "strength": "10 mg + 20 mg", "form": "Tablet", "source": "Synthetic fixture", "confidence": "verified",
        })
        self.assertEqual(self.calls, [])

    def test_combo_checks_each_ingredient_and_skips_internal_mentions(self):
        self.label("Fixture Alpha", "Fixture Beta is contraindicated in this synthetic fixture.")
        self.label("Fixture Beta")
        self.label("Fixture Gamma", "Monitor Fixture Beta in this synthetic fixture.")
        result = self.check("Fixture Duoo", "Fixture Solo")["pairs"][0]
        self.assertCountEqual(self.calls, ["Fixture Alpha", "Fixture Beta", "Fixture Gamma"])
        self.assertEqual(result["ingredientsA"], ["Fixture Alpha", "Fixture Beta"])
        self.assertEqual(result["ingredientsB"], ["Fixture Gamma"])
        self.assertEqual(result["verdict"], "ask_doctor")
        self.assertFalse(result["flagged_contraindicated"])
        self.assertEqual(result["excerpts"][0]["labelDrug"], "Fixture Gamma")
        label_text = self.check("Fixture Duoo", "Fixture Solo", fullLabelId=result["excerpts"][0]["labelTextId"])
        self.assertEqual(label_text["text"], "Monitor Fixture Beta in this synthetic fixture.")

    def test_explicit_generic_combination_queries_its_individual_ingredients(self):
        self.label("Fixture Alpha")
        self.label("Fixture Beta")
        self.label("Fixture Gamma", "Monitor Fixture Beta in this synthetic fixture.")
        result = self.check("Fixture Alffa + Fixture Beta", "Fixture Solo")["pairs"][0]
        self.assertCountEqual(self.calls, ["Fixture Alpha", "Fixture Beta", "Fixture Gamma"])
        self.assertEqual(result["ingredientsA"], ["Fixture Alpha", "Fixture Beta"])
        self.assertEqual(result["verdict"], "ask_doctor")

    def test_nlem_spelling_aliases_use_the_matching_fda_ingredients(self):
        pairs = (
            ("Lignocaine + Adrenaline", ["Lidocaine", "Epinephrine"]),
            ("Tenofovir Disproxil Fumarate + Glucose", ["Tenofovir disoproxil fumarate", "Dextrose"]),
        )
        for combination, fda_names in pairs:
            with self.subTest(combination=combination):
                interactions.cache.clear()
                self.calls.clear()
                for name in fda_names:
                    self.label(name)
                self.label("Fixture Gamma", f"Monitor {combination.split(' + ')[0]} in this synthetic fixture.")
                pair = self.check(combination, "Fixture Solo")["pairs"][0]
                self.assertCountEqual(self.calls, [*fda_names, "Fixture Gamma"])
                self.assertEqual(pair["ingredientsA"], combination.split(" + "))
                self.assertEqual(pair["verdict"], "ask_doctor")

    def test_explicit_alias_and_fda_name_share_one_ingredient(self):
        self.label("Lidocaine")
        pair = self.check("Lignocaine", "Lidocaine")["pairs"][0]
        self.assertEqual(self.calls, ["Lidocaine"])
        self.assertEqual((pair["status"], pair["verdict"]), ("same_ingredients", "cannot_check"))

    def test_explicit_alias_still_requires_a_single_ingredient_label(self):
        self.label("Lidocaine", substances=["Lidocaine", "Fixture Alpha"])
        self.label("Fixture Gamma")
        body = self.check("Lignocaine", "Fixture Solo")
        self.assertCountEqual(self.calls, ["Lidocaine", "Fixture Gamma"])
        self.assertEqual(body["pairs"][0]["verdict"], "cannot_check")
        self.assertEqual(body["unknownDrugs"], [{"status": "drug_not_found", "name": "Lignocaine"}])

    def test_generic_combination_with_missing_ingredient_returns_grey(self):
        self.label("Fixture Alpha")
        self.label("Fixture Gamma")
        result = self.check("Fixture Alpha + Fixture Missing", "Fixture Solo")
        self.assertCountEqual(self.calls, ["Fixture Alpha", "Fixture Missing", "Fixture Gamma"])
        self.assertEqual(result["pairs"][0]["verdict"], "cannot_check")
        self.assertEqual(result["unknownDrugs"], [{"status": "drug_not_found", "name": "Fixture Missing"}])

    def test_generic_combination_does_not_guess_an_ambiguous_alias(self):
        with closing(sqlite3.connect(self.catalog.path)) as db, db:
            beta_id = db.execute("SELECT id FROM ingredients WHERE name_display = 'Fixture Beta'").fetchone()[0]
            db.execute("INSERT INTO ingredient_names VALUES (?, ?)", ("fixture alffa", beta_id))
        self.label("Fixture Alpha")
        self.label("Fixture Beta")
        self.label("Fixture Gamma")
        result = self.check("Fixture Alffa + Fixture Beta", "Fixture Solo")["pairs"][0]
        self.assertEqual(self.calls, ["Fixture Gamma"])
        self.assertEqual((result["status"], result["verdict"]), ("drug_not_found", "cannot_check"))

    def test_duplicate_brand_formulas_leave_room_for_distinct_results(self):
        with closing(sqlite3.connect(self.catalog.path)) as db, db:
            duo_id = db.execute("SELECT id FROM brands WHERE brand_name = 'Fixture Duo'").fetchone()[0]
            gamma_id = db.execute("SELECT id FROM ingredients WHERE name_display = 'Fixture Gamma'").fetchone()[0]
            for index in range(12):
                duplicate_id = db.execute("""
                    INSERT INTO brands SELECT NULL, brand_name, brand_normalized, manufacturer, form,
                    strength_text, pack, source, source_file, imported_on, verified_by, verified_on, confidence,
                    missing_ingredient_evidence, suspect_strength
                    FROM brands WHERE id = ?
                """, (duo_id,)).lastrowid
                db.execute("INSERT INTO brand_names VALUES (?, ?)", ("fixture duo", duplicate_id))
                if index == 11:
                    db.execute("INSERT INTO brand_ingredients VALUES (?, ?, NULL, NULL)", (duplicate_id, gamma_id))
                else:
                    # The same formula in another source can list the ingredients in reverse order.
                    db.execute("""
                        INSERT INTO brand_ingredients
                        SELECT ?, ingredient_id, strength_value, strength_unit
                        FROM brand_ingredients WHERE brand_id = ? ORDER BY rowid DESC
                    """, (duplicate_id, duo_id))
            count = db.execute("SELECT count(*) FROM brands WHERE brand_normalized = 'fixture duo'").fetchone()[0]
        self.assertEqual(count, 13)
        response = self.client.get("/api/drugs/search", params={"q": "fixture duo"})
        self.assertEqual(response.status_code, 200)
        formulas = [frozenset(row["ingredients"]) for row in response.json()["results"] if row["name"] == "Fixture Duo"]
        self.assertCountEqual(formulas, [frozenset({"Fixture Alpha", "Fixture Beta"}), frozenset({"Fixture Gamma"})])

    def test_partial_combo_or_unresolved_name_cannot_return_green(self):
        self.label("Fixture Alpha")
        self.label("Fixture Gamma")
        result = self.check("Fixture Duo", "Fixture Solo")
        self.assertEqual(result["pairs"][0]["verdict"], "cannot_check")
        self.assertEqual(result["unknownDrugs"], [{"status": "drug_not_found", "name": "Fixture Beta"}])
        result = self.check("Fixture Dou", "Fixture Solo")
        self.assertEqual(result["pairs"][0]["status"], "drug_not_found")
        self.assertIn("Fixture Dou", self.calls)

    def test_one_known_component_can_still_show_label_evidence(self):
        self.label("Fixture Alpha")
        self.label("Fixture Gamma", "Fixture Alpha is contraindicated in this synthetic fixture.")
        result = self.check("Fixture Duo", "Fixture Solo")
        self.assertEqual(result["pairs"][0]["verdict"], "do_not_combine")
        self.assertEqual(result["unknownDrugs"], [{"status": "drug_not_found", "name": "Fixture Beta"}])

    def test_conflicting_formula_does_not_guess_or_fall_back_by_brand(self):
        with closing(sqlite3.connect(self.catalog.path)) as db, db:
            echo = db.execute("SELECT id FROM brands WHERE brand_name = 'Fixture Solo'").fetchone()[0]
            db.execute("INSERT INTO brand_names VALUES (?, ?)", ("fixture duo", echo))
        self.label("Fixture Gamma")
        result = self.check("Fixture Duo", "Fixture Solo")
        self.assertEqual(result["pairs"][0]["status"], "drug_not_found")
        self.assertEqual(self.calls, ["Fixture Gamma"])

    def test_multi_ingredient_label_cannot_resolve_one_ingredient(self):
        self.label("Fixture Alpha", substances=["Fixture Alpha", "Fixture Beta"])
        self.label("Fixture Gamma")
        result = self.check("Fixture Alpha", "Fixture Solo")
        self.assertEqual(result["pairs"][0]["status"], "drug_not_found")

    def test_aliases_for_same_ingredient_do_not_compare_it_to_itself(self):
        self.label("Fixture Alpha", "Fixture Alpha is mentioned in this synthetic fixture.")
        result = self.check("Fixture Alpha", "Fixture Alffa")
        self.assertEqual(self.calls, ["Fixture Alpha"])
        self.assertEqual(result["pairs"][0]["status"], "same_ingredients")
        self.assertEqual(result["pairs"][0]["verdict"], "cannot_check")


class IndiaBundleTests(unittest.TestCase):
    def test_vercel_ships_reviewed_artifact_and_excludes_raw_files(self):
        config = json.loads((DATA_PATH.parents[2] / "vercel.json").read_text(encoding="utf-8"))
        function = config["functions"]["api/index.py"]
        self.assertEqual(function["includeFiles"], "backend/data/drugs.sqlite")
        self.assertIn("backend/data/raw/**", function["excludeFiles"])
        self.assertIsNone(DrugCatalog(DATA_PATH.with_name("absent.sqlite")).resolve("Fixture Duo"))
