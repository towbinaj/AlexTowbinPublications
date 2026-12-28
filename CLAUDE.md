# CLAUDE.md — Alex Towbin Publications

https://publications.alextowbin.com/ : a static, PubMed-style site of the owner's
publications, plus Impact, Media and About pages. **This repo is public**
(GitHub Pages). `README.md` explains how it works for the owner; this file
holds the rules and the decisions behind them.

## What this is
`.github/workflows/deploy.yml` runs hourly at :41 (best effort: GitHub skips
slots when busy), on every push to `main`, and from **Run workflow**. It runs
the tests, then `scripts/build.py`, which reads the owner's private Google
Sheets and Drive folder (service account, read-only), fills in data from
PubMed / Crossref / OpenAlex, copies allowed PDFs to Cloudflare R2
(`img.alextowbin.com/pubs/`) and writes `_site/`, which is deployed to Pages.
Lookups, link checks and media pictures are cached between runs in the Actions
cache (`.cache/meta.json`, `.cache/media`).

## Secrets — non-negotiable
- The **sheet IDs**, the **Drive folder ID** and the **Google service-account
  key** live only in repo secrets (`PUBS_SHEET_ID`, `PUBS_MEDIA_SHEET_ID`,
  `PUBS_DRIVE_FOLDER`, `GOOGLE_SERVICE_ACCOUNT`). Never put them in code,
  config, tests, docs, commit messages or fixtures, and never print them. On
  Google API errors, log the HTTP status only (the URL contains the IDs).
- Never publish Drive file IDs or file names; PDFs go to R2 as
  `pubs/<id>-<md5 prefix>.pdf`.
- The sheet's **Notes** column is never read (it isn't in `COLUMNS`). Only
  `PUBLIC_FIELDS` reach `pubs.json`. The About tab's column B is never read.
- Never commit an export of the real sheet; tests use synthetic data.
- Don't send the owner's name or email to outside services. Papers are looked
  up by PMID / DOI / OpenAlex ID only, never by author search. NCBI gets
  `tool=` but no email.
- Don't get around sites' bot blocking (no faked browser identity). Use the
  Internet Archive copy or ask the owner instead.
- Secret-scan every diff before committing, e.g.
  `git diff --cached | grep -nE "docs.google.com/spreadsheets/d/|drive.google.com|@gmail|private_key"`.

## Layout
```
config.json            site settings (name, tagline, tabs, author_names, profiles, press_skip, share_pdf_journals…)
scripts/build.py       sheets + Drive → PubMed/Crossref/OpenAlex → PDFs to R2 → _site/
scripts/icons.json     profile icon shapes (Academicons / Font Awesome)
scripts/world.json     pre-projected world map for the Impact page (Natural Earth)
site/index.html        main list (template); app.js = list, filters, details; cite.js = citation formats
site/paper.html        per-paper page p/<id>/ (no app JS)
site/impact.html, about.html, media.html, 404.html   other page templates (small inline scripts only)
site/style.css         all styles; site/fonts/ is byte-identical to photo.alextowbin.com's
tests/test_build.py    offline tests (fixtures in tests/fixtures/); tests/cite.test.js runs with node
.github/workflows/     deploy.yml (test → build → deploy), test.yml (pytest on pull requests)
```

## Dev commands
```
pip install -r requirements.txt pytest
python -m pytest -q tests                 # keep green; CI runs it before every build
node tests/cite.test.js
python scripts/build.py --demo 150        # synthetic data, no network or secrets
python -m http.server -d _site 8000
```
`--rows rows.json --offline` builds from a local export of the sheet (keep it
out of the repo). GUI checks: Playwright at 1440×900 and `devices['iPhone 13']`;
look for page errors and horizontal overflow. Keep those scripts out of the repo.

## Owner decisions (don't relitigate)

### Data and links
- The source of truth is the owner's Google Sheet (*Peer-reviewed* and
  *Non-peer-reviewed* tabs; **In CV = Y** rows). Not a PubMed author search.
