import json
from pathlib import Path

import httpx
import pytest
import respx
from mcp import Client

from pharma_mcp import server
from pharma_mcp.cms import DATASET, PartD
from pharma_mcp.http import ApiClient
from pharma_mcp.literature import PubMed
from pharma_mcp.openfda import OpenFDA
from pharma_mcp.rxnorm import RxNorm
from pharma_mcp.trials import Trials

FIX = Path(__file__).parent / "fixtures"
FDA = "https://api.fda.gov"
CT = "https://clinicaltrials.gov/api/v2"
RX = "https://rxnav.nlm.nih.gov/REST"
PM = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
CMS = "https://data.cms.gov/data-api/v1"


def fx(name: str) -> dict:
    return json.loads((FIX / name).read_text())


def total(n: int) -> dict:
    return {"meta": {"results": {"total": n}}, "results": [{}]}


@pytest.fixture(autouse=True)
def fresh_clients(monkeypatch):
    # new clients per test: empty cache, no throttling delay
    monkeypatch.setattr(server, "_fda", OpenFDA(ApiClient(FDA, min_interval_s=0)))
    monkeypatch.setattr(server, "_trials", Trials(ApiClient(CT, min_interval_s=0)))
    rx = RxNorm(ApiClient(RX, min_interval_s=0))

    async def as_given(name, cap=8):  # tests of FAERS tools don't depend on RxNorm
        return [name]

    monkeypatch.setattr(rx, "faers_names", as_given)
    monkeypatch.setattr(server, "_rxnorm", rx)
    monkeypatch.setattr(server, "_pubmed", PubMed(ApiClient(PM, min_interval_s=0)))
    monkeypatch.setattr(server, "_partd", PartD(ApiClient(CMS, min_interval_s=0)))


async def call(name: str, args: dict) -> dict:
    async with Client(server.mcp) as c:
        res = await c.call_tool(name, args)
    assert not res.is_error, res
    return res.structured_content or json.loads(res.content[0].text)


async def test_lists_all_tools():
    async with Client(server.mcp) as c:
        names = {t.name for t in (await c.list_tools()).tools}
    assert names == {
        "search_drug_labels",
        "get_adverse_events",
        "signal_check",
        "drug_recalls",
        "search_trials",
        "get_trial",
        "normalize_drug",
        "adverse_event_trend",
        "compare_signals",
        "drug_shortages",
        "drug_approvals",
        "ndc_lookup",
        "medicare_spending",
        "search_literature",
        "drug_overview",
    }


@respx.mock
async def test_labels():
    route = respx.get(f"{FDA}/drug/label.json").mock(
        return_value=httpx.Response(200, json=fx("label.json"))
    )
    out = await call("search_drug_labels", {"drug": "exampleglutide"})
    lab = out["labels"][0]
    assert lab["brand_name"] == "EXAMPLEGLU" and "THYROID" in lab["boxed_warning"]
    assert lab["source"].endswith("sample-set-id-0001")
    assert 'openfda.generic_name:"exampleglutide"' in route.calls[0].request.url.params["search"]


@respx.mock
async def test_not_found_is_empty_not_error():
    respx.get(f"{FDA}/drug/label.json").mock(
        return_value=httpx.Response(
            404, json={"error": {"code": "NOT_FOUND", "message": "No matches found!"}}
        )
    )
    assert await call("search_drug_labels", {"drug": "nonexistentdrug"}) == {"labels": []}


@respx.mock
async def test_adverse_events_with_shares():
    def respond(request):
        p = request.url.params
        return httpx.Response(200, json=fx("event_counts.json") if "count" in p else total(46000))

    respx.get(f"{FDA}/drug/event.json").mock(side_effect=respond)
    out = await call("get_adverse_events", {"drug": "exampleglutide", "limit": 4})
    assert out["total_reports"] == 46000
    assert out["reactions"][0] == {"reaction": "NAUSEA", "reports": 9200, "share_of_reports": 0.2}
    assert "causation" in out["note"]


@respx.mock
async def test_signal_check_builds_table_from_four_queries():
    def respond(request):
        s = request.url.params.get("search")
        if s is None:
            return httpx.Response(200, json=total(20_000_000))
        if "AND" in s:
            return httpx.Response(200, json=total(1200))
        if "medicinalproduct" in s:
            return httpx.Response(200, json=total(46_000))
        return httpx.Response(200, json=total(60_000))

    respx.get(f"{FDA}/drug/event.json").mock(side_effect=respond)
    out = await call("signal_check", {"drug": "exampleglutide", "reaction": "pancreatitis"})
    d = out["disproportionality"]
    assert out["counts"]["drug_and_reaction"] == 1200
    assert d["a"] == 1200 and d["b"] == 44_800 and d["c"] == 58_800
    assert d["prr"] > 2 and d["is_signal"]


