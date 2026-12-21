# Monitoring the directory

The daily `Daily directory health check` workflow runs `python -m pipeline.healthcheck` after the refresh workflow. It checks whether the pipeline and deployment are healthy, **emails only on a failure/ALERT**, and sends a **monthly all-clear on the 1st** when every health-check run in the previous month succeeded (at least 25 runs). It does not email on healthy ordinary days.

## Email setup

Add these repository secrets under **Settings → Secrets and variables → Actions**:

| Secret | Required | Example / notes |
| --- | --- | --- |
| `SMTP_HOST` | Yes | `smtp.gmail.com`, `smtp.resend.com`, etc. |
| `SMTP_PORT` | Yes | `587` (STARTTLS) or `465` (SSL) |
| `SMTP_USERNAME` | Usually | SMTP login; for Resend use `resend` |
| `SMTP_PASSWORD` | Yes | SMTP password or API key; use an app password for Gmail |
| `ALERT_TO` | Yes | Your email address; comma-separate multiple recipients |
| `ALERT_FROM` | Optional | Defaults to `SMTP_USERNAME`; must be an allowed sender for your provider |

Test with **Actions → Daily directory health check → Run workflow** and tick **Send a test OK email** (`test_email`). A failing run sends `[wmbiglaw] Health ALERT — …`, prints details in the log, and exits non-zero so GitHub can also notify you. A normal healthy run prints the report in the Actions log and sends no email. On the 1st, if the previous month had at least 25 runs and all succeeded, it sends `[wmbiglaw] Monthly health OK — …`.

If SMTP secrets are not set, alerts still fail the workflow/log and print `Email skipped`; the monthly digest is skipped. Missing monthly email on the 1st is itself a signal that either the month had a problem or the workflow/email setup stopped.

## What the daily check verifies

- `data/refresh-status.json` is readable and `refreshed` is no more than 36 hours old.
- No firm failures are recorded in the heartbeat.
- The public JSON has the expected top-level and profile fields and contains none of the metadata fields (`fetched_at`, `source_url`, `http_status`, `final_url`, `via`, `proxy_asn`, `repository`).
- Heartbeat counts, firm profile sums, and actual person counts reconcile.
- Profile count is at least 1,500 and at least 180 firms have profiles.
- Compared with the previous refresh: profiles do not drop more than 2%, firms with profiles do not fall by more than 3, review items do not spike, Discovery-active firms do not drop sharply, and Source-needs-review firms do not spike.
- Per-firm coverage snapshot diff against the previous committed catalog/directory: a firm moving to a worse coverage state (`Discovery active` → `Partial access`/`Source needs review`, or `Partial access` → `Source needs review`), a firm gaining a new crawl issue, parsed coverage dropping by 10+ percentage points, or a firm’s profile count dropping sharply/going to zero raises an `ALERT`.
- The live home page returns 200 and contains the site title; live `data/directory.json` returns 200, matches the repository profile count and `updated` date, and contains no provenance fields.
- It reports as watchlist items: zero-profile firms with unparsed gaps, zero-profile firms that are partial/with issues, and profiles not verified in 60 days.

The per-firm snapshot is the previous commit that changed `data/catalog.json` / `site/data/directory.json`; it is only compared when the current HEAD commit changed those files, so a manual run after a code push does not re-alert old data changes.

A green check means the automation and deployment are running. It does **not** prove every profile is accurate or that no profiles are missing.

## What the current numbers mean

As of the 2026-12-20 data:

- **Personal data:** 1,640 profiles across 224 published firms; 193 firms have at least one profile.
- **Coverage:** 144 firms `Discovery active`, 69 `Partial access`, 11 `Source needs review`.
- **Review queue:** 66 items. Most are bios whose published office (27) or title (26) is no longer clear, plus error/no-W&M/name-change/redirect cases. These are held instead of silently overwriting or deleting a person.
- **31 zero-profile firms** are not all the same:
  - **21 parsed most of their roster and found no W&M match** (at least 90% of discovered bios parsed). Examples: Dickinson Wright 600/600, Cole, Scott & Kissane 649/650, Robins Kaplan 213/213. This is evidence of zero matches, not proof: a parser blind spot could still hide people.
  - **2 have large unparsed gaps:** Cole Schotz (222/402 parsed, 55%) and Irell & Manella (82/98, 84%).
  - **8 are `Partial access` / have crawl issues:** Atkinson, Andelson, Loya, Ruud & Romo; Bookoff McAndrews; Choate, Hall & Stewart; Dovel & Luner; Greenspoon Marder; Hinckley Allen; Lewis & Llewellyn; Reid Collins & Tsai.

