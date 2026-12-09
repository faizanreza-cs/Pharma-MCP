"""pharma-mcp server: public drug-safety and clinical-trial data as MCP tools.

Run over stdio (default, for desktop assistants and IDEs):
    pharma-mcp
or over HTTP:
    pharma-mcp --transport streamable-http --port 8000
"""

from __future__ import annotations

import argparse
import asyncio
from typing import Any

from mcp.server.mcpserver import MCPServer

from pharma_mcp import __version__
from pharma_mcp.cms import PartD
from pharma_mcp.http import UpstreamError
from pharma_mcp.literature import PubMed
from pharma_mcp.openfda import OpenFDA
from pharma_mcp.rxnorm import RxNorm
from pharma_mcp.trials import Trials

INSTRUCTIONS = """\
Tools for public US drug data: FDA labels, adverse events (FAERS), recalls, shortages, approvals
and the NDC directory (openFDA), RxNorm, ClinicalTrials.gov, PubMed and Medicare Part D spending.
- When a user gives a brand name or a misspelling, call normalize_drug first and pass its
  generic name to the adverse-event tools (FAERS is searched by the name on the report).
- Adverse-event (FAERS) results are voluntary reports: present counts and signals as
  associations, never as proof that a drug causes an event, and never as medical advice.
- Cite the source links the tools return.
"""

mcp = MCPServer(
    name="pharma-mcp",
    version=__version__,
    instructions=INSTRUCTIONS,
    website_url="https://github.com/faizanreza-cs/pharma-mcp",
)
_fda = OpenFDA()
_trials = Trials()
_rxnorm = RxNorm()
_pubmed = PubMed()
_partd = PartD()


def _err(e: Exception) -> dict[str, Any]:
    return {"error": f"{type(e).__name__}: {e}"}


async def _aliases(drug: str, include_brands: bool) -> list[str] | None:
    """The ingredient and its brand names, so FAERS counts every report of the drug."""
    if not include_brands:
        return None
    try:
        return await _rxnorm.faers_names(drug)
    except UpstreamError:  # RxNorm down: search the name as given
        return None


@mcp.tool(
    description="Search FDA drug labels (package inserts) by brand or generic name. "
    "Returns boxed warning, indications, contraindications, warnings and "
    "adverse reactions sections, trimmed, with a DailyMed link."
)
async def search_drug_labels(drug: str, limit: int = 3) -> dict[str, Any]:
    try:
        return {"labels": await _fda.search_labels(drug, max(1, min(limit, 10)))}
    except (ValueError, UpstreamError) as e:
        return _err(e)


@mcp.tool(
    description="Most frequently reported adverse reactions for a drug in FAERS "
    "(FDA Adverse Event Reporting System), with report counts. Optionally "
    "only serious reports. By default counts reports under the ingredient and all its brand "
    "names (from RxNorm); set include_brands=false to search the name as given."
)
async def get_adverse_events(
    drug: str, limit: int = 10, serious_only: bool = False, include_brands: bool = True
) -> dict[str, Any]:
    try:
        names = await _aliases(drug, include_brands)
        out = await _fda.top_reactions(drug, max(1, min(limit, 50)), serious_only, names)
        return {**out, "searched_names": names or [drug]}
    except (ValueError, UpstreamError) as e:
        return _err(e)


@mcp.tool(
    description="Pharmacovigilance signal check for a drug-reaction pair in FAERS: "
    "proportional reporting ratio (PRR) and reporting odds ratio (ROR) with "
    "95% confidence intervals, Yates chi-squared, and whether it meets the "
    "Evans signal criteria, plus the BCPNN information component (IC025 > 0 is a signal). "
    "Use MedDRA preferred terms, e.g. 'PANCREATITIS'. Counts the ingredient and its brand "
    "names unless include_brands=false."
)
async def signal_check(drug: str, reaction: str, include_brands: bool = True) -> dict[str, Any]:
    try:
        names = await _aliases(drug, include_brands)
        return {**await _fda.signal(drug, reaction, names), "searched_names": names or [drug]}
    except (ValueError, UpstreamError) as e:
        return _err(e)


@mcp.tool(
    description="Recent FDA drug recalls (enforcement reports) matching a drug name, "
    "with classification (Class I is most serious), reason and status."
)
async def drug_recalls(drug: str, limit: int = 5) -> dict[str, Any]:
    try:
        return {"recalls": await _fda.recalls(drug, max(1, min(limit, 25)))}
    except (ValueError, UpstreamError) as e:
        return _err(e)


@mcp.tool(
    description="Search ClinicalTrials.gov by condition, intervention and/or sponsor. "
    "Filter by status (e.g. RECRUITING, COMPLETED) and phase (PHASE1, PHASE2, "
    "PHASE3, PHASE4). Returns NCT id, title, phase, enrollment, dates, sponsor."
)
async def search_trials(
    condition: str | None = None,
    intervention: str | None = None,
    status: str | None = None,
    phase: str | None = None,
    sponsor: str | None = None,
    limit: int = 10,
) -> dict[str, Any]:
    try:
        return await _trials.search(condition, intervention, status, phase, sponsor, limit)
    except (ValueError, UpstreamError) as e:
        return _err(e)


