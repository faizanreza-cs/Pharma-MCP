"""openFDA: drug labels, adverse event reports (FAERS) and enforcement reports (recalls).

Docs: https://open.fda.gov/apis/  Set OPENFDA_API_KEY for higher rate limits.
"""

from __future__ import annotations

import datetime
import os
import re
from typing import Any

from pharma_mcp.http import ApiClient, NotFound
from pharma_mcp.signals import disproportionality, table

BASE = "https://api.fda.gov"
FAERS_NOTE = (
    "FAERS contains voluntary reports. Counts show what was reported, not how often a drug "
    "causes an event, and do not establish causation."
)


def _q(value: str) -> str:
    """Quote a search term for openFDA (drop quotes and backslashes, collapse spaces)."""
    v = re.sub(r"\s+", " ", re.sub(r'[\\"]', "", value)).strip()
    if not v:
        raise ValueError("search term is empty")
    return f'"{v}"'


def _drug(name: str, aliases: list[str] | None = None) -> str:
    """FAERS reports that mention a drug: by the name the reporter wrote, or by openFDA's
    harmonized generic or brand name, for the name and any aliases (its ingredient and brands).
    Most reports name the brand (OZEMPIC, not semaglutide), and openFDA does not harmonize every
    report, so matching one name in one field misses most of them."""
    names = list(dict.fromkeys([name, *(aliases or [])]))
    parts = [
        f"patient.drug.{field}:{_q(n)}"
        for n in names
        for field in ("medicinalproduct", "openfda.generic_name", "openfda.brand_name")
    ]
    return "(" + " OR ".join(parts) + ")"


def _first(v: Any) -> Any:
    return v[0] if isinstance(v, list) and v else v


def _clip(v: Any, n: int = 800) -> str | None:
    s = _first(v)
    if not s:
        return None
    s = re.sub(r"\s+", " ", str(s)).strip()
    return s if len(s) <= n else s[: n - 1] + "…"