- PubMed profile link: `Towbin A[Author] AND 1998:3000[dp]` (every Towbin A
  paper from 1998 on is the owner's; `Towbin AJ` missed some).
- **PDFs** (owner's rule, 2026-12-04): post only papers in PMC or with an actual
  open license per OpenAlex (cc-*, cc0, public domain; any location), or
  `PDF OK` = Y. Bronze / publisher-specific "free to read" links to the journal.
  `PDF OK` = N blocks. *Free full text downloaded* does **not** count.
  Per-journal exception: `config.json` `share_pdf_journals` (J Pediatr Case Rep,
  Appl Radiol). PDFs are added by dropping `PR-###` / `NPR-###` files into the
  Drive folder.
  File names `NPR-### Author - Title.pdf`: a title that clearly matches a different
  paper (same kind) wins over the number (`match_pdfs_by_title`, ≥ 0.9; ties: first
  author, then nearest number). Added 2026-12-14 when the Non-peer-reviewed tab was
  renumbered to match the CV (2 abstracts inserted at NPR-36 and NPR-121); the Drive
  files keep their old numbers and the connector can't rename them.
- **Links:** no PDF → the sheet's *Article link* (the sheet is the source of
  truth), then DOI, then PubMed. Never drop a sheet link. `none` in Article link
  = no journal link (for dead pages, 2026-12-04). Broken article links are
  reported in the run summary (`check_links`).
- **One work, one count** (2026-12-16): OpenAlex merges a preprint into its published
  version, so both rows get the same work. `dedupe_openalex` keeps citations, FWCI and
  top 1%/10% on one row (peer-reviewed first, then newest) and clears them on the others
  (e.g. NPR-136 medRxiv → PR-232 Nature Health); logged in the build output.
- **Every author is listed** in list rows and paper pages, never shortened
  (2026-12-05). Fallback: the sheet's optional **Authors** column (filled from
  the CV for 35 NPR rows; PubMed/Crossref win). Papers with neither show first
  author + owner and are listed in the run summary (`report_partial_authors`).
- **Tags are the site's only topics** (2026-12-04/05): one `Tags` column
  (multi-select dropdown, comma or semicolon separated). The tag list is the
  sheet's own dropdown (`read_tag_options`); `config.json` `tags` is only the
  fallback; unknown names are dropped with a warning. No automatic MeSH topics.
  Colors follow dropdown order (`topic_colors`, 20 colors). In list rows topics
  are quiet mono text (after a Juice review; may revert); colored chips in the
  expanded details and filters.

### Look and layout
- **Fixed top bar** like photo.alextowbin.com: name, page links *Publications /
  Impact / Media / About* (`page_nav()`, `{{NAV}}` in every template; Media only
  when the media sheet has rows, `NAV_HIDE`), compact search once the big one
  scrolls away, theme toggle. **Keep the hook**: `#sitebar` plus `config.json`
  `sites` and `home_url` (the bar name links to `home_url`). Separate from the
  other alextowbin.com sites for now.
- **Type matches photo.alextowbin.com** (2026-12-05): same font files, stacks,
  antialiased, mono labels 400 11.5px/.08em. Change both
  sites together, except body weight: 400 here (owner, 2026-12-28: 300 was hard to read), 300 there.
- **Light + dark** themes (device setting, plus a toggle).
- **One left edge on desktop** (2026-12-05): Impact, About, Media and paper
  pages use the full `.wrap` with content in a left-aligned column (Impact
  932px, About/paper 772px), eyebrow and h1 at the same spot on every page.
- **Page tops** (2026-12-28): one flat pale tint (`--cover`; `.cover` / `.band`) instead of the
  color wash. Keep it simple: the owner rejected a citation map ("hard to figure out how it's
  related to me") and a deep blue header with photo, credentials and titles ("too much").
- **No first person** anywhere on the site (owner, 2026-12-28: too informal): one short line
  without a period under the name on Publications, Impact and Media, none on About. *Updated*
  dates sit in the footer, in Cincinnati time (`local_today`, `cincinnati()` in app.js), not UTC.
- **Site icons** (2026-12-05): the photo site's "AT." design on the publications
  blue #1d5a8e (`site/favicon.*`, `apple-touch-icon.png`, `icon-192/512.png`,
  `site.webmanifest`). Share image `site/og.jpg` is static: re-render it if the
  name or tagline change.

### Main list
- Search boxes just say *Search* on every page (owner, 2026-12-28).
- Search, filter sidebar (year histogram + From/To menus, type, role, full
  text, topic, journal), list grouped by year. Details **expand in place**.
  CV numbers show only in the expanded details. Topic and Journal filters fold
  to the 8 most common + *Show all*.
- Each paper also gets a static page `p/<id>/` (2026-12-04): share links,
  Scholar `citation_*` meta, sitemap, no app JS.
- **Renumbered papers forward** (owner, 2026-12-24: a CV number can change, rarely):
  `track_moves` remembers papers by DOI / PMID / title (`_ids` in the cache; the live
  `pubs.json` if the cache is lost), writes a forwarding page at the old `p/<id>/`
  (`moved_page`, `moved.json`, kept for good as `_moved`), carries the New date over, and
  media / award Paper values follow (`follow_moves`) with a warning. The daily CV agent
  (a scheduled task, not in this repo) numbers new rows itself: next number, In CV = Y; a
  JPCR case that skips a DOI leaves the number free for the missing case.