@mcp.tool(
    description="Full details of one clinical trial by NCT id: summary, eligibility "
    "criteria, primary outcomes, enrollment, sponsor and status."
)
async def get_trial(nct_id: str) -> dict[str, Any]:
    try:
        return await _trials.get(nct_id)
    except (ValueError, UpstreamError) as e:
        return _err(e)


@mcp.tool(
    description="Normalize a drug name with RxNorm: brand or misspelled name in, the "
    "ingredient (generic) name, RxCUI, brand names and products out. Use it before other "
    "tools when the user gives a brand, a misspelling or a product with a strength."
)
async def normalize_drug(name: str) -> dict[str, Any]:
    try:
        return await _rxnorm.normalize(name)
    except (ValueError, UpstreamError) as e:
        return _err(e)


@mcp.tool(
    description="FAERS adverse-event reports per year for a drug, or for a drug and one "
    "reaction (MedDRA preferred term), to see whether reporting is rising or falling."
)
async def adverse_event_trend(
    drug: str, reaction: str | None = None, years: int = 10, include_brands: bool = True
) -> dict[str, Any]:
    try:
        names = await _aliases(drug, include_brands)
        out = await _fda.trend(drug, reaction, years, names)
        return {**out, "searched_names": names or [drug]}
    except (ValueError, UpstreamError) as e:
        return _err(e)


@mcp.tool(
    description="Compare one reaction across several drugs in FAERS (for example the "
    "drugs in a class): PRR, ROR and the BCPNN information component (IC025) for each, "
    "ranked by PRR. Up to 8 drugs; use generic names and a MedDRA preferred term."
)
async def compare_signals(drugs: list[str], reaction: str) -> dict[str, Any]:
    names = [d for d in dict.fromkeys(x.strip() for x in drugs) if d][:8]
    if len(names) < 2:
        return {"error": "give at least two drug names"}
    rows = []
    for name in names:  # sequential: each check is four openFDA calls, and openFDA throttles
        try:
            r = await _fda.signal(name, reaction, await _aliases(name, True))
        except (ValueError, UpstreamError) as e:
            rows.append({"drug": name, **_err(e)})
            continue
        dp = r.get("disproportionality") or {}
        rows.append(
            {
                "drug": name,
                "cases": r["counts"]["drug_and_reaction"],
                "drug_reports": r["counts"]["drug_total"],
                "prr": dp.get("prr"),
                "prr_ci": dp.get("prr_ci"),
                "ror": dp.get("ror"),
                "ic025": dp.get("ic025"),
                "signal_evans": dp.get("is_signal"),
                "signal_ic025": dp.get("ic_signal"),
                **({"error": r["error"]} if r.get("error") else {}),
            }
        )
    rows.sort(key=lambda x: -(x.get("prr") or 0))
    return {
        "reaction": reaction,
        "drugs": rows,
        "note": "Reporting ratios compare how often a reaction is reported for each drug "
        "against all other drugs. They are not incidence rates and are confounded by "
        "indication, publicity and reporting volume.",
    }


@mcp.tool(
    description="Current FDA drug shortages matching a drug name: availability, reason, "
    "manufacturer, package NDC and when it was posted."
)
async def drug_shortages(drug: str, limit: int = 10) -> dict[str, Any]:
    try:
        return await _fda.shortages(drug, max(1, min(limit, 50)))
    except (ValueError, UpstreamError) as e:
        return _err(e)


@mcp.tool(
    description="FDA approval history from Drugs@FDA: application number (NDA, ANDA or "
    "BLA), sponsor, original approval date, products and recent supplement approvals."
)
async def drug_approvals(drug: str, limit: int = 5) -> dict[str, Any]:
    try:
        return {"applications": await _fda.approvals(drug, max(1, min(limit, 20)))}
    except (ValueError, UpstreamError) as e:
        return _err(e)


@mcp.tool(
    description="Look up the FDA NDC directory by drug name or by NDC code (product "
    "'0169-4130' or package '0169-4130-13'): labeler, dosage form, strength, marketing "
    "category and package descriptions."
)
async def ndc_lookup(query: str, limit: int = 10) -> dict[str, Any]:
    try:
        return {"products": await _fda.ndc(query, max(1, min(limit, 50)))}
    except (ValueError, UpstreamError) as e:
        return _err(e)


