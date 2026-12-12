# Quality report

Generated 2026-12-12 by `python -m pipeline.quality --sample-size 100 --seed 20261212`.
This report measures what can be measured. It is not a claim that the directory contains every W&M alum at every firm.

## Coverage against firm school filters

- Firms with a usable filter: **31**
- Filter-returned profiles matched to the directory: **257**
- Verified missing profiles: **0**
- Filters excluded because they returned non-W&M people: **10**
- Missing links not verified this run: **18**
- Strict measured coverage (only filters with no non-W&M hits): **100.0%** (95% CI 98.5%–100.0%)
- Strict lower bound if every unverified link were missing: **93.5%**
- Broad coverage (every filter with at least one match; 10 filters also returned non-W&M people): **100.0%**, lower bound **91.2%**

A firm is included in the strict rate only when its saved filter returned profile links and none of the checked links lacked a W&M degree. The broad rate includes filters that returned some non-W&M people too; a filter that returns every lawyer is not usable as ground truth.

| Firm | Matched | Missing | Not returned by filter | Coverage |
| --- | ---: | ---: | ---: | ---: |
| Alston & Bird | 7 | 0 | 0 | 100.0% |
| Blank Rome | 9 | 0 | 0 | 100.0% |
| Cleary Gottlieb | 6 | 0 | 2 | 100.0% |
| Cooley | 22 | 0 | 1 | 100.0% |
| Covington & Burling | 36 | 0 | 0 | 100.0% |
| Davis Polk | 13 | 0 | 0 | 100.0% |
| Fox Rothschild | 4 | 0 | 4 | 100.0% |
| Fried Frank | 11 | 0 | 0 | 100.0% |
| Goodwin | 10 | 0 | 9 | 100.0% |
| Greenberg Traurig | 17 | 0 | 0 | 100.0% |
| Herrick | 2 | 0 | 2 | 100.0% |
| Jackson Lewis | 10 | 0 | 0 | 100.0% |
| Jenner & Block | 3 | 0 | 2 | 100.0% |
| King & Spalding | 4 | 0 | 6 | 100.0% |
| Michael Best | 4 | 0 | 0 | 100.0% |
| Milbank | 3 | 0 | 1 | 100.0% |
| McDermott Will & Schulte | 6 | 0 | 8 | 100.0% |
| Paul Hastings | 10 | 0 | 0 | 100.0% |
| Paul, Weiss | 10 | 0 | 0 | 100.0% |
| Proskauer | 5 | 0 | 0 | 100.0% |
| Ropes & Gray | 10 | 0 | 0 | 100.0% |
| Spencer Fane | 5 | 0 | 0 | 100.0% |
| Simpson Thacher & Bartlett | 12 | 0 | 0 | 100.0% |
| Sterne, Kessler, Goldstein & Fox | 7 | 0 | 0 | 100.0% |
| Stradley Ronon | 1 | 0 | 2 | 100.0% |
| Thompson Hine | 4 | 0 | 0 | 100.0% |
| Vedder Price | 4 | 0 | 0 | 100.0% |
| White & Case | 7 | 0 | 0 | 100.0% |
| Willkie Farr & Gallagher | 4 | 0 | 0 | 100.0% |
| Wachtell, Lipton, Rosen & Katz | 1 | 0 | 4 | 100.0% |
| Wilson Sonsini | 10 | 0 | 7 | 100.0% |

## Catalog snapshot

- Profiles: **1,631** across **193** firms.
- Missing at least one graduation year: **400**
- No practice tags: **363**; no office: **113**
- Hand-verified profiles: **220**

## Firm source health

| Coverage status | Firms |
| --- | ---: |
| Discovery active | 133 |
| Partial access | 70 |
| Source needs review | 21 |

## Accuracy sample

- Sample: **100** published profiles; **95** could be re-read (5 unavailable or blocked).
- Exact profile agreement: **68/95 = 71.6%** (95% CI 61.8%–79.7%).
- Core-field agreement (name, title, degrees, years): **92/95 = 96.8%** (95% CI 91.1%–98.9%).
- Practices agreement when the current bio lists practices: **74.3%** (74 profiles); offices: **100.0%** (85 profiles).
- Archive sources used: **2**
- Per-profile review sheet: [`data/quality-sample.csv`](data/quality-sample.csv)

| Field | Agreement | 95% CI |
| --- | ---: | --- |
| Name | 94/95 (98.9%) | 94.3%–99.8% |
| Title | 93/95 (97.9%) | 92.6%–99.4% |
| Offices | 90/95 (94.7%) | 88.3%–97.7% |
| Practices | 73/95 (76.8%) | 67.4%–84.2% |
| Degrees | 94/95 (98.9%) | 94.3%–99.8% |
| Years | 95/95 (100.0%) | 96.1%–100.0% |

### Mismatches reviewed

A mismatch can be a stale published field or a fresh extraction that missed a field. Review the CSV before treating it as a site error.

