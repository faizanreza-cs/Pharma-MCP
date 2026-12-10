<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/logo-dark.svg">
  
  <img src="docs/img/logo.svg" alt="Pharma MCP" height="100">
</picture>

<p><em>FDA drug labels, adverse event reports, recalls and ClinicalTrials.gov for any AI assistant, plus pharmacovigilance signal detection.</em></p>

[![CI](https://github.com/faizanreza-cs/pharma-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/faizanreza-cs/pharma-mcp/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.11%20%7C%203.12%20%7C%203.13-blue)
![MCP](https://img.shields.io/badge/MCP-server-6f42c1)
![License](https://img.shields.io/badge/license-MIT-green)
[![Website](https://img.shields.io/badge/Website-Visit-0B7F7E)](https://faizanreza-cs.github.io/Pharma-MCP/)
[![PyPI](https://img.shields.io/pypi/v/pharma-mcp)](https://pypi.org/project/pharma-mcp/)
[![Pharma MCP on Glama](https://glama.ai/mcp/servers/faizanreza-cs/Pharma-MCP/badges/score.svg)](https://glama.ai/mcp/servers/faizanreza-cs/Pharma-MCP)

[![LinkedIn](https://img.shields.io/badge/LinkedIn-Connect-0A66C2)](https://www.linkedin.com/in/faizanreza)
[![X](https://img.shields.io/badge/Follow-000000?logo=x&logoColor=white)](https://x.com/cs_faizan)

</div>

# ⚡ Overview

Ask your assistant *"Is pancreatitis reported more for tirzepatide than for the other GLP-1s?"*,
*"Is amoxicillin in shortage?"*, *"How much did Medicare Part D spend on Ozempic in 2024?"* or
*"Find recruiting phase 3 trials for type 2 diabetes sponsored by Novo Nordisk"*. It calls
these tools, and every answer links back to the FDA, NLM, CMS or ClinicalTrials.gov source.
No API keys needed.

## Tools

| Tool | Source | What it returns |
|---|---|---|
| `drug_overview` | all of the below | One call for a broad question: identity, label highlights, approvals, shortages, recalls, top FAERS reactions |
| `normalize_drug` | RxNorm (NLM) | Brand or misspelled name to ingredient, RxCUI, brands and products |
| `search_drug_labels` | openFDA drug labels | Boxed warning, indications, contraindications, warnings, adverse reactions (trimmed), DailyMed link |
| `get_adverse_events` | openFDA FAERS | Most reported reactions with counts and share of reports, optionally serious-only |
| `signal_check` | openFDA FAERS | **PRR and ROR with 95% CIs, Yates chi-squared, the Evans flag and the BCPNN information component (IC025)** for a drug–reaction pair |
| `compare_signals` | openFDA FAERS | The same statistics for one reaction across up to 8 drugs, ranked |
| `adverse_event_trend` | openFDA FAERS | Reports per year for a drug, or a drug and a reaction |
| `drug_recalls` | openFDA enforcement | Recalls with Class I/II/III, reason, status, firm, dates |
| `drug_shortages` | openFDA drug shortages | Current shortages: availability, reason, manufacturer, package NDC |
| `drug_approvals` | Drugs@FDA | NDA/ANDA/BLA, sponsor, original approval date, products, recent supplements |
| `ndc_lookup` | FDA NDC directory | By name or NDC code: labeler, form, strength, marketing category, packages |
| `medicare_spending` | CMS Part D | Gross spending, claims, beneficiaries and unit-cost trend, 2020–2024 |
| `search_literature` | PubMed (NCBI) | Articles for a PubMed query: title, journal, date, DOI, free full text |
| `search_trials` | ClinicalTrials.gov v2 | Trials by condition, intervention or sponsor, filtered by status and phase |
| `get_trial` | ClinicalTrials.gov v2 | Summary, eligibility criteria, primary outcomes, enrollment, sponsor |

Three prompts chain the tools: `drug_safety_brief` (a one-page safety brief),
`signal_review` (a possible signal against comparators, the trend, the label and the
literature) and `market_access_brief` (approvals, Part D spending, shortages and late-stage
trials).

### FAERS counts every report of a drug

Most FAERS reports name a brand (OZEMPIC, MOUNJARO), and openFDA doesn't map every report to
the generic name. Searching one name in one field finds a fraction of the reports: 3,776 for
"tirzepatide" against 181,458 once Mounjaro and Zepbound are included. So the FAERS tools look
the drug up in RxNorm and search the ingredient and the brands of its single-ingredient
products, in the reported name and openFDA's harmonized fields. Combination products are left
out (metformin brings in Glucophage, not Janumet). Each answer lists the `searched_names`; pass
`include_brands=false` to search the name as given.

### How `signal_check` works

From four FAERS counts (drug and reaction, drug, reaction, all reports) it builds the 2×2
table

|  | reaction | other reactions |
|---|---|---|
| **drug** | a | b |
| **other drugs** | c | d |

and computes PRR = [a/(a+b)] / [c/(c+d)] and ROR = ad/bc, with log-normal 95% confidence
intervals and a Yates-corrected chi-squared. A pair is flagged when **PRR ≥ 2, χ² ≥ 4 and at
least 3 cases** (Evans et al., 2001), the screening rule used in pharmacovigilance practice.
When a reaction is reported only for this drug (a zero cell), PRR and ROR use the
Haldane-Anscombe correction (+0.5 per cell), so it can still be flagged. Reactions are
matched as exact MedDRA terms, the same terms `get_adverse_events` lists.

It also reports the **BCPNN information component**, the Bayesian measure the WHO Uppsala
Monitoring Centre uses: IC = log2[(a + 0.5) / (E + 0.5)] with E = (a+b)(a+c)/N, and the lower
bound of its 95% credibility interval, IC025 (Norén et al., 2013). IC025 > 0 is a signal, and it
is more conservative than PRR for drugs with few reports.

> FAERS holds voluntary reports. A signal is a statistical association that deserves review,
> not proof that the drug causes the event. The server's instructions tell the assistant to
> present results that way and never as medical advice.

## Install

With any MCP-compatible client (desktop assistants, IDE agents), add this to the client's MCP
server config:

```json
{
  "mcpServers": {
    "pharma": {
      "command": "uvx",
      "args": ["pharma-mcp"],
      "env": { "OPENFDA_API_KEY": "optional-your-key" }
    }
  }
}
```

It is on [PyPI](https://pypi.org/project/pharma-mcp/) (`pip install pharma-mcp`) and in the
[MCP Registry](https://registry.modelcontextprotocol.io/) as `io.github.faizanreza-cs/pharma-mcp`.

### Try it before installing

Pharma MCP is listed on [Glama](https://glama.ai/mcp/servers/faizanreza-cs/Pharma-MCP), where you
can browse its tools, check its quality score and test it online in the
[MCP Inspector](https://glama.ai/mcp/inspector).

Or run it from source:

```bash
git clone https://github.com/faizanreza-cs/pharma-mcp && cd pharma-mcp
make setup
make run                    # stdio
make http                   # streamable HTTP at http://127.0.0.1:8000/mcp
make inspect                # MCP Inspector (needs Node)
```

No keys are needed. Two are optional: `OPENFDA_API_KEY` raises openFDA's limit from 1,000 to
120,000 requests a day (free at https://open.fda.gov/apis/authentication/), and `NCBI_API_KEY`
raises PubMed's from 3 to 10 requests a second.

## Built for real use

- **Polite to public APIs:** responses are cached for an hour, requests are spaced out, and
  429 and 5xx responses are retried with backoff, honouring `Retry-After`.
- **Doesn't fail on "no results":** openFDA answers 404 when nothing matches, and the server
  returns an empty list instead of an error.
- **Validated inputs:** NCT id format, trial status and phase enums, empty search terms. Bad
  input returns a clear error message to the model, not an exception.
- **Compact outputs:** long label sections are trimmed so they don't flood the context window.
- **Tests:** 33, all offline. Signal math (PRR, ROR, chi-squared, IC) is checked against
  hand-computed values, including zero-cell cases. Every tool is exercised end to end through a real MCP client
  against mocked HTTP. Retries, `Retry-After` parsing, caching and query escaping are covered.
  CI runs on Python 3.11 to 3.13, plus a Docker build and handshake check.

The test fixtures are hand-made samples in the documented response shapes, not real data
(see `tests/fixtures/README.md`).

## License

MIT. Not affiliated with the FDA or NIH. Data come from public APIs and are provided as-is.

<!-- mcp-name: io.github.faizanreza-cs/pharma-mcp -->