- Paper titles use the sans font everywhere: list, Selected cards and paper pages (owner,
  2026-12-28: the serif was hard to read), and so do the bio's opening paragraph and the Media
  page's Featured headline and outlet names, and the Impact / About section headings and figures;
  the serif is only for the owner's name and the year headings.
- **Featured strip**: a random 6 of `Featured` = Y each visit (falls back to
  most cited) plus "All selected →" (`?selected=1`, same as the *Selected* chip).
- **Quick chips**: *Clear all ×* (first, only while something is filtered;
  2026-12-06), Selected, Lead author (first or senior), Last 5 years, Top 10%,
  Top 1%, 100+ citations, Full text. Most cited / New / With trainees chips were
  removed (2026-12-05); New badges and the Sort menu stay. *In the news* chip
  (`?news=1`) and badge (2026-12-07): papers with stories in the media sheet's
  Paper column (`news` list of {t, o, d, u} in pubs.json, from `link_media_papers`),
  listed under *In the news* in the expanded details (below the abstract).
- *Award-winning* chip (`?awards=1`), badge and *Awards* list (2026-12-14, owner asked):
  the publications sheet's **Awards** tab, the owner's whole award list from the CV, one row
  per award (`read_awards`, `parse_awards_tab`: Year, Award, Organization, Work, Recipient,
  Details, Paper, Link). Link (optional, http(s) only, `safe_url`) is a page showing the award; the award name links to it (`u`). Paper takes CV numbers like the media sheet (`paper_ids`, several allowed,
  `none` = never link); a paper can have many awards. **Only the Paper column links** (owner,
  2026-12-14: the numbers are stable once correct). Blank Paper: `link_awards` compares Work
  with paper titles and suggests ≥ 0.6 (`AWARD_SUGGEST`) in the run summary (`report_awards`,
  which also lists Paper numbers not in the sheet). `awards` list of {y, t, o, r, d, u} in pubs.json; listed above
  *In the news* in the details and on the paper page (`paper_awards_html`); searchable. Work is
  not published. Awards with no paper (Fellow, Best Doctor…) aren't shown yet (maybe About later).
- **Article type column is definitive** (owner, 2026-12-16): both tabs have an *Article type*
  dropdown right after Tags, filled for every row; Whitepaper (and the unused Review and
  Guideline/consensus) left the Tags dropdown. The allowed types are that dropdown's choices
  (`read_type_options`, like `read_tag_options`; `ARTICLE_TYPES` is the fallback), and
  pubs.json `atypes` gives the filter order, so adding a choice adds a type to the site. Blank
  cells fall back to the automatic type below and are listed in the run summary
  (`report_article_types`). A value not in the dropdown is ignored with a warning.
  *Perspective* added 2026-12-18 (concept / how-to / viewpoint papers, e.g. customer service);
  QI stays a topic, not a type. *Quality improvement report* and *Applied informatics report*
  added the same day for papers that describe a project or a team's experience (e.g. PR-150
  Disaster Planning); papers with measured results stay Original research. Multicenter trial and Invited left the Tags dropdown.
- **Article types** (owner asked, 2026-12-16): `article_type` gives each paper one of
  `ARTICLE_TYPES` (Original research, Review, Perspective, Quality improvement report, Applied informatics report, Guideline / consensus, White paper, Case report,
  Editorial / commentary, Abstract, Preprint, Book chapter, Other): sheet `Article type`
  column → `Whitepaper` tag (`TYPE_TAGS`; dropped from topics) → title (`title_type`: white paper /
  guidelines, recommendations, consensus, diagnostic criteria, unless `TITLE_STUDY` words or
  PubMed calls it a letter/preprint; added for the TSC criteria paper) → PubMed types (`PM_TYPES`) →
  preprint servers → "suppl" abstracts → OpenAlex/Crossref type → `CASE_JOURNALS` /
  `REVIEW_JOURNALS` → Original research (peer) / Other. `atype` in pubs.json; second list
  under *Type* in the filters, *Original research* quick chip (after Lead author), shown in
  the details and the paper page's eyebrow.