@respx.mock
async def test_signal_check_unknown_drug():
    respx.get(f"{FDA}/drug/event.json").mock(
        return_value=httpx.Response(404, json={"error": {"code": "NOT_FOUND"}})
    )
    out = await call("signal_check", {"drug": "zzz", "reaction": "nausea"})
    assert "no FAERS reports" in out["error"]


@respx.mock
async def test_signal_check_unknown_reaction():
    def respond(request):
        s = request.url.params.get("search") or ""
        n = 0 if "reactionmeddrapt" in s else 20_000_000 if not s else 46_000
        return httpx.Response(200, json=total(n))

    respx.get(f"{FDA}/drug/event.json").mock(side_effect=respond)
    out = await call("signal_check", {"drug": "exampleglutide", "reaction": "pancreatitus"})
    assert "MedDRA" in out["error"] and "disproportionality" not in out


@respx.mock
async def test_recalls():
    respx.get(f"{FDA}/drug/enforcement.json").mock(
        return_value=httpx.Response(200, json=fx("recalls.json"))
    )
    out = await call("drug_recalls", {"drug": "exampleglutide"})
    assert out["recalls"][0]["classification"] == "Class II"


@respx.mock
async def test_search_and_get_trial():
    route = respx.get(f"{CT}/studies").mock(
        return_value=httpx.Response(200, json=fx("studies.json"))
    )
    out = await call(
        "search_trials", {"condition": "type 2 diabetes", "status": "recruiting", "phase": "phase3"}
    )
    s = out["studies"][0]
    assert s["nct_id"] == "NCT00000001" and s["phases"] == ["PHASE3"] and s["locations"] == 2
    params = route.calls[0].request.url.params
    assert params["filter.overallStatus"] == "RECRUITING"
    assert params["filter.advanced"] == "AREA[Phase]PHASE3"

    respx.get(f"{CT}/studies/NCT00000001").mock(
        return_value=httpx.Response(200, json=fx("studies.json")["studies"][0])
    )
    one = await call("get_trial", {"nct_id": "nct00000001"})
    assert one["eligibility"]["min_age"] == "18 Years"
    assert one["primary_outcomes"] == ["Change in HbA1c at week 26"]


async def test_input_validation_returns_errors():
    assert "error" in await call("get_trial", {"nct_id": "12345"})
    assert "error" in await call("search_trials", {})
    assert "error" in await call("search_trials", {"condition": "x", "status": "bogus"})


@respx.mock
async def test_retry_then_cache(monkeypatch):
    route = respx.get(f"{FDA}/drug/enforcement.json").mock(
        side_effect=[httpx.Response(503), httpx.Response(200, json=fx("recalls.json"))]
    )
    client = ApiClient(FDA, min_interval_s=0)
    fda = OpenFDA(client)
    slept: list[float] = []

    async def no_sleep(s):
        slept.append(s)

    monkeypatch.setattr("pharma_mcp.http.asyncio.sleep", no_sleep)
    first = await fda.recalls("x")
    second = await fda.recalls("x")
    assert first == second and route.call_count == 2  # one retry, then served from cache
    await client.aclose()


@pytest.mark.parametrize(
    ("retry_after", "expected"),
    [("2", 2.0), ("99999", 30.0), ("Wed, 21 Oct 2026 07:28:00 GMT", 1.0)],
)
@respx.mock
async def test_retry_after_is_parsed_and_capped(monkeypatch, retry_after, expected):
    respx.get(f"{FDA}/x.json").mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": retry_after}),
            httpx.Response(200, json={"ok": 1}),
        ]
    )
    slept: list[float] = []

    async def fake_sleep(s):
        slept.append(s)

    monkeypatch.setattr("pharma_mcp.http.asyncio.sleep", fake_sleep)
    client = ApiClient(FDA, min_interval_s=0)
    assert await client.get("/x.json") == {"ok": 1}
    assert slept == [expected]
    await client.aclose()


# ---------------------------------------------------------------------------- new tools


@respx.mock
async def test_faers_search_matches_reported_generic_and_brand_names():
    def respond(request):
        p = request.url.params
        return httpx.Response(200, json=fx("event_counts.json") if "count" in p else total(5))

    route = respx.get(f"{FDA}/drug/event.json").mock(side_effect=respond)
    await call("get_adverse_events", {"drug": "semaglutide"})
    search = route.calls[0].request.url.params["search"]
    for field in ("medicinalproduct", "openfda.generic_name", "openfda.brand_name"):
        assert f'patient.drug.{field}:"semaglutide"' in search


