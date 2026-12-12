# William & Mary in BigLaw

**Live site: [wmbiglaw.com](https://wmbiglaw.com/)**

A searchable directory of William & Mary graduates working at the largest U.S. law firms. It ranks firms by their number of W&M alumni and lets you search and filter the people by firm, practice area, location, seniority, and graduation year. Each listing links to the person's bio on the firm's website.

## What it covers

- **Firms:** the 200 largest U.S. law firms by revenue in the 2026 Am Law 200, plus 25 boutique firms selected using the Vault and Benchmark Litigation rankings. The roster is in [`config/firms.tsv`](config/firms.tsv).
- **People:** W&M alumni whose firm bio lists a William & Mary degree. That includes every degree (JD, BA, BS, BBA, MBA, LLM, and others) and every role the firm publishes, not only attorneys.
- **Source:** most data comes from the bios on each firm's website. Missing graduation years can be filled from a public search result or LinkedIn when the bio gives none; every such year is recorded with evidence. Blocked firms use Internet Archive snapshots and public search results for verification.

## How the data is collected and checked

- **Crawling.** A Python pipeline finds each firm's public bios through its sitemaps and people pages, reads the education section, and keeps people with a W&M degree. It follows each site's robots.txt rules and crawl delays.
- **Blocked-site fallback.** Some firms answer the identified crawler with 403 or 429 but serve the same public page to a browser. The crawler retries those pages with a browser-compatible HTTP transport, still under the same robots.txt rules and delays. This is why several firms that were previously hand-only now refresh automatically.
- **Saved-filter audit.** Once a month a real browser loads the saved school-filter links in [`config/sources.json`](config/sources.json), verifies each new person in the firm bio, and writes the W&M matches to [`config/filter-candidates.txt`](config/filter-candidates.txt). The next daily refresh rechecks each candidate before publishing it.
- **Hand-verified firms.** A few firms still block every automated route. Their alumni are checked by hand from the firm's own people search or bio and recorded in [`config/manual-alumni.json`](config/manual-alumni.json), with the evidence for each person. As of this update, only O’Melveny & Myers, Fenwick, and Brown Rudnick still block all automated rechecks; the other hand-verified firms are rechecked by the daily crawl.
- **Blocked sources.** For the firms listed in [`config/blocked-firms.json`](config/blocked-firms.json) the pipeline does not bypass robots.txt or anti-bot challenges. It reads public Internet Archive snapshots and, when a search API is configured, public search results for evidence. The quality report records the snapshot age and whether the archive still supports each W&M degree, so stale hand-maintained profiles are visible instead of silently trusted.
- **Missing years.** [`pipeline/search_years.py`](pipeline/search_years.py) finds graduation years the firm bio omits by querying an official search API, parsing only snippets that explicitly pair a degree and year with William & Mary, and recording the evidence in `data/search-years.jsonl`. It applies only consistent, high-confidence matches, and the API client throttles requests and retries rate limits.
- **Quality measurement.** [`pipeline/quality.py`](pipeline/quality.py) measures two different things: coverage against the firm's own saved school filters, and field-level accuracy on a seeded sample of published profiles. It also reports change-handling trends from the ledger and review queue. See [`docs/QUALITY.md`](docs/QUALITY.md).
- **Firm verification routes.** [`docs/FIRM_SOURCES.md`](docs/FIRM_SOURCES.md) explains how each firm's alumni are found and gives search links or browser steps where available.
- **Standardized fields.** Degrees use standard abbreviations, practice areas map to 36 shared categories, seniority is grouped into Partner, Counsel, Associate, and Support, and suburban offices are grouped with their metro area in the location filter.
- **A change ledger and an audit.** [`docs/CHANGE_LEDGER.md`](docs/CHANGE_LEDGER.md) records every addition, removal, move, promotion, and correction with the reason for it. [`docs/AUDIT.md`](docs/AUDIT.md) lists where the directory may be incomplete or wrong: firms with gaps, people not re-checked automatically, inferred details, manual overrides, and the standing assumptions. Both are rebuilt after every refresh.
- **Review before publishing.** Unclear degrees, possible duplicates, and bios that disappear go to a review list instead of publishing automatically. Every manual correction is recorded with its reason in [`data/decisions.json`](data/decisions.json).
- **Change resilience.** New bios are added; a removed bio is held and counted as missing rather than silently deleted; a moved bio updates its URL; promotions, title changes, and office moves update the record; a bare W&M school line with another law school's JD is not misattributed as a W&M JD; robots-disallowed pages are not fetched. [`tests/test_resilience.py`](tests/test_resilience.py) exercises these cases, and the quality report tracks the corresponding changes in production.

## Updates

A GitHub Actions workflow refreshes the directory every day at 09:23 UTC: it rechecks bios, picks up new hires, promotions, and office moves, and redeploys the site. Every crawl also updates [`data/refresh-status.json`](data/refresh-status.json), a small heartbeat that records the run date, profile and firm counts, review-item count, failures, and coverage. Committing that file each day keeps the repository active, so GitHub does not disable the schedule after 60 quiet days.

A second workflow runs on the first of each month to re-read the saved school filters in a real browser and refresh [`config/filter-candidates.txt`](config/filter-candidates.txt). The daily refresh picks up those candidates automatically.

A weekly workflow fills missing graduation years when a search API is configured; without a key it exits cleanly and does nothing. A monthly quality workflow runs the coverage and accuracy measurements, writes [`docs/QUALITY.md`](docs/QUALITY.md), and adds verified coverage gaps to [`config/quality-candidates.txt`](config/quality-candidates.txt) for the next daily refresh. The quality measurements run without search keys; only the blocked-firm search evidence is skipped.

Start with the [change ledger](docs/CHANGE_LEDGER.md) for the latest verified changes. For a browser check, bookmark [Daily checks](docs/FIRM_SOURCES.md#daily-checks). It pairs each saved firm school filter with the corresponding W&M in BigLaw roster. The [workflow run history](https://github.com/EliCLunt/wm-alum-law/actions/workflows/directory.yml) shows when the refresh last ran and provides the `directory-review` download for scheduled and manually triggered runs.

## Measuring quality

[`docs/QUALITY.md`](docs/QUALITY.md) separates two questions that are easy to confuse:

- **Coverage:** for firms with a usable saved school filter, how many of the people that filter returns are in the directory? Missing links are fetched and verified; links that cannot be verified are reported separately, and the report gives both the measured rate and a lower bound.
- **Accuracy:** a reproducible seeded sample of published profiles is re-read from the live bio (or the Internet Archive when direct access is blocked) and compared field by field. Rates include 95% confidence intervals; unavailable sources are counted separately rather than treated as errors.

The report also tracks new listings, removals, promotions, office moves, review-queue reasons, recheck freshness, and the number of defined change-resilience scenarios. It is a measurement, not a claim of universal completeness: firms with no usable filter or no accessible source are outside the coverage denominator.

Run it locally with `.venv/bin/python -m pipeline.quality --sample-size 100`. The monthly quality workflow runs the same command and publishes the updated report.

The 2026-12-12 baseline: **31** strict filters / **36** broad filters, with **257** strict / **330** broad filter-returned profiles matched, **0** verified missing profiles, and a coverage lower bound of **93.5%** strict / **91.2%** broad. The 100-profile accuracy sample had **95** readable sources, **96.8%** core-field agreement, and **74.3%** practice agreement when the current bio lists practices. Details and confidence intervals are in [`docs/QUALITY.md`](docs/QUALITY.md).

## Suggestions

Spot an error or a missing alum? Email [elunt@wm.edu](mailto:elunt@wm.edu).

## Project layout

| Path | Contents |
| --- | --- |
| `site/` | The static website (HTML, CSS, and JavaScript, with no build step) and its published data in `site/data/directory.json` |
| `pipeline/` | The Python crawler, parser, publisher, search/archive fallbacks, browser filter audit, and quality measurement |
| `config/` | Firm roster, per-firm source settings, hand-verified alumni, practice areas, location groups, and generated filter/quality candidates |
| `data/` | The full catalog of verified records, manual decisions, refresh heartbeat, and quality sample/report data |
| `docs/CHANGE_LEDGER.md` | Every change to the directory, with the reason (data in `data/ledger.jsonl`) |
| `docs/AUDIT.md` | Where the data may be incomplete or uncertain, and the assumptions behind it |
| `docs/QUALITY.md` | Measured coverage, accuracy sample, blocked-firm evidence, and change-handling trends |
| `docs/FIRM_SOURCES.md` | How each firm's alumni are collected and how to verify them |
| `docs/COVERAGE_PROGRESS.md` | Completeness work: filters checked, firms still to check, and the LinkedIn year queue |
| `data/linkedin-years.jsonl` | Every LinkedIn year lookup, found or not (`python -m pipeline.linkedin_years` applies them) |
| `data/search-years.jsonl` | Every search-assisted year lookup with its evidence (`python -m pipeline.search_years`) |
| `tests/` | Pipeline tests |

## Running it locally

Requires Python 3.13 or newer.

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m http.server 8767 --directory site   # then open http://localhost:8767/
.venv/bin/python -m unittest discover -s tests           # run the tests
```

The monthly browser filter and quality audits have extra dependencies; the daily crawler does not:
`pip install playwright && playwright install chromium`.

## Maintaining the data

```sh
.venv/bin/python -m pipeline.refresh                    # crawl and publish (what the daily workflow runs)
.venv/bin/python -m pipeline.refresh --firm latham --dry-run   # try one firm without publishing
.venv/bin/python -m pipeline.manual                     # turn hand-verified entries into decisions
.venv/bin/python -m pipeline.refresh --publish-only     # apply decisions with no network requests
.venv/bin/python -m pipeline.sources_report             # regenerate docs/FIRM_SOURCES.md
.venv/bin/python -m pipeline.reports                    # regenerate docs/CHANGE_LEDGER.md and docs/AUDIT.md
.venv/bin/python -m pipeline.browser_filters             # optional: re-read saved school filters in a browser (needs Playwright)
.venv/bin/python -m pipeline.search_years --limit 500 --apply   # fill missing years from an official search API
.venv/bin/python -m pipeline.quality --sample-size 100          # write docs/QUALITY.md and data/quality.json
```

To fix a record, append an entry with a unique `id` and a `reason` to `data/decisions.json`, then publish:

| Action | Effect |
| --- | --- |
| `approve` | Add a verified person (name, firm, title, seniority, offices, practices, and degrees with evidence). |
| `correct` | Override one or more fields on an existing person; the override stays until unlocked. |
| `unlock` | Return a person to automatic updates from their bio. |
| `hide` | Remove a person and keep that bio URL from being re-added. |

```json
{
  "id": "fix-office-example",
  "action": "correct",
  "bio": "https://www.example.com/people/jane-doe",
  "reason": "The firm bio lists New York as her office.",
  "fields": { "offices": ["New York"] }
}
```

Optional repository secrets add extra features. Any one of `BRAVE_SEARCH_API_KEY`, `SERPAPI_API_KEY`, or `GOOGLE_CSE_API_KEY` + `GOOGLE_CSE_ID` enables official web search for bios a firm's site doesn't link and for missing graduation years; the weekly year workflow and the monthly filter audit use it. `DEEPSEEK_API_KEY` or `ANTHROPIC_API_KEY` enables AI-assisted matching of firm practice labels to the 36 categories. Everything else works without them; search-dependent jobs exit cleanly when no provider is configured.

## Analytics

Google Analytics 4 is wired in through `site/analytics.js`; it stays off until the property's Measurement ID (`G-…`) is pasted into that file, and visits from `localhost` are never sent. Besides page views, the site sends these events: `select_firm` (a firm clicked in the rankings), `filter_directory` and `sort_directory` (filter or sort changes), `search_directory` (a search was made; the text typed is never sent), and `view_bio` (a firm bio opened). The About page tells visitors that the site uses Google Analytics.

## Domain

The site is served by GitHub Pages at **wmbiglaw.com** (set under the repository's **Settings → Pages**). The domain is registered with Cloudflare, which also runs its DNS. GitHub issues the HTTPS certificate itself, so the Cloudflare DNS records for the domain must be **DNS only** (grey cloud), not proxied. Page headers (`site/index.html`, `site/about/index.html`, `site/about.html`), `site/sitemap.xml`, and `site/robots.txt` use the full address; update them if the domain ever changes.

## Credits

An independent alumni project, not affiliated with William & Mary. The header photo of William & Mary Law School is by [Passpeas](https://commons.wikimedia.org/wiki/File:William_%26_Mary_Law_School.jpg), edited with Adobe Firefly and cropped, used under [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/). The Instrument Serif and Public Sans fonts are included under their SIL Open Font Licenses in `site/assets/`.
