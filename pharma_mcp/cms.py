"""CMS Medicare Part D Spending by Drug (data.cms.gov), calendar years 2020 to 2024.

Docs: https://data.cms.gov/summary-statistics-on-use-and-payments/medicare-medicaid-spending-by-drug
Free, no key. Spending is gross drug cost before manufacturer rebates.
"""

from __future__ import annotations

import re
from typing import Any

from pharma_mcp.http import ApiClient

BASE = "https://data.cms.gov/data-api/v1"
# Medicare Part D Spending by Drug, the release covering 2020-2024
DATASET = "7e0b4365-fd63-4a29-8f5e-e0ac9f66a81b"
YEARS = (2020, 2021, 2022, 2023, 2024)
NOTE = (
    "Gross drug cost paid under Medicare Part D, before manufacturer rebates and discounts, "
    "so net spending is lower. 'Overall' rows sum every manufacturer of that brand and generic."
)


def _num(v: Any) -> float | None:
    try:
        return float(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


class PartD:
    def __init__(self, client: ApiClient | None = None) -> None:
        self.client = client or ApiClient(BASE, ttl_s=86400)

    async def spending(self, drug: str, limit: int = 10) -> dict[str, Any]:
        term = re.sub(r"\s+", " ", drug).strip()
        if not term:
            raise ValueError("drug name is empty")
        rows = await self.client.get(
            f"/dataset/{DATASET}/data", {"keyword": term, "size": max(limit * 4, 20)}
        )
        out = []
        for r in rows or []:
            if r.get("Mftr_Name") != "Overall":  # one line per brand and generic
                continue
            years = {}
            for y in YEARS:
                spend = _num(r.get(f"Tot_Spndng_{y}"))
                if spend is None:
                    continue
                years[str(y)] = {
                    "total_spending_usd": round(spend),
                    "claims": _num(r.get(f"Tot_Clms_{y}")),
                    "beneficiaries": _num(r.get(f"Tot_Benes_{y}")),
                    "avg_spending_per_beneficiary_usd": _num(r.get(f"Avg_Spnd_Per_Bene_{y}")),
                }
            out.append(
                {
                    "brand_name": r.get("Brnd_Name"),
                    "generic_name": r.get("Gnrc_Name"),
                    "manufacturers": _num(r.get("Tot_Mftr")),
                    "by_year": years,
                    "unit_cost_change_2023_2024": _num(r.get("Chg_Avg_Spnd_Per_Dsg_Unt_23_24")),
                    "unit_cost_cagr_2020_2024": _num(r.get("CAGR_Avg_Spnd_Per_Dsg_Unt_20_24")),
                }
            )
            if len(out) >= limit:
                break
        out.sort(key=lambda x: -(x["by_year"].get("2024", {}).get("total_spending_usd") or 0))
        return {
            "query": drug,
            "drugs": out,
            "note": NOTE,
            "source": "https://data.cms.gov/summary-statistics-on-use-and-payments/"
            "medicare-medicaid-spending-by-drug/medicare-part-d-spending-by-drug",
        }
