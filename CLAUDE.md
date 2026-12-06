# CLAUDE.md — Alex Towbin Publications

publications.alextowbin.com: a static, PubMed-style site of the owner's
publications. See `README.md` for how it works and the setup steps.
This repo will be **public** (GitHub Pages).

## Secrets — non-negotiable
- The **sheet IDs**, the **Drive folder ID** and the **Google service-account
  key** live only in repo secrets (`PUBS_SHEET_ID`, `PUBS_MEDIA_SHEET_ID`, `PUBS_DRIVE_FOLDER`,
  `GOOGLE_SERVICE_ACCOUNT`). Never put them in code, config, tests, docs,
  commit messages or fixtures, and never print them. On Google API errors,
  log the HTTP status only (the URL contains the IDs).
- Never publish Drive file IDs or file names; PDFs go to R2 as
  `pubs/<id>-<md5 prefix>.pdf`.
- The sheet's **Notes** column is never read (it isn't in `COLUMNS`). Only
  `PUBLIC_FIELDS` reach `pubs.json`.
- Never commit an export of the real sheet; tests use synthetic data.
- Don't send the owner's name or email to outside services. The build looks
  papers up by PMID/DOI only, never by author search. NCBI gets `tool=` but no email.
- Secret-scan every diff before committing, e.g.
  `git diff --cached | grep -nE "docs.google.com/spreadsheets/d/|drive.google.com|@gmail|private_key"`.

## Owner decisions (don't relitigate)
- The source of truth is the owner's Google Sheet (*Peer-reviewed* and
  *Non-peer-reviewed* tabs; **In CV = Y** rows). Not a PubMed author search.
- **PDFs:** post only papers in PMC or with an actual open license per
  OpenAlex (cc-*, cc0, public domain; any location), or `PDF OK` = Y.
  Bronze / publisher-specific "free to read" links to the journal (owner's
  rule, 2026-12-04). `PDF OK` = N blocks. *Free full text downloaded* does
  **not** count (owner's rule, 2026-12-04). Everything else links to the journal.
  Per-journal exception in `config.json`: `share_pdf_journals` (owner may
  share them; J Pediatr Case Rep, Appl Radiol).
- **Links:** no PDF → the sheet's *Article link* (owner's rule; the sheet is
  the source of truth). Fallback DOI, then PubMed. Never drop a sheet link. `none` in Article link = no journal link (owner's choice for dead pages, 2026-12-04).
- PDFs are added by dropping them into the Drive folder, named `PR-###` or
  `NPR-###`.
- Layout: a **fixed top bar** like photo.alextowbin.com (name, page links
  *Publications / Impact / Media / About* (`page_nav()`; Media only when the media sheet has rows, `NAV_HIDE`, `{{NAV}}` in every template; owner asked 2026-12-05),
  compact search once the big one scrolls away, theme toggle; `#sitebar` nav
  for the other sites). Then search, a filter sidebar (year histogram, type,
  role, full text, topic, journal), and a list grouped by year. Details **expand in
  place**. Each paper also gets a static page `p/<id>/` (owner asked,
  2026-12-04): share links, Scholar `citation_*` meta, sitemap, no app JS. Extras: citation counts (OpenAlex) and a Cite
  menu. CV numbers show only in the expanded details. **Every author is listed** in list rows and paper pages, never shortened (owner asked, 2026-12-05); papers with no PubMed/Crossref record show first author + owner only and are listed in the run summary (`report_partial_authors`). Fallback source: the sheet's optional **Authors** column (filled from the owner's CV for 35 NPR rows, 2026-12-05; PubMed/Crossref win when present).
- **One left edge on desktop** (owner asked, 2026-12-05): Impact, About and paper pages use the full `.wrap` like the main page, with content in a left-aligned column (Impact 932px, About/paper 772px), not a centered narrower column. The eyebrow and h1 sit at the same spot on every page (same top padding). About: photo floats right beside the name, bio wraps around it. Impact, About and paper pages carry the main page's top color wash (body.paper-page).
- **Site icons** (owner asked, 2026-12-05): same design as photo.alextowbin.com's ("AT." in Instrument Serif, upright A + italic T, cream on a solid square, gold dot) but on the publications blue #1d5a8e: `site/favicon.svg|.ico`, `favicon-32.png`, `apple-touch-icon.png`, `icon-192/512.png`, `site.webmanifest`, linked in every template.
- **Light + dark** themes (follow the device setting, plus a toggle).
- **Type matches photo.alextowbin.com** (owner asked, 2026-12-05): same font
  files (`site/fonts/`, byte-identical), stacks, body weight 300 + antialiased,
  mono labels 400 11.5px/.08em, top-bar name and nav. Change both sites together.
