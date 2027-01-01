import asyncio
import unittest
from contextlib import ExitStack
from datetime import datetime
from unittest.mock import patch

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend import interactions


def label(generic, *, brand="", classes=(), mechanisms=(), structures=(), text=""):
    return {
        "openfda": {
            "generic_name": [generic],
            "brand_name": [brand] if brand else [],
            "pharm_class_epc": list(classes),
            "pharm_class_moa": list(mechanisms),
            "pharm_class_cs": list(structures),
            "substance_name": [generic],
        },
        "drug_interactions": [text] if text else [],
        "set_id": f"test-{generic.lower()}",
    }


class LabelCheckTests(unittest.TestCase):
    def setUp(self):
        interactions.cache.clear()
        interactions.request_times.clear()
        self.addCleanup(interactions.cache.clear)
        self.addCleanup(interactions.request_times.clear)
        stack = ExitStack()
        self.addCleanup(stack.close)
        app = FastAPI()
        app.include_router(interactions.router)
        self.client = stack.enter_context(TestClient(app))
        self.lookups = []
        self.labels = {}

        def respond(request):
            self.assertEqual(str(request.url.copy_with(query=None)), interactions.LABEL_URL)
            self.assertEqual(set(request.url.params), {"search", "limit"})
            search = request.url.params["search"]
            name = search.split('"')[1].lower()
            self.lookups.append(name)
            if name not in self.labels:
                return httpx.Response(404, json={"error": {"code": "NOT_FOUND"}})
            records = self.labels[name]
            if isinstance(records, int):
                return httpx.Response(records, json={"error": {"code": "UNAVAILABLE"}})
            return httpx.Response(200, json={"results": records})

        stack.enter_context(patch.object(
            interactions, "openfda_client",
            lambda: httpx.AsyncClient(transport=httpx.MockTransport(respond)),
        ))

    def check(self, *names):
        response = self.client.post("/interactions/check", json={"drugs": names})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_label_mention_preserves_original_text_and_provenance(self):
        text = "TestBeta is contraindicated in this fixture."
        self.labels = {
            "testalpha": [label("TestAlpha", brand="Fixture Brand", text=f"Fixture heading. {text} Unrelated text.")],
            "testbeta": [label("TestBeta")],
        }
        data = self.check("TestAlpha", "TestBeta")
        result = data["pairs"][0]
        self.assertEqual(result["status"], "label_mention")
        self.assertEqual(result["source"], "FDA drug label (openFDA)")
        self.assertTrue(result["flagged_contraindicated"])
        self.assertEqual(result["verdict"], "do_not_combine")
        self.assertEqual(result["verdictText"], "Do not combine. Ask your doctor or pharmacist.")
        self.assertEqual(result["labelDrug"], ["Fixture Brand"])
        excerpt, = result["excerpts"]
        self.assertEqual(excerpt["matchType"], "name")
        self.assertEqual(excerpt["labelDrug"], "Fixture Brand")
        self.assertEqual(excerpt["labelSetId"], "test-testalpha")
        self.assertEqual(excerpt["text"], f"Fixture heading. {text} Unrelated text.")
        self.assertEqual(excerpt["text"][excerpt["matchStart"]:excerpt["matchEnd"]], "TestBeta")
        self.assertIsNotNone(datetime.fromisoformat(data["fetchedAt"]).tzinfo)

    def test_no_mention_does_not_match_substrings_or_blank_sections(self):
        self.labels = {
            "testalpha": [label("TestAlpha", text="TestBetaSuffix appears only as a longer name.")],
            "testbeta": [label("TestBeta")],
        }
        result = self.check("TestAlpha", "TestBeta")["pairs"][0]
        self.assertEqual(result["status"], "not_found_in_labels")
        self.assertEqual(result["message"], interactions.NO_MENTION)
        self.assertEqual(result["excerpts"], [])
        self.assertFalse(result["flagged_contraindicated"])
        self.assertEqual(result["verdict"], "none_found")
        self.assertEqual(result["verdictText"],
                         "No known interaction found in FDA label data. This is not a guarantee.")

    def test_unknown_drug_is_reported_separately(self):
        self.labels = {"testalpha": [label("TestAlpha")]}
        data = self.check("TestAlpha", "TestBtea")
        self.assertEqual(data["unknownDrugs"], [{"status": "drug_not_found", "name": "TestBtea"}])
        pair = data["pairs"][0]
        self.assertEqual(pair["status"], "drug_not_found")
        self.assertEqual(pair["verdict"], "cannot_check")
        self.assertEqual(pair["verdictText"], "We couldn't check this combination.")
        self.assertCountEqual(self.lookups, ["testalpha", "testbtea"])

    def test_brand_and_plural_class_are_compared_in_both_directions(self):
        self.labels = {
            "testalpha": [label("TestAlpha", brand="Brand Alpha", text="The fixture mentions, e.g. Sample-Class Drugs.")],
            "brand beta": [label("TestBeta", brand="Brand Beta", classes=("Sample-Class Drug [EPC]",),
                                 text="Brand Alpha also appears here.")],
        }
        pair = self.check("TestAlpha", "Brand Beta")["pairs"][0]
        self.assertEqual(pair["labelDrug"], ["Brand Alpha", "Brand Beta"])
        self.assertEqual(pair["verdict"], "ask_doctor")
        self.assertEqual(pair["verdictText"], "Ask your doctor or pharmacist before using together.")
        self.assertEqual([entry["text"] for entry in pair["excerpts"]], [
            "The fixture mentions, e.g. Sample-Class Drugs.",
            "Brand Alpha also appears here.",
        ])
        self.assertEqual(pair["excerpts"][0]["matchType"], "class")
        self.assertEqual(pair["excerpts"][0]["matchedClass"], "Sample-Class Drug")
        self.assertEqual(pair["excerpts"][1]["matchType"], "name")

    def test_class_only_matches_use_the_returned_metadata(self):
        cases = (
            ("NSAIDs", "Nonsteroidal Anti-inflammatory Drug", "classes", "[EPC]"),
            ("oral hypoglycemic", "Oral Hypoglycemic Agent", "mechanisms", "[MoA]"),
            ("ANTIDIABETIC", "Antidiabetic Agents", "classes", "[EPC]"),
            ("anticoagulants", "Anticoagulant", "classes", "[EPC]"),
            ("biguanide", "Biguanides", "structures", "[Chemical/Ingredient]"),
        )
        for term, class_name, field, tag in cases:
            with self.subTest(term=term):
                interactions.cache.clear()
                self.labels = {
                    "testalpha": [label("TestAlpha", text=f"Monitor with {term} in the fixture.")],
                    "testbeta": [label("TestBeta", **{field: (f"{class_name} {tag}",)})],
                }
                pair = self.check("TestAlpha", "TestBeta")["pairs"][0]
                self.assertEqual(pair["verdict"], "ask_doctor")
                self.assertFalse(pair["flagged_contraindicated"])
                excerpt, = pair["excerpts"]
                self.assertEqual(excerpt["matchType"], "class")
                self.assertEqual(excerpt["matchedClass"], class_name)
                self.assertEqual(excerpt["text"][excerpt["matchStart"]:excerpt["matchEnd"]], term)

    def test_no_class_metadata_does_not_guess_from_the_drug_name(self):
        self.labels = {
            "testalpha": [label("TestAlpha", text="Review concurrent use with antidiabetic agents.")],
            "testbeta": [label("TestBeta")],
        }
        pair = self.check("TestAlpha", "TestBeta")["pairs"][0]
        self.assertEqual(pair["verdict"], "none_found")
        self.assertEqual(pair["excerpts"], [])

    def test_name_match_takes_precedence_when_a_class_also_occurs(self):
        self.labels = {
            "testalpha": [label("TestAlpha", text="Monitor anticoagulants such as TestBeta.")],
            "testbeta": [label("TestBeta", classes=("Anticoagulant [EPC]",))],
        }
        pair = self.check("TestAlpha", "TestBeta")["pairs"][0]
        excerpt, = pair["excerpts"]
        self.assertEqual(pair["verdict"], "ask_doctor")
        self.assertEqual(excerpt["matchType"], "name")
        self.assertEqual(excerpt["text"][excerpt["matchStart"]:excerpt["matchEnd"]], "TestBeta")

    def test_class_match_escalates_only_for_an_unnegated_contraindication_in_its_sentence(self):
        cases = (
            ("NSAIDs are contraindicated in this fixture.", "do_not_combine", True),
            ("NSAIDs are not contraindicated in this fixture.", "ask_doctor", False),
            ("An unrelated product is contraindicated. Monitor NSAIDs.", "ask_doctor", False),
        )
        for text, verdict, flagged in cases:
            with self.subTest(text=text):
                interactions.cache.clear()
                self.labels = {
                    "testalpha": [label("TestAlpha", text=text)],
                    "testbeta": [label("TestBeta", classes=("Nonsteroidal Anti-inflammatory Drug [EPC]",))],
                }
                pair = self.check("TestAlpha", "TestBeta")["pairs"][0]
                self.assertEqual(pair["verdict"], verdict)
                self.assertEqual(pair["flagged_contraindicated"], flagged)
                self.assertEqual(pair["excerpts"][0]["matchType"], "class")

    def test_negated_contraindications_keep_the_mention_without_the_flag(self):
        self.labels = {
            "testalpha": [label("TestAlpha", text=(
                "The fixture says TestBeta is NOT contraindicated. "
                "TestBeta was marked not contraindicated. "
                "TestBeta is no longer contraindicated."
            ))],
            "testbeta": [label("TestBeta")],
        }
        pair = self.check("TestAlpha", "TestBeta")["pairs"][0]
        self.assertEqual(pair["status"], "label_mention")
        self.assertEqual(pair["verdict"], "ask_doctor")
        self.assertFalse(pair["flagged_contraindicated"])
        self.assertEqual(len(pair["excerpts"]), 2)
        self.assertEqual(pair["moreExcerptsAvailable"], 0)

    def test_negation_does_not_hide_a_second_occurrence_in_the_excerpt(self):
        self.labels = {
            "testalpha": [label("TestAlpha", text=(
                "TestBeta is not contraindicated in the first fixture; in the second it is contraindicated."
            ))],
            "testbeta": [label("TestBeta")],
        }
        pair = self.check("TestAlpha", "TestBeta")["pairs"][0]
        self.assertTrue(pair["flagged_contraindicated"])
        self.assertEqual(pair["verdict"], "do_not_combine")

    def test_window_preserves_adjacent_sentences_and_marks_original_spelling(self):
        context = "🔎 AVOID this fixture. Test‑Beta is not recommended. Monitor for LIFE-THREATENING reactions."
        self.labels = {
            "testalpha": [label("TestAlpha", text=f"Older sentence. {context} Later sentence.")],
            "test beta": [label("Test Beta")],
        }
        pair = self.check("TestAlpha", "Test Beta")["pairs"][0]
        excerpt, = pair["excerpts"]
        self.assertEqual(excerpt["text"], context)
        self.assertEqual(excerpt["text"][excerpt["matchStart"]:excerpt["matchEnd"]], "Test‑Beta")
        self.assertFalse(excerpt["fromTable"])
        self.assertEqual(pair["keyPhrases"], ["avoid", "not recommended", "monitor", "life-threatening"])

    def test_table_match_is_detected_but_the_drug_list_is_omitted(self):
        items = [f"FixtureDrug{index}" for index in range(70)]
        items.insert(35, "TestBeta")
        table = ", ".join(items) + "."
        section = f"Earlier sentence. {table} Later sentence."
        self.labels = {
            "testalpha": [label("TestAlpha", text=section)],
            "testbeta": [label("TestBeta")],
        }
        pair = self.check("TestAlpha", "TestBeta")["pairs"][0]
        self.assertEqual(pair["status"], "label_mention")
        self.assertEqual(pair["verdict"], "ask_doctor")
        self.assertEqual(pair["excerpts"], [])
        self.assertEqual(pair["moreExcerptsAvailable"], 0)

    def test_prose_excerpt_leaves_out_long_or_list_like_neighboring_sentences(self):
        table = ", ".join(f"FixtureDrug{index}" for index in range(12)) + "."
        match = "Monitor TestBeta for possible effects."
        long_sentence = f"Review {'fixture ' * 80} information."
        self.labels = {
            "testalpha": [label("TestAlpha", text=f"{table} {match} {long_sentence}")],
            "testbeta": [label("TestBeta")],
        }
        pair = self.check("TestAlpha", "TestBeta")["pairs"][0]
        excerpt, = pair["excerpts"]
        self.assertEqual(excerpt["text"], match)
        self.assertEqual(excerpt["text"][excerpt["matchStart"]:excerpt["matchEnd"]], "TestBeta")
        self.assertFalse(excerpt["clippedStart"])
        self.assertFalse(excerpt["clippedEnd"])

    def test_duplicate_excerpts_across_labels_do_not_consume_the_direction_limits(self):
        repeat = "TestBeta may affect fixture metabolism."
        self.labels = {
            "testalpha": [
                label("TestAlpha", brand="First Alpha", text=repeat),
                label("TestAlpha", brand="Second Alpha", text=repeat),
                label("TestAlpha", brand="Third Alpha", text="TESTBETA may affect the fixture metabolism!"),
                label("TestAlpha", brand="Fourth Alpha", text="Assess fixture changes after using TestBeta."),
                label("TestAlpha", brand="Fifth Alpha", text="TestBeta warrants an additional review."),
            ],
            "testbeta": [label("TestBeta", text=(
                "The fixture lists TestAlpha. TestAlpha appears in another result. "
                "Review the reference information about TestAlpha."
            ))],
        }
        pair = self.check("TestAlpha", "TestBeta")["pairs"][0]
        self.assertEqual([excerpt["labelDrug"] for excerpt in pair["excerpts"]], [
            "First Alpha", "Fourth Alpha", "TestBeta", "TestBeta",
        ])
        quotes = " ".join(excerpt["text"] for excerpt in pair["excerpts"])
        self.assertEqual(quotes.count("TestAlpha appears in another result."), 1)
        self.assertEqual(pair["moreExcerptsAvailable"], 1)

    def test_omitting_an_oversized_sentence_preserves_its_verdict(self):
        section = f"TestBeta {'fixture ' * 80}is contraindicated in this fixture."
        self.labels = {"testalpha": [label("TestAlpha", text=section)], "testbeta": [label("TestBeta")]}
        pair = self.check("TestAlpha", "TestBeta")["pairs"][0]
        self.assertEqual(pair["excerpts"], [])
        self.assertTrue(pair["flagged_contraindicated"])
        self.assertEqual(pair["verdict"], "do_not_combine")

    def test_partial_brand_and_combination_generic_do_not_resolve(self):
        self.labels = {
            "testalpha": [label("TestAlpha and TestGamma", brand="TestAlpha Plus")],
            "testbeta": [label("TestBeta")],
            "brand": [label("TestBeta", brand="Brand Beta")],
        }
        data = self.check("TestAlpha", "TestBeta", "Brand")
        self.assertEqual(data["unknownDrugs"], [
            {"status": "drug_not_found", "name": "TestAlpha"},
            {"status": "drug_not_found", "name": "Brand"},
        ])

    def test_openfda_outage_returns_json_and_retries_once(self):
        self.labels = {"testalpha": 503, "testbeta": [label("TestBeta")]}
        response = self.client.post("/interactions/check", json={"drugs": ["TestAlpha", "TestBeta"]})
        self.assertEqual(response.status_code, 503)
        data = response.json()
        self.assertEqual(data["detail"], "FDA drug labels are temporarily unavailable. Try again later.")
        self.assertEqual(data["unknownDrugs"], [])
        pair = data["pairs"][0]
        self.assertEqual(pair["status"], "data_source_failed")
        self.assertEqual(pair["verdict"], "cannot_check")
        self.assertEqual(pair["verdictText"], "We couldn't check this combination.")
        self.assertEqual(self.lookups.count("testalpha"), 2)
        self.assertNotIn("testalpha", interactions.cache)

    def test_one_failed_lookup_preserves_the_verdict_for_unaffected_pairs(self):
        self.labels = {
            "testalpha": [label("TestAlpha", text="TestBeta is contraindicated in this fixture.")],
            "testbeta": [label("TestBeta")],
            "testgamma": 503,
        }
        response = self.client.post("/interactions/check", json={"drugs": ["TestAlpha", "TestBeta", "TestGamma"]})
        self.assertEqual(response.status_code, 503)
        self.assertEqual([pair["verdict"] for pair in response.json()["pairs"]], [
            "do_not_combine", "cannot_check", "cannot_check",
        ])

    def test_timeout_is_retried_once(self):
        attempts = []

        async def stall(request):
            attempts.append(str(request.url))
            await asyncio.sleep(60)

        with (
            patch.object(interactions, "LOOKUP_TIMEOUT", 0.01),
            patch.object(interactions, "openfda_client",
                         lambda: httpx.AsyncClient(transport=httpx.MockTransport(stall))),
        ):
            response = self.client.post("/interactions/check", json={"drugs": ["TestAlpha", "TestBeta"]})
        self.assertEqual(response.status_code, 503)
        self.assertIsNone(response.json()["fetchedAt"])
        self.assertEqual(len(attempts), 4)

    def test_six_lookups_start_in_parallel(self):
        names = ["Fixture One", "Fixture Two", "Fixture Three", "Fixture Four", "Fixture Five", "Fixture Six"]
        pending = []
        ready = asyncio.Event()

        async def respond(request):
            name = request.url.params["search"].split('"')[1]
            pending.append(name)
            if len(pending) == len(names):
                ready.set()
            await ready.wait()
            return httpx.Response(200, json={"results": [label(name)]})

        with (
            patch.object(interactions, "LOOKUP_TIMEOUT", 0.2),
            patch.object(interactions, "openfda_client",
                         lambda: httpx.AsyncClient(transport=httpx.MockTransport(respond))),
        ):
            data = self.check(*names)
        self.assertCountEqual(pending, names)
        self.assertEqual(len(data["pairs"]), 15)

    def test_control_characters_are_stripped_and_cache_is_used(self):
        self.labels = {"testalpha": [label("TestAlpha")]}
        first = self.check("  Test\u0000Alpha ", "TestBeta")
        second = self.check("testalpha", "testbeta")
        self.assertEqual(first["fetchedAt"], second["fetchedAt"])
        self.assertCountEqual(self.lookups, ["testalpha", "testbeta"])

    def test_invalid_inputs_and_rate_limit(self):
        for names in (["Only one"], [f"Fixture {i}" for i in range(7)], ["TestAlpha", "x" * 61],
                      ["TestAlpha", "\u0001x"]):
            response = self.client.post("/interactions/check", json={"drugs": names})
            self.assertEqual(response.status_code, 422)
        with patch.object(interactions, "REQUESTS_PER_MINUTE", 1):
            self.check("TestAlpha", "TestBeta")
            response = self.client.post("/interactions/check", json={"drugs": ["TestAlpha", "TestBeta"]})
        self.assertEqual(response.status_code, 429)
        self.assertIn("Retry-After", response.headers)
        self.assertCountEqual(self.lookups, ["testalpha", "testbeta"])


class UpstreamBudgetTests(unittest.IsolatedAsyncioTestCase):
    async def test_retry_uses_only_the_remaining_time(self):
        async def stall(_):
            await asyncio.sleep(60)

        async with httpx.AsyncClient(transport=httpx.MockTransport(stall)) as client:
            with (
                patch.object(interactions, "LOOKUP_TIMEOUT", 0.05),
                patch.object(interactions, "OPENFDA_BUDGET", 0.08),
                patch.object(interactions.asyncio, "wait_for", wraps=asyncio.wait_for) as wait_for,
                self.assertRaises(interactions.OpenFDAUnavailable),
            ):
                await interactions.fetch_label_records(client, "fixture")
        timeouts = [call.kwargs["timeout"] for call in wait_for.call_args_list]
        self.assertEqual(timeouts[0], 0.05)
        if len(timeouts) == 2:
            self.assertLess(timeouts[1], 0.031)