class OpenFDA:
    def __init__(self, client: ApiClient | None = None) -> None:
        key = os.environ.get("OPENFDA_API_KEY")
        self.client = client or ApiClient(BASE, default_params={"api_key": key} if key else {})

    async def _total(self, path: str, search: str | None) -> int:
        try:
            data = await self.client.get(path, {"search": search, "limit": 1})
        except NotFound:
            return 0
        return int(data["meta"]["results"]["total"])

    # ------------------------------------------------------------------ labels
    async def search_labels(self, drug: str, limit: int = 3) -> list[dict[str, Any]]:
        q = _q(drug)
        search = f"openfda.brand_name:{q} OR openfda.generic_name:{q}"
        try:
            data = await self.client.get("/drug/label.json", {"search": search, "limit": limit})
        except NotFound:
            return []
        out = []
        for r in data.get("results", []):
            o = r.get("openfda", {})
            out.append(
                {
                    "brand_name": _first(o.get("brand_name")),
                    "generic_name": _first(o.get("generic_name")),
                    "manufacturer": _first(o.get("manufacturer_name")),
                    "route": o.get("route"),
                    "effective_date": r.get("effective_time"),
                    "boxed_warning": _clip(r.get("boxed_warning")),
                    "indications_and_usage": _clip(r.get("indications_and_usage")),
                    "contraindications": _clip(r.get("contraindications")),
                    "warnings_and_cautions": _clip(
                        r.get("warnings_and_cautions") or r.get("warnings")
                    ),
                    "adverse_reactions": _clip(r.get("adverse_reactions")),
                    "set_id": r.get("set_id"),
                    "source": f"https://dailymed.nlm.nih.gov/dailymed/lookup.cfm?setid={r.get('set_id')}",
                }
            )
        return out

    # ------------------------------------------------------------------ adverse events
    async def top_reactions(
        self,
        drug: str,
        limit: int = 10,
        serious_only: bool = False,
        aliases: list[str] | None = None,
    ) -> dict[str, Any]:
        search = _drug(drug, aliases)
        if serious_only:
            search += " AND serious:1"
        total = await self._total("/drug/event.json", search)
        try:
            data = await self.client.get(
                "/drug/event.json",
                {
                    "search": search,
                    "count": "patient.reaction.reactionmeddrapt.exact",
                    "limit": limit,
                },
            )
            rows = data.get("results", [])
        except NotFound:
            rows = []
        return {
            "drug": drug,
            "serious_only": serious_only,
            "total_reports": total,
            "reactions": [
                {
                    "reaction": r["term"],
                    "reports": r["count"],
                    "share_of_reports": round(r["count"] / total, 4) if total else None,
                }
                for r in rows
            ],
            "note": FAERS_NOTE,
        }

    async def signal(
        self, drug: str, reaction: str, aliases: list[str] | None = None
    ) -> dict[str, Any]:
        d = _drug(drug, aliases)
        # .exact matches one MedDRA term, the same field get_adverse_events counts
        e = f"patient.reaction.reactionmeddrapt.exact:{_q(reaction.upper())}"
        drug_event = await self._total("/drug/event.json", f"{d} AND {e}")
        drug_total = await self._total("/drug/event.json", d)
        event_total = await self._total("/drug/event.json", e)
        all_reports = await self._total("/drug/event.json", None)
        result: dict[str, Any] = {
            "drug": drug,
            "reaction": reaction,
            "counts": {
                "drug_and_reaction": drug_event,
                "drug_total": drug_total,
                "reaction_total": event_total,
                "all_reports": all_reports,
            },
        }
        if drug_total == 0:
            result["error"] = f"no FAERS reports found for {drug!r}; try the generic name"
            return result
        if event_total == 0:
            result["error"] = (
                f"no FAERS reports found for reaction {reaction!r}; use a MedDRA preferred term"
            )
            return result
        a, b, c, dd = table(drug_event, drug_total, event_total, all_reports)
        result["disproportionality"] = disproportionality(a, b, c, dd).to_dict()
        result["note"] = (
            "A statistical association in voluntary reports, to prompt review. " + FAERS_NOTE
        )
        return result

    # ------------------------------------------------------------------ recalls
    async def recalls(self, drug: str, limit: int = 5) -> list[dict[str, Any]]:
        q = _q(drug)
        search = f"product_description:{q} OR openfda.generic_name:{q} OR openfda.brand_name:{q}"
        try:
            data = await self.client.get(
                "/drug/enforcement.json",
                {"search": search, "limit": limit, "sort": "report_date:desc"},
            )
        except NotFound:
            return []
        return [
            {
                "recall_number": r.get("recall_number"),
                "classification": r.get("classification"),
                "status": r.get("status"),
                "reason": _clip(r.get("reason_for_recall"), 400),
                "product": _clip(r.get("product_description"), 300),
                "firm": r.get("recalling_firm"),
                "initiated": r.get("recall_initiation_date"),
                "report_date": r.get("report_date"),
            }
            for r in data.get("results", [])
        ]

    # ------------------------------------------------------------------ trends
    async def trend(
        self,
        drug: str,
        reaction: str | None = None,
        years: int = 10,
        aliases: list[str] | None = None,
    ) -> dict[str, Any]:
        """FAERS reports per year (by the date FDA received them), counted year by year: a
        count over receivedate returns capped daily buckets, which undercounts."""
        search = _drug(drug, aliases)
        if reaction:
            search += f" AND patient.reaction.reactionmeddrapt.exact:{_q(reaction.upper())}"
        this_year = datetime.date.today().year
        series = []
        for y in range(this_year - max(1, min(years, 20)) + 1, this_year + 1):
            n = await self._total(
                "/drug/event.json", f"{search} AND receivedate:[{y}0101 TO {y}1231]"
            )
            series.append({"year": y, "reports": n})
        while series and series[0]["reports"] == 0:  # before the drug was on the market
            series.pop(0)
        return {
            "drug": drug,
            "reaction": reaction,
            "by_year": series,
            "note": f"By the year FDA received each report; {this_year} is partial, and "
            "openFDA lags FAERS by a quarter. " + FAERS_NOTE,
        }

    # ------------------------------------------------------------------ shortages
    async def shortages(self, drug: str, limit: int = 10) -> dict[str, Any]:
        q = _q(drug)
        search = (
            f"generic_name:{q} OR openfda.generic_name:{q} OR openfda.brand_name:{q} "
            f"OR openfda.substance_name:{q}"
        )
        try:
            data = await self.client.get(
                "/drug/shortages.json", {"search": search, "limit": min(limit * 3, 100)}
            )
            rows = data.get("results", [])
        except NotFound:
            rows = []
        out = []
        for r in rows:
            o = r.get("openfda", {})
            out.append(
                {
                    "generic_name": r.get("generic_name"),
                    "brand_name": _first(o.get("brand_name")),
                    "manufacturer": _first(o.get("manufacturer_name")) or r.get("company_name"),
                    "package_ndc": r.get("package_ndc"),
                    "presentation": r.get("presentation"),
                    "status": r.get("status"),
                    "availability": r.get("availability"),
                    "details": _clip(r.get("related_info"), 300),
                    "reason": r.get("shortage_reason"),
                    "therapeutic_category": r.get("therapeutic_category"),
                    "first_posted": r.get("initial_posting_date"),
                    "updated": r.get("update_date"),
                }
            )
        current = [x for x in out if (x["status"] or "").lower() != "resolved"]
        return {
            "drug": drug,
            "current": current[:limit],
            "resolved_count": len(out) - len(current),
            "note": "FDA's drug shortage list, per package. A shortage at one manufacturer may "
            "not affect supply from others.",
            "source": "https://dps.fda.gov/drugshortages",
        }

    # ------------------------------------------------------------------ approvals
    async def approvals(self, drug: str, limit: int = 5) -> list[dict[str, Any]]:
        q = _q(drug)
        search = f"openfda.generic_name:{q} OR openfda.brand_name:{q} OR products.brand_name:{q}"
        try:
            data = await self.client.get("/drug/drugsfda.json", {"search": search, "limit": limit})
        except NotFound:
            return []
        out = []
        for r in data.get("results", []):
            subs = r.get("submissions", [])
            orig = [s for s in subs if s.get("submission_type") == "ORIG"]
            approved = sorted(
                (s for s in subs if s.get("submission_status") == "AP"),
                key=lambda s: s.get("submission_status_date", ""),
                reverse=True,
            )
            app = r.get("application_number", "")
            out.append(
                {
                    "application_number": app,
                    "application_type": "NDA"
                    if app.startswith("NDA")
                    else "ANDA (generic)"
                    if app.startswith("ANDA")
                    else "BLA"
                    if app.startswith("BLA")
                    else None,  # fmt: skip
                    "sponsor": r.get("sponsor_name"),
                    "original_approval": _date(orig[0].get("submission_status_date"))
                    if orig and orig[0].get("submission_status") == "AP"
                    else None,
                    "products": [
                        {
                            "brand_name": p.get("brand_name"),
                            "ingredients": ", ".join(
                                f"{i.get('name')} {i.get('strength', '')}".strip()
                                for i in p.get("active_ingredients", [])
                            ),
                            "dosage_form": p.get("dosage_form"),
                            "route": p.get("route"),
                            "marketing_status": p.get("marketing_status"),
                        }
                        for p in r.get("products", [])[:10]
                    ],
                    "recent_actions": [
                        {
                            "date": _date(s.get("submission_status_date")),
                            "type": s.get("submission_type"),
                            "class": s.get("submission_class_code_description"),
                        }
                        for s in approved[:5]
                    ],
                    "source": "https://www.accessdata.fda.gov/scripts/cder/daf/index.cfm?"
                    f"event=overview.process&ApplNo={re.sub(r'[^0-9]', '', app)}",
                }
            )
        return out

    # ------------------------------------------------------------------ NDC directory
    async def ndc(self, query: str, limit: int = 10) -> list[dict[str, Any]]:
        q = query.strip()
        if re.fullmatch(r"[0-9]{4,5}-[0-9]{3,4}(-[0-9]{1,2})?", q):
            field = "packaging.package_ndc" if q.count("-") == 2 else "product_ndc"
            search = f"{field}:{_q(q)}"
        else:
            v = _q(q)
            search = f"brand_name:{v} OR generic_name:{v}"
        try:
            data = await self.client.get("/drug/ndc.json", {"search": search, "limit": limit})
        except NotFound:
            return []
        return [
            {
                "product_ndc": r.get("product_ndc"),
                "brand_name": r.get("brand_name"),
                "generic_name": r.get("generic_name"),
                "labeler": r.get("labeler_name"),
                "dosage_form": r.get("dosage_form"),
                "route": r.get("route"),
                "active_ingredients": [
                    f"{i.get('name')} {i.get('strength', '')}".strip()
                    for i in r.get("active_ingredients", [])
                ],
                "marketing_category": r.get("marketing_category"),
                "application_number": r.get("application_number"),
                "product_type": r.get("product_type"),
                "packages": [
                    {"package_ndc": p.get("package_ndc"), "description": p.get("description")}
                    for p in r.get("packaging", [])[:5]
                ],
                "rxcui": (r.get("openfda") or {}).get("rxcui"),
            }
            for r in data.get("results", [])
        ]


def _date(v: Any) -> str | None:
    s = str(v or "")
    return f"{s[:4]}-{s[4:6]}-{s[6:8]}" if re.fullmatch(r"\d{8}", s) else (s or None)