- Separate from the other alextowbin.com sites for now. **Keep the hook**:
  `#sitebar` (in the top bar) plus `config.json` `sites` and `home_url`
  (the bar name links to `home_url`).
- Extras (owner asked, 2026-12-04): sheet columns `Trainee mentorship` (filter: *Formal mentor* under *My role*, between First and Senior author, also in that order on the Impact report; owner asked 2026-12-05)
  (badge + filter) and `Featured` (strip; falls back to most cited), New
  badges (first-seen dates kept in the Actions cache as `_seen`) + `feed.xml` (no visible icon, owner's choice 2026-12-05; kept in `<head>`),
  broken-link report in the run summary, Export, profile icons
  (`profiles`; Academicons shapes in `scripts/icons.json`, on the main page and paper pages; 32px on desktop, 38px on phones, owner's choice 2026-12-05), GoatCounter (`goatcounter`, prefix `/publications`; same
  no-count rules as the photo site), citations-per-year sparkline. Featured strip: a random 6 each visit (owner chose, 2026-12-05) plus an "All selected →" link (every Featured paper, `?selected=1`; same as the *Selected* chip, which is always in the row, owner asked 2026-12-06). Quick chips: *Clear all ×* (first, only while a search/filter/year range is on; owner asked for an easy clear on phones, 2026-12-06), Selected, Lead author (first or senior), Last 5 years (from today's date), Top 10%, Top 1%, 100+ citations (OpenAlex count), Full text; the trainee badge reads *Mentor* (Most cited, New and With trainees chips removed, owner asked 2026-12-05; New badges and the Sort menu stay).
- **Impact report page** (owner chose, 2026-12-05, after rejecting a stats strip
  of counts and then one of impact figures): no stats on the main page, just
  the *Impact* link in the top bar. `impact/` (template `site/impact.html`, built by
  `impact_page()`) holds counts, citations, FWCI, top 10%/1%, citing countries (world map shaded by citing papers in decade steps + legend, tap/click shows the count (small inline script in impact.html), owner asked 2026-12-05: `world_map()`, inline SVG from `scripts/world.json`, list as fallback),
  most cited, journals and topics. OpenAlex lookups by OpenAlex work ID only.
- **About page** (owner asked, 2026-12-05): `about/` (template `site/about.html`,
  `about_page()`): bio, research areas (tag chips) + Impact report link,
  profiles. The bio comes from the sheet's **About** tab, column A, one
  paragraph per cell (`read_bio`; column B = notes, never read); fallback
  `config.json` `bio`. Plain text, escaped; `[words](https://…)` links only (`bio_html`).
  Photo (owner OK'd public download, 2026-12-05): the newest `portrait*` image in
  the Drive folder (now `Portrait.jpg`); `portrait_url` (Dropbox share link) is an unset fallback. `make_portrait`:
  square crop, 1x/2x JPEG `about/alex-towbin-portrait.jpg`; drops GPS/camera/all tags
  except Artist/Copyright, adds ImageDescription. Shown as a circle. The bio is the owner's (from
  their long bio, lightly edited); the owner edits it in the sheet.
- **Media page** (owner chose, 2026-12-06: a page on this site, not a subdomain, and
  nothing about media on the Impact page): `media/` (template `site/media.html`,
  `media_page()`), from the private media sheet (`read_media`, first tab: Title, URL,
  Publication or Website, Published Date, Publication Year; `parse_media`). Two parts,
  *In the media* and *Blog posts* (title ends in "(author)"; owner asked for blog posts
  apart from media), switched by `#news` / `#blog`, with search and type chips (small
  inline script; without it both lists show). Same-title rows (reposts, syndication)
  merge into one entry with *Also at* links; "Title not recorded…" rows are skipped
  (owner kept the Richard Towbin SPR article: it mentions the owner). Links are
  text-only, escaped, http(s) only. **Rich top, calm list** (owner chose after a Juice
  mockup, 2026-12-06, worried 180 mixed items would look cluttered): *In the media*
  opens with one Featured card (random from the past year, else from the year before the newest item, a new pick on each visit from JSON in the page (`featured_pool`; no-JS fallback = the day's pick), owner asked 2026-12-06; sheet `Featured` = Y rows win; `Quote` / og:description;
  `Image` / video thumbnail / og:image) and a sideways-scrolling **Watch** row of a random 12 (`WATCH_SHOWN`) of all YouTube
  links, reshuffled each visit, that play in place, then a **Listen** row (`media_listen`:
  Podcast rows not on YouTube, text cards with a wave icon, link out; no embedded players,
  hosts differ; owner OK'd 2026-12-06). Only items with a picture are featured
  (`featured_with_pictures`, owner's rule 2026-12-06); `Featured` = N excludes a row.
  Also (owner asked, 2026-12-06): *As featured in* row at the head of the All coverage list, above its search (owner asked to keep it with the list, 2026-12-06; tap filters, tapped name highlighted, tap again clears) (`media_press_html`: top 8 outlets as serif names, no counts; replaced the outlet bar chart, owner chose 2026-12-06; own channels/platforms/reposts skipped via config `press_skip`;
  `outlet_group` strips trailing brackets; tap = filter), outlet + year menus (counted within the other filters, so no pick leads to nothing; 44px tall, 16px on phones) and Clear all,
  media link check (`check_media_links`, main + Also at links; dead links are **not shown** (`drop_dead_media`, an entry moves to a working Also at link; a redirect to the site's home page counts as dead, `moved_to_home`), only listed in the run summary; owner's rule 2026-12-06), name check (`check_media_mentions`: does the page contain the surname (blocked sites: the Internet Archive copy, `archive_mentions`); a yes is cached for good, not rechecked each build; no/blocked rechecked every 30 days and listed in the run summary; a `Verified` = Y column (F on Tracker) skips it, for pages the owner checked by hand; a Y is remembered by link in the meta cache for good (`remember_verified`, `vf:` keys; N forgets) because the sheet's main tab gets rewritten as A:E, which wiped column F more than once (2026-12-06); owner rejected a separate Verified tab ("too complex"), one column only; owner asked 2026-12-06; pages that load without the name are **hidden** (`hide_unconfirmed_media`) unless Verified or the title says "not named"; blocked pages stay shown; owner's rule 2026-12-06: wrong links not displayed),
  VideoObject JSON-LD (`media_jsonld`), and a `Paper` column (`paper_id`, PR-/NPR-) that links
  the row to `p/<id>/` and adds *In the news* to that paper's page (`paper_news_html`). (youtube-nocookie, iframe only after a tap). No outlet filter,
  no third-party images in the list. Pictures: `media_assets()` downloads, center-crops
  16:9 and re-encodes them into `media/` (no hotlinking), one blue soft-light tint; kept in `.cache/media` (Actions cache with meta.json) so each picture is downloaded once.
- **Tags** (owner chose, 2026-12-04): one sheet column `Tags`, a multi-select
  dropdown, comma or semicolon separated. The tag list is the sheet's own
  dropdown choices (read each build, `read_tag_options`); `config.json`
  `tags` is only the fallback. Unknown names are dropped with a warning.
  **Tags are the site's only topics** (owner chose, 2026-12-05): one
  *Topics* filter and chips; automatic MeSH topics were dropped. Untagged
  papers have none. In the list rows topics are quiet mono text, not colored pills (owner chose, 2026-12-05,
  after a Juice review; may revert); colored chips stay in the expanded details and filters. Colors follow the dropdown order (`topic_colors`, 20 colors).
- Topic and Journal filters fold to the 8 most common + *Show all* (owner asked,
  2026-12-05). Share image `site/og.jpg` is static (re-render if name/tagline change).
- Low maintenance: no expiring tokens. The service-account key doesn't expire.

## Conventions
- Plain HTML/CSS/JS, no framework or build step. Render data with
  `textContent` only. Respect `prefers-reduced-motion`. No horizontal scroll at
  phone width. Form fields (inputs, selects) are **16px or larger on phones**, or iPhone Safari zooms the page on tap (owner hit this, 2026-12-06).
- Engine logic gets offline tests (`tests/`). Never hit the network in tests.
  `site/cite.js` is tested with node (`tests/cite.test.js`).
- GUI checks: use Playwright at 1440×900 and iPhone 13, and keep those
  scripts out of the repo.
- A push to `main` deploys. Work on a branch unless the owner says otherwise.
  Update `README.md` when behavior or settings change.
- PubMed profile link: `Towbin A[Author] AND 1998:3000[dp]` (owner: every Towbin A paper from 1998 on is theirs; `Towbin AJ` missed some).