@mcp.tool(
    description="Medicare Part D spending by drug, 2020-2024 (CMS): total gross spending, "
    "claims, beneficiaries and spending per beneficiary per year, with unit-cost trend. "
    "Search by brand or generic name."
)
async def medicare_spending(drug: str, limit: int = 10) -> dict[str, Any]:
    try:
        return await _partd.spending(drug, max(1, min(limit, 25)))
    except (ValueError, UpstreamError) as e:
        return _err(e)


@mcp.tool(
    description="Search PubMed for published literature. Accepts PubMed syntax, e.g. "
    "'semaglutide AND pancreatitis' or 'tirzepatide[ti] AND randomized controlled "
    "trial[pt]'. Returns PMID, title, journal, date, DOI and a free full-text link when "
    "there is one. sort: relevance or recent."
)
async def search_literature(query: str, limit: int = 10, sort: str = "relevance") -> dict[str, Any]:
    try:
        return await _pubmed.search(query, max(1, min(limit, 50)), sort)
    except (ValueError, UpstreamError) as e:
        return _err(e)


@mcp.tool(
    description="One-call overview of a drug: RxNorm identity, label highlights (boxed "
    "warning, indications), FDA approvals, current shortages, recent recalls and the top "
    "FAERS reactions. Use it as the first step for broad questions about a drug."
)
async def drug_overview(drug: str) -> dict[str, Any]:
    try:
        identity = await _rxnorm.normalize(drug)
    except (ValueError, UpstreamError) as e:
        return _err(e)
    generic = identity.get("generic_for_other_tools") or drug

    async def safe(coro: Any) -> Any:
        try:
            return await coro
        except (ValueError, UpstreamError) as e:
            return _err(e)

    labels, approvals, shortages, recalls, events = await asyncio.gather(
        safe(_fda.search_labels(drug, 1)),
        safe(_fda.approvals(drug, 3)),
        safe(_fda.shortages(generic, 5)),
        safe(_fda.recalls(generic, 3)),
        safe(_fda.top_reactions(generic, 10, False, await _aliases(drug, True))),
    )
    if isinstance(labels, list) and not labels and generic.lower() != drug.lower():
        labels = await safe(_fda.search_labels(generic, 1))  # brand not indexed: try generic
    label = labels[0] if isinstance(labels, list) and labels else None
    return {
        "identity": identity,
        "label": {
            k: label[k]
            for k in (
                "brand_name",
                "generic_name",
                "boxed_warning",
                "indications_and_usage",
                "source",
            )
        }
        if label
        else None,
        "approvals": approvals,
        "current_shortages": shortages.get("current") if isinstance(shortages, dict) else shortages,
        "recent_recalls": recalls,
        "top_adverse_events": events,
    }


@mcp.prompt(
    description="Draft a safety brief for a drug from its label, FAERS reports, "
    "recalls and ongoing trials."
)
def drug_safety_brief(drug: str) -> str:
    return (
        f"Prepare a one-page safety brief for {drug}. Use search_drug_labels for the boxed "
        "warning and key warnings, get_adverse_events for the most reported reactions, "
        "signal_check on the two or three reactions that look most specific to this drug, "
        "drug_recalls, and search_trials for recruiting studies. Separate label facts from "
        "spontaneous-report associations, cite every source link, and end with the limitations "
        "of FAERS data."
    )


@mcp.prompt(
    description="Review a possible safety signal: disproportionality against similar drugs, "
    "the reporting trend, the label and the literature."
)
def signal_review(drug: str, reaction: str, comparators: str = "") -> str:
    comp = (
        f" Compare against: {comparators}."
        if comparators
        else (" Pick two or three drugs of the same class as comparators.")
    )
    return (
        f"Review whether {reaction} is a possible safety signal for {drug}. Use normalize_drug, "
        f"then signal_check and compare_signals for {reaction}.{comp} Use adverse_event_trend "
        "to see whether reporting changed over time, search_drug_labels to see whether the "
        "label already lists it, and search_literature for case reports and studies. Report "
        "PRR, ROR and IC025 with their intervals, say whether it is already labelled, and end "
        "with the limitations of spontaneous reports. Cite every source."
    )


@mcp.prompt(
    description="Market access snapshot for a drug: approvals, Medicare Part D spending, "
    "shortages and late-stage trials."
)
def market_access_brief(drug: str) -> str:
    return (
        f"Prepare a market access snapshot for {drug}. Use drug_overview, drug_approvals for "
        "the approval history and competing applications, medicare_spending for the Part D "
        "spending trend (say that it is gross of rebates), drug_shortages, and search_trials "
        "for recruiting phase 3 trials in its main indication. Present numbers in tables and "
        "cite every source."
    )


def main() -> None:
    p = argparse.ArgumentParser(prog="pharma-mcp")
    p.add_argument("--transport", default="stdio", choices=["stdio", "sse", "streamable-http"])
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8000)
    a = p.parse_args()
    if a.transport == "stdio":
        mcp.run("stdio")
    else:
        mcp.run(a.transport, host=a.host, port=a.port)


if __name__ == "__main__":
    main()
