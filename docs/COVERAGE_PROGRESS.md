# Coverage and graduation-year progress

Working log for making the directory complete. Updated 2026-12-01. Generated facts come from `config/sources.json`, `config/manual-alumni.json`, `data/linkedin-years.jsonl`, and `site/data/directory.json`.

## Rules for this work

- A firm counts as covered when its own people-search school filter has been run and every result compared with the directory (dated note in `config/sources.json` → `check`).
- Do not sweep every bio by hand. Where a firm has no filter, fix the crawler's discovery settings so the daily refresh reads the roster.
- Graduation years come only from the firm bio or the person's own LinkedIn education section. The residue is queued in `data/linkedin-queue.json`; `python -m pipeline.linkedin` works it with 2–3 signed-in accounts (one sticky residential IP per account per day, 120 views/day default, hard ceiling 200) and batches lookups by firm. Every lookup, found or not, is logged in `data/linkedin-years.jsonl`; `python -m pipeline.linkedin_years` turns new years into decisions.

## Status at a glance

- **1613 people** published (1,599 at the start of 2026-11-30's review).
- **1177** have a year for every W&M degree; **435** are missing at least one year.
- LinkedIn lookups: **30 done** on 2026-12-01 (24 years found, 6 no match). **428 people** with a missing year have not been looked up yet.
- School-filter checks done in this pass: **19 firms** (listed below). Firms with a recorded verification route: see `docs/FIRM_SOURCES.md`.
- Firms where a school filter exists but has not been run yet: **32**.

## Corrections made

- Removed **Brian Hamilton** (Troutman): visiting student at W&M; J.D. from Maryland. Parser now holds a bare W&M law-school line for review when the bio lists another school's J.D. (tests added).
- Added from school filters, the review queue, and crawler fixes:
  - Garry R. Boehlert (Saul Ewing) — J.D., William & Mary Law School, 1981
  - Megan A. Christensen (Manatt) — The College of William & Mary, B.A., 1996
  - Anthony C. Badami (Gordon Rees Scully Mansukhani) — J.D., William & Mary Law School
  - Diana P. Danzberger (Gordon Rees Scully Mansukhani) — J.D., William and Mary School of Law, 1994; B.A., with honors, magna cum laude, Philosophy, College of William and Mary
  - Juliet Israel (Gordon Rees Scully Mansukhani) — J.D., William & Mary Law School, 2025
  - Meredith G. Johnson (Gordon Rees Scully Mansukhani) — J.D., William & Mary Law School, 2024
  - William W. Sleeth III (Gordon Rees Scully Mansukhani) — J.D., William and Mary School of Law, 2008
  - Jeremy M. Tjia (Gordon Rees Scully Mansukhani) — J.D., William & Mary Law School, 2020
  - Courtney C. Williams (Gordon Rees Scully Mansukhani) — J.D., College of William & Mary, 2010
  - Ayumi T. Somers (BakerHostetler) — MBA, Raymond A. Mason School of Business at William & Mary
  - Jason P. Huff (Smith, Gambrell & Russell) — College of William & Mary
  - Geoffrey G. Burr (Brownstein Hyatt Farber Schreck) — B.A., 1999, The College of William & Mary
  - John M. Stewart and Phillip A. Buhler (GrayRobinson) — found once the crawler was pointed at the firm's A–Z pages.

## School filters checked in this pass

| Firm | Missing people found |
| --- | --- |
| Polsinelli | none — all listed |
| Saul Ewing | Garry R. Boehlert |
| Knobbe Martens | none — all listed |
| Dorsey & Whitney | none — all listed |
| Dinsmore | none — all listed |
| Arnold & Porter | none — all listed |
| Baker Botts | none — all listed |
| Bradley | none — all listed |
| Butler Snow | none — all listed |
| Taft | none — all listed |
| Manatt | Megan A. Christensen |
| Pillsbury | none — all listed |
| Faegre Drinker | none — all listed |
| Littler | none — all listed |
| Gordon Rees Scully Mansukhani | Anthony C. Badami, Diana P. Danzberger, Juliet Israel, Meredith G. Johnson, William W. Sleeth III, Jeremy M. Tjia, Courtney C. Williams |
| Haynes Boone | none — all listed |
| Crowell & Moring | none — all listed |
| Fish & Richardson | none — all listed |
| Brownstein Hyatt Farber Schreck | Geoffrey G. Burr |

Of 19 filter checks, 15 matched the directory exactly. Every missing person came from a firm where the crawler was blocked, stale, or holding the bio for review.

## Still to do

### School filters found but not yet run

Lowenstein Sandler, Loeb & Loeb, Fisher Phillips, Clark Hill, Benesch, Bracewell, Finnegan, Munger, Tolles & Olson, Thompson Coburn, Marshall Dennehey, Ice Miller, Kelley Drye & Warren, Hinshaw & Culbertson, Boies Schiller Flexner, Goulston & Storrs, Adams and Reese, Seward & Kissel, Offit Kurman, Armstrong Teasdale, Cox, Castle & Nicholson, Robins Kaplan, Porter Wright, Tucker Ellis, Sullivan & Worcester, UB Greensfelder, Axinn, Veltrop & Harkrider, Hueston Hennigan, Irell & Manella, Keker, Van Nest & Peters, Selendy Gay, Kellogg, Hansen, Todd, Figel & Frederick, Wheeler Trigg O’Donnell.

Lower priority: these firms' crawls read hundreds of bios, and the healthy-crawl firms checked so far all matched.

### Firms with no school filter seen (crawler only)

Lewis Brisbois, Fragomen, Ogletree Deakins, Barnes & Thornburg, Mintz, Williams & Connolly, ArentFox Schiff, Susman Godfrey, Shook, Hardy & Bacon, Wilson Elser, Kilpatrick, Akerman, Steptoe, Gunderson Dettmer, Jackson Walker, Buchalter, Frost Brown Todd, Dickinson Wright, Choate, Hall & Stewart, Cole, Scott & Kissane, Allen Matkins, Dykema, Lathrop GPM, Phelps Dunbar, Patterson Belknap, Hughes Hubbard & Reed, Kobre & Kim, Cole Schotz, Pryor Cashman, Freeman Mathis & Gary, Robinson+Cole, Shumaker, Atkinson, Andelson, Loya, Ruud & Romo, GrayRobinson, Stevens & Lee, Procopio, Hinckley Allen, Bartlit Beck, Bird Marella, Groom Law Group, McKool Smith, Hecker Fink, MoloLamken, Rogers Joseph O’Donnell, Zuckerman Spaeder, BakerHostetler, DLA Piper, Womble Bond Dickinson and Baker Donelson (their "Education" filter is a practice area). GrayRobinson's crawler was fixed on 2026-12-01 (313 bios now read).

### Not yet looked at

Perkins Coie, Dovel & Luner, Gibbs & Bruns, Lewis & Llewellyn, Reid Collins & Tsai, Wilkinson Stekloff, Bookoff McAndrews.

### Firms with no on-site way to check and a blocked crawler

- **DLA Piper, WilmerHale, Goldberg Segalla**: no school filter, search matches names only, and the crawler is refused. Listings come from earlier manual checks only; these firms may be missing people.
- **Dentons, O’Melveny, Norton Rose Fulbright**: covered by a full-text keyword search (see their `check` notes), not a school filter.

### Data questions to resolve

- **Jason P. Huff** (Smith Gambrell): bio lists "College of William & Mary" with no degree; published as "Degree" until LinkedIn confirms it.
- ~~Thomas Terp~~ — resolved 2026-12-01: owner decided to include him (Partner Emeritus, advising through Taft Business Consulting).
- **Alyssa N. Glass** (Blank Rome): B.B.A. 2016 from LinkedIn. J.D. year has no public source (owner found no LinkedIn showing it); leave blank unless the bio adds it.
- ~~Amanda Lutick~~ — resolved 2026-12-01: corrected to B.B.A., 2016.

### LinkedIn: no match yet (retry by full name)

- Aaron Shepard — no LinkedIn profile naming Snell & Wilmer
- Alexandra Greco — no matching LinkedIn profile
- Alicia Raines Barrs — no matching LinkedIn profile
- Alison R. Redick — no LinkedIn result (retry by full name)
- An Shen — retry: An Shen, attorney in Washington, DC, no firm on LinkedIn card
- Andrew R. Board — retry: no LinkedIn card naming Davis Polk

### LinkedIn queue

428 people still need a lookup; continue alphabetically from **Anisa A. Somani** (the queue is every published person with a missing year who has no entry in `data/linkedin-years.jsonl`).
