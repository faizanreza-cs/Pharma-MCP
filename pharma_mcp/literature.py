"""PubMed (NCBI E-utilities): search the biomedical literature.

Docs: https://www.ncbi.nlm.nih.gov/books/NBK25501/  Free; without a key NCBI allows 3 requests
per second. Set NCBI_API_KEY to raise that to 10.
"""

from __future__ import annotations

import os
from typing import Any

from pharma_mcp.http import ApiClient

BASE = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
SORTS = {"relevance": "relevance", "recent": "pub_date"}


class PubMed:
    def __init__(self, client: ApiClient | None = None) -> None:
        key = os.environ.get("NCBI_API_KEY")
        params = {"tool": "pharma-mcp", **({"api_key": key} if key else {})}
        self.client = client or ApiClient(BASE, min_interval_s=0.35, default_params=params)

    async def search(self, query: str, limit: int = 10, sort: str = "relevance") -> dict[str, Any]:
        query = query.strip()
        if not query:
            raise ValueError("query is empty")
        if sort not in SORTS:
            raise ValueError(f"sort must be one of {sorted(SORTS)}")
        found = await self.client.get(
            "/esearch.fcgi",
            {
                "db": "pubmed",
                "term": query,
                "retmode": "json",
                "retmax": limit,
                "sort": SORTS[sort],
            },  # fmt: skip
        )
        res = found.get("esearchresult", {})
        ids = res.get("idlist", [])
        articles = []
        if ids:
            summ = await self.client.get(
                "/esummary.fcgi", {"db": "pubmed", "id": ",".join(ids), "retmode": "json"}
            )
            docs = summ.get("result", {})
            for pmid in ids:
                d = docs.get(pmid, {})
                aids = {a.get("idtype"): a.get("value") for a in d.get("articleids", [])}
                authors = [a.get("name") for a in d.get("authors", []) if a.get("name")]
                articles.append(
                    {
                        "pmid": pmid,
                        "title": d.get("title"),
                        "journal": d.get("source"),
                        "published": d.get("pubdate"),
                        "authors": authors[:3] + (["et al."] if len(authors) > 3 else []),
                        "publication_types": d.get("pubtype", []),
                        "doi": aids.get("doi"),
                        "free_full_text": f"https://pmc.ncbi.nlm.nih.gov/articles/{aids['pmc']}/"
                        if aids.get("pmc")
                        else None,
                        "source": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
                    }
                )
        return {
            "query": query,
            "query_as_searched": res.get("querytranslation"),
            "total_matches": int(res.get("count", 0)),
            "sort": sort,
            "articles": articles,
        }
