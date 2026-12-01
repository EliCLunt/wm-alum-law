# William & Mary in BigLaw

**Live site: [wmbiglaw.com](https://wmbiglaw.com/)**

A searchable directory of William & Mary graduates working at the largest U.S. law firms. It ranks firms by their number of W&M alumni and lets you search and filter the people by firm, practice area, location, seniority, and graduation year. Each listing links to the person's bio on the firm's website.

## What it covers

- **Firms:** the 200 largest U.S. law firms by revenue in the 2026 Am Law 200, plus 25 boutique firms selected using the Vault and Benchmark Litigation rankings. The roster is in [`config/firms.tsv`](config/firms.tsv).
- **People:** anyone whose firm bio lists a William & Mary degree. That includes every degree (JD, BA, BS, BBA, MBA, LLM, and others) and every role the firm publishes, not only attorneys.
- **Source:** all data comes from the bios on each firm's website.

## How the data is collected and checked

- **Crawling.** A Python pipeline finds each firm's public bios through its sitemaps and people pages, reads the education section, and keeps people with a W&M degree. It follows each site's robots.txt rules and crawl delays.
- **Hand-verified firms.** Some firms block automated requests. Their alumni are checked by hand from the firm's own people search or bio and recorded in [`config/manual-alumni.json`](config/manual-alumni.json), with the evidence for each person.
- **Firm verification routes.** [`docs/FIRM_SOURCES.md`](docs/FIRM_SOURCES.md) explains how each firm's alumni are found and gives search links or browser steps where available.
- **Standardized fields.** Degrees use standard abbreviations, practice areas map to 36 shared categories, seniority is grouped into Partner, Counsel, Associate, and Support, and suburban offices are grouped with their metro area in the location filter.
- **A change ledger and an audit.** [`docs/CHANGE_LEDGER.md`](docs/CHANGE_LEDGER.md) records every addition, removal, move, promotion, and correction with the reason for it. [`docs/AUDIT.md`](docs/AUDIT.md) lists where the directory may be incomplete or wrong: firms with gaps, people not re-checked automatically, inferred details, manual overrides, and the standing assumptions. Both are rebuilt after every refresh.
- **Review before publishing.** Unclear degrees, possible duplicates, and bios that disappear go to a review list instead of publishing automatically. Every manual correction is recorded with its reason in [`data/decisions.json`](data/decisions.json).

## Updates

A GitHub Actions workflow refreshes the directory every day at 09:23 UTC: it rechecks bios, picks up new hires, promotions, and office moves, and redeploys the site.

Start with the [change ledger](docs/CHANGE_LEDGER.md) for the latest verified changes. For a browser check, bookmark [Daily checks](docs/FIRM_SOURCES.md#daily-checks). It pairs each saved firm school filter with the corresponding W&M in BigLaw roster. The [workflow run history](https://github.com/EliCLunt/wm-alum-law/actions/workflows/directory.yml) shows when the refresh last ran and provides the `directory-review` download for scheduled and manually triggered runs.

## Suggestions

Spot an error or a missing alum? Email [elunt@wm.edu](mailto:elunt@wm.edu).

## Project layout

| Path | Contents |
| --- | --- |
| `site/` | The static website (HTML, CSS, and JavaScript, with no build step) and its published data in `site/data/directory.json` |
| `pipeline/` | The Python crawler, parser, and publisher |
| `config/` | Firm roster, per-firm source settings, hand-verified alumni, practice areas, and location groups |
| `data/` | The full catalog of verified records and the log of manual decisions |
| `docs/CHANGE_LEDGER.md` | Every change to the directory, with the reason (data in `data/ledger.jsonl`) |
| `docs/AUDIT.md` | Where the data may be incomplete or uncertain, and the assumptions behind it |
| `docs/FIRM_SOURCES.md` | How each firm's alumni are collected and how to verify them |
| `docs/COVERAGE_PROGRESS.md` | Completeness work: filters checked, firms still to check, and the LinkedIn year queue |
| `data/linkedin-years.jsonl` | Every LinkedIn year lookup, found or not (`python -m pipeline.linkedin_years` applies them) |
| `tests/` | Pipeline tests |

## Running it locally

Requires Python 3.13 or newer.

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m http.server 8767 --directory site   # then open http://localhost:8767/
.venv/bin/python -m unittest discover -s tests           # run the tests
```

## Maintaining the data

```sh
.venv/bin/python -m pipeline.refresh                    # crawl and publish (what the daily workflow runs)
.venv/bin/python -m pipeline.refresh --firm latham --dry-run   # try one firm without publishing
.venv/bin/python -m pipeline.manual                     # turn hand-verified entries into decisions
.venv/bin/python -m pipeline.refresh --publish-only     # apply decisions with no network requests
.venv/bin/python -m pipeline.sources_report             # regenerate docs/FIRM_SOURCES.md
.venv/bin/python -m pipeline.reports                    # regenerate docs/CHANGE_LEDGER.md and docs/AUDIT.md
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

Optional repository secrets add extra features: `BRAVE_SEARCH_API_KEY` adds web search for bios a firm's site doesn't link, and `DEEPSEEK_API_KEY` or `ANTHROPIC_API_KEY` enables AI-assisted matching of firm practice labels to the 36 categories. Everything else works without them.

## Analytics

Google Analytics 4 is wired in through `site/analytics.js`; it stays off until the property's Measurement ID (`G-…`) is pasted into that file, and visits from `localhost` are never sent. Besides page views, the site sends these events: `select_firm` (a firm clicked in the rankings), `filter_directory` and `sort_directory` (filter or sort changes), `search_directory` (a search was made; the text typed is never sent), and `view_bio` (a firm bio opened). The About page tells visitors that the site uses Google Analytics.

## Domain

The site is served by GitHub Pages at **wmbiglaw.com** (set under the repository's **Settings → Pages**). The domain is registered with Cloudflare, which also runs its DNS. GitHub issues the HTTPS certificate itself, so the Cloudflare DNS records for the domain must be **DNS only** (grey cloud), not proxied. Page headers (`site/index.html`, `site/about/index.html`, `site/about.html`), `site/sitemap.xml`, and `site/robots.txt` use the full address; update them if the domain ever changes.

## Credits

An independent alumni project, not affiliated with William & Mary. The header photo of William & Mary Law School is by [Passpeas](https://commons.wikimedia.org/wiki/File:William_%26_Mary_Law_School.jpg), edited with Adobe Firefly and cropped, used under [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/). The Instrument Serif and Public Sans fonts are included under their SIL Open Font Licenses in `site/assets/`.
