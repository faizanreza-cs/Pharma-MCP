"""RxNorm (NLM RxNav): normalize a drug name to its ingredient, brands and products.

Docs: https://lhncbc.nlm.nih.gov/RxNav/APIs/RxNormAPIs.html  Free, no key. NLM asks clients to
stay under 20 requests per second; the shared client spaces calls well below that.
"""

from __future__ import annotations

import re
from typing import Any

from pharma_mcp.http import ApiClient, NotFound

BASE = "https://rxnav.nlm.nih.gov/REST"
TTYS = {"IN": "ingredient", "MIN": "ingredient", "PIN": "ingredient", "BN": "brand"}


class RxNorm:
    def __init__(self, client: ApiClient | None = None) -> None:
        self.client = client or ApiClient(BASE, min_interval_s=0.1, ttl_s=86400)

    async def _get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        try:
            return await self.client.get(path, params) or {}
        except NotFound:
            return {}

    async def find(self, name: str) -> tuple[str | None, str]:
        """RxCUI for a name: exact or normalized match first, then the closest spelling."""
        name = name.strip()
        if not name:
            raise ValueError("drug name is empty")
        data = await self._get("/rxcui.json", {"name": name, "search": 2})
        ids = data.get("idGroup", {}).get("rxnormId") or []
        if ids:
            return ids[0], "exact"
        data = await self._get("/approximateTerm.json", {"term": name, "maxEntries": 5})
        for c in data.get("approximateGroup", {}).get("candidate", []):
            if c.get("source") == "RXNORM" and c.get("rxcui"):
                return c["rxcui"], f"closest spelling: {c.get('name')}"
        return None, "no match"

    async def normalize(self, name: str) -> dict[str, Any]:
        rxcui, how = await self.find(name)
        if rxcui is None:
            return {"query": name, "error": f"no RxNorm concept matches {name!r}"}
        props = (await self._get(f"/rxcui/{rxcui}/properties.json")).get("properties") or {}
        related = await self._get(f"/rxcui/{rxcui}/related.json", {"tty": "IN MIN BN SCD SBD"})
        groups: dict[str, list[dict[str, str]]] = {}
        for g in related.get("relatedGroup", {}).get("conceptGroup", []):
            for c in g.get("conceptProperties", []) or []:
                groups.setdefault(g["tty"], []).append({"rxcui": c["rxcui"], "name": c["name"]})
        ingredients = groups.get("IN", []) + groups.get("MIN", [])
        if props.get("tty") in ("IN", "MIN") and not any(i["rxcui"] == rxcui for i in ingredients):
            ingredients.insert(0, {"rxcui": rxcui, "name": props.get("name", "")})
        products = groups.get("SCD", []) + groups.get("SBD", [])
        return {
            "query": name,
            "match": how,
            "rxcui": rxcui,
            "name": props.get("name"),
            "term_type": props.get("tty"),
            "ingredients": ingredients,
            "brands": groups.get("BN", []),
            "products": products[:25],
            "product_count": len(products),
            "generic_for_other_tools": ", ".join(i["name"] for i in ingredients) or None,
            "source": f"https://mor.nlm.nih.gov/RxNav/search?searchBy=RXCUI&searchTerm={rxcui}",
        }

    async def faers_names(self, name: str, cap: int = 8) -> list[str]:
        """Names to search FAERS with: the name given, its ingredient and the brands of every
        single-ingredient product of it (Mounjaro and Zepbound for tirzepatide; Glucophage but
        not Janumet for metformin). A brand is widened to its ingredient, since safety signals
        are assessed by ingredient. openFDA does not harmonize every report to the generic
        name, so newer drugs are found mostly by brand."""
        names = [name.strip()]
        try:
            rxcui, _ = await self.find(name)
        except ValueError:
            return names
        if rxcui is None:
            return names
        props = (await self._get(f"/rxcui/{rxcui}/properties.json")).get("properties") or {}
        if props.get("tty") != "IN":
            related = await self._get(f"/rxcui/{rxcui}/related.json", {"tty": "IN"})
            ins = [
                c
                for g in related.get("relatedGroup", {}).get("conceptGroup", [])
                for c in g.get("conceptProperties") or []
            ]
            if len(ins) != 1:  # a combination product, or nothing: keep the name as given
                return names
            rxcui, ingredient = ins[0]["rxcui"], ins[0]["name"]
        else:
            ingredient = props.get("name", "")
        names.append(ingredient)
        related = await self._get(f"/rxcui/{rxcui}/related.json", {"tty": "SBD"})
        for g in related.get("relatedGroup", {}).get("conceptGroup", []):
            for c in g.get("conceptProperties") or []:
                m = re.search(r"\[([^\]]+)\]$", c["name"])
                if m and " / " not in c["name"]:
                    names.append(m.group(1))
        seen: dict[str, str] = {}
        for n in names:
            if n:
                seen.setdefault(n.lower(), n)
        return list(seen.values())[:cap]
