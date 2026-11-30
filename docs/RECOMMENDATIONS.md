# Recommendations for keeping the site healthy

Written 2026-11-30. Nothing here is set up yet; these are options to consider. Items are
ordered by how much they protect the site over the next one to five years.

## Check soon

- **Confirm the daily refresh runs on GitHub.** It is scheduled for 09:23 UTC each day. After the
  next scheduled time, open the repository's **Actions** tab and check that a run of *Refresh and
  publish the directory* appears and succeeds. Every crawl so far ran on a personal computer; some
  firm sites block cloud servers such as GitHub's, so compare the counts in `docs/AUDIT.md` and
  `docs/FIRM_SOURCES.md` before and after the first scheduled runs. A firm whose count drops to
  zero there is probably blocking GitHub.
- **Turn on Enforce HTTPS** in **Settings → Pages** once GitHub has issued the certificate for
  wmbiglaw.com. The Cloudflare DNS records must stay **DNS only** (grey cloud) for GitHub to issue
  and renew it.

## Keeping the data correct over time

1. **Watch for silent breakage.** When a firm redesigns its website, the crawler can stop reading
   its bios without any error; the firm's count simply freezes or drops. Glance at
   `docs/CHANGE_LEDGER.md` and the *Firms with gaps* section of `docs/AUDIT.md` every few weeks. A
   possible future addition is a check that fails the workflow (GitHub then emails the owner) when a
   firm's count falls sharply or goes to zero.
2. **Re-check the hand-verified firms a few times a year.** About 180 people at roughly 25 firms
   that block automated access are never re-checked automatically. `docs/AUDIT.md` lists them under
   *Covered only by hand*, and `docs/FIRM_SOURCES.md` has each firm's check links. Update
   `config/manual-alumni.json`, then run `python -m pipeline.manual` and
   `python -m pipeline.refresh --publish-only`.
3. **Update the firm list every year.** The roster in `config/firms.tsv` is the 2026 Am Law 200,
   which is republished each spring. The pipeline requires exactly ranks 1–200 plus 25 boutiques,
   so replace the ranks and add or remove firms once a year. Keep existing firm IDs where possible
   so published people keep their records.
4. **Work through the review list.** `docs/AUDIT.md` → *Waiting for review* lists possible alumni
   the pipeline was unsure about; they stay unpublished until a decision is added to
   `data/decisions.json`.

## Keeping the site running

- **Software updates.** GitHub retires old versions of its Actions building blocks and of Python
  every year or two. Turning on Dependabot (repository **Settings → Code security**) opens
  update pull requests automatically, including security alerts for the Python packages; they only
  need to be merged. Without it, check the Actions tab for deprecation warnings once or twice a year.
- **Scheduled runs and inactivity.** GitHub disables scheduled workflows in public repositories
  after 60 days with no activity and sends an email first. The daily data commits normally count as
  activity, but if that email arrives, re-enable the workflow from the Actions tab.
- **Domain.** Keep auto-renew on for wmbiglaw.com in Cloudflare with a current payment card, and
  keep the domain verified under the GitHub account's **Settings → Pages**.
- **Accounts.** Use two-factor authentication on GitHub, Cloudflare, and Google Analytics, and
  store the recovery codes somewhere safe. Losing the GitHub account means losing the site.
- **Optional API keys.** If the DeepSeek (or other) key in the repository secrets expires, the site
  keeps working; only the AI-assisted matching of practice areas stops until the key is replaced.

## Capacity and speed

- GitHub Pages serves the site from a global content network with no server or database, so a few
  hundred or a few thousand visitors a day is well within its limits (about 100 GB of transfer a
  month; a first visit is roughly 0.3–0.45 MB).
- Phones load a 900-pixel copy of the header photo (`site/assets/law-school-900.webp`). If the
  photo is ever replaced, make both sizes.

## Keeping the code and data private

- The repository is public, which the free GitHub Pages plan requires. Making it private (GitHub
  Pro, about $4 a month) would hide the crawler, decisions, ledger, audit, and hand-checked lists.
  Private repositories have a monthly allowance of Actions minutes, so check how long the daily
  refresh takes before switching.
- The website's own files and the published data (`site/data/directory.json`) are downloaded by
  every visitor's browser and cannot be hidden. Facts such as names and employers are generally not
  protected by copyright.
- The repository has no license file, so by default nobody has permission to reuse the code.

## Feature ideas

- **Copy link to this view.** The address bar no longer carries filters, so a filtered view (for
  example, one firm's alumni) cannot be shared. A small "Copy link" button could restore that.
- **Dark mode.** Possible, but low value for this site.