@respx.mock
async def test_normalize_drug_misspelled_brand():
    respx.get(f"{RX}/rxcui.json").mock(return_value=httpx.Response(200, json={"idGroup": {}}))
    respx.get(f"{RX}/approximateTerm.json").mock(
        return_value=httpx.Response(
            200,
            json={
                "approximateGroup": {
                    "candidate": [
                        {"rxcui": "1991307", "source": "MMSL"},
                        {"rxcui": "1991307", "name": "Ozempic", "source": "RXNORM"},
                    ]
                }
            },
        )  # fmt: skip
    )
    respx.get(f"{RX}/rxcui/1991307/properties.json").mock(
        return_value=httpx.Response(200, json={"properties": {"name": "Ozempic", "tty": "BN"}})
    )
    respx.get(f"{RX}/rxcui/1991307/related.json").mock(
        return_value=httpx.Response(
            200,
            json={
                "relatedGroup": {
                    "conceptGroup": [
                        {
                            "tty": "IN",
                            "conceptProperties": [{"rxcui": "1991302", "name": "semaglutide"}],
                        },
                        {
                            "tty": "BN",
                            "conceptProperties": [{"rxcui": "1991307", "name": "Ozempic"}],
                        },
                        {
                            "tty": "SBD",
                            "conceptProperties": [
                                {"rxcui": "1", "name": "semaglutide 2 MG/ML Injection [Ozempic]"}
                            ],
                        },
                    ]
                }
            },
        )  # fmt: skip
    )
    out = await call("normalize_drug", {"name": "ozempik"})
    assert out["match"] == "closest spelling: Ozempic"
    assert out["generic_for_other_tools"] == "semaglutide" and out["product_count"] == 1


@respx.mock
async def test_adverse_event_trend_counts_each_year():
    def respond(request):
        s = request.url.params["search"]
        year = int(s.split("receivedate:[")[1][:4])
        return httpx.Response(200, json=total(0 if year < 2025 else year - 2000))

    respx.get(f"{FDA}/drug/event.json").mock(side_effect=respond)
    out = await call("adverse_event_trend", {"drug": "x", "years": 5})
    assert out["by_year"][0]["year"] == 2025  # leading empty years dropped
    assert out["by_year"][0]["reports"] == 25


@respx.mock
async def test_compare_signals_ranks_by_prr():
    def respond(request):
        s = request.url.params.get("search")
        if s is None:
            return httpx.Response(200, json=total(10_000_000))
        strong = '"stronglutide"' in s
        if "AND" in s:
            return httpx.Response(200, json=total(300 if strong else 30))
        if "medicinalproduct" in s:
            return httpx.Response(200, json=total(10_000))
        return httpx.Response(200, json=total(20_000))

    respx.get(f"{FDA}/drug/event.json").mock(side_effect=respond)
    out = await call(
        "compare_signals", {"drugs": ["weakglutide", "stronglutide"], "reaction": "pancreatitis"}
    )
    assert [d["drug"] for d in out["drugs"]] == ["stronglutide", "weakglutide"]
    assert out["drugs"][0]["signal_ic025"] and out["drugs"][0]["ic025"] > 0
    assert "error" in await call("compare_signals", {"drugs": ["one"], "reaction": "x"})


@respx.mock
async def test_shortages_split_current_and_resolved():
    respx.get(f"{FDA}/drug/shortages.json").mock(
        return_value=httpx.Response(
            200,
            json={
                "results": [
                    {
                        "generic_name": "Midazolam Injection",
                        "status": "Current",
                        "availability": "Unavailable",
                        "openfda": {"brand_name": ["MIDAZOLAM"]},
                    },
                    {"generic_name": "Midazolam Injection", "status": "Resolved"},
                ]
            },
        )  # fmt: skip
    )
    out = await call("drug_shortages", {"drug": "midazolam"})
    assert len(out["current"]) == 1 and out["resolved_count"] == 1
    assert out["current"][0]["availability"] == "Unavailable"


@respx.mock
async def test_drug_approvals():
    respx.get(f"{FDA}/drug/drugsfda.json").mock(
        return_value=httpx.Response(
            200,
            json={
                "results": [
                    {
                        "application_number": "NDA209637",
                        "sponsor_name": "NOVO",
                        "products": [
                            {
                                "brand_name": "OZEMPIC",
                                "dosage_form": "INJECTABLE",
                                "active_ingredients": [
                                    {"name": "SEMAGLUTIDE", "strength": "2MG/1.5ML"}
                                ],
                            }
                        ],
                        "submissions": [
                            {
                                "submission_type": "ORIG",
                                "submission_status": "AP",
                                "submission_status_date": "20171205",
                            },
                            {
                                "submission_type": "SUPPL",
                                "submission_status": "AP",
                                "submission_status_date": "20250128",
                                "submission_class_code_description": "Efficacy",
                            },
                        ],
                    }
                ]
            },
        )  # fmt: skip
    )
    app = (await call("drug_approvals", {"drug": "ozempic"}))["applications"][0]
    assert app["application_type"] == "NDA" and app["original_approval"] == "2017-12-05"
    assert app["recent_actions"][0]["date"] == "2025-01-28"
    assert app["products"][0]["ingredients"] == "SEMAGLUTIDE 2MG/1.5ML"


