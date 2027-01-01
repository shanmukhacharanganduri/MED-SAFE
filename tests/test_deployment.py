import json
import os
import unittest
from importlib import reload
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

import main
from api import index as vercel
from backend import interactions
from backend.drug_catalog import DATA_PATH, DrugCatalog


class DeploymentTests(unittest.TestCase):
    def setUp(self):
        interactions.request_times.clear()
        self.addCleanup(interactions.request_times.clear)
        self.addCleanup(reload, main)
        self.enterContext(patch.object(interactions, "drug_catalog", DrugCatalog(DATA_PATH.with_name("absent.sqlite"))))

    def test_health_and_only_supported_routes(self):
        with TestClient(main.app) as client:
            self.assertEqual(client.get("/health").json(), {"status": "ok"})
            self.assertEqual(client.get("/drugs/search").status_code, 422)
            self.assertEqual(client.post("/interactions/check", json={"drugs": []}).status_code, 422)
            self.assertEqual(client.post("/predict").status_code, 404)
            for path in ("/", "/docs", "/redoc", "/openapi.json"):
                self.assertEqual(client.get(path).status_code, 404)

    def test_local_cors_is_opt_in(self):
        production = "https://med-safe-one.vercel.app"
        local = ("http://localhost:3000", "http://127.0.0.1:5500")
        for flag in ("0", "1"):
            with patch.dict(os.environ, {"ALLOW_LOCAL_ORIGINS": flag}):
                with TestClient(reload(main).app) as client:
                    for origin in (production, *local, "https://unrelated.example"):
                        with self.subTest(flag=flag, origin=origin):
                            response = client.options("/interactions/check", headers={
                                "Origin": origin,
                                "Access-Control-Request-Method": "POST",
                                "Access-Control-Request-Headers": "content-type",
                            })
                            allowed = origin == production or (flag == "1" and origin in local)
                            self.assertEqual(response.status_code, 200 if allowed else 400)
                            self.assertEqual(response.headers.get("access-control-allow-origin"),
                                             origin if allowed else None)

    def test_vercel_prefix_and_rewrite_destinations(self):
        config = json.loads((Path(__file__).resolve().parents[1] / "vercel.json").read_text())
        rewrites = {rule["source"]: rule["destination"] for rule in config["rewrites"]}

        def respond(_):
            return httpx.Response(200, json={"results": [
                {"openfda": {"generic_name": ["Ibuprofen"], "brand_name": ["Fixture Brand"]}},
            ]})

        with (
            patch.object(interactions, "openfda_client",
                         lambda: httpx.AsyncClient(transport=httpx.MockTransport(respond))),
            TestClient(vercel.app) as client,
        ):
            for path in ("/api/health", rewrites["/api/health"]):
                self.assertEqual(client.get(path).json(), {"status": "ok"})
            for path in ("/api/drugs/search?q=ibu", rewrites["/api/drugs/search"] + "&q=ibu"):
                self.assertEqual(client.get(path).json(), {"results": [{
                    "name": "Ibuprofen", "type": "ingredient", "ingredients": ["Ibuprofen"],
                    "strength": "", "form": "", "source": interactions.SOURCE, "confidence": "official",
                }]})
            for path in ("/api/interactions/check", rewrites["/api/interactions/check"]):
                response = client.post(path, json={"drugs": ["Ibuprofen", "Fixture Brand"]})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()["pairs"][0]["verdict"], "none_found")
            self.assertEqual(client.get("/health").status_code, 404)
            self.assertEqual(client.get("/api/index").status_code, 404)
            self.assertEqual(client.get("/api/index?__medsafe_route=unknown").status_code, 404)

    def test_search_returns_distinct_label_names_matching_the_prefix(self):
        def respond(request):
            self.assertEqual(str(request.url.copy_with(query=None)), interactions.LABEL_URL)
            self.assertIn("openfda.generic_name.exact:DRUG\\ NAM*", request.url.params["search"])
            self.assertIn("openfda.brand_name.exact:Drug\\ Nam*", request.url.params["search"])
            return httpx.Response(200, json={"results": [
                {"openfda": {"generic_name": ["Drug Name One"], "brand_name": ["Unrelated Brand"]}},
                {"openfda": {"generic_name": ["DRUG NAME ONE"], "brand_name": ["Drug Name Two"]}},
            ]})

        with (
            patch.object(interactions, "openfda_client",
                         lambda: httpx.AsyncClient(transport=httpx.MockTransport(respond))),
            TestClient(main.app) as client,
        ):
            response = client.get("/drugs/search", params={"q": "drug nam"})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json(), {"results": [
                {"name": "Drug Name Two", "type": "brand", "ingredients": ["DRUG NAME ONE"], "strength": "", "form": "",
                 "source": interactions.SOURCE, "confidence": "official"},
                {"name": "Drug Name One", "type": "ingredient", "ingredients": ["Drug Name One"],
                 "strength": "", "form": "", "source": interactions.SOURCE, "confidence": "official"},
            ]})
            self.assertEqual(client.get("/drugs/search", params={"q": "x"}).status_code, 422)

    def test_search_reports_upstream_failure_after_one_retry(self):
        calls = []

        def unavailable(request):
            calls.append(request)
            return httpx.Response(503)

        with (
            patch.object(interactions, "openfda_client",
                         lambda: httpx.AsyncClient(transport=httpx.MockTransport(unavailable))),
            TestClient(main.app) as client,
        ):
            response = client.get("/drugs/search", params={"q": "fixture"})
        self.assertEqual(response.status_code, 503)
        self.assertEqual(len(calls), 2)

    def test_fallback_search_deduplicates_same_brand_formula_only(self):
        def respond(_):
            return httpx.Response(200, json={"results": [
                {"openfda": {"brand_name": ["Fixture Brand"], "substance_name": names}}
                for names in (["Fixture Alpha", "Fixture Beta"], ["Fixture Beta", "FIXTURE ALPHA"], ["Fixture Gamma"])
            ]})

        with (
            patch.object(interactions, "openfda_client",
                         lambda: httpx.AsyncClient(transport=httpx.MockTransport(respond))),
            TestClient(main.app) as client,
        ):
            response = client.get("/drugs/search", params={"q": "fixture brand"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual([row["ingredients"] for row in response.json()["results"]],
                         [["Fixture Alpha", "Fixture Beta"], ["Fixture Gamma"]])