| Person | Firm | Fields | Detail |
| --- | --- | --- | --- |
| Clarence D. Long IV | mayerbrown.com | practices | practices: {'published': ['Commercial Litigation'], 'current': []} |
| Kaylie Raber Wilkinson | clearygottlieb.com | practices | practices: {'published': ['Antitrust & Competition', 'Appellate & Supreme Court', 'Banking & Finance' |
| Lubna Alamri | whitecase.com | offices | offices: {'published': ['Riyadh'], 'current': []} |
| Anne K. Dailey | troutman.com | practices | practices: {'published': ['Energy & Natural Resources', 'Privacy & Cybersecurity'], 'current': ['Ener |
| Christopher B. Ghio | dinsmore.com | practices | practices: {'published': ['Appellate & Supreme Court', 'Banking & Finance', 'Bankruptcy & Restructuri |
| Jordon S. Pollard | stblaw.com | practices | practices: {'published': ['Banking & Finance', 'Corporate & Governance'], 'current': ['Corporate & Go |
| Matthew R. Keehn | vedder.com | practices | practices: {'published': [], 'current': ['Banking & Finance', 'Private Equity', 'Venture Capital & Em |
| Maryia Y. Jones | troutman.com | practices | practices: {'published': ['Banking & Finance', 'Commercial Litigation', 'Privacy & Cybersecurity', 'P |
| Dr. Zoltán Hegymegi-Barakonyi LL.M. | bakermckenzie.com | offices | offices: {'published': ['Budapest'], 'current': []} |
| Sarah E. Spencer | paulhastings.com | name, title, practices | title: {'published': 'of counsel', 'current': 'of counsel intellectual property'}; practices: {'published': [], 'current': ['Intellectual Property']}; name: {'published': 'Sarah E. Spencer', 'current': 'Sarah E. Spencer  |
| Heidi M. Brown | dentons.com | offices | offices: {'published': ['Naples'], 'current': []} |
| Sergio F. Oehninger | morganlewis.com | practices | practices: {'published': ['Commercial Litigation', 'Energy & Natural Resources', 'Insurance', 'White  |
| Ethan Heben | kirkland | practices | practices: {'published': ['Antitrust & Competition', 'Corporate & Governance', 'International Trade & |
| Catherine E. Medvene | mayerbrown.com | practices | practices: {'published': ['Antitrust & Competition', 'Banking & Finance', 'Commercial Litigation', 'H |
| Christine Daya | dlapiper.com | practices | practices: {'published': [], 'current': ['Government Relations & Public Policy', 'International Trade |
| Haydn J. Richards Jr. | bradley.com | practices | practices: {'published': ['Banking & Finance', 'Financial Regulation & Enforcement', 'Government Rela |
| Ravi P. Patel | troutman.com | practices | practices: {'published': ['Banking & Finance'], 'current': []} |
| Maxim (Max) A. Miroff | wlrk.com | title, offices | title: {'published': 'associate', 'current': 'associate intellectual property'}; offices: {'published': ['New York'], 'current': []} |
| Abigail Hylton | troutman.com | practices | practices: {'published': ['Environmental & Land Use', 'White Collar & Investigations'], 'current': [] |
| Jiacheng (Jason) Xi | latham | practices | practices: {'published': ['Energy & Natural Resources', 'Investment Funds & Asset Management', 'Priva |

## Blocked-firm evidence

These firms block automated direct access. The table records the latest Internet Archive snapshot and whether it still supports the W&M degree. An archived page is evidence for review, never proof of a current role.

| Person | Firm | Archive age | Archive confirms W&M | Search hits |
| --- | --- | ---: | --- | ---: |
| Peter Farrell | Brown Rudnick | 421 days | yes | 0 |
| Tammy Hopkins | Brown Rudnick | 422 days | yes | 0 |
| Susan Sieger-Grimm | Brown Rudnick | 306 days | yes | 0 |
| Carrie Schroll | Fenwick | 125 days | yes | 0 |
| Billy Abbott | O’Melveny & Myers | 211 days | yes | 0 |
| David Cartwright | O’Melveny & Myers | 1162 days | yes | 0 |
| Alexander N. Ely | O’Melveny & Myers | 213 days | yes | 0 |
| Katie Falcone | O’Melveny & Myers | — days | no | 0 |
| Trevor T. Garmey | O’Melveny & Myers | — days | no | 0 |
| Eleanor Gilbert Dunn | O’Melveny & Myers | 242 days | yes | 0 |
| David N. Kelley | O’Melveny & Myers | 242 days | yes | 0 |
| Jessica L. Lu | O’Melveny & Myers | — days | no | 0 |
| Benjamin D. Singer | O’Melveny & Myers | 211 days | yes | 0 |
| Colin Stanton | O’Melveny & Myers | — days | no | 0 |

## Change handling

- Profiles rechecked in the last 7 days: **1,391**
- Profiles rechecked in the last 30 days: **1,631**
- Changes in the last 30 days: **95 added**, **3 removed**, **21 role changes**, **4 office changes**.
- Review queue: **23** items (existing_bio_unclear_title: 14, practices_evidence_changed: 9).
- Manual-only profiles not rechecked in 30 days: **0**
- Test scenarios defined: **111**

## What this does not measure

- Firms with no saved filter, no accessible sitemap, or only block access are not in the coverage denominator.
- Accuracy compares the site to the current public bio (or an archive snapshot). It cannot prove that a person is still at the firm when every source is blocked.
- Missing graduation years and practice tags are incompleteness, not necessarily error.
- The archive fallback is evidence for review; an old snapshot is not proof of a current role.