- **Full name for search** (owner asked, 2026-12-16): `config.json` `full_name`, `seo_name`,
  `alternate_names`, `honorific_suffix`, `job_title`, `affiliations` → home `<title>`, meta
  descriptions, schema.org Person (`person_ld`, with alternateName) on the home page and as
  the owner's author entry on paper pages; Scholar `citation_author` for the owner is
  "Towbin, Alexander J.". The visible name stays "Alex Towbin".
- **Calmer look** (2026-12-27, after an "unslop" review the owner amended): no colored stripe
  beside papers or Selected cards (owner found it confusing). Badge color only for PDF, New,
  Top 1%/10%, *Award-winning* and *In the news* (owner: keep those two colored, they're
  uncommon); Ahead of print, Mentor and Other are plain text. Solid blue instead of
  blue-to-green gradients; Impact figures in the text color. Journal and outlet names
  are **italic everywhere** (owner, 2026-12-28). Spacing in steps of 4, and no text under 11px (except the menu
  on 320px phones).
  Chart label size is set per chart width in style.css (`@container`), since the SVG scales.
- `Trainee mentorship` column → *Mentor* badge and *Formal mentor* under *Role* (between First and Senior author, same order on the Impact report).
- New badges (first-seen dates in the cache as `_seen`, `NEW_DAYS` = 60) and
  `feed.xml` (no visible icon, 2026-12-05; kept in `<head>`). Export, Cite menu,
  citation counts and a citations-per-year sparkline.
- Profile icons (`profiles`; 32px desktop, 38px phones) on the main and paper
  pages. GoatCounter (`goatcounter`, prefix `/publications`; same no-count rules
  as the photo site).

### Impact page
- `impact/` (`site/impact.html`, `impact_page()`; 2026-12-05, after the owner
  rejected stats strips on the main page): counts, citations, FWCI, top 10%/1%,
  citing countries (world map in decade steps + legend, tap/click shows the
  count; `world_map()`, list fallback), most cited, journals and topics. Nothing
  about media here. 2026-12-18 (owner asked): *Kinds of work* after Output (`hbars`, one
  bar per article type, dropdown order, links `?atype=`); year charts get
  y gridlines with numbers (`grid_steps`: two to four steps ending close to the tallest
  bar; citations every 500, owner, 2026-12-28). **No peer-reviewed / other split
  on this page** (owner, 2026-12-24: tried stacked bars, "it lessens the impact"); journals lead "N most frequent of M"; topics lead says topics overlap.

### About page
- `about/` (`site/about.html`, `about_page()`; 2026-12-05): bio, research areas
  (tag chips) + Impact link, profiles. The bio is the sheet's **About** tab,
  column A, one paragraph per cell (`read_bio`); fallback `config.json` `bio`.
  Plain text, escaped; `[words](https://…)` links only (`bio_html`). The owner
  edits it in the sheet. Photo (owner, 2026-12-28, picked from two mockups): 320px, rounded
  corners, beside the bio on the page's right edge; under 900px a small one inside the header.
  Not a circle hanging off the header ("goofy", "off center"). Research areas are plain
  outlined chips here, not colored.