Zero profiles can mean “no W&M alumni found,” “blocked/incomplete crawl,” or “parser missed W&M in bios.” The only way to separate them is a test against ground truth: a firm school filter, an external search for `site:firm "William & Mary"`, or a manual sample of bios. Only 31 strict / 36 broad saved school filters are usable, and none of the 31 zero-profile firms currently has a runnable saved filter URL, so most zero-profile checks require the external-search or manual route.

## The four silent-failure questions

### 1. Did a firm change its website markup so new hires are missed?
Watch per-firm `discovered`, `parsed`, `checked`, and `issues` in `data/catalog.json` / `docs/AUDIT.md`. A markup break usually shows up as a jump in unparsed/queued pages, HTTP errors, or a firm’s profile count staying flat while its peer firms grow. The daily check now flags per-firm coverage transitions, new crawl issues, parsed-coverage drops, and profile/firm drops. **Golden parser fixtures** in `tests/fixtures/parsers/` (run by `tests/test_parser_fixtures.py` in CI) guard the extractor against regressions on the major templates. A green check still cannot know that a firm hired someone who is missing; expanding the fixture set to every distinct firm template and comparing roster size over time remains the next layer of positive-control coverage.

### 2. Did a heuristic misread a title, office, or degree?
Watch the review queue (`docs/AUDIT.md` “Waiting for review”) and `docs/QUALITY.md` monthly accuracy report. Spikes in `unclear_title`, `offices_evidence_changed`, `degrees_evidence_changed`, or role/office changes across many firms point to a parser or heuristic change; isolated changes are probably real. Corrections belong in `data/decisions.json` with a reason. The health check flags review spikes and stale verification dates; the monthly quality workflow samples live bios field by field.

### 3. Did a firm start blocking the crawler and quietly return fewer profiles?
Watch per-firm `coverage`, `issues`, and `freshness` in `refresh-status.json`, not just whether the workflow is green. A firm moving from `Discovery active` to `Partial access` or `Source needs review`, or a sudden drop in `discovered`/`parsed`/`checked` counts, is the early signal. The health check now alerts on aggregate `Discovery active` drops, `Source needs review` spikes, profile/firm drops, non-empty `failures`, **and per-firm coverage transitions / new issues / parsed-ratio drops / profile drops**. The monthly quality report remains the field-level backstop.

### 4. Should a stale profile have been removed?
The crawler only removes a person after confirmed evidence (HTTP 410, two separate 404s, a retired/former title, or a hand decision); otherwise it holds them for review. Watch profiles whose `verified` date is old, entries in the review queue for “bio returned an error” / “no longer mentions W&M” / “redirects elsewhere,” and the manual-verified list in `docs/AUDIT.md`. The health check warns when profiles have not been verified in 60 days. Removing on a single transient error would create false removals, so a human decision remains appropriate for ambiguous cases.

## Zero-profile search audit

A weekly `Audit zero-profile firms with web search` workflow (Sunday 07:23 UTC, before the daily refresh) runs `python -m pipeline.zero_profile_audit` when a search API key is configured. It searches every zero-profile firm for `site:<firm> "William & Mary"` variants and writes:

- `config/zero-profile-candidates.txt` — candidate bio URLs that the next daily refresh treats as priority pages.
- `data/zero-profile-audit.json` — full search hits/snippets.
- `docs/ZERO_PROFILE_AUDIT.md` — readable per-firm table.

Search hits are leads only; a candidate must still pass the normal extractor before publication. If no search key is configured, the workflow exits cleanly without changing files.

## Autonomy path

1. **Implemented:** Alerts-only daily health email + monthly all-clear + live/repo comparison + aggregate trends + per-firm coverage/profile transition alerts + zero-profile external-search candidate audit + golden parser fixture tests for major templates.
2. **Next (optional):** Expand golden fixtures to every distinct firm markup template; store an expected roster-size baseline per firm; auto-open a GitHub issue for alerts that persist more than one day.
3. **For ground truth:** For firms with saved school filters, run the filter monthly and compare results to published names. For firms without filters, use the zero-profile search audit; treat search hits as leads, not automatic publications.
4. **Keep human review for truth changes:** unclear degrees/titles, removals, and corrections. Automation can surface anomalies; it should not silently publish ambiguous personal data.
