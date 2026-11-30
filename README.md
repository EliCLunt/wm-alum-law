# William & Mary BigLaw Directory

A searchable directory of William & Mary graduates at Am Law firms and selected boutiques. The firm ranking uses published profile counts. Expand it to view the full tracked roster. The static site lives in `site/`. The Python pipeline discovers public bios, verifies degree evidence, normalizes practice areas and office names, and republishes the verified data.

## Run locally

Python 3.13 or newer is supported. The website has no JavaScript dependencies or build step.

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m http.server 8767 --directory site
```

Open [the local directory](http://localhost:8767/).

```sh
.venv/bin/python -m unittest discover -s tests
node --check site/directory.js
```

## Host on GitHub Pages

1. Push the project to your GitHub repository with `main` as its default branch. Enable Issues if you want to receive corrections through the included issue form.
2. In **Settings → Pages → Build and deployment**, choose **GitHub Actions**. Run **Refresh and publish the directory** from the **Actions** tab for the first refresh and deployment. [GitHub Pages workflow documentation](https://docs.github.com/en/pages/getting-started-with-github-pages/using-custom-workflows-with-github-pages)
3. The workflow runs daily at 09:23 UTC, saves verified data to `main`, and deploys `site/` from that run. The repository must allow the workflow token to push generated data to `main`. If branch rules block the bot, give the automation an appropriate route to write generated data before relying on unattended refreshes. GitHub can disable scheduled workflows in public repositories after 60 days without repository activity. [GitHub Actions schedule documentation](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule)

The correction link derives the repository from the GitHub Pages URL. The workflow embeds the repository name in the directory data for custom domains.

## Refresh and coverage

The 2026 roster in `config/firms.tsv` contains ranks 1–200 and 25 selected boutiques. The Am Law rank column comes from the complete public 2026 9Sail table, cross-checked against ALM's published Top 100 chart. The boutiques are an editorial selection informed by Vault and Benchmark Litigation, with additional IP, tax, benefits, and government contracts firms. Existing firm bios establish individual listings. [2026 Am Law 200 data table](https://9sail.com/resources/press-publication/2026-digital-visibility-index-release/) · [ALM 2026 Am Law 100 chart](https://assets.alm.com/91/74/b00003054f078e59d89205239a82/nylj041626a.pdf) · [Vault boutique rankings](https://legacy.vault.com/best-companies-to-work-for/law/best-law-firms-in-each-practice-area/litigation-specialty) · [Benchmark Litigation](https://benchmarklitigation.com/countries/united-states/us)

The crawler uses public sitemaps, linked people pages, and profile URLs in public page data. It checks robots rules, respects crawl delays, and stops an origin's batch on rate limiting. The default daily run inspects up to 60 bios per firm, so large rosters fill over multiple runs. Known alumni, manually supplied source URLs, and newly discovered URLs get priority. Previously checked members of the broader roster rotate through the queue. Coverage statuses distinguish reachable directories from sources that need discovery or parsing work.

```sh
.venv/bin/python -m pipeline.refresh
.venv/bin/python -m pipeline.refresh --firm hunton --discover --force --per-firm 100
.venv/bin/python -m pipeline.refresh --firm latham --dry-run
# Full sweep of every discovered bio (hours; per-firm time budget in seconds)
.venv/bin/python -m pipeline.refresh --dry-run --per-firm 100000 --budget 36000 --workers 120
# After a parser change, re-read only the bios whose result could change
.venv/bin/python -m pipeline.refresh --known-only --recheck other_affiliation,unclear_degree,unclear_title,no_profile,verified
```

- `config/firms.tsv` defines the annual roster and the usual people-directory path. Use `config/sources.json` to specify a firm's additional public sitemap or directory paths, permitted host aliases, profile URL patterns, and template selectors. Other source options:
  - `url` and `hosts` follow a firm to a new domain (for example a merger) while keeping its firm ID.
  - `profile_paths` lists bio URL prefixes; the longest matching prefix wins.
  - `root_profiles` accepts short, name-like root slugs (`/jane-doe`) on sites that publish bios beside articles.
  - `people_sitemaps` lists sitemaps that contain only bios; every URL in them is a bio candidate.
  - `school_search` queries the firm's own people search for each W&M school name and prioritizes the bios it returns.
  - `api` reads bios from a firm's JSON API (currently Great Jakes sites) and renders them for the usual extractor.
  - `delay` slows requests for a firm that rate-limits the crawler.
- `docs/FIRM_SOURCES.md` lists, for every firm, how its alumni are collected, the crawl numbers, and the exact links or steps to check the count on the firm's own site. Regenerate it with `python -m pipeline.sources_report` after each refresh. The verification routes come from the `check` entries in `config/sources.json`.
- To update firms checked by hand: open each link under the firm in `docs/FIRM_SOURCES.md`, compare the names with `config/manual-alumni.json`, add or remove entries, then run `python -m pipeline.manual` and `python -m pipeline.refresh --publish-only`. An entry may set `seniority` when a firm's title is unusual (Sterne Kessler's "Director" is a partner).
- `config/manual-alumni.json` records alumni verified by hand at firms whose sites block automated requests or forbid crawling in robots.txt. Each entry cites the public bio text or the firm's school filter. `python -m pipeline.manual` converts the entries to approve decisions in `data/decisions.json`.
- `config/seed-bios.txt` accepts leads from human research and correction reports. A URL enters through the usual source verification before publication.
- `.wm-cache/` keeps crawl queues, request validators, the most recent observations, and bounded enrichment state. GitHub Actions restores this cache before refreshes. Losing the cache restarts discovery and preserves published records in `data/catalog.json`.
- `config/practices.json` defines 36 standardized practice areas. The four seniority values are Partner, Counsel, Associate, and Support. International office markets are in scope.

### Optional API access

The crawler and rules-based normalization work without credentials. Add any desired secrets under **Settings → Secrets and variables → Actions**.

| Setting | Purpose |
| --- | --- |
| `BRAVE_SEARCH_API_KEY` | Adds weekly public web search for firm bios, especially useful when a firm exposes only part of its roster. Search results are leads and must pass the same live firm-bio verification. |
| `ANTHROPIC_API_KEY` | Enables Claude practice-label normalization. The default model is `claude-haiku-5-5`. |
| `DEEPSEEK_API_KEY` | Enables DeepSeek practice-label normalization. The default model is `deepseek-flash`. |

Repository variables `LLM_PROVIDER` and `LLM_MODEL` select the provider and model. `LLM_MAX_CALLS` sets a per-run cap and defaults to 60. Claude Pro and Claude API billing are separate. DeepSeek uses an API key from its platform. The model receives firm practice labels and allowed categories. Degree eligibility, identity, source URLs, roles, and offices are determined from source evidence and editorial decisions. [Claude API access](https://support.claude.com/en/articles/8114521-how-can-i-access-the-claude-api) · [DeepSeek API setup](https://api-docs.deepseek.com/) · [Brave Search API setup](https://api-dashboard.search.brave.com/app/documentation/web-search/get-started)

## Review and corrections

Listings require a conferred W&M degree. Any published firm professional can qualify. A bio that is inaccessible, has unclear education, or appears to name an existing alum at a second firm can produce a review item. The refresh workflow uploads these items, source links, and field-level changes as the `directory-review` Actions artifact. Locally they are in `data/latest-review.json`, or in `.wm-cache/review.json` after a dry run.

A new qualifying bio publishes automatically when its identity is unambiguous. Clear changes on an existing bio, such as promotions and office moves, also publish automatically. When a second firm's bio appears, the pipeline can preserve the person's existing record ID and transfer it after an exact normalized name and degree-year match plus confirmed unavailability of the old profile. Confirmed unavailability means HTTP 410, two separate dates with HTTP 404, or a clear inactive title. A missing profile without confirming evidence about a move stays in review. Because the directory records when it observes changes, a new listing can be a newly found profile or a new hire. Use **Recently changed** to sort by the date of the latest recorded change.

To resolve a public issue or a review item, check the source and append a unique decision to `data/decisions.json`. The table shows the supported actions.

| Action | Fields and effect |
| --- | --- |
| `approve` | Add a verified record with `name`, `firm` (configured firm ID), `title`, `seniority`, `offices`, `practices`, and `degrees` in `fields`. Each degree needs `degree`, `year` (or null), and a short `evidence` excerpt. An optional `replace` URL records a verified move using the previous person's ID. |
| `correct` | Set one or more verified profile fields in `fields` on an existing record. Corrected fields stay pinned on the same source until unlocked. |
| `unlock` | Return the existing profile to automatic field updates. |
| `hide` | Remove an inactive or erroneous record and suppress rediscovery of that URL until an explicit new approval. |

Here is an example of an office correction.

```json
{
  "id": "issue-12",
  "action": "correct",
  "bio": "https://www.lw.com/en/people/example-person",
  "reason": "Issue #12 and the firm bio confirm the current office.",
  "fields": { "offices": ["New York"] }
}
```

The default-branch push runs the editorial publisher and deploys the corrected directory. Preview the same command locally with `.venv/bin/python -m pipeline.refresh --publish-only`. For an annual roster revision, keep firm IDs stable where possible, update the ranks and sources, and clear or replace affected listings before removing firms from scope.

## Credits

The directory is an independent alumni project. The page displays a cropped view of the William & Mary Law School photo by Passpeas, served as a resized WebP under CC BY-SA 4.0. The locally hosted Instrument Serif and Public Sans fonts are distributed with their SIL Open Font Licenses in `site/assets/`. [William & Mary Law School photo](https://commons.wikimedia.org/wiki/File:William_%26_Mary_Law_School.jpg) · [Photo license](https://creativecommons.org/licenses/by-sa/4.0/)