@respx.mock
async def test_ndc_lookup_by_package_code():
    route = respx.get(f"{FDA}/drug/ndc.json").mock(
        return_value=httpx.Response(
            200,
            json={
                "results": [
                    {
                        "product_ndc": "0169-4130",
                        "brand_name": "Ozempic",
                        "packaging": [
                            {"package_ndc": "0169-4130-13", "description": "1 PEN in 1 CARTON"}
                        ],
                    }
                ]
            },
        )  # fmt: skip
    )
    out = await call("ndc_lookup", {"query": "0169-4130-13"})
    assert out["products"][0]["packages"][0]["package_ndc"] == "0169-4130-13"
    assert route.calls[0].request.url.params["search"].startswith("packaging.package_ndc:")


@respx.mock
async def test_medicare_spending_keeps_overall_rows():
    row = {"Brnd_Name": "Ozempic", "Gnrc_Name": "Semaglutide", "Tot_Mftr": "1",
           "Tot_Spndng_2024": "12970296347", "Tot_Clms_2024": "9000000",
           "Tot_Benes_2024": "1952637", "Avg_Spnd_Per_Bene_2024": "6642.4"}  # fmt: skip
    respx.get(f"{CMS}/dataset/{DATASET}/data").mock(
        return_value=httpx.Response(
            200, json=[{**row, "Mftr_Name": "Overall"}, {**row, "Mftr_Name": "Novo Nordisk"}]
        )  # fmt: skip
    )
    out = await call("medicare_spending", {"drug": "semaglutide"})
    assert len(out["drugs"]) == 1
    assert out["drugs"][0]["by_year"]["2024"]["total_spending_usd"] == 12970296347
    assert "rebates" in out["note"]


@respx.mock
async def test_search_literature():
    respx.get(f"{PM}/esearch.fcgi").mock(
        return_value=httpx.Response(
            200, json={"esearchresult": {"count": "298", "idlist": ["34305810"]}}
        )
    )
    respx.get(f"{PM}/esummary.fcgi").mock(
        return_value=httpx.Response(
            200,
            json={
                "result": {
                    "34305810": {
                        "title": "Safety of Semaglutide.",
                        "source": "Front Endocrinol",
                        "pubdate": "2021",
                        "authors": [{"name": "Smits MM"}],
                        "articleids": [
                            {"idtype": "doi", "value": "10.3389/x"},
                            {"idtype": "pmc", "value": "PMC8294388"},
                        ],
                    }
                }
            },
        )  # fmt: skip
    )
    out = await call("search_literature", {"query": "semaglutide AND pancreatitis"})
    a = out["articles"][0]
    assert out["total_matches"] == 298 and a["doi"] == "10.3389/x"
    assert a["free_full_text"].endswith("PMC8294388/")
    assert "error" in await call("search_literature", {"query": "x", "sort": "bogus"})


@respx.mock
async def test_faers_names_widen_to_single_ingredient_brands():
    rx = RxNorm(ApiClient(RX, min_interval_s=0))
    respx.get(f"{RX}/rxcui.json").mock(
        return_value=httpx.Response(200, json={"idGroup": {"rxnormId": ["2601723"]}})
    )
    respx.get(f"{RX}/rxcui/2601723/properties.json").mock(
        return_value=httpx.Response(200, json={"properties": {"name": "tirzepatide", "tty": "IN"}})
    )
    respx.get(f"{RX}/rxcui/2601723/related.json").mock(
        return_value=httpx.Response(
            200,
            json={
                "relatedGroup": {
                    "conceptGroup": [
                        {
                            "tty": "SBD",
                            "conceptProperties": [
                                {"name": "tirzepatide 5 MG in 0.5 ML Auto-Injector [Mounjaro]"},
                                {"name": "tirzepatide 5 MG in 0.5 ML Auto-Injector [Zepbound]"},
                                {"name": "tirzepatide 10 MG in 0.5 ML Auto-Injector [Mounjaro]"},
                                {"name": "metformin 500 MG / tirzepatide 5 MG Oral Tablet [Combo]"},
                            ],
                        }
                    ]
                }
            },
        )  # fmt: skip
    )
    assert await rx.faers_names("tirzepatide") == ["tirzepatide", "Mounjaro", "Zepbound"]


def test_drug_clause_covers_every_name_and_field():
    from pharma_mcp.openfda import _drug

    clause = _drug("tirzepatide", ["tirzepatide", "Mounjaro"])
    assert clause.count(" OR ") == 5
    assert 'patient.drug.medicinalproduct:"Mounjaro"' in clause
