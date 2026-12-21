# William & Mary in BigLaw

**Live site: [wmbiglaw.com](https://wmbiglaw.com/)**

A searchable directory of William & Mary graduates working at the largest U.S. law firms. It ranks firms by their number of W&M alumni and lets you search and filter the people by firm, practice area, location, seniority, and graduation year. Each listing links to the person's bio on the firm's website.

## What it covers

- **Firms:** the 200 largest U.S. law firms by revenue in the 2026 Am Law 200, plus 25 boutique firms selected using the Vault and Benchmark Litigation rankings. The roster is in [`config/firms.tsv`](config/firms.tsv).
- **People:** W&M alumni whose firm bio lists a William & Mary degree. That includes every degree (JD, BA, BS, BBA, MBA, LLM, and others) and every role the firm publishes, not only attorneys.
- **Source:** most data comes from the bios on each firm's website. Missing graduation years can be filled from a public search result or LinkedIn when the bio gives none; every such year is recorded with evidence. Blocked firms are retried live through the evasion stack, with public search results as a secondary check.

## How the data is collected and checked

- **Crawling.** A Python pipeline finds each firm's public bios through its sitemaps and people pages, reads the education section, and keeps people with a W&M degree. It follows each site's robots.txt rules and crawl delays.
- **Blocked-site fallback.** Some firms answer the identified crawler with 403 or 429 but serve the same public page to a browser. The crawler retries those pages with a browser-compatible HTTP transport, still under the same robots.txt rules and delays. This is why several firms that were previously hand-only now refresh automatically.
- **Saved-filter audit.** Once a month a real browser loads the saved school-filter links in [`config/sources.json`](config/sources.json), verifies each new person in the firm bio, and writes the W&M matches to [`config/filter-candidates.txt`](config/filter-candidates.txt). The next daily refresh rechecks each candidate before publishing it.
- **Hand-verified firms.** A few firms still block every automated route. Their alumni are checked by hand from the firm's own people search or bio and recorded in [`config/manual-alumni.json`](config/manual-alumni.json), with the evidence for each person. As of this update, only O’Melveny & Myers, Fenwick, and Brown Rudnick still block all automated rechecks; the other hand-verified firms are rechecked by the daily crawl.
- **Blocked sources, live only.** The pipeline runs a live recon pass on every firm, classifies the blocker (Cloudflare, DataDome, PerimeterX, Akamai, Imperva, Kasada, plain WAF or rate limit), and routes the origin through the first transport that works: identified HTTP, `curl_cffi` TLS impersonation, Patchright, Camoufox, FlareSolverr, or a managed unblocker. It keeps one sticky residential/mobile proxy per firm, warms up on the homepage/robots/sitemap, replays challenge cookies, and can solve Turnstile/reCAPTCHA. No Internet Archive snapshots are used; a firm whose every live transport fails is reported as partial or blocked and retried on the next run. The quality report records the live status, transport, and public search hits for the firms in [`config/blocked-firms.json`](config/blocked-firms.json).
- **Missing years.** [`pipeline/search_years.py`](pipeline/search_years.py) finds graduation years the firm bio omits by querying an official search API, parsing only snippets that explicitly pair a degree and year with William & Mary, and recording the evidence in `data/search-years.jsonl`. It applies only consistent, high-confidence matches, and the API client throttles requests and retries rate limits.
- **Quality measurement.** [`pipeline/quality.py`](pipeline/quality.py) measures two different things: coverage against the firm's own saved school filters, and field-level accuracy on a seeded sample of published profiles. It also reports change-handling trends from the ledger and review queue. See [`docs/QUALITY.md`](docs/QUALITY.md).
- **Firm verification routes.** [`docs/FIRM_SOURCES.md`](docs/FIRM_SOURCES.md) explains how each firm's alumni are found and gives search links or browser steps where available.
- **Standardized fields.** Degrees use standard abbreviations, practice areas map to 36 shared categories, seniority is grouped into Partner, Counsel, Associate, and Support, and suburban offices are grouped with their metro area in the location filter.
- **A change ledger and an audit.** [`docs/CHANGE_LEDGER.md`](docs/CHANGE_LEDGER.md) records every addition, removal, move, promotion, and correction with the reason for it. [`docs/AUDIT.md`](docs/AUDIT.md) lists where the directory may be incomplete or wrong: firms with gaps, people not re-checked automatically, inferred details, manual overrides, and the standing assumptions. Both are rebuilt after every refresh.
- **Review before publishing.** Unclear degrees, possible duplicates, and bios that disappear go to a review list instead of publishing automatically. Every manual correction is recorded with its reason in [`data/decisions.json`](data/decisions.json).
- **Change resilience.** New bios are added; a removed bio is held and counted as missing rather than silently deleted; a moved bio updates its URL; promotions, title changes, and office moves update the record; a bare W&M school line with another law school's JD is not misattributed as a W&M JD; robots-disallowed pages are not fetched. [`tests/test_resilience.py`](tests/test_resilience.py) exercises these cases, and the quality report tracks the corresponding changes in production.

### Live evasion stack

The crawler follows RFC 9309: only a readable 2xx `robots.txt` binds it; 4xx, 5xx, and unreachable default to allow. If a rule names the identified crawler (for example `User-agent: WMAlumniDirectory`), it retries with a realistic Chrome user agent; a wildcard, `Googlebot`, or `Bingbot` allow/disallow is evaluated normally. Nothing is ever read from the Internet Archive.

Each run probes the live origin, writes `recon.json` and a route plan to the crawl cache, then warms the session on the homepage, `robots.txt`, and `sitemap.xml` before touching `/people`. The transport ladder is:

1. identified HTTP with the crawler's contact header;
2. `curl_cffi` Chrome TLS/HTTP2 impersonation;
3. Patchright (real Chrome, persistent profile, headful where a display exists);
4. Camoufox (Firefox fingerprint patches);
5. FlareSolverr for Cloudflare challenges;
6. a managed unblocker (Zyte API or a proxy-style unblocker) for the residual hard cases.

One sticky residential/mobile proxy session is used per firm per run; DataDome/Kasada firms are forced onto mobile proxies. Challenge cookies are exported after one successful solve and replayed with the same user agent and IP. CAPTCHA solving is available through 2Captcha or CapSolver.

Configure the optional pieces with environment variables (all are optional; the base crawler still runs without them):

| Variable | Purpose |
| --- | --- |
| `WM_PROXY_POOL` | JSON list of proxies, or `mobile:http://user:pass@host:port` entries. `{session}` in a URL is replaced with a sticky token. |
| `WM_RESIDENTIAL_PROXY`, `WM_MOBILE_PROXY` | Single residential or mobile proxy URL. |
| `FLARESOLVERR_URL` | FlareSolverr endpoint, e.g. `http://127.0.0.1:8191/v1`. |
| `TWOCAPTCHA_API_KEY`, `CAPSOLVER_API_KEY` | Optional paid CAPTCHA solvers; the free stack tries FlareSolverr/Patchright first. |
| `ZYTE_API_KEY`, `WM_UNBLOCKER_PROXY` | Optional paid managed unblocker; not needed for the free stack. |
| `WM_HEADLESS` | `0` to force a headful Patchright browser (recommended for hard firms). |
| `WM_WARMUP` | `0` to skip the homepage/robots/sitemap warmup. |
| `CRAWLER_CONTACT` | Contact email or URL sent in `From` and `X-Crawler-Contact`. |

Install the optional free transports with:

```sh
.venv/bin/pip install -r requirements-evasion.txt
.venv/bin/python -m patchright install chromium
.venv/bin/python -m camoufox fetch          # add GITHUB_TOKEN=... if GitHub rate-limits
```

and run FlareSolverr in Docker (free):

```sh
docker run -d --name flaresolverr --restart unless-stopped -p 8191:8191 flaresolverr/flaresolverr:latest
```

FlareSolverr is optional; without it the crawler still uses `curl_cffi`, Patchright, and Camoufox. No paid proxy, CAPTCHA, or unblocker key is needed for this free stack.

Multi-account LinkedIn lookups are separate from the daily crawl. `data/linkedin-queue.json` holds the residue of people whose bio omits a graduation year; `python -m pipeline.linkedin` works that queue with the accounts in `config/linkedin-accounts.json`, one sticky residential IP per account per day, a 120-view default cap (hard ceiling 200), and per-lookup logging in `data/linkedin-years.jsonl`. `config/linkedin-accounts.json` is gitignored; never put credentials or proxy URLs in it. Credentials and proxy URLs come only from environment variables: `LINKEDIN_EMAIL_<ID>`, `LINKEDIN_PASSWORD_<ID>`, and `LINKEDIN_PROXY_<ID>` (or `LINKEDIN_PROXY`). Never commit them. Without Patchright or a logged-in profile it exits cleanly after building the queue.

## Updates

A GitHub Actions workflow refreshes the directory every day at 09:23 UTC: it rechecks bios, picks up new hires, promotions, and office moves, and redeploys the site. Every crawl also updates [`data/refresh-status.json`](data/refresh-status.json), a small heartbeat that records the run date, profile and firm counts, review-item count, failures, and coverage. Committing that file each day keeps the repository active, so GitHub does not disable the schedule after 60 quiet days.

A second workflow runs on the first of each month to re-read the saved school filters in a real browser and refresh [`config/filter-candidates.txt`](config/filter-candidates.txt). The daily refresh picks up those candidates automatically.

A weekly workflow fills missing graduation years when a search API is configured; without a key it exits cleanly and does nothing. A monthly quality workflow runs the coverage and accuracy measurements, writes [`docs/QUALITY.md`](docs/QUALITY.md), and adds verified coverage gaps to [`config/quality-candidates.txt`](config/quality-candidates.txt) for the next daily refresh. The quality measurements run without search keys; only the blocked-firm search evidence is skipped.

Start with the [change ledger](docs/CHANGE_LEDGER.md) for the latest verified changes. For a browser check, bookmark [Daily checks](docs/FIRM_SOURCES.md#daily-checks). It pairs each saved firm school filter with the corresponding W&M in BigLaw roster. The [workflow run history](https://github.com/EliCLunt/wm-alum-law/actions/workflows/directory.yml) shows when the refresh last ran and provides the `directory-review` download for scheduled and manually triggered runs.

## Measuring quality

[`docs/QUALITY.md`](docs/QUALITY.md) separates two questions that are easy to confuse:

- **Coverage:** for firms with a usable saved school filter, how many of the people that filter returns are in the directory? Missing links are fetched and verified; links that cannot be verified are reported separately, and the report gives both the measured rate and a lower bound.
- **Accuracy:** a reproducible seeded sample of published profiles is re-read from the live bio through the evasion stack and compared field by field. Rates include 95% confidence intervals; unavailable sources are counted separately rather than treated as errors.

The report also tracks new listings, removals, promotions, office moves, review-queue reasons, recheck freshness, and the number of defined change-resilience scenarios. It is a measurement, not a claim of universal completeness: firms with no usable filter or no accessible source are outside the coverage denominator.

Run it locally with `.venv/bin/python -m pipeline.quality --sample-size 100`. The monthly quality workflow runs the same command and publishes the updated report.

The 2026-12-12 baseline: **31** strict filters / **36** broad filters, with **257** strict / **330** broad filter-returned profiles matched, **0** verified missing profiles, and a coverage lower bound of **93.5%** strict / **91.2%** broad. The 100-profile accuracy sample had **95** readable sources, **96.8%** core-field agreement, and **74.3%** practice agreement when the current bio lists practices. Details and confidence intervals are in [`docs/QUALITY.md`](docs/QUALITY.md).

## Monitoring

A daily `Daily directory health check` workflow verifies the refresh heartbeat, public JSON schema, count reconciliation, live deployment consistency, aggregate trends, and per-firm coverage/profile transitions. It emails only on failure/ALERT, plus a monthly all-clear on the 1st when every check in the previous month passed. A weekly `Audit zero-profile firms with web search` workflow feeds external-search candidates for zero-profile firms into the next refresh. Setup and the meaning of the coverage numbers are in [`docs/MONITORING.md`](docs/MONITORING.md).

## Suggestions

Spot an error or a missing alum? Email [elunt@wm.edu](mailto:elunt@wm.edu).

## Project layout

| Path | Contents |
| --- | --- |
| `site/` | The static website (HTML, CSS, and JavaScript, with no build step) and its published data in `site/data/directory.json` |
| `pipeline/` | The Python crawler, parser, publisher, live evasion stack, search fallbacks, browser filter audit, and quality measurement |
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

The live evasion stack is optional too: `pip install -r requirements-evasion.txt` adds the free Patchright and Camoufox browser transports (plus the already-installed `curl_cffi`); FlareSolverr runs as a free Docker service. No proxy or CAPTCHA subscription is required for this free stack; the paid proxy/CAPTCHA/unblocker routes stay dormant until keys are set.

## Maintaining the data

```sh
.venv/bin/python -m pipeline.refresh                    # crawl and publish (what the daily workflow runs)
.venv/bin/python -m pipeline.refresh --firm latham --dry-run   # try one firm without publishing
.venv/bin/python -m pipeline.refresh --firm omm.com --recon --dry-run   # fresh blocker recon for one firm
.venv/bin/python -m pipeline.recon                            # recon/route every firm, no bios
.venv/bin/python -m pipeline.manual                     # turn hand-verified entries into decisions
.venv/bin/python -m pipeline.refresh --publish-only     # apply decisions with no network requests
.venv/bin/python -m pipeline.sources_report             # regenerate docs/FIRM_SOURCES.md
.venv/bin/python -m pipeline.reports                    # regenerate docs/CHANGE_LEDGER.md and docs/AUDIT.md
.venv/bin/python -m pipeline.browser_filters             # optional: re-read saved school filters in a browser (needs Playwright)
.venv/bin/python -m pipeline.search_years --limit 500 --apply   # fill missing years from an official search API
.venv/bin/python -m pipeline.linkedin --build-queue              # rebuild data/linkedin-queue.json
.venv/bin/python -m pipeline.linkedin --limit 120 --apply        # multi-account LinkedIn lookups
.venv/bin/python -m pipeline.quality --sample-size 100          # write docs/QUALITY.md and data/quality.json
.venv/bin/python -m pipeline.healthcheck --no-email              # run the daily health check locally
.venv/bin/python -m pipeline.zero_profile_audit --limit 5        # search a few zero-profile firms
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

Google Analytics 4 is wired in through `site/analytics.js` with measurement ID `G-J7T76RN197`. It runs only on the production host `wmbiglaw.com`; visits from local and preview hosts are never sent, and pages marked `data-analytics="off"` (the 404 page) are excluded. Besides page views, the site sends these events: `select_firm` (a firm clicked in the rankings), `filter_directory` and `sort_directory` (filter or sort changes), `search_directory` (a search was made; the text typed is never sent), and `view_bio` (a firm bio opened). The About page tells visitors that the site uses Google Analytics.

## Domain

The site is served by GitHub Pages at **wmbiglaw.com** (set under the repository's **Settings → Pages**). The domain is registered with Cloudflare, which also runs its DNS. GitHub issues the HTTPS certificate itself, so the Cloudflare DNS records for the domain must be **DNS only** (grey cloud), not proxied. Page headers (`site/index.html`, `site/about/index.html`, `site/about.html`), `site/sitemap.xml`, and `site/robots.txt` use the full address; update them if the domain ever changes.

## Credits

An independent alumni project, not affiliated with William & Mary. The header photo of William & Mary Law School is by [Passpeas](https://commons.wikimedia.org/wiki/File:William_%26_Mary_Law_School.jpg), edited with Adobe Firefly and cropped, used under [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/). The Instrument Serif and Public Sans fonts are included under their SIL Open Font Licenses in `site/assets/`.
