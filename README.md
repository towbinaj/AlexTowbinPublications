# Alex Towbin · Publications

Source for **https://publications.alextowbin.com/**, a searchable,
PubMed-style list of Alex Towbin's publications. Each entry expands in place
to show the abstract, a citation in AMA, APA, BibTeX or RIS format, a
**Share** button (the device's share sheet, or Email/LinkedIn/X/Bluesky/Facebook),
**Copy link**, and
**Read PDF** (where the license allows) or **View at journal**.

Also on the site:
- **A page per paper** (`/p/pr-76/`): what Share and Copy link point to. Each
  has a preview card for social media and the `citation_*` tags Google
  Scholar reads, and all of them are listed in `sitemap.xml`.
- **Selected publications**: papers marked `Featured` = Y in the sheet (a random six
  show in the strip, new on each visit; "All selected →" lists every one (same as the *Selected* chip)),
  or the six most cited if none are marked.
- **Quick filters** (Selected, Lead author = first or senior, Last 5 years, Top 10%, Top 1%, In the news, Award-winning, 100+ citations, Full text; sorting by citations is in *Sort*; a *Clear all ×* chip leads the row whenever anything is filtered), a
  *Formal mentor* option under *My role*, and **Export** of the papers shown (BibTeX, RIS or
  AMA text).
- **In the news** badges on papers that news stories are about (from the media
  sheet's **Paper** column; the stories are listed under *In the news* when you open a
  paper, and on the paper's page), and an
  *In the news* quick filter (`?news=1`).
- **Award-winning** badges on papers that won awards (from the sheet's **Awards** tab;
  the awards are listed under *Awards* when you open a paper and on its own page), and an
  *Award-winning* quick filter (`?awards=1`).
- **New** badges for papers first seen in the last 60 days (and from this year
  or last), and an Atom feed of new papers at `/feed.xml` (no icon on the page; feed
  readers find it from the page header).
- **Pages in the top bar**: *Publications* (the list), *Impact*, *Media* and *About*,
  like Work / Collections / About on the photo site. They appear on every page.
- An **Impact report** page (`/impact/`). It's static, built each run, and holds
  everything numeric: output counts (publications, first and senior author, as
  formal mentor, full text) with a publications-per-year chart (the year charts have gridlines with numbers); *Kinds of work*, one bar per article type (all publications together), in the Article type dropdown's order, each linking to the filtered list; citations, h-index and i10-index with a citations-per-year chart;
  field-weighted citation impact (mean FWCI; 1.0 = world average for papers
  of the same field, year and type) and top 10% / top 1% papers (OpenAlex);
  the countries citing the work, shown on a world map shaded by the number of citing papers from each country (1–9, 10–99, 100–999, 1,000–9,999, 10,000+; approximate, OpenAlex counts summed over batches of 50 papers), tap or click a country for its count, with a list fallback ( shapes from Natural Earth, public domain, via world-atlas, pre-projected in `scripts/world.json`)); the most cited papers; top journals and
  topics. The main page has no stats strip.
- An **About** page (`/about/`): your bio, your research areas (tags with
  counts, each linking to the filtered list) with a link to the Impact
  report, and the profile icons. **Edit the bio in the sheet's
  `About` tab**: one paragraph per cell in column A (column B is for notes and
  isn't read; the first paragraph is shown larger). Links: `[words](https://…)`. If the tab can't be read,
  `config.json` `bio` is used. **Photo:** `Portrait.jpg` in the Drive PDF folder (any image whose name
  starts with `portrait`; the newest wins; anyone can download it from the site,
  owner's choice). `config.json` `portrait_url` (a Dropbox share link) is an
  optional fallback, unset now. The build crops
  it to a square and resizes it, removes location, camera and all other tags
  (keeping only the photographer credit, if any, plus "Portrait of …"), and
  publishes it as `about/alex-towbin-portrait.jpg`.
- **Top 1% / Top 10%** badges on papers, a *Top 10%* quick filter
  (`?top=10`), and each paper's field-weighted impact in its details and on
  its page.
- **Topics** and **Journal** filters show the 8 most common, then *Show all*
  (the journal list gets a find box). Topic chips use 20 colors (t0–t19 in
  `style.css`).
- **Share image** `site/og.jpg` (1200×630) for the main page and every paper
  page. It's a static file: if the name or tagline changes, re-render it.
- Accessibility: checked with Lighthouse and axe (WCAG 2.2 AA). The year
  histogram is a mouse shortcut, and the From/To menus are the accessible
  control.
- A **page not found** screen with a search box, links to browse, and
  suggested papers from the words in the broken address (`/pr-76` goes
  straight to that paper). Broken incoming links are counted in GoatCounter
  under `/publications/404/…`.
- **Blue header** with your name, photo (`Portrait.jpg` in the Drive folder), letters after
  your name (`credentials`), what you do (`role`) and the `tagline`. Change the three text
  lines in `config.json`; an empty one (`""`) is left out.
- Profile links under the tagline (`profiles` in `config.json`). ORCID, Google
  Scholar, Scopus, PubMed, Doximity, LinkedIn, Instagram and X show as icons (Academicons,
  SIL OFL 1.1, and Font Awesome, CC BY 4.0; see `site/ICONS-LICENSE.txt`), with the name in the tooltip; any other name shows
  as text. The same icons appear at the bottom of each paper page. Icon
  shapes live in `scripts/icons.json`.
- Visit counts with GoatCounter (`goatcounter` in `config.json`, the same
  account as the photo site; pages are counted under `/publications/…`). No
  cookies. Visit the site once with `#nocount` to stop counting your own
  browser.

A GitHub Action rebuilds the site every hour (best effort), on every push to
`main`, and from the **Run workflow** button:

1. It reads the publication list from the owner's Google Sheet (tabs
   *Peer-reviewed* and *Non-peer-reviewed*; rows with **In CV = Y**).
2. It fills in full titles, authors, abstracts and MeSH terms from **PubMed**
   (by PMID) or **Crossref** (by DOI), and citation counts and open-access
   status from **OpenAlex**. Results are cached between runs.
3. Topics are your tags from the sheet's `Tags` column (one *Topics*
   filter, colored chips; each tag's color follows its place in the
   dropdown list). Untagged papers have no topic.
4. It looks in the Google Drive PDF folder for files named `PR-076 …pdf` or
   `NPR-250 …pdf` and publishes a PDF only when the paper may be shared (see
   below). If the name also has the title (`NPR-250 Smith A - Title.pdf`) and that
   title belongs to a different paper than the number, the title wins, so PDFs stay
   with their papers when CV numbers shift (the Non-peer-reviewed tab was renumbered
   to match the CV on 2026-12-14). Renaming the files to the new numbers is optional. Each PDF is copied to Cloudflare R2
   (`img.alextowbin.com/pubs/`) under a neutral name.
5. It builds a static site in `_site/` and deploys it to GitHub Pages.

## Keeping it up to date (owner)

- **New paper:** add a row to the sheet as usual. It appears on the next build. The daily
  publications agent now does this itself: it gives each new paper the next CV number and
  In CV = Y, so it posts within the hour. A Journal of Pediatric Case Reports case that
  publishes before an earlier DOI gets the number after a saved one (e.g. 0129 → NPR-268
  while NPR-267 waits for 0128); after 14 days the agent asks you about the missing case.
- **Changing a CV number** (rare): just change it. The build recognizes the paper by its
  DOI, PMID or title, so its old page forwards to the new one, its New date stays, and media
  and award rows that still name the old number follow it (the build log says which rows to
  update).
- **New PDF:** drop it in the Drive folder, named with the CV number first
  (`PR-123 Author - Title.pdf`).
- **New media item or blog post:** add a row to the media sheet's *Tracker* tab
  (see [Media page](#media-page)).
- **After a build:** the run's summary page (Actions → the run) lists anything
  to look at: broken paper and media links, media pages that don't seem to name
  you (hidden until you put Y in *Verified*), media stories that look like
  they're about one of your papers (put its CV number in *Paper*), and papers
  with incomplete author lists.
- **Bio:** edit the sheet's *About* tab.
- **Publish now:** open the repo's **Actions** tab, choose **Build & deploy
  site**, then **Run workflow**.

### Optional sheet columns
Add any of these headers to either tab. Columns are found by name, so their
order doesn't matter.

| Column | Values | Effect |
|---|---|---|
| `PDF OK` | `Y` / `N` | `Y` posts the PDF even if it isn't detected as open access (for example, your accepted manuscript). `N` never posts it. |
| `Topics` | `Liver; Informatics` | Optional, older column: read as more tags. |
| `Hide` | `Y` | Leaves the row off the site. |
| `Title` | full title | Replaces the title from PubMed/Crossref and the shortened sheet title. |
| `Featured` | `Y` | Shows the paper under *Selected publications* (the strip shows a random six on each visit; all are listed via *All selected →*). |
| `Tags` | `Invited, Multicenter trial` | The paper's topics (multi-select dropdown in the sheet). Each tag is a choice in the *Topics* filter, quiet text in the list, a colored chip in the details, and a link on the paper page. The tag list is read from the sheet's Tags dropdown on every build, so to add a tag, just add it to the dropdown. (`config.json` `tags` is only a fallback if the dropdown can't be read.) Names not in the list are ignored with a warning in the build log. |
| `Authors` | `Smith A, Towbin AJ` | Optional. The full author list, used only when PubMed and Crossref have no record (filled from the CV for the Applied Radiology case reports). |
| `Trainee mentorship` | `Y` | Adds a *Mentor* badge and includes it in the *Formal mentor* filter (under *My role*). |
| `Article type` | `Review` | The paper's type (dropdown, one choice), next to Tags. **This is the final word**: filled in for every paper on 2026-12-16 (Whitepaper moved here from Tags). The list of types is read from this column's dropdown on every build, so to add a type, add it to the dropdown and pick it; it appears in the site's *Type* filter in dropdown order. A blank cell gets an automatic type (below), and the run summary lists those under *Article types to confirm*. |

**Article types** (the *Type* filter, the *Original research* quick filter, the details and
the paper page) come from the `Article type` column. Only when it's blank are they worked out
in this order: a `Whitepaper` tag
(which is a type, so it no longer shows as a topic); the title ("white paper", or
"guidelines", "recommendations", "consensus", "diagnostic criteria", unless the title reads
like a study, e.g. "Implementation of … guidelines"); PubMed's publication types (Review,
Systematic Review, Meta-Analysis, Case Reports, Practice Guideline, Consensus Development
Conference, Editorial, Comment, Letter, Preprint); preprint servers (medRxiv, Research
Square…); meeting abstracts (a "suppl" DOI); OpenAlex / Crossref types (review, editorial,
letter, book chapter); Applied Radiology and J Pediatr Case Rep cases; RadioGraphics as
Review; otherwise *Original research* (peer-reviewed) or *Other*.

The **Notes** column is never read or published.

### When a PDF is public
A PDF is posted only if the paper has an actual open license according to
OpenAlex (Creative Commons such as CC-BY, CC0, or public domain) or it has a
PMCID (it's in PubMed Central), or the row says `PDF OK` = Y. "Bronze" papers
(free to read on the publisher's site but with no license) and
"publisher-specific" access link to the journal. Having the file
in Drive (or *Free full text downloaded* = Y) isn't enough. `PDF OK` = N
always blocks it. Every other paper links to the journal, and a PDF that stops
qualifying is removed from R2 on the next build.

Per-journal exceptions in `config.json`:
- `share_pdf_journals`: journals whose PDFs you may share. They're posted as
  if `PDF OK` = Y (a row's `PDF OK` = N still wins). Currently *J Pediatr Case Rep* and *Appl Radiol*.

A paper without a posted PDF links to its **Article link** from the sheet
(or, if that's empty, its DOI or PubMed page). To fix a link that doesn't
work, change it in the sheet. If the journal page is gone for good, write
`none` in *Article link*: the paper then shows no journal link (its own page,
abstract and citation stay).

### Broken-link report
Each build checks the sheet's *Article link* URLs (each one about every three
days). Links that return 404 or point to a site that no longer exists appear
as warnings on the Actions run and in a table on the run's summary page. Links
that block robots or time out aren't reported.

### Author lists
Every author is shown, in the list and on each paper's page. The names come
from the paper's PubMed record (by PMID), or Crossref (by DOI) when PubMed has
none, or else from the sheet's optional **Authors** column (written as in the
CV: `Smith A, Towbin AJ, Jones B`). A paper with none of these shows only its
first author and you; those papers are listed under *Incomplete author lists*
on the run's summary page.

### Media page
`/media/` lists news coverage, interviews, podcasts and talks (*In the media*) and
your own posts (*Blog posts*), from a second, private sheet (secret
`PUBS_MEDIA_SHEET_ID`, shared with the service account as Viewer). It reads the
first tab (*Tracker*), columns A–E, plus **Verified** (F) and **Paper** (G), which you
fill in by hand, and **Role** (H), **Format** (I) and **Notes** (J):
- **Role** *Author* = your own blog post; a role with *not named* (e.g. *Research coverage,
  not named*) = a story you know doesn't name you; *Interviewed* sets the Interview type.
- **Format** sets the type (Video, Podcast, Webinar, Press release, Newsletter…).
- **Notes** is for you: it's never shown on the site. A note with *repost* keeps that row
  from taking the main link.
- **Verified** *Dead* or *Incorrect* leaves the row off the site (remembered by link too).
- Older rows can still carry these as a bracket note at the end of the title. **Title**, **URL**, **Publication or Website**, **Published Date**
(`Nov 11, 2026` or `2026-11-11`) and **Publication Year** (used when there's no date).
- A title ending in **(author)** is a blog post; everything else is media.
- A note in brackets at the end made only of words like *podcast, video,
  webinar, speaker, interview, press release, newsletter, mentioned, repost*
  is dropped from the shown title; those words (and the outlet, e.g. YouTube
  or SIIMcast) set the type label and the type chips. Other brackets, like
  *(RSNA 2025 interview)*, stay in the title.
- Rows with the same title (a repost, or the same story on two sites) show
  once, with **Also at** links. Rows marked *repost* never take the main link.
- Rows without an http(s) link, and *Title not recorded…* rows, are skipped.
- **Top of *In the media***: one **Featured** card, then a **Watch** row of
  12 YouTube videos picked at random on each visit from all of them, then a
  **Listen** row: matching cards (no pictures) for podcasts that aren't on
  YouTube, newest first, each opening the episode. Podcasts on YouTube play in Watch. Videos play on the page (YouTube's
  privacy-enhanced player, loaded only when tapped). Below, the full year list
  with search and type chips; *Blog posts* is the list only.
- The featured card is a **random item with a picture from the past year** (if there's none, a
  random one from the year before the newest item), picked again on each visit.
- Only items with a picture are featured (none with a picture: no card).
- **As featured in**: at the head of *All coverage*, just above the search, the 8
  outlets with the most coverage as a row of names (no counts); tap one to filter
  the list below to it (it stays highlighted; tap again to clear).
  Outlets are grouped by the name before any brackets (*YouTube (SIIM)* counts as
  YouTube). Your own channels, platforms and reposts are left out: `config.json`
  `press_skip` (names starting with any of them; default your department blog,
  Cincinnati Children's, YouTube, SIIM, PR Newswire, GlobeNewswire, Virtus, Vega).
- **Research**: stories linked to one of your papers (the **Paper** column) get the
  *Research* type, so the *Research* chip shows just those, each with *Read the paper*.
- **Paper suggestions**: for stories with no Paper yet, each build looks on the story's
  page for a DOI or PubMed link to one of your papers, or the paper's full title, and
  lists likely matches in the run summary (*Media stories that look like they're about a
  paper*). Nothing is linked until you put the CV number (e.g. `PR-123`) in column G. A story
  that matches two papers can take both (`PR-38, PR-88`): each paper gets the badge.
  A page is looked at once; one with no match is looked at again after 30 days. Like
  Verified, a Paper value is remembered by link even if the column is later cleared;
  write `none` to unlink a story.
- **Filters** above the list: search, type chips, an outlet menu and a year menu
  (their counts follow the other filters, so every choice shows something), and
  *Clear all ×* when anything is set.
- **Broken links**: each build checks the media links, *Also at* links included
  (cached for days, like the paper links). A link that returns 404 or whose site is
  gone is left off the Media page and listed in the run summary; if an entry's main
  link is gone but an *Also at* link works, the entry moves to that link.
  A link that redirects to the site's home page (the article was removed) counts as gone.
- **Name check**: links not marked **Verified** are opened once and searched for the
  surname from `author_names`. Sites that turn away automated visits are read from the Internet Archive's latest copy instead. A page with the name is confirmed for good and never
  checked again. Pages without it, and pages that block automated visits, are listed
  in the run summary (rechecked every 30 days) until you check them yourself and put
  **Y** in the row's **Verified** column (F). The build remembers a Y by link, for
  good, so it survives the column being wiped or the rows being re-sorted; put **N**
  to take it back. The sheet's filter covers A:J, so sorting moves every column with its row.
  A page that loads but doesn't name you is **left off the Media page** (it's likely the
  wrong link), unless its title says "not named" (research coverage you know doesn't
  mention you) or it's marked Verified. Pages that block the check stay on the page.
- **Videos for search engines**: each dated video is described in the page's
  structured data (schema.org VideoObject), so Google can list it with its thumbnail.
- Optional columns: **Verified** (Y: you checked the page by hand; remembered by link even if later cleared; N undoes it), **Featured** (Y: only those rows are picked from, at random;
  N: never featured), **Paper** (column G; the paper's CV number, e.g. `PR-123`, or several for a story about
  more than one paper, e.g. `PR-38, PR-88`, and each of them counts: the row gets
  a *Read the paper* link and the *Research* type, the paper gets an *In the news* badge
  and its page lists the story; remembered by link, `none` unlinks), **Quote** (shown on the featured card in quotes;
  otherwise the article's own one-line summary) and **Image** (an https picture
  for the featured card; otherwise the video's thumbnail or the article's own
  preview image).
- Pictures are downloaded once (kept between builds in the Actions cache, so a
  build only fetches new ones), cropped to 16:9, re-encoded (no metadata) and
  served from this site, with one blue tint so they look like a set.
  If a picture can't be fetched the card is shown without it.
- Without the secret, or if the sheet can't be read, there's no Media page or
  link (the build log says why) and the rest of the site builds as usual.

## Privacy
The sheet IDs, the Drive folder ID and the Google key exist only as **GitHub
repo secrets**. They are never in the code, the config, the logs or the built
site. The site doesn't show Drive file names or IDs.

| Secret | What |
|---|---|
| `GOOGLE_SERVICE_ACCOUNT` | the whole JSON key file of a Google service account |
| `PUBS_SHEET_ID` | the long ID in the sheet's URL, between `/d/` and `/edit` |
| `PUBS_DRIVE_FOLDER` | the ID at the end of the PDF folder's URL |
| `PUBS_MEDIA_SHEET_ID` | the media sheet's ID (Media page; optional) |
| `R2_ACCOUNT_ID`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `R2_BUCKET` | same values as the photo site |

## One-time setup (done)

Kept for reference, in case the site ever has to be set up again.

1. **Google service account** (a robot login for the build; it doesn't expire):
   1. At https://console.cloud.google.com create a project (for example,
      *alextowbin-publications*).
   2. Go to **APIs & Services → Library** and enable the **Google Sheets API**
      and the **Google Drive API**.
   3. Go to **IAM & Admin → Service Accounts → Create service account**. Name
      it `publications-site` and give it no roles. Click **Done**.
   4. Open the account, go to **Keys → Add key → Create new key → JSON**, and
      save the file it downloads.
   5. Copy the account's email address (`…@….iam.gserviceaccount.com`). Share
      the **sheet** and the **PDF folder** with it as **Viewer**, the same way
      you'd share with a person.
2. **GitHub secrets:** in this repo, go to **Settings → Secrets and variables
   → Actions → New repository secret** and add the secrets in the table above.
   For `GOOGLE_SERVICE_ACCOUNT`, paste the whole JSON file. Then delete the
   downloaded key file.
3. **Pages:** free GitHub Pages needs the repo to be **public** (it is). Go to
   **Settings → Pages**, set **Source** to **GitHub Actions**, and set the
   **Custom domain** to `publications.alextowbin.com`.
4. **DNS (Cloudflare):** add a `CNAME` record named `publications` that points
   to `towbinaj.github.io`, set to **DNS only** (grey cloud). When GitHub
   shows the certificate, turn on **Enforce HTTPS**.
5. Push to `main`. The first build runs automatically.

## Awards tab
The publications sheet's **Awards** tab lists every award from the CV, one row per award
(an award won in several years gets a row per year):

| Column | Example | What it does |
|---|---|---|
| `Year` | `2015` | Shown after the award. |
| `Award` | `RadioGraphics Publication Award` | Required; rows without it are skipped. |
| `Organization` | `RSNA` | Shown with the year. |
| `Work` | `Hereditary Pediatric Renal Cystic Disorders…` | The exhibit, abstract or talk the award was for, as in the CV. Not shown; used to find the paper. |
| `Recipient` | `E. Smith` | For awards a trainee received: shown as *Awarded to E. Smith*. |
| `Details` | `With Distinction` | Shown after the year. |
| `Paper` | `PR-85` or `PR-85, PR-90` | Links the award to those papers (*Award-winning* badge, *Awards* list). `none` = never link. |
| `Link` | `https://pubs.rsna.org/doi/10.1148/radiol.219030` | Optional page that shows the award (a winners list, a news story). The award's name links to it. http(s) only. |

A paper can have any number of awards. Only the **Paper** column links an award to a
paper (CV numbers, like the media sheet). For an award with an empty **Paper**, each build
compares its **Work** with your papers' titles and lists close matches in the run summary
under *Awards*; put the CV number in **Paper** to link it. The run summary also lists Paper
numbers that aren't in the sheet. Awards not tied to a paper (Fellow, Best Doctor, reviewer
awards) stay in the tab with **Paper** empty; the site doesn't show them yet.

## Linking the other alextowbin.com sites (later)
The fixed top bar has a hidden slot for links to your other sites. Fill in
`config.json` and the links appear, and your name in the bar links to `home_url`:

```json
"home_url": "https://alextowbin.com/",
"sites": [{"name": "Photography", "url": "https://photo.alextowbin.com/"},
          {"name": "Publications", "url": "https://publications.alextowbin.com/"}]
```

## Development
```
pip install -r requirements.txt pytest
python -m pytest -q tests              # offline; CI runs it before every build
node tests/cite.test.js                # citation formats
python scripts/build.py --demo 150     # synthetic data, no network or secrets
python -m http.server -d _site 8000
```
`python scripts/build.py --rows rows.json --offline` builds from a local
export of the sheet: `{"Peer-reviewed": [[header…], [row…]…], …}`. Keep that
file out of the repo.

Citation data comes from PubMed (NLM), Crossref and OpenAlex (CC0). Fonts are
Geist and Instrument Serif (SIL OFL, `site/fonts/OFL.txt`). Profile icons are
from Academicons (SIL OFL) and Font Awesome (CC BY 4.0); see
`site/ICONS-LICENSE.txt`. The world map is from Natural Earth (public domain).