- Photo (owner OK'd public download): the newest `portrait*` image in the Drive
  folder (`Portrait.jpg`). `make_portrait`: square crop, 1x/2x JPEG, drops GPS,
  camera and all tags except Artist/Copyright, adds ImageDescription. `portrait_url` is an unset fallback.

### Media page
- `media/` (`site/media.html`, `media_page()`; 2026-12-06: a page on this site,
  not a subdomain). Source: the private media sheet's first tab, *Tracker*
  (`read_media`, `parse_media`): Title, URL, Publication or Website, Published
  Date, Publication Year, plus Verified (F) and Paper (G), which the owner fills
  in by hand, Role (H), Format (I), Notes (J) (owner moved the title notes there,
  2026-12-07: Role *Author* = blog post, a role with *not named* = not_named,
  *Interviewed* → Interview type; Format → types; Notes is read for *repost* only
  and **never published**), and optional Featured, Quote, Image. Verified *Dead* /
  *Incorrect* (`MEDIA_BAD`) leaves a row off the site, remembered by link like Y
  (`media_marked_bad`, `vf:` = "bad"). The sheet's filter covers A:J.
- Two parts, *In the media* and *Blog posts* (title ends in "(author)"),
  switched by `#news` / `#blog`. Same-title rows merge into one entry with
  *Also at* links. "Title not recorded…" rows and rows without an http(s) link
  are skipped. Links are text-only, escaped, http(s) only.
- **Rich top, calm list** (after a Juice mockup): one Featured card (a random
  item **with a picture** from the past year, else from the year before the
  newest item; new pick each visit from `featured_pool`; `Featured` = Y rows
  win, N excludes), a **Watch** row of a random 12 YouTube videos (`WATCH_SHOWN`;
  youtube-nocookie, iframe only after a tap) and a **Listen** row (podcasts not
  on YouTube, text cards, link out; no embedded players).
- *All coverage* list: **As featured in** row at its head (`media_press_html`:
  top 8 outlets as larger names, no counts; own channels skipped via
  `press_skip`; tap filters, tapped name highlighted, tap again clears), then
  search, type chips, outlet and year menus (counts follow the other filters)
  and *Clear all*. No third-party images in the list.
- **Wrong links are not displayed** (owner's rule, 2026-12-06):
  - Dead links (404/410, site gone, or a redirect to the site's home page,
    `moved_to_home`) are dropped (`check_media_links`, `drop_dead_media`); an
    entry moves to a working *Also at* link. Listed in the run summary.
  - Name check (`check_media_mentions`): does the page contain the surname
    (blocked sites: the Internet Archive copy, `archive_mentions`). A yes is
    cached for good; no/blocked are rechecked every 30 days and listed in the run
    summary. Pages that load without the name are **hidden**
    (`hide_unconfirmed_media`) unless Verified or the title says "not named".
    Blocked pages stay shown.
  - **Verified** = Y (column F) is for pages the owner checked by hand. It's
    **one column on the main tab** (owner rejected a separate tab as "too
    complex"). Whatever refreshes the sheet rewrites A:E and has wiped F, so a Y
    is remembered by link in the cache for good (`remember_verified`, `vf:`
    keys); N forgets it. The sheet's basic filter covers A:J so sorting keeps every column
    with its row.
- **Media and papers** (owner asked, 2026-12-07; nothing about media on the Impact
  page, decided 2026-12-06): the Paper column links a story to `p/<id>/`
  (*Read the paper*, *Research* type and chip, *In the news* on the paper's page
  and badge in the list). Paper can hold several CV numbers (`PR-38, PR-88`,
  `paper_ids`); each paper counts the story (owner asked, 2026-12-07) and the row
  reads *Read the papers: <journal year>, …*. The build only **suggests** links
  (`suggest_media_papers`, `paper_refs`: a DOI / PubMed / PMC link to the paper on
  the story's page, or its full title of 6+ words; `mp2:` cache (was `mp:`, reset when NPR numbers shifted), a find kept for
  good, a miss retried after 30 days) in the run summary; the owner fills in the
  column. Paper values are remembered by link like Verified (`remember_papers`,
  `pp:` keys; `none` unlinks).
- Pages are fetched with the site's own User-Agent (`fetch_page`); blocked sites
  are read from the Internet Archive copy, never by posing as a browser.
- Pictures (`media_assets()`): downloaded once, center-cropped 16:9,
  re-encoded with one blue soft-light tint, served from `media/` (no
  hotlinking). VideoObject JSON-LD (`media_jsonld`). A `Paper` column (`PR-` /
  `NPR-`) links the row to `p/<id>/` and adds *In the news* there
  (`paper_news_html`).

## Ideas for later (owner may ask; not started)
Suggested 2026-12-07; the owner said maybe later:
1. Talks page (invited lectures, keynotes, grand rounds) from a sheet tab, like Media.
2. Honors and current roles on About, from the About tab.
3. Fill `config.json` `sites` (Photography + Publications) so the sites link to each other.
4. *Download CV* on About from a PDF in the Drive folder (only if the owner wants the CV public).
Skipped on purpose: plain-language paper summaries (owner declined, 2026-12-13), Altmetric/Dimensions badges (third-party tracking), live social feeds (expiring tokens), contact form.

## Conventions
- Plain HTML/CSS/JS, no framework or build step. Render data with
  `textContent` only; treat sheet data as untrusted. Respect
  `prefers-reduced-motion`. No horizontal scroll at phone width. Form fields are
  **16px or larger on phones**, or iPhone Safari zooms on tap. Hover colors only
  under `@media (hover:hover)` (sticky hover on iPhone).
- Engine logic gets offline tests. Never hit the network in tests.
- Stale pages: `pubs.json` and the page config carry the same `code` hash (index.html, app.js,
  cite.js, style.css). A page kept from before an update (Home Screen apps keep pages long)
  sees the mismatch and loads the new page once (`?v=<code>`, guarded by sessionStorage).
- Low maintenance: no expiring tokens (the service-account key doesn't expire).
- Update `README.md` (owner-facing) and this file when behavior or settings
  change.
- A push to `main` deploys. The owner's standing practice is to push to the
  work branch and `main`.
