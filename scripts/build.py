#!/usr/bin/env python3
"""Build publications.alextowbin.com into _site/.

Pipeline (each run, hourly in CI):
  1. Read the publication list from the owner's Google Sheet (two tabs:
     peer-reviewed and non-peer-reviewed). Keep rows with "In CV" = Y.
  2. Fill in full titles, authors, abstracts and MeSH terms from PubMed (by
     PMID) or Crossref (by DOI); citation counts and open-access status from
     OpenAlex. Results are cached in .cache/meta.json between runs.
  3. Topics = the owner's tags (the sheet's "Tags" dropdown column; the
     choices come from the dropdown itself). Untagged papers have none.
  4. List the owner's Drive folder of PDFs (named PR-076 …, NPR-250 …), and
     publish a PDF only when the paper may be shared (open access, in PMC,
     or marked "PDF OK" = Y in the sheet). Allowed PDFs are copied to
     Cloudflare R2 under neutral names; everything else links to the journal.
  5. Write the static site: index.html, p/<id>/ pages, pubs.json, sitemap, feed, robots, 404.

PRIVACY: the sheet ID, the Drive folder ID and the Google key come only from
the environment (repo secrets PUBS_SHEET_ID, PUBS_DRIVE_FOLDER,
GOOGLE_SERVICE_ACCOUNT, and PUBS_MEDIA_SHEET_ID for the Media page). Never print, write or publish them, or any Drive
file ID or name. The sheet's Notes column is never published.

Usage:
  python scripts/build.py                 # real build (needs the secrets)
  python scripts/build.py --demo 120      # synthetic data, no network
  python scripts/build.py --rows rows.json [--offline]   # local sheet export
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import math
import os
import random
import re
import shutil
import sys
import time
import xml.etree.ElementTree as ET
from datetime import date, datetime, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
SITE = ROOT / "site"
OUT = ROOT / "_site"
CACHE = ROOT / ".cache"
META_CACHE = CACHE / "meta.json"

UA = "alextowbin-publications-site/1.0 (static site build)"
TOOL = "alextowbin-publications"
HTTP_TIMEOUT = 40

# How long cached lookups stay fresh (seconds).
META_TTL = 30 * 86400      # PubMed / Crossref records rarely change
CITES_TTL = 20 * 3600      # OpenAlex citation counts: about once a day

KINDS = {"peer": "PR", "other": "NPR"}


def log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def warn(msg: str) -> None:
    # "::warning::" lines show on the GitHub Actions run summary.
    print(f"::warning::{msg}", flush=True)


# ---------------------------------------------------------------- config

def load_config() -> dict:
    cfg = json.loads((ROOT / "config.json").read_text())
    cfg.setdefault("author_names", ["Towbin AJ", "Towbin A"])
    cfg.setdefault("sites", [])
    cfg.setdefault("tabs", {"Peer-reviewed": "peer", "Non-peer-reviewed": "other"})
    return cfg


# ---------------------------------------------------------------- sheet rows

def _norm_header(h: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(h).lower()).strip()


# Sheet column (normalized header) -> field. Matched by name, so columns can
# be reordered or added in the sheet. "notes" is deliberately absent.
COLUMNS = {
    "cv item": "n", "cv item #": "n", "pmid": "pmid", "pmcid": "pmcid", "doi": "doi",
    "first author": "first_author", "author position": "position", "short title": "short_title",
    "title": "title", "journal": "journal", "status": "status", "epub date": "epub",
    "final citation": "citation", "in cv": "in_cv",
    "free full text downloaded": "free_text", "article link doi or journal site": "link",
    "article link": "link", "topics": "topics", "pdf ok": "pdf_ok", "hide": "hide",
    "show on site": "show", "trainee mentorship": "trainee", "trainee": "trainee", "featured": "featured", "tags": "tags",
    "authors": "authors_sheet", "article type": "atype", "publication type": "atype",
}


def yes(v) -> bool:
    return str(v or "").strip().lower() in {"y", "yes", "true", "1", "x", "✓"}


def no(v) -> bool:
    return str(v or "").strip().lower() in {"n", "no", "false", "0"}


def role_of(position: str) -> str:
    p = (position or "").strip().lower()
    if p.startswith("first") or p in {"sole", "only", "single"}:
        return "first"
    if p.startswith("last") or p.startswith("senior"):
        return "senior"
    return "co"


def year_of(*texts: str) -> int | None:
    for t in texts:
        m = re.search(r"\b(19[5-9]\d|20\d\d)\b", t or "")
        if m:
            return int(m.group(1))
    return None


def google_id(v: str) -> str:
    """The bare ID from a secret that may hold a full Google address or a
    trailing '?usp=sharing': '/d/<id>' (sheet), '/folders/<id>' (folder),
    or the ID itself."""
    v = (v or "").strip()
    m = re.search(r"/(?:d|folders)/([A-Za-z0-9_-]{10,})", v)
    if m:
        return m.group(1)
    return re.split(r"[?#/\s]", v, maxsplit=1)[0]


def clean_doi(v: str) -> str:
    v = (v or "").strip()
    v = re.sub(r"^(https?://(dx\.)?doi\.org/|doi:\s*)", "", v, flags=re.I)
    return v if re.match(r"^10\.\d{4,9}/\S+$", v) else ""


def clean_pmid(v: str) -> str:
    v = str(v or "").strip()
    return v if re.fullmatch(r"\d{1,9}", v) else ""


def clean_pmcid(v: str) -> str:
    v = str(v or "").strip().upper()
    return v if re.fullmatch(r"PMC\d{3,10}", v) else ""


def safe_url(v: str) -> str:
    v = (v or "").strip()
    return v if re.match(r"^https?://[^\s\"'<>]+$", v) else ""


def parse_rows(values: list[list[str]], kind: str) -> list[dict]:
    """One sheet tab (header row first) -> publication records."""
    if not values:
        return []
    header = [COLUMNS.get(_norm_header(h)) for h in values[0]]
    out = []
    for raw in values[1:]:
        row: dict[str, str] = {}
        for i, field in enumerate(header):
            if field and i < len(raw) and field not in row:
                row[field] = str(raw[i]).strip()
        n = row.get("n", "")
        if not re.fullmatch(r"\d{1,5}", n):
            continue
        if "in_cv" in row and not yes(row["in_cv"]):
            continue
        if yes(row.get("hide")) or ("show" in row and row["show"] and no(row["show"])):
            continue
        short = re.sub(r"\s*(\.\.\.|…)$", "", row.get("short_title", ""))
        rec = {
            "id": f"{KINDS[kind].lower()}-{int(n)}",
            "kind": kind,
            "n": int(n),
            "title": row.get("title") or short,
            "title_short": bool(not row.get("title") and re.search(r"(\.\.\.|…)$", row.get("short_title", ""))),
            "first_author": row.get("first_author", ""),
            "role": role_of(row.get("position", "")),
            "journal": row.get("journal", ""),
            "status": row.get("status", ""),
            "citation": row.get("citation", ""),
            "epub": row.get("epub", ""),
            "year": year_of(row.get("citation", ""), row.get("epub", "")),
            "pmid": clean_pmid(row.get("pmid")),
            "pmcid": clean_pmcid(row.get("pmcid")),
            "doi": clean_doi(row.get("doi")),
            "link": safe_url(row.get("link")),
            # "none" in Article link: the journal page is gone, show no journal link.
            "no_link": (row.get("link") or "").strip().lower() in ("none", "no link"),
            "free_text": yes(row.get("free_text")),
            "pdf_ok": "yes" if yes(row.get("pdf_ok")) else ("no" if no(row.get("pdf_ok")) else ""),
            "topics_override": [t.strip() for t in re.split(r"[;,]", row.get("topics", "")) if t.strip()],
            "trainee": yes(row.get("trainee")),
            "featured": yes(row.get("featured")),
            "tags_raw": [t.strip() for t in re.split(r"[;,]", row.get("tags", "")) if t.strip()],
            "atype_sheet": (row.get("atype") or "").strip(),
            # Optional Authors column ("Smith A, Towbin AJ"): used when PubMed and
            # Crossref have no record (owner filled it from the CV, 2026-12-05).
            "authors_sheet": [a.strip()[:80] for a in re.split(r"[;,]", row.get("authors_sheet", "")) if a.strip()][:300],
        }
        out.append(rec)
    return out


# ---------------------------------------------------------------- Google APIs

def google_session(env=os.environ) -> requests.Session | None:
    """Authorized session for the Sheets + Drive APIs from the service-account
    key in GOOGLE_SERVICE_ACCOUNT (JSON). None if not configured."""
    raw = (env.get("GOOGLE_SERVICE_ACCOUNT") or "").strip()
    if not raw:
        return None
    from google.oauth2 import service_account  # only needed in CI
    from google.auth.transport.requests import Request
    info = json.loads(raw)
    creds = service_account.Credentials.from_service_account_info(
        info, scopes=["https://www.googleapis.com/auth/spreadsheets.readonly",
                      "https://www.googleapis.com/auth/drive.readonly"])
    creds.refresh(Request())
    s = requests.Session()
    s.headers.update({"Authorization": f"Bearer {creds.token}", "User-Agent": UA})
    return s


def read_sheet(gs: requests.Session, sheet_id: str, tabs: dict) -> dict[str, list[list[str]]]:
    params = [("ranges", f"'{t}'!A1:AZ5000") for t in tabs] + [("majorDimension", "ROWS")]
    r = gs.get(f"https://sheets.googleapis.com/v4/spreadsheets/{sheet_id}/values:batchGet",
               params=params, timeout=HTTP_TIMEOUT)
    if r.status_code != 200:
        # Status only: the URL contains the (secret) sheet ID.
        raise SystemExit(f"Couldn't read the publications sheet (HTTP {r.status_code}). "
                         "Is it shared with the service account's email (Viewer)?")
    ranges = r.json().get("valueRanges", [])
    return {t: (ranges[i].get("values", []) if i < len(ranges) else []) for i, t in enumerate(tabs)}


def read_bio(gs: requests.Session, sheet_id: str, tab: str) -> list[str] | None:
    """Bio for the About page: column A of the sheet's About tab, one paragraph per cell.
    None if the tab can't be read (missing tab: config.json "bio" is used)."""
    r = gs.get(f"https://sheets.googleapis.com/v4/spreadsheets/{sheet_id}/values/'{tab}'!A1:A40",
               params={"majorDimension": "ROWS"}, timeout=HTTP_TIMEOUT)
    if r.status_code != 200:
        warn(f"Couldn't read the sheet's {tab} tab (HTTP {r.status_code}); using config.json bio.")
        return None
    return clean_bio(r.json().get("values", []))


def read_awards(gs: requests.Session, sheet_id: str, tab: str) -> list[list[str]] | None:
    """The sheet's Awards tab (header row first). None if it can't be read (no tab: no awards)."""
    r = gs.get(f"https://sheets.googleapis.com/v4/spreadsheets/{sheet_id}/values/'{tab}'!A1:L1000",
               params={"majorDimension": "ROWS"}, timeout=HTTP_TIMEOUT)
    if r.status_code != 200:
        warn(f"Couldn't read the sheet's {tab} tab (HTTP {r.status_code}); no awards shown.")
        return None
    return r.json().get("values", [])


def col_letter(i: int) -> str:
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def tag_options_from(meta: dict) -> list[str]:
    """Dropdown choices (ONE_OF_LIST) from a spreadsheets.get response, in order, no repeats."""
    out = []
    for sh in meta.get("sheets", []):
        for block in sh.get("data", []):
            for row in block.get("rowData", []):
                for cell in row.get("values", []):
                    cond = (cell.get("dataValidation") or {}).get("condition") or {}
                    if cond.get("type") == "ONE_OF_LIST":
                        for v in cond.get("values", []):
                            t = re.sub(r"\s+", " ", str(v.get("userEnteredValue", ""))).strip()
                            if t and t.lower() not in {o.lower() for o in out}:
                                out.append(t[:40])
    return out


def read_dropdown_options(gs: requests.Session, sheet_id: str, tabs: dict[str, list[list[str]]],
                          names: tuple[str, ...], label: str) -> list[str]:
    """The choices in each tab's dropdown (row 2) of the column called one of `names`."""
    ranges = []
    for tab, rows in tabs.items():
        header = [_norm_header(h) for h in (rows[0] if rows else [])]
        col = next((header.index(n) for n in names if n in header), None)
        if col is not None:
            ranges.append(("ranges", f"'{tab}'!{col_letter(col)}2"))
    if not ranges:
        return []
    r = gs.get(f"https://sheets.googleapis.com/v4/spreadsheets/{sheet_id}",
               params=ranges + [("includeGridData", "true"), ("fields", "sheets.data.rowData.values.dataValidation")],
               timeout=HTTP_TIMEOUT)
    if r.status_code != 200:
        warn(f"Couldn't read the {label} dropdown (HTTP {r.status_code}); using the built-in list.")
        return []
    return tag_options_from(r.json())


def read_tag_options(gs: requests.Session, sheet_id: str, tabs: dict[str, list[list[str]]]) -> list[str]:
    """The owner's tag list = the choices in each tab's Tags dropdown (row 2)."""
    return read_dropdown_options(gs, sheet_id, tabs, ("tags",), "Tags")


REQUIRED_HEADERS = {"tags": ("tags",), "Article type": ("article type", "publication type")}


def check_headers(tabs: dict[str, list[list[str]]]) -> list[str]:
    """Missing column headers (an erased header cell makes the build silently skip the
    column; happened 2026-12-18). Returns "Tab: Column" strings and warns for each."""
    missing = []
    for tab, rows in tabs.items():
        header = {_norm_header(h) for h in (rows[0] if rows else [])}
        for label, names in REQUIRED_HEADERS.items():
            if not header & set(names):
                missing.append(f"{tab}: {label.capitalize() if label == 'tags' else label}")
    for m in missing:
        warn(f"The {m} column header is missing (row 1 is blank or renamed); that column is ignored until it's back.")
    return missing


def read_type_options(gs: requests.Session, sheet_id: str, tabs: dict[str, list[list[str]]]) -> list[str]:
    """The owner's article types = the choices in each tab's Article type dropdown (row 2);
    adding a choice there adds it to the site (owner asked, 2026-12-16)."""
    return read_dropdown_options(gs, sheet_id, tabs, ("article type", "publication type"), "Article type")


PDF_NAME = re.compile(r"^\s*(N?PR)[\s_-]*0*(\d{1,5})(?!\d)", re.I)


def pdf_id(name: str) -> str | None:
    """'PR-076 Schwimmer JB - ….pdf' -> 'pr-76'; 'NPR-250 …' -> 'npr-250'."""
    m = PDF_NAME.match(name or "")
    if not m or not name.lower().endswith(".pdf"):
        return None
    return f"{m.group(1).lower()}-{int(m.group(2))}"


def list_drive_pdfs(gs: requests.Session, folder: str) -> dict[str, dict]:
    """Publication id -> {fid, md5, size} for PDFs directly in the folder."""
    out: dict[str, dict] = {}
    token = None
    while True:
        params = {"q": f"'{folder}' in parents and trashed = false and mimeType = 'application/pdf'",
                  "fields": "nextPageToken, files(id, name, md5Checksum, size, modifiedTime)",
                  "pageSize": 1000, "supportsAllDrives": "true", "includeItemsFromAllDrives": "true"}
        if token:
            params["pageToken"] = token
        r = gs.get("https://www.googleapis.com/drive/v3/files", params=params, timeout=HTTP_TIMEOUT)
        if r.status_code != 200:
            warn(f"Couldn't list the PDF folder (HTTP {r.status_code}). Is it shared with the service account?")
            return out
        data = r.json()
        for f in data.get("files", []):
            pid = pdf_id(f.get("name", ""))
            if not pid:
                continue
            prev = out.get(pid)
            if prev and prev["modified"] >= f.get("modifiedTime", ""):
                continue  # two files for one paper: newest wins
            out[pid] = {"fid": f["id"], "md5": f.get("md5Checksum") or hashlib.md5(f["id"].encode()).hexdigest(),
                        "size": int(f.get("size") or 0), "modified": f.get("modifiedTime", ""), "name": f.get("name", "")}
        token = data.get("nextPageToken")
        if not token:
            return out


def pdf_name_parts(name: str) -> tuple[str, str]:
    """'NPR-258 Le BI - Biliary Rhabdomyosarcoma.pdf' -> ('Le BI', 'Biliary Rhabdomyosarcoma'); ('', '') if
    the name has no ' - ' title."""
    m = re.match(r"^\s*N?PR[-_ ]?\d+\s+(.*?)\s+-\s+(.+?)(?:\.pdf)?\s*$", name or "", re.I)
    return (m.group(1), m.group(2)) if m else ("", "")


def pdf_title_score(file_key: str, paper_key: str) -> float:
    from difflib import SequenceMatcher
    if not file_key or not paper_key:
        return 0.0
    if file_key == paper_key:
        return 1.0
    if len(file_key) >= 12 and paper_key.startswith(file_key):  # file names cut long titles short
        return 0.97
    return SequenceMatcher(None, file_key, paper_key).ratio()


def match_pdfs_by_title(drive: dict[str, dict], items: list[dict]) -> tuple[dict[str, dict], list[tuple]]:
    """A PDF goes to the paper its file-name title matches, when that is a different paper
    than its number says: the sheet was renumbered to match the CV (owner, 2026-12-14) and
    the Drive files keep their old numbers. Same kind only (PR / NPR); ties go to the same
    first author, then the nearest number. Names without a title, or no clear match: the number wins."""
    by_kind: dict[str, list[tuple[dict, str]]] = {}
    for it in items:
        by_kind.setdefault(it["id"].split("-")[0], []).append((it, title_key(it.get("title", ""))))
    ids = {it["id"]: it for it in items}
    out: dict[str, dict] = {}
    moved = []
    for pid, f in drive.items():
        author, title = pdf_name_parts(f.get("name", ""))
        target = pid
        fk = title_key(title)
        if fk:
            kind, num = pid.split("-")[0], int(pid.split("-")[1])
            scored = [(pdf_title_score(fk, k), it) for it, k in by_kind.get(kind, [])]
            best = max((sc for sc, _ in scored), default=0.0)
            own = pdf_title_score(fk, title_key(ids[pid]["title"])) if pid in ids else 0.0
            if best >= 0.9 and own < best:
                sur = (author.split() or [""])[0].lower()
                cands = [it for sc, it in scored if sc >= best - 1e-9]
                cands.sort(key=lambda it: (not (sur and str(it.get("first_author", "")).lower().startswith(sur)),
                                           abs(it["n"] - num)))
                target = cands[0]["id"]
        if target != pid:
            moved.append((pid, target))
        prev = out.get(target)
        if prev and prev["modified"] >= f["modified"]:
            continue
        out[target] = f
    return out, moved


def download_drive_file(gs: requests.Session, fid: str) -> bytes | None:
    r = gs.get(f"https://www.googleapis.com/drive/v3/files/{fid}",
               params={"alt": "media", "supportsAllDrives": "true"}, timeout=120)
    if r.status_code != 200 or not r.content.startswith(b"%PDF"):
        return None
    return r.content


def find_portrait(gs: requests.Session, folder: str) -> dict | None:
    """The newest image named portrait… (e.g. Portrait.jpg) directly in the Drive folder."""
    params = {"q": f"'{folder}' in parents and trashed = false and mimeType contains 'image/' and name contains 'portrait'",
              "fields": "files(id, md5Checksum, modifiedTime)", "orderBy": "modifiedTime desc", "pageSize": 5,
              "supportsAllDrives": "true", "includeItemsFromAllDrives": "true"}
    r = gs.get("https://www.googleapis.com/drive/v3/files", params=params, timeout=HTTP_TIMEOUT)
    if r.status_code != 200:
        warn(f"Couldn't look for a portrait in the Drive folder (HTTP {r.status_code}).")
        return None
    files = r.json().get("files", [])
    return files[0] if files else None


def download_portrait(gs: requests.Session, fid: str) -> bytes | None:
    r = gs.get(f"https://www.googleapis.com/drive/v3/files/{fid}",
               params={"alt": "media", "supportsAllDrives": "true"}, timeout=120)
    return r.content if r.status_code == 200 and len(r.content) < 40_000_000 else None


PORTRAIT_PX = 360  # shown at up to 180 css px; 1x and 2x files


PORTRAIT_FILE = "alex-towbin-portrait"  # published as about/<name>.jpg and <name>@2x.jpg


def make_portrait(data: bytes, name: str = "") -> tuple[bytes, bytes] | None:
    """Square-crop, resize and re-encode the portrait (1x, 2x JPEGs). Location, camera
    and every other tag are dropped; only the photographer credit (Artist, Copyright)
    is kept, and the description names the person."""
    from io import BytesIO
    from PIL import Image, ImageOps
    try:
        src = Image.open(BytesIO(data))
        old = src.getexif()
        im = ImageOps.exif_transpose(src).convert("RGB")
    except Exception:
        return None
    exif = Image.Exif()
    for tag in (0x013B, 0x8298):  # Artist, Copyright: credit the photographer
        v = str(old.get(tag) or "").strip()
        if v:
            exif[tag] = v[:200]
    if name:
        exif[0x010E] = f"Portrait of {name}"  # ImageDescription
    side = min(im.size)
    left, top = (im.width - side) // 2, max(0, (im.height - side) // 3)  # keep a little more of the top (the face)
    im = im.crop((left, top, left + side, top + side))
    out = []
    for px in (PORTRAIT_PX // 2, PORTRAIT_PX):
        b = BytesIO()
        im.resize((px, px), Image.LANCZOS).save(b, "JPEG", quality=86, optimize=True, progressive=True, exif=exif)
        out.append(b.getvalue())
    return out[0], out[1]


def dropbox_direct(url: str) -> str | None:
    """A Dropbox share link as a direct download (dl=1). https Dropbox links only."""
    if not re.match(r"^https://(www\.)?dropbox\.com/", url or ""):
        return None
    u = re.sub(r"([?&])dl=0", r"\1dl=1", url)
    return u if "dl=1" in u else u + ("&" if "?" in u else "?") + "dl=1"


def portrait_img(cfg: dict, root: str = "") -> str:
    """The portrait's <img>, or nothing without a portrait. `root` is the path to about/."""
    if not cfg.get("_portrait"):
        return ""
    src, px = f"{root}{PORTRAIT_FILE}", PORTRAIT_PX // 2
    return (f'<img class="portrait" src="{src}.jpg" srcset="{src}.jpg 1x, {src}@2x.jpg 2x" '
            f'width="{px}" height="{px}" alt="Portrait of {esc(cfg["name"])}">')


def header_line(cfg: dict, key: str) -> str:
    """A text line of the main page's header; a list in config.json gives one line per entry."""
    v = cfg.get(key) or []
    lines = [esc(x) for x in ([v] if isinstance(v, str) else v) if x]
    return f'<p class="{key}">' + "".join(f"<span>{x}</span>" for x in lines) + "</p>" if lines else ""


def fetch_portrait_url(url: str) -> bytes | None:
    direct = dropbox_direct(url)
    if not direct:
        warn("portrait_url must be a Dropbox share link (https://www.dropbox.com/…).")
        return None
    try:
        r = requests.get(direct, headers={"User-Agent": UA}, timeout=60)
    except requests.RequestException as e:
        warn(f"Couldn't download the portrait ({type(e).__name__}).")
        return None
    if r.status_code != 200 or len(r.content) > 40_000_000:
        warn(f"Couldn't download the portrait (HTTP {r.status_code}).")
        return None
    return r.content


# ---------------------------------------------------------------- metadata cache

class Cache:
    def __init__(self, path: Path | None = None, now: float | None = None):
        self.path = path or META_CACHE
        self.now = now or time.time()
        try:
            self.data = json.loads(self.path.read_text())
        except (OSError, ValueError):
            self.data = {}

    def get(self, key: str, ttl: float):
        e = self.data.get(key)
        if e and self.now - e.get("t", 0) < ttl:
            return e.get("v")
        return None

    def stale(self, key: str):
        e = self.data.get(key)
        return e.get("v") if e else None

    def put(self, key: str, value) -> None:
        self.data[key] = {"t": self.now, "v": value}

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.data, separators=(",", ":")))


def http(method: str, url: str, **kw) -> requests.Response | None:
    kw.setdefault("timeout", HTTP_TIMEOUT)
    kw.setdefault("headers", {})["User-Agent"] = UA
    for attempt in range(3):
        try:
            r = requests.request(method, url, **kw)
        except requests.RequestException:
            r = None
        if r is not None and r.status_code < 500 and r.status_code != 429:
            return r
        time.sleep(1.5 * (attempt + 1))
    return r


# ---------------------------------------------------------------- PubMed

def _text(el) -> str:
    return re.sub(r"\s+", " ", "".join(el.itertext())).strip() if el is not None else ""


def parse_pubmed_xml(xml: str) -> dict[str, dict]:
    """efetch XML -> {pmid: record}."""
    out = {}
    root = ET.fromstring(xml)
    for art in root.iter("PubmedArticle"):
        mc = art.find("MedlineCitation")
        pmid = _text(mc.find("PMID"))
        a = mc.find("Article")
        authors = []
        for au in a.findall("AuthorList/Author"):
            if au.find("CollectiveName") is not None:
                authors.append(_text(au.find("CollectiveName")))
                continue
            last, ini = _text(au.find("LastName")), _text(au.find("Initials"))
            if last:
                authors.append(f"{last} {ini}".strip())
        abstract = []
        for t in a.findall("Abstract/AbstractText"):
            txt = _text(t)
            if txt:
                abstract.append({"label": (t.get("Label") or "").title() if t.get("Label") else "", "text": txt})
        j = a.find("Journal")
        ji = j.find("JournalIssue") if j is not None else None
        pd = ji.find("PubDate") if ji is not None else None
        year = year_of(_text(pd.find("Year")) if pd is not None else "", _text(pd.find("MedlineDate")) if pd is not None else "")
        if not year:
            year = year_of(_text(a.find("ArticleDate/Year")))
        mesh = [_text(d) for d in mc.findall("MeshHeadingList/MeshHeading/DescriptorName")]
        kws = [_text(k) for k in mc.findall("KeywordList/Keyword")]
        ids = {i.get("IdType"): _text(i) for i in art.findall("PubmedData/ArticleIdList/ArticleId")}
        types = [_text(t) for t in a.findall("PublicationTypeList/PublicationType")]
        out[pmid] = {
            "title": re.sub(r"\.$", "", _text(a.find("ArticleTitle"))),
            "authors": authors,
            "abstract": abstract,
            "journal": _text(j.find("ISOAbbreviation")) if j is not None else "",
            "journal_full": _text(j.find("Title")) if j is not None else "",
            "volume": _text(ji.find("Volume")) if ji is not None else "",
            "issue": _text(ji.find("Issue")) if ji is not None else "",
            "pages": _text(a.find("Pagination/MedlinePgn")),
            "year": year,
            "mesh": mesh,
            "keywords": kws,
            "doi": clean_doi(ids.get("doi", "")),
            "pmcid": clean_pmcid(ids.get("pmc", "")),
            "types": types,
        }
    return out


def fetch_pubmed(pmids: list[str], cache: Cache) -> dict[str, dict]:
    out, todo = {}, []
    for p in pmids:
        v = cache.get(f"pm:{p}", META_TTL)
        if v is not None:
            out[p] = v
        else:
            todo.append(p)
    for i in range(0, len(todo), 200):
        batch = todo[i:i + 200]
        r = http("POST", "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi",
                 data={"db": "pubmed", "id": ",".join(batch), "retmode": "xml", "tool": TOOL})
        if r is None or r.status_code != 200:
            warn(f"PubMed lookup failed for {len(batch)} papers; using cached or sheet data.")
            for p in batch:
                if cache.stale(f"pm:{p}"):
                    out[p] = cache.stale(f"pm:{p}")
            continue
        try:
            got = parse_pubmed_xml(r.text)
        except ET.ParseError:
            got = {}
        for p, rec in got.items():
            cache.put(f"pm:{p}", rec)
            out[p] = rec
        time.sleep(0.4)  # NCBI: max 3 requests/second without a key
    return out


# ---------------------------------------------------------------- Crossref

def strip_tags(s: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s or ""))).strip()


def parse_crossref(msg: dict) -> dict:
    authors = []
    for a in msg.get("author", []):
        fam = a.get("family") or a.get("name") or ""
        ini = "".join(p[0] for p in re.split(r"[\s.-]+", a.get("given", "")) if p)
        if fam:
            authors.append(f"{fam} {ini.upper()}".strip())
    parts = (msg.get("published-print") or msg.get("published-online") or msg.get("issued") or {}).get("date-parts") or [[None]]
    abstract = strip_tags(msg.get("abstract", ""))
    abstract = re.sub(r"^Abstract\s+", "", abstract)
    return {
        "title": strip_tags((msg.get("title") or [""])[0]),
        "authors": authors,
        "abstract": [{"label": "", "text": abstract}] if abstract else [],
        "journal": (msg.get("short-container-title") or msg.get("container-title") or [""])[0],
        "journal_full": (msg.get("container-title") or [""])[0],
        "volume": msg.get("volume", ""),
        "issue": msg.get("issue", ""),
        "pages": msg.get("page", ""),
        "year": parts[0][0] if parts and parts[0] else None,
        "mesh": [], "keywords": list(msg.get("subject", [])),
        "doi": clean_doi(msg.get("DOI", "")), "pmcid": "", "types": [msg.get("type", "")],
    }


def fetch_crossref(dois: list[str], cache: Cache) -> dict[str, dict]:
    out = {}
    for d in dois:
        v = cache.get(f"cr:{d.lower()}", META_TTL)
        if v is None:
            r = http("GET", f"https://api.crossref.org/works/{requests.utils.quote(d, safe='/')}")
            if r is not None and r.status_code == 200:
                v = parse_crossref(r.json().get("message", {}))
                cache.put(f"cr:{d.lower()}", v)
            elif r is not None and r.status_code == 404:
                cache.put(f"cr:{d.lower()}", {})
                v = {}
            else:
                v = cache.stale(f"cr:{d.lower()}")
            time.sleep(0.1)
        if v:
            out[d.lower()] = v
    return out


# ---------------------------------------------------------------- OpenAlex

def open_license(lic: str) -> bool:
    """An actual open license (Creative Commons, CC0, public domain). Not
    'publisher-specific-oa', 'other-oa' or no license (bronze)."""
    lic = (lic or "").strip().lower()
    return lic.startswith("cc-") or lic in {"cc0", "cc-0", "public-domain", "pd"}


def parse_openalex(work: dict) -> dict:
    oa = work.get("open_access") or {}
    locs = [work.get("best_oa_location") or {}, work.get("primary_location") or {}] + list(work.get("locations") or [])
    lics = [str((l or {}).get("license") or "") for l in locs]
    lic = next((x for x in lics if open_license(x)), next((x for x in lics if x), ""))
    return {
        "cites": int(work.get("cited_by_count") or 0),
        "type": str(work.get("type") or ""),
        "is_oa": bool(oa.get("is_oa")),
        "oa_status": oa.get("oa_status") or "",
        "license": lic,
        "by_year": {str(c["year"]): int(c.get("cited_by_count") or 0)
                    for c in (work.get("counts_by_year") or []) if c.get("year") and c.get("cited_by_count")},
        "open_license": open_license(lic),
        # Field-normalized impact (OpenAlex): FWCI (1.0 = world average for
        # papers of the same field, year and type) and the citation percentile.
        "oa_id": str(work.get("id") or "").rstrip("/").rsplit("/", 1)[-1],
        "fwci": round(float(work["fwci"]), 2) if isinstance(work.get("fwci"), (int, float)) else None,
        "top": top_bucket(work.get("citation_normalized_percentile")),
    }


def top_bucket(pct) -> int:
    """1 = top 1% of its field and year, 10 = top 10%, 0 = neither / unknown."""
    if not isinstance(pct, dict):
        return 0
    return 1 if pct.get("is_in_top_1_percent") else 10 if pct.get("is_in_top_10_percent") else 0


def fetch_openalex(items: list[dict], cache: Cache) -> dict[str, dict]:
    """Keyed by 'pmid:N' or 'doi:x'."""
    out, need_pm, need_doi = {}, [], []
    for it in items:
        for key in ([f"pmid:{it['pmid']}"] if it.get("pmid") else []) + ([f"doi:{it['doi'].lower()}"] if it.get("doi") else []):
            v = cache.get(f"oa4:{key}", CITES_TTL)
            if v is not None:  # {} = remembered miss
                if v:
                    out[key] = v
                break
        else:
            if it.get("pmid"):
                need_pm.append(it["pmid"])
            elif it.get("doi"):
                need_doi.append(it["doi"].lower())

    def run(field: str, vals: list[str]):
        for i in range(0, len(vals), 50):
            batch = vals[i:i + 50]
            r = http("GET", "https://api.openalex.org/works",
                     params={"filter": f"{field}:" + "|".join(batch), "per-page": 50,
                             "select": "id,ids,doi,type,cited_by_count,counts_by_year,open_access,best_oa_location,primary_location,locations,"
                                       "fwci,citation_normalized_percentile"})
            if r is None or r.status_code != 200:
                warn("OpenAlex lookup failed; citation counts may be out of date.")
                for v in batch:
                    st = cache.stale(f"oa4:{field}:{v}")
                    if st:
                        out[f"{field}:{v}"] = st
                continue
            found = set()
            for w in r.json().get("results", []):
                rec = parse_openalex(w)
                ids = w.get("ids") or {}
                if field == "pmid":
                    k = (ids.get("pmid") or "").rstrip("/").rsplit("/", 1)[-1]
                else:
                    k = clean_doi(w.get("doi") or ids.get("doi") or "").lower()
                if k in batch:
                    found.add(k)
                    cache.put(f"oa4:{field}:{k}", rec)
                    out[f"{field}:{k}"] = rec
            for v in set(batch) - found:
                cache.put(f"oa4:{field}:{v}", {})  # remember the miss for a day
            time.sleep(0.15)

    run("pmid", need_pm)
    run("doi", need_doi)
    return out


def fetch_citing_countries(oa_ids: list[str], cache: Cache) -> dict[str, tuple[str, int]] | None:
    """Countries of the institutions of authors citing these works (OpenAlex
    group_by on the citing works). Looks up by OpenAlex work IDs only.
    {ISO alpha-2 code: (name, citing papers)} sorted by name, or None when
    unknown. Counts are summed over batches of 50 works, so a paper citing
    works in two batches counts twice (close enough for shading)."""
    ids = sorted({i for i in oa_ids if re.fullmatch(r"W\d+", i or "")})
    if not ids:
        return None
    names: dict[str, str] = {}
    counts: dict[str, int] = {}
    ok = True
    for i in range(0, len(ids), 50):
        batch = ids[i:i + 50]
        key = "cc3:" + hashlib.sha1("|".join(batch).encode()).hexdigest()[:16]
        got = cache.get(key, CITES_TTL)
        if got is None:
            r = http("GET", "https://api.openalex.org/works",
                     params={"filter": "cites:" + "|".join(batch), "group_by": "institutions.country_code",
                             "per-page": 200})
            if r is not None and r.status_code == 200:
                got = []
                for g in r.json().get("group_by", []):
                    code = str(g.get("key") or "").rstrip("/").rsplit("/", 1)[-1].upper()
                    if code and code not in ("UNKNOWN", "NULL"):
                        try:
                            c = max(0, int(g.get("count") or 0))
                        except (TypeError, ValueError):
                            c = 0
                        got.append([code, str(g.get("key_display_name") or code)[:60], c])
                cache.put(key, got)
            else:
                got = cache.stale(key)
                if got is None:
                    ok = False
                    continue
            time.sleep(0.15)
        for code, name, c in got:
            names[code] = name
            counts[code] = counts.get(code, 0) + c
    if not ok:
        warn("OpenAlex citing-country lookup failed for some papers; the count may be low.")
    return {c: (names[c], counts[c]) for c in sorted(names, key=names.get)} or None


MAP_BINS = (1, 10, 100, 1_000, 10_000)  # citing papers: 1–9, 10–99, … 10,000+


def map_bin(n: int) -> int:
    """Shade step 1–5 for a country's count of citing papers (decades)."""
    return max(1, sum(n >= t for t in MAP_BINS))


def world_map(countries: dict[str, tuple[str, int]], path: Path = ROOT / "scripts" / "world.json") -> str:
    """Inline SVG world map, citing countries shaded by how many papers from
    there cite the work (owner asked, 2026-12-05). One hue, light to dark,
    in decade steps with a legend. Shapes: Natural Earth (public domain) via
    world-atlas, pre-projected in scripts/world.json; tiny countries get a dot."""
    try:
        m = json.loads(path.read_text())
    except (OSError, ValueError):
        return ""
    on = {c: v for c, v in countries.items() if re.fullmatch(r"[A-Z]{2}", c)}
    tip = lambda c: f"<title>{esc(on[c][0])}: {on[c][1]:,} citing paper{'s' * (on[c][1] != 1)}</title>"
    parts = []
    for code, d in m["paths"].items():
        if not re.fullmatch(r"[A-Z]{2}", code) or not re.fullmatch(r"[-0-9MLZmlz.,]+", d):
            continue
        if code in on:
            parts.append(f'<path class="on q{map_bin(on[code][1])}" d="{d}">{tip(code)}</path>')
        else:
            parts.append(f'<path d="{d}"/>')
    for code, (x, y) in m.get("dots", {}).items():
        if code in on:
            parts.append(f'<circle class="on q{map_bin(on[code][1])}" cx="{float(x):g}" cy="{float(y):g}" r="4">'
                         f'{tip(code)}</circle>')
    top = max((map_bin(v[1]) for v in on.values()), default=1)
    keys = []
    for i in range(1, top + 1):
        lo = MAP_BINS[i - 1]
        label = f"{lo:,}+" if i == top else (f"{lo:,}" if MAP_BINS[i] - 1 == lo else f"{lo:,}–{MAP_BINS[i] - 1:,}")
        keys.append(f'<li><i class="on q{i}"></i>{label}</li>')
    n = len(countries)
    return (f'<figure class="worldmap"><svg viewBox="0 0 {int(m["w"])} {int(m["h"])}" role="img" '
            f'aria-label="World map: cited by authors in {n:,} countries, shaded by number of citing papers" '
            f'focusable="false">' + "".join(parts) + "</svg>"
            '<p class="mapout" aria-live="polite" data-hint="Tap or click a country for its count">'
            "Tap or click a country for its count</p>"
            f'<figcaption><span>Citing papers</span><ul class="mapkey">{"".join(keys)}</ul></figcaption></figure>')


# ---------------------------------------------------------------- merging

def norm_name(s: str) -> str:
    return re.sub(r"[^a-z ]", "", (s or "").lower().replace(".", "")).strip()


def is_me(author: str, names: list[str]) -> bool:
    """Exact match on 'Last Initials' (so 'Towbin RB' is someone else)."""
    a = norm_name(author)
    return any(a == norm_name(n) for n in names)


def merge(rec: dict, pm: dict | None, cr: dict | None, oa: dict | None, names: list[str]) -> dict:
    src = pm or cr or {}
    it = dict(rec)
    if src.get("title") and (rec["title_short"] or not rec["title"] or len(src["title"]) > len(rec["title"])):
        it["title"] = src["title"]
        it["title_short"] = False
    it["authors"] = src.get("authors") or rec.get("authors_sheet") or []
    if not it["authors"]:
        # Sheet only: first author + me where known.
        fa = rec["first_author"]
        if rec["role"] == "first" or is_me(fa, names):
            it["authors"] = [names[0]]
        else:
            it["authors"] = [fa, "…", names[0]] if fa else [names[0]]
            if rec["role"] == "senior" and fa:
                it["authors"] = [fa, "…", names[0]]
    it["me"] = [i for i, a in enumerate(it["authors"]) if is_me(a, names)]
    it["abstract"] = src.get("abstract") or []
    # The sheet's journal name wins: Crossref files some DOIs under the
    # publisher's other journal (JPCR DOIs come back as "AR" / Applied Radiology).
    # The full name is used only when the lookup agrees on the journal.
    src_j = src.get("journal") or ""
    it["journal"] = rec["journal"] or src_j
    same = not rec["journal"] or _jkey(src_j) == _jkey(rec["journal"])
    it["journal_full"] = (src.get("journal_full") or "") if same else ""
    it["volume"], it["issue"], it["pages"] = src.get("volume", ""), src.get("issue", ""), src.get("pages", "")
    it["year"] = rec["year"] or src.get("year")
    it["doi"] = rec["doi"] or src.get("doi", "")
    it["pmcid"] = rec["pmcid"] or src.get("pmcid", "")
    it["mesh"] = src.get("mesh", [])
    it["keywords"] = src.get("keywords", [])
    it["types"] = src.get("types", [])
    it["cites"] = oa["cites"] if oa else None
    it["is_oa"] = bool(oa and oa.get("is_oa"))
    it["license"] = (oa or {}).get("license", "")
    it["open_license"] = bool(oa and oa.get("open_license"))
    it["cites_by_year"] = (oa or {}).get("by_year") or {}
    it["oa_id"] = (oa or {}).get("oa_id", "")
    it["fwci"] = (oa or {}).get("fwci")
    it["top"] = (oa or {}).get("top", 0)
    it["oa_type"] = (oa or {}).get("type", "")
    return it


# ---------------------------------------------------------------- topics

DEMO_TAGS = ["Liver", "Pediatric Cancer", "Informatics", "Kidney", "Quality Improvement", "Review", "Appendicitis",
             "Contrast Media", "Radiation Dose", "Enterprise Imaging", "Liver Tumors", "Cystic Fibrosis"]


def topic_colors(tags: list[str]) -> dict[str, int]:
    """Chip color (0-19, t0-t19 in style.css) per tag, by its place in the dropdown list."""
    return {t: i % 20 for i, t in enumerate(tags)}


def clean_tags(raw: list[str], allowed: list[str], where: str = "") -> list[str]:
    """Keep the known tags (the sheet's dropdown, else config.json "tags"), in their spelling and order."""
    canon = {re.sub(r"\s+", " ", t).strip().lower(): t for t in allowed}
    got = set()
    for t in raw:
        k = re.sub(r"\s+", " ", t).strip().lower()
        if k in canon:
            got.add(canon[k])
        elif k:
            warn(f"{where}: tag '{t[:40]}' isn't in the Tags dropdown; ignored")
    return [t for t in allowed if t in got]


# ---------------------------------------------------------------- PDFs

def pdf_allowed(it: dict) -> bool:
    """Owner's rule: post a PDF only if the paper is in PMC or has an actual
    open license per OpenAlex (CC-BY etc.; bronze / publisher-specific
    'free to read' does not count), or the row says PDF OK = Y. PDF OK = N
    always blocks. Having the file (or 'Free full text downloaded') is not enough."""
    if it.get("pdf_ok") == "no":
        return False
    if it.get("pdf_ok") == "yes":
        return True
    return bool(it.get("open_license") or it.get("pmcid"))


def pdf_key(pid: str, md5: str, prefix: str) -> str:
    return f"{prefix}{pid}-{md5[:10]}.pdf"


R2_ENV = ("R2_ACCOUNT_ID", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY", "R2_BUCKET")


def r2_client(env=os.environ):
    vals = {k: (env.get(k) or "").strip() for k in R2_ENV}
    if not all(vals.values()):
        return None, None
    import boto3  # only needed in CI
    c = boto3.client("s3", endpoint_url=f"https://{vals['R2_ACCOUNT_ID']}.r2.cloudflarestorage.com",
                     aws_access_key_id=vals["R2_ACCESS_KEY_ID"], aws_secret_access_key=vals["R2_SECRET_ACCESS_KEY"],
                     region_name="auto")
    return c, vals["R2_BUCKET"]


def sync_pdfs(items: list[dict], drive: dict[str, dict], cfg: dict, gs, client, bucket) -> int:
    """Upload allowed PDFs that aren't in R2 yet; set item['pdf']. Removes
    PDFs under the prefix that are no longer allowed or no longer in Drive,
    except when the Drive listing came back empty (likely a read failure).
    Returns the number of published PDFs."""
    prefix = cfg.get("pdf_prefix", "pubs/")
    base = cfg["pdf_url"].rstrip("/")
    remote = set()
    for page in client.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix):
        remote.update(o["Key"] for o in page.get("Contents", []))
    wanted = set()
    for it in items:
        f = drive.get(it["id"])
        if not f or not pdf_allowed(it):
            continue
        key = pdf_key(it["id"], f["md5"], prefix)
        if key not in remote:
            body = download_drive_file(gs, f["fid"])
            if body is None:
                warn(f"Couldn't download the PDF for {it['id'].upper()}.")
                continue
            client.put_object(Bucket=bucket, Key=key, Body=body, ContentType="application/pdf",
                              ContentDisposition=f'inline; filename="{it["id"]}.pdf"',
                              CacheControl="public, max-age=31536000, immutable")
            log(f"  uploaded PDF {it['id']}")
        wanted.add(key)
        it["pdf"] = f"{base}/{key}"  # e.g. https://img.alextowbin.com/pubs/pr-76-1a2b3c4d5e.pdf
    stale = sorted(k for k in remote if k.endswith(".pdf") and k not in wanted)
    if stale and not drive:
        warn(f"Drive folder listed no PDFs; keeping {len(stale)} PDFs in R2. Is the folder shared with the service account?")
    elif stale:
        for i in range(0, len(stale), 1000):
            client.delete_objects(Bucket=bucket, Delete={"Objects": [{"Key": k} for k in stale[i:i + 1000]]})
        log(f"  removed {len(stale)} PDF(s) that are no longer allowed or no longer in Drive")
    return len(wanted)


# ---------------------------------------------------------------- stats

def h_index(cites: list[int]) -> int:
    c = sorted((x for x in cites if x), reverse=True)
    return sum(1 for i, x in enumerate(c, 1) if x >= i)


def nice_top(v: float) -> int:
    """The chart's top value: v rounded up to 1, 2, 2.5 or 5 × a power of ten."""
    if v <= 0:
        return 1
    mag = 10 ** math.floor(math.log10(v))
    for f in (1, 2, 2.5, 5, 10):
        if v <= f * mag:
            return max(1, int(round(f * mag)))
    return int(v)


def grid_steps(top: int) -> list[int]:
    """0, the middle and the top of the y axis (whole numbers only)."""
    mid = top / 2
    return [0] + ([int(mid)] if mid == int(mid) and mid else []) + [top]


def year_chart(data: dict, label: str, unit: str, series: tuple[str, ...] = ()) -> str:
    """Bar chart of values per year as inline SVG (no scripts). `data` maps
    year -> number, or year -> (a, b) for two stacked series named in `series`."""
    ys = sorted(int(y) for y in data)
    if not ys:
        return ""
    ys = list(range(ys[0], ys[-1] + 1))
    zero = tuple(0 for _ in series) if series else 0
    val = lambda y: data.get(str(y), data.get(y, zero))
    tot = lambda v: sum(v) if isinstance(v, (tuple, list)) else v
    mx = nice_top(max([1] + [tot(val(y)) for y in ys]))
    # Fixed drawing width so short and long spans fill the chart alike. The y-axis numbers
    # (owner asked, 2026-12-18) sit on their gridlines at the left; style.css sets their size
    # per chart width, because the drawing shrinks on a phone.
    w, h, pad, head = 640, 150, 0, 24
    slot = (w - pad) / len(ys)
    bw, gap = round(slot * .74, 1), round(slot * .26, 1)
    parts = []
    for i, y in enumerate(ys):
        v = val(y)
        segs = list(v) if isinstance(v, (tuple, list)) else [v]
        x, top = round(pad + i * slot, 1), h
        tip = f"{y}: " + (", ".join(f"{n:,} {s}" for n, s in zip(segs, series)) if series else f"{tot(v):,} {unit}")
        g = []
        for k, n in enumerate(segs):
            bh = round(n / mx * (h - 4)) if n else 0
            if bh:
                top -= bh
                g.append(f'<rect class="s{k}" x="{x}" y="{top}" width="{bw}" height="{bh}" rx="2"/>')
        if not g:
            g.append(f'<rect class="s9" x="{x}" y="{h - 1}" width="{bw}" height="1"/>')
        parts.append(f'<g><title>{esc(tip)}</title>{"".join(g)}</g>')
    step = 5 if len(ys) > 14 else 2 if len(ys) > 6 else 1
    ticks = "".join(f'<text x="{round(pad + i * slot + bw / 2, 1)}" y="{h + 20}">{y}</text>'
                    for i, y in enumerate(ys) if (ys[-1] - y) % step == 0)
    grid = "".join(f'<line class="grid" x1="{pad}" x2="{w}" y1="{gy}" y2="{gy}"/>'
                   + (f'<text class="yl" x="{pad}" y="{gy - 5}">{gv:,}</text>' if gv else "")
                   for gv in grid_steps(mx) for gy in [round(h - gv / mx * (h - 4), 1)])
    summary = f"{label}, {ys[0]} to {ys[-1]}: " + ", ".join(f"{y} {tot(val(y))}" for y in ys)
    return (f'<svg class="ychart" viewBox="0 {-head} {w} {h + 26 + head}" role="img" aria-label="{esc(summary)}">{grid}{"".join(parts)}{ticks}</svg>')


def hbars(rows: list[tuple[str, int, str]], unit: str) -> str:
    """Ranked horizontal bars: (label, count, link or '')."""
    if not rows:
        return ""
    mx = max(n for _, n, _ in rows) or 1
    out = []
    for name, n, href in rows:
        lab = f'<a href="{esc(href)}">{esc(name)}</a>' if href else esc(name)
        out.append(f'<li><span class="hl">{lab}</span><span class="hb"><i style="width:{max(2, round(n / mx * 100))}%"></i></span>'
                   f'<span class="hn" title="{n:,} {esc(unit)}">{n:,}</span></li>')
    return f'<ol class="hbars">{"".join(out)}</ol>'


def count_pixel(counter: str, path: str) -> str:
    """GoatCounter hit for a static page, with app.js's no-count rules
    (Do Not Track, local previews, the owner's browser via #nocount)."""
    if not counter:
        return ""
    return ("<script>(function(){try{if(localStorage.getItem('at-no-count')==='1')return}catch(e){}"
            "if(navigator.doNotTrack==='1'||/^(localhost|127\\.|\\[::1\\])/.test(location.hostname))return;"
            "var q=new URLSearchParams({p:" + json.dumps(path) + ",t:document.title,"
            "s:screen.width+','+screen.height+','+(devicePixelRatio||1),r:document.referrer,rnd:Math.random().toString(36).slice(2)});"
            "var i=new Image();i.referrerPolicy='no-referrer-when-downgrade';i.src=" + json.dumps(counter) + "+'?'+q})();</script>")


def impact_body(items: list[dict], st: dict, countries: dict[str, tuple[str, int]] | None, root: str = "../",
                types: list[str] | None = None) -> str:
    """The impact report (owner asked, 2026-12-05): counts and impact on their
    own page instead of a strip on the main page."""
    n = lambda v: "–" if v is None else f"{v:,}"

    def tiles(rows):
        rows = [r for r in rows if r[1] not in (None, "–")]
        cells = "".join(f'<div class="stat"><dt>{esc(a)}</dt><dd>{esc(b)}'
                        + (f'<span class="ssub">{esc(c)}</span>' if c else "") + "</dd></div>" for a, b, c in rows)
        cols = len(rows) if len(rows) <= 5 else -(-len(rows) // 2)  # 7 -> 4+3, 6 -> 3+3
        return f'<dl class="stats" style="--cols:{cols}">{cells}</dl>' if cells else ""

    def sec(sid, title, inner, lead=""):
        if not inner:
            return ""
        lead_html = f'<p class="ilead">{lead}</p>' if lead else ""
        return f'<section class="isec" aria-labelledby="h-{sid}"><h2 id="h-{sid}">{esc(title)}</h2>{lead_html}{inner}</section>'

    def plist(rows, extra):
        if not rows:
            return ""
        lis = "".join(
            f'<li><a href="{root}p/{esc(it["id"])}/">{esc(it["title"])}</a>'
            f'<span class="pmeta">{esc(" · ".join(x for x in [it.get("journal") or "", str(it.get("year") or "")] if x))}'
            f' · {esc(extra(it))}</span></li>' for it in rows)
        return f'<ol class="plist">{lis}</ol>'

    out = []
    # Output
    by_year: dict[str, int] = {}
    for it in items:
        if it.get("year"):
            by_year[str(it["year"])] = by_year.get(str(it["year"]), 0) + 1
    out.append(sec("output", "Output", tiles([
        ("Publications", n(st["total"]), ""),
        ("First author", n(st["first"]), ""),
        ("As formal mentor", n(st["trainee"]) if st.get("trainee") else None, ""),
        ("Senior author", n(st["senior"]), ""),
        ("Full text here", n(st["pdfs"]) if st.get("pdfs") else None, ""),
    ]) + (f'<figure class="chart">{year_chart(by_year, "Publications per year", "publications")}'
          '<figcaption>Publications per year</figcaption></figure>'
          if by_year else "")))
    # Kinds of work (owner asked, 2026-12-18): one bar per article type. Peer-reviewed and
    # other are not split on this page (owner, 2026-12-24: it lessens the impact).
    kc: dict[str, int] = {}
    for it in items:
        if it.get("atype"):
            kc[it["atype"]] = kc.get(it["atype"], 0) + 1
    order = [t for t in (types or ARTICLE_TYPES) if t in kc] + sorted(t for t in kc if t not in (types or ARTICLE_TYPES))
    krows = [(t, kc[t], f"{root}?atype={requests.utils.quote(t)}") for t in order]
    out.append(sec("kinds", "Kinds of work", hbars(krows, "publications"),
                   "Each publication has one article type. Tap a type to see them."))
    # Citations
    cy = cites_by_year(items, span=60)
    first = next((y for y, v in cy.items() if v), None)
    cy = {y: v for y, v in cy.items() if first and y >= first}
    out.append(sec("citations", "Citations", tiles([
        ("Citations", n(st.get("citations")), "OpenAlex"), ("h-index", n(st.get("h_index")), "h papers cited ≥ h times"),
        ("i10-index", n(st.get("i10")) if st.get("citations") is not None else None, "papers cited ≥ 10 times"),
    ]) + (f'<figure class="chart">{year_chart(cy, "Citations per year", "citations")}<figcaption>Citations received per year</figcaption></figure>'
          if cy else "")))
    # Field-normalized
    tops = sorted((it for it in items if it.get("top") == 1), key=lambda it: -(it.get("cites") or 0))
    out.append(sec("field", "Compared with the field", tiles([
        ("Field impact", f'{st["fwci"]:.1f}×' if st.get("fwci") is not None else None,
         f'world average = 1.0 · {st.get("fwci_n", 0):,} papers'),
        ("Top 10% papers", n(st.get("top10")) if st.get("top10") is not None else None, "most cited 10% of their field and year"),
        ("Top 1% papers", n(st.get("top1")) if st.get("top10") is not None else None, "most cited 1% of their field and year"),
    ]) + (f'<h3>Top 1% papers</h3>{plist(tops, lambda it: f"{it.get('cites') or 0:,} citations")}' if tops else "")))
    # Reach
    if countries:
        out.append(sec("reach", "Reach", tiles([("Cited in", f"{len(countries):,} countries", "where citing authors work")])
                       + world_map(countries)
                       + f'<details class="countries"><summary>Show as a list</summary>'
                         f'<p>{esc(", ".join(f"{nm} ({c:,})" for nm, c in sorted(countries.values(), key=lambda v: (-v[1], v[0]))))}</p></details>'))
    # Most cited
    mc = sorted((it for it in items if it.get("cites")), key=lambda it: (-it["cites"], -(it.get("year") or 0)))[:10]
    out.append(sec("cited", "Most cited", plist(mc, lambda it: f'{it["cites"]:,} citations'
                                                + (f' · {it["fwci"]:.1f}× field' if it.get("fwci") is not None else ""))))
    # Journals and topics
    jc: dict[str, int] = {}
    tc: dict[str, int] = {}
    for it in items:
        if it.get("journal"):
            jc[it["journal"]] = jc.get(it["journal"], 0) + 1
        for t in it.get("topics", []):
            tc[t] = tc.get(t, 0) + 1
    jrows = [(j, c, f"{root}?journal={requests.utils.quote(j)}") for j, c in sorted(jc.items(), key=lambda x: (-x[1], x[0]))[:12]]
    trows = [(t, c, f"{root}?topic={requests.utils.quote(t)}") for t, c in sorted(tc.items(), key=lambda x: (-x[1], x[0]))]
    jlead = (f"The {len(jrows)} most frequent of {len(jc):,} journals" if len(jc) > len(jrows) else "Journals")
    out.append(sec("journals", "Where the work appears", hbars(jrows, "publications"), jlead))
    tagged = sum(1 for it in items if it.get("topics"))
    tlead = (f"A publication can have more than one topic, so these add up to more than the "
             f"{tagged:,} publications with a topic." if tagged else "")
    out.append(sec("topics", "Topics", hbars(trows, "publications"), tlead))
    return "".join(out)


def impact_page(items: list[dict], st: dict, countries: dict[str, tuple[str, int]] | None, cfg: dict, site_url: str,
                template: str, version: str, years: str, profiles: str, counter: str) -> str:
    vals = {
        "{{SITE_NAME}}": esc(cfg["title"]), "{{NAME}}": esc(cfg["name"]), "{{SITE_URL}}": esc(site_url),
        "{{PAGE_URL}}": esc(f"{site_url}impact/"),
        "{{DESCRIPTION}}": esc(f"Publication output, citations, field-weighted impact and reach for {seo_name(cfg)}."),
        "{{UPDATED}}": esc(f"{date.today().day} {date.today():%B %Y}"), "{{BODY}}": impact_body(items, st, countries, types=type_choices(cfg)),
        "{{NAV}}": page_nav("impact", "../"),
        "{{PROFILES}}": profiles, "{{VERSION}}": version, "{{YEARS}}": esc(years),
        "{{COPYRIGHT}}": esc(cfg.get("copyright_holder", cfg["name"])),
        "{{PIXEL}}": count_pixel(counter, cfg.get("goatcounter_prefix", "") + "/impact/"),
    }
    for k, v in vals.items():
        template = template.replace(k, v)
    return template


PAGE_NAV = [("home", "", "Publications"), ("impact", "impact/", "Impact"), ("media", "media/", "Media"), ("about", "about/", "About")]
NAV_HIDE: set[str] = {"media"}  # write_site shows Media once the media sheet has rows


def page_nav(current: str, root: str) -> str:
    """The site's pages in the top bar (owner asked, 2026-12-05; like the photo site's Work / Collections / About)."""
    links = []
    for key, path, label in PAGE_NAV:
        if key in NAV_HIDE:
            continue
        href = (root + path) or "./"
        cur = ' aria-current="page"' if key == current else ""
        links.append(f'<a href="{esc(href)}"{cur}>{label}</a>')
    return f'<nav class="bar-nav pagenav" aria-label="Pages">{"".join(links)}</nav>'


def clean_bio(lines) -> list[str]:
    """Bio paragraphs: plain text, one per non-empty cell; at most 12 of 1,500 characters."""
    out = []
    for x in lines or []:
        t = re.sub(r"\s+", " ", str(x if not isinstance(x, list) else (x[0] if x else ""))).strip()
        if t:
            out.append(t[:1500])
    return out[:12]


BIO_LINK = re.compile(r"\[([^\]\n]{1,200})\]\((https://[^\s()<>\"']{1,500})\)")


def bio_html(text: str) -> str:
    """One bio paragraph: plain text, escaped, plus [words](https://…) links (https only)."""
    out, pos = [], 0
    for m in BIO_LINK.finditer(text):
        out.append(esc(text[pos:m.start()]))
        out.append(f'<a href="{esc(m.group(2))}" rel="noopener">{esc(m.group(1))}</a>')
        pos = m.end()
    return "".join(out) + esc(text[pos:])


def bio_text(text: str) -> str:
    """The bio paragraph without link markup (for the page description)."""
    return BIO_LINK.sub(lambda m: m.group(1), text)


def about_body(items: list[dict], st: dict, cfg: dict, root: str = "../") -> str:
    bio = cfg.get("_bio") or clean_bio(cfg.get("bio"))
    out = ['<div class="bio">' + "".join(f"<p>{bio_html(p)}</p>" for p in bio) + "</div>"] if bio else []
    tc: dict[str, int] = {}
    for it in items:
        for t in it.get("topics", []):
            tc[t] = tc.get(t, 0) + 1
    colors = topic_colors(cfg.get("tags", []))
    link = f'<p class="impact-link"><a href="{root}impact/">Impact report<span aria-hidden="true"> →</span></a></p>'
    if tc:
        chips = "".join(f'<a class="chip t{colors.get(t, 7)}" href="{root}?topic={esc(requests.utils.quote(t))}">{esc(t)}'
                        f'<span class="cn">{c}</span></a>'
                        for t, c in sorted(tc.items(), key=lambda x: (-x[1], x[0])))
        out.append(f'<section class="isec" aria-labelledby="h-areas"><h2 id="h-areas">Research areas</h2>'
                   f'<p class="ilead">Tap an area to see its publications.</p><p class="chips">{chips}</p>{link}</section>')
    else:
        out.append(link)
    return "".join(out)


def about_page(items: list[dict], st: dict, cfg: dict, site_url: str, template: str, version: str,
               years: str, profiles: str, counter: str) -> str:
    vals = {
        "{{SITE_NAME}}": esc(cfg["title"]), "{{NAME}}": esc(cfg["name"]), "{{SITE_URL}}": esc(site_url),
        "{{PAGE_URL}}": esc(f"{site_url}about/"),
        "{{DESCRIPTION}}": esc(bio_text(((cfg.get("_bio") or clean_bio(cfg.get("bio"))) or [cfg.get("description", "")])[0])[:300]),
        "{{NAV}}": page_nav("about", "../"), "{{BODY}}": about_body(items, st, cfg),
        "{{PORTRAIT}}": portrait_img(cfg),
        "{{PROFILES}}": profiles, "{{VERSION}}": version, "{{YEARS}}": esc(years),
        "{{COPYRIGHT}}": esc(cfg.get("copyright_holder", cfg["name"])),
        "{{PIXEL}}": count_pixel(counter, cfg.get("goatcounter_prefix", "") + "/about/"),
    }
    for k, v in vals.items():
        template = template.replace(k, v)
    return template


# ---------------------------------------------------------------- media

# Media coverage and blog posts: a second, private sheet (repo secret PUBS_MEDIA_SHEET_ID),
# columns Title, URL, Publication or Website, Published Date, Publication Year.
# A title ending in "(author)" is a blog post (owner asked, 2026-12-06); everything else is media.
MEDIA_COLUMNS = {"title": "title", "url": "url", "publication or website": "outlet", "publication": "outlet",
                 "website": "outlet", "outlet": "outlet", "published date": "date", "date": "date",
                 "publication year": "year", "year": "year", "featured": "featured", "quote": "quote",
                 "summary": "quote", "image": "image", "paper": "paper", "cv #": "paper", "cv number": "paper",
                 "verified": "verified", "checked": "verified", "role": "role", "format": "format",
                 "type": "format", "notes": "notes", "note": "notes"}
# Verified column values that mean "don't show this row" (owner marks dead or wrong links by hand).
MEDIA_BAD = {"dead", "incorrect", "wrong", "broken", "hide"}
MEDIA_KINDS = [("Interview", r"\binterview"), ("Podcast", r"\bpodcast|siimcast"), ("Video", r"\bvideo\b|youtube"),
               ("Webinar", r"\bwebinar|virtual event"), ("Press release", r"press release"),
               ("Newsletter", r"newsletter|media brief")]
# A trailing "(…)" made only of these words is a note for the site, not part of the title.
MEDIA_NOTE_WORDS = {"author", "podcast", "video", "webinar", "speaker", "interview", "press", "release", "newsletter",
                    "media", "brief", "virtual", "event", "mentioned", "also", "on", "youtube", "fireside", "chat",
                    "moderator", "named", "as", "reviewer", "repost", "and", "auntminnie", "panelist"}
MEDIA_DATE_FORMATS = ("%b %d, %Y", "%B %d, %Y", "%Y-%m-%d", "%m/%d/%Y", "%d %b %Y", "%d %B %Y", "%b %Y", "%B %Y", "%Y")


def media_date(v: str, year: str = "") -> tuple[str, str, int | None]:
    """(sort key YYYY-MM-DD, label, year) from "Nov 11, 2026", "2023-05-30", "May 2023" or a year."""
    v = re.sub(r"\s+", " ", (v or "").replace("Sept ", "Sep ")).strip().rstrip(".")
    for f in MEDIA_DATE_FORMATS:
        try:
            d = datetime.strptime(v, f)
        except ValueError:
            continue
        if "%d" in f:
            return d.strftime("%Y-%m-%d"), f"{d.day} {d:%b %Y}", d.year
        if "%b" in f or "%B" in f:
            return d.strftime("%Y-%m-00"), f"{d:%b %Y}", d.year
        return f"{d.year}-00-00", str(d.year), d.year
    y = year_of(v, year or "")
    return (f"{y}-00-00", str(y), y) if y else ("0000-00-00", "", None)


def paper_id(v: str) -> str:
    """'PR-123' / 'npr 12' → the paper's page id ('pr-123'), else ''."""
    m = re.match(r"^\s*(N?PR)\s*-?\s*0*(\d{1,4})\s*$", v or "", flags=re.I)
    return f"{m.group(1).lower()}-{int(m.group(2))}" if m else ""


def paper_ids(v: str) -> list[str]:
    """'PR-38, PR-88' / 'PR-38; npr 7' → ['pr-38', 'pr-88']: a story can be about more than one paper."""
    out = []
    for part in re.split(r"[,;/&]|\band\b", v or ""):
        pid = paper_id(part)
        if pid and pid not in out:
            out.append(pid)
    return out


def outlet_group(outlet: str) -> str:
    """'YouTube (SIIM)' → 'YouTube', 'DOTmed (Spanish edition)' → 'DOTmed': one name per outlet."""
    return re.sub(r"\s*\([^()]*\)\s*$", "", outlet or "").strip() or outlet or "Other"


def youtube_id(url: str) -> str:
    """The video ID of a youtube.com/watch, youtu.be, /shorts/ or /embed/ link, else ""."""
    m = re.match(r"^https?://(?:www\.|m\.)?(?:youtube\.com/(?:watch\?(?:[^#]*&)?v=|shorts/|embed/|live/)|youtu\.be/)"
                 r"([A-Za-z0-9_-]{11})(?![A-Za-z0-9_-])", url or "")
    return m.group(1) if m else ""


def media_key(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", title.lower())


def parse_media(values: list[list[str]]) -> tuple[list[dict], list[dict]]:
    """(media, blog posts), newest first. Rows need a title and an http(s) link; "Title not
    recorded…" rows are skipped. Rows with the same title (reposts, the same story on two
    sites) become one entry with "Also at" links."""
    if not values:
        return [], []
    head = [MEDIA_COLUMNS.get(_norm_header(h), "") for h in values[0]]
    rows = []
    for n, raw in enumerate(values[1:]):
        r = {k: str(raw[i]).strip() for i, k in enumerate(head) if k and i < len(raw)}
        title, url = re.sub(r"\s+", " ", r.get("title", ""))[:300], safe_url(r.get("url", ""))
        if not title or not url or title.lower().startswith("title not recorded"):
            continue
        m = re.search(r"\s*\(([^()]*)\)\s*$", title)
        note = m.group(1).lower() if m else ""
        words = set(re.findall(r"[a-z]+", note))
        shown = title[:m.start()].strip() if m and words and words <= MEDIA_NOTE_WORDS else title
        shown = re.sub(r"^VIDEO:\s*", "", shown, flags=re.I) or shown
        if r.get("verified", "").strip().lower() in MEDIA_BAD:
            continue  # marked Dead / Incorrect in the Verified column
        outlet = re.sub(r"\s+", " ", r.get("outlet", ""))[:120]
        # Role / Format / Notes columns (2026-12-07) carry what the title notes used to; Notes is
        # read for "repost" only and never published (like the publications sheet's Notes).
        role, fmt, notes = (r.get(k, "").lower() for k in ("role", "format", "notes"))
        hay = f"{title} {outlet} {fmt} {role if 'interview' in role else ''}".lower()
        kinds = [k for k, rx in MEDIA_KINDS if re.search(rx, hay)]
        sort, label, year = media_date(r.get("date", ""), r.get("year", ""))
        yt = youtube_id(url)
        if yt and "Video" not in kinds:
            kinds.append("Video")
        rows.append({"title": shown, "url": url, "outlet": outlet, "date": label, "sort": sort, "year": year,
                     "kinds": kinds, "blog": "author" in words or role.strip() == "author",
                     "repost": "repost" in words or "repost" in notes, "n": n,
                     "yt": yt, "featured": yes(r.get("featured")), "nofeature": no(r.get("featured")),
                     "papers": paper_ids(r.get("paper", "")),
                     "nopaper": (r.get("paper") or "").strip().lower() in {"none", "no", "n", "-"}, "verified": yes(r.get("verified")), "unverified": no(r.get("verified")),
                     "not_named": bool(re.search(r"\bnot named\b", f"{title} {role}", flags=re.I)),
                     "quote": re.sub(r"\s+", " ", r.get("quote", ""))[:400], "image": safe_url(r.get("image", ""))})
    # Newest first, sheet order on ties; reposts last so the original keeps the main link.
    rows.sort(key=lambda x: x["sort"], reverse=True)
    rows.sort(key=lambda x: x["repost"])
    groups: dict[tuple, dict] = {}
    out = []
    for r in rows:
        k = (r["blog"], media_key(r["title"]))
        if k in groups:
            g = groups[k]
            g["verified"] = g["verified"] or r["verified"]
            g["unverified"] = g["unverified"] or r["unverified"]
            g["not_named"] = g["not_named"] or r["not_named"]
            if r["url"] != g["url"] and all(r["url"] != a["url"] for a in g["also"]):
                g["also"].append({"outlet": r["outlet"] or "another site", "url": r["url"]})
            continue
        r["also"] = []
        groups[k] = r
        out.append(r)
    out.sort(key=lambda x: x["n"])
    out.sort(key=lambda x: x["sort"], reverse=True)
    for r in out:
        for x in ("repost", "n"):
            r.pop(x, None)
    return [r for r in out if not r["blog"]], [r for r in out if r["blog"]]


def page_meta(html: str) -> dict:
    """og:image / og:description (or twitter:/name= variants) from an article's HTML."""
    out = {}
    for tag in re.findall(r"<meta\b[^>]*>", html[:300_000], flags=re.I):
        k = re.search(r'(?:property|name)\s*=\s*["\']([^"\']+)', tag, flags=re.I)
        v = re.search(r'content\s*=\s*["\']([^"\']*)', tag, flags=re.I)
        if not k or not v:
            continue
        key = k.group(1).lower()
        for want, names in (("image", ("og:image", "og:image:url", "twitter:image")),
                            ("desc", ("og:description", "description", "twitter:description"))):
            if key in names and want not in out and v.group(1).strip():
                out[want] = __import__("html").unescape(v.group(1).strip())
    return out


def media_image(data: bytes, size: tuple[int, int]) -> bytes | None:
    """Center-crop to `size`'s shape, resize, re-encode as JPEG (drops all metadata)."""
    from io import BytesIO
    from PIL import Image, ImageOps
    try:
        im = Image.open(BytesIO(data))
        im = ImageOps.exif_transpose(im).convert("RGB")
    except Exception:
        return None
    im = ImageOps.fit(im, size, Image.LANCZOS)
    b = BytesIO()
    im.save(b, "JPEG", quality=82, optimize=True, progressive=True)
    return b.getvalue()


MEDIA_IMG_CACHE = CACHE / "media"  # kept between runs in the Actions cache with meta.json


def cached_picture(srcs: list[str], size: tuple[int, int], cache: "Cache", fetch, folder: Path) -> bytes | None:
    """The first of `srcs` that loads, cropped to `size` and re-encoded. Kept on disk, so a
    picture is downloaded once; a source that failed is retried after a week."""
    for src in srcs:
        if not src:
            continue
        key = hashlib.sha1(f"{src} {size}".encode()).hexdigest()[:20]
        path = folder / f"{key}.jpg"
        if path.exists():
            return path.read_bytes()
        if cache.get("mi:" + key, 7 * 86400) == "fail":
            continue
        data = fetch(src)
        jpg = media_image(data, size) if data else None
        if jpg:
            folder.mkdir(parents=True, exist_ok=True)
            path.write_bytes(jpg)
            return jpg
        cache.put("mi:" + key, "fail")
    return None


def media_assets(media: list[dict], cache: "Cache", get=None, folder: Path | None = None) -> dict:
    """Pictures for the Media page, served from this site: a thumbnail per video and a 16:9
    picture for every item the featured card can pick (sheet Image, else the video's
    thumbnail, else the article's preview image), plus each article's one-line summary.
    Pictures are cached on disk and page details for 30 days, so a build only downloads new ones."""
    get = get or (lambda u: http("GET", u, timeout=20))
    folder = folder or MEDIA_IMG_CACHE
    files, out = {}, {"thumbs": {}, "feat": {}}

    def fetch(u):
        r = get(u)
        ok = r is not None and r.status_code == 200 and len(r.content) < 15_000_000
        return r.content if ok else None

    for v in media_watch(media):
        jpg = cached_picture([f"https://i.ytimg.com/vi/{v['yt']}/hqdefault.jpg"], (480, 270), cache, fetch, folder)
        if jpg:
            files[f"v/{v['yt']}.jpg"] = jpg
            out["thumbs"][v["yt"]] = f"v/{v['yt']}.jpg"
    for f in featured_pool(media):
        meta = {}
        if not f["yt"]:
            meta = cache.get("mf:" + f["url"], 30 * 86400)
            if meta is None:
                r = get(f["url"])
                ok = r is not None and r.status_code == 200 and "html" in r.headers.get("content-type", "")
                meta = page_meta(r.text) if ok else {}
                cache.put("mf:" + f["url"], meta)
        srcs = ([f["image"]] if f.get("image") else []) + (
            [f"https://i.ytimg.com/vi/{f['yt']}/maxresdefault.jpg", f"https://i.ytimg.com/vi/{f['yt']}/hqdefault.jpg"]
            if f["yt"] else [safe_url(meta.get("image", ""))])
        jpg = cached_picture(srcs, (960, 540), cache, fetch, folder)
        entry = {}
        if jpg:
            name = f"f/{hashlib.sha1(jpg).hexdigest()[:12]}.jpg"
            files[name] = jpg
            entry["img"] = name
        if meta.get("desc"):
            entry["desc"] = re.sub(r"\s+", " ", meta["desc"])[:260]
        out["feat"][f["url"]] = entry
    out["files"] = files
    return out


def read_media(gs: requests.Session, sheet_id: str, tab: str = "") -> list[list[str]] | None:
    """Rows of the media sheet's first tab (or `tab`). None if it can't be read."""
    rng = f"'{tab}'!A1:J3000" if tab else "A1:J3000"
    r = gs.get(f"https://sheets.googleapis.com/v4/spreadsheets/{sheet_id}/values/{rng}",
               params={"majorDimension": "ROWS"}, timeout=HTTP_TIMEOUT)
    if r.status_code != 200:
        # Status only: the URL contains the (secret) sheet ID.
        warn(f"Couldn't read the media sheet (HTTP {r.status_code}); no Media page this run. "
             "Is it shared with the service account's email (Viewer)?")
        return None
    return r.json().get("values", [])


def remember_papers(groups: tuple, cache: "Cache") -> int:
    """The Paper column is remembered by link, like Verified: a story linked to a paper stays
    linked if the column is later wiped. `none` in Paper unlinks it. Returns how many stories
    got their paper from memory."""
    n = 0
    for rows in groups:
        for r in rows:
            key = "pp:" + r["url"]
            if r.get("papers"):
                cache.put(key, r["papers"])
            elif r.get("nopaper"):
                cache.data.pop(key, None)
            elif cache.stale(key):
                old = cache.stale(key)
                r["papers"] = [old] if isinstance(old, str) else list(old)
                n += 1
    return n


def media_marked_bad(values: list[list[str]]) -> set[str]:
    """Links whose Verified cell says Dead / Incorrect (those rows are never shown)."""
    if not values:
        return set()
    head = [MEDIA_COLUMNS.get(_norm_header(h), "") for h in values[0]]
    out = set()
    for raw in values[1:]:
        r = {k: str(raw[i]).strip() for i, k in enumerate(head) if k and i < len(raw)}
        if r.get("verified", "").lower() in MEDIA_BAD and safe_url(r.get("url", "")):
            out.add(safe_url(r["url"]))
    return out


def remember_verified(groups: tuple, cache: "Cache", bad=()) -> int:
    """The Verified column is remembered by link, for good: if it's later wiped or the rows are
    re-sorted, a link checked once stays verified (Y), and one marked Dead / Incorrect (`bad`)
    stays hidden. N forgets either. Remembered-bad entries get r["bad"] (left off the page) and
    remembered-bad Also at links are dropped. Returns how many entries were verified from memory."""
    for u in bad:
        cache.put("vf:" + u, "bad")
    n = 0
    for rows in groups:
        for r in rows:
            urls = [r["url"]] + [a["url"] for a in r.get("also", [])]
            if r.get("verified"):
                for u in urls:
                    cache.put("vf:" + u, True)
            elif r.get("unverified"):
                for u in urls:
                    cache.data.pop("vf:" + u, None)
            elif cache.stale("vf:" + r["url"]) == "bad":
                r["bad"] = True
            elif any(cache.stale("vf:" + u) is True for u in urls):
                r["verified"] = True
                n += 1
            r["also"] = [a for a in r.get("also", []) if cache.stale("vf:" + a["url"]) != "bad"]
    return n


def media_list(rows: list[dict], root: str = "../") -> str:
    out, year = [], "x"
    for r in rows:
        if r["year"] != year:
            if year != "x":
                out.append("</ol>")
            year = r["year"]
            out.append(f'<h3 class="yr"><span>{esc(year or "Undated")}</span></h3><ol class="mlist">')
        kinds = f'<span class="mk">{esc(" · ".join(r["kinds"]))}</span>' if r["kinds"] else ""
        when = f' · <time datetime="{esc(r["sort"].replace("-00", ""))}">{esc(r["date"])}</time>' if r["date"] else ""
        extra = []
        papers = r.get("papers") or []
        if len(papers) == 1:
            extra.append(f'<a href="{root}p/{esc(papers[0])}/">Read the paper</a>')
        elif papers:
            names = r.get("paper_labels") or {}
            extra.append("Read the papers: " + ", ".join(
                f'<a href="{root}p/{esc(p)}/">{esc(names.get(p) or p.upper())}</a>' for p in papers))
        if r["also"]:
            extra.append("Also at " + ", ".join(
                f'<a href="{esc(a["url"])}" rel="noopener">{esc(a["outlet"])}</a>' for a in r["also"]))
        also = f'<p class="malso">{" · ".join(extra)}</p>' if extra else ""
        out.append(f'<li class="mitem" data-k="{esc(" ".join(k.lower() for k in r["kinds"]))}" '
                   f'data-o="{esc(outlet_group(r["outlet"]))}" data-y="{esc(r["year"] or "")}">'
                   f'<a class="mt" href="{esc(r["url"])}" rel="noopener">{esc(r["title"])}</a>'
                   f'<p class="mm"><span class="mo">{esc(r["outlet"])}</span>{when}{kinds}</p>{also}</li>')
    if out:
        out.append("</ol>")
    return "".join(out)


def media_day(r: dict) -> date | None:
    """The row's date (a year-only date counts as 1 January, a month-only one as the 1st)."""
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", r.get("sort", ""))
    if not m or m.group(1) == "0000":
        return None
    y, mo, d = (int(x) for x in m.groups())
    return date(y, mo or 1, d or 1)


def pick_featured(media: list[dict], today: date | None = None) -> dict | None:
    """The big card (owner's rule, 2026-12-06): a random item from the past year; if there is
    none, a random item from the year before the newest one. Rows marked Featured = Y win
    (random among them). The pick changes once a day (seeded by the date), so the card and its
    picture stay the same across that day's builds."""
    today = today or date.today()
    rnd = random.Random(today.isoformat())
    pool = featured_pool(media, today)
    return rnd.choice(pool) if pool else None


def featured_pool(media: list[dict], today: date | None = None) -> list[dict]:
    """What the featured card picks from: rows marked Featured = Y; else the past year;
    else the year before the newest dated item. Newest first."""
    today = today or date.today()
    media = [r for r in media if not r.get("nofeature")]  # Featured = N: never in the card
    marked = [r for r in media if r.get("featured")]
    if marked:
        return marked
    dated = [(media_day(r), r) for r in media if media_day(r)]
    if not dated:
        return media[:1]
    newest = max(d for d, _ in dated)
    end = today if (today - newest).days <= 365 else newest
    return [r for d, r in dated if 0 <= (end - d).days <= 365]


WATCH_SHOWN = 12  # videos shown at once; a random set on each visit (owner asked, 2026-12-06)


def media_watch(media: list[dict]) -> list[dict]:
    """Every YouTube row (newest first); the page shows a random WATCH_SHOWN of them."""
    return [r for r in media if r.get("yt")]


def media_feat_data(r: dict, assets: dict) -> dict:
    a = assets.get("feat", {}).get(r["url"], {})
    return {"t": r["title"], "u": r["url"], "o": r["outlet"], "d": r.get("date", ""),
            "q": (r.get("quote") or "").strip('"“” '), "s": a.get("desc", ""), "i": a.get("img", "")}


def media_featured_html(f: dict, assets: dict, pool: list[dict] | None = None) -> str:
    """The card for today's pick (what visitors without scripts see) plus the whole pool as
    JSON, so the page can show a random one on each visit."""
    d = media_feat_data(f, assets)
    img = ""
    if d["i"]:
        img = (f'<a class="mfimg" href="{esc(d["u"])}" rel="noopener" tabindex="-1" aria-hidden="true">'
               f'<img src="{esc(d["i"])}" alt="" width="960" height="540"></a>')
    summary = (f'<p class="mfq">“{esc(d["q"])}”</p>' if d["q"]
               else f'<p class="mfs">{esc(d["s"])}</p>' if d["s"] else "")
    when = f' · <time>{esc(d["d"])}</time>' if d["d"] else ""
    data = ""
    if pool and len(pool) > 1:
        data = ('<script type="application/json" id="mfdata">'
                + json.dumps([media_feat_data(r, assets) for r in pool], ensure_ascii=False).replace("</", "<\\/")
                + "</script>")
    return (f'<article class="mfeat{" noimg" if not img else ""}" id="mfeat">{img}<div class="mfbody"><p class="eyebrow">Featured</p>'
            f'<h2 class="mft"><a href="{esc(d["u"])}" rel="noopener">{esc(d["t"])}</a></h2>{summary}'
            f'<p class="mm"><span class="mo">{esc(d["o"])}</span>{when}</p></div></article>{data}')


def media_watch_html(vids: list[dict], assets: dict) -> str:
    if not vids:
        return ""
    cards = []
    for n, v in enumerate(vids):
        thumb = assets.get("thumbs", {}).get(v["yt"])
        pic = (f'<img src="{esc(thumb)}" alt="" width="480" height="270" loading="lazy">' if thumb else "")
        cards.append(f'<li class="mvid"{" hidden" if n >= WATCH_SHOWN else ""}><a class="mvplay" href="{esc(v["url"])}" rel="noopener" data-yt="{esc(v["yt"])}" '
                     f'aria-label="Play video: {esc(v["title"])}">{pic}<span class="mvbtn" aria-hidden="true"></span></a>'
                     f'<p class="mvt">{esc(v["title"])}</p><p class="mvo">{esc(v["outlet"])}'
                     f'{" · " + esc(v["date"]) if v.get("date") else ""}</p></li>')
    return (f'<section class="mwatch" aria-labelledby="h-watch"><h2 id="h-watch" class="msub">Watch</h2>'
            f'<ul class="mvrow" data-shown="{WATCH_SHOWN}">{"".join(cards)}</ul></section>')


def media_listen(media: list[dict]) -> list[dict]:
    """Podcasts that aren't on YouTube (those play in Watch), newest first."""
    return [r for r in media if "Podcast" in r["kinds"] and not r.get("yt")]


WAVE_SVG = ('<svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true"><path d="M4 10v4M8 7v10M12 4v16M16 8v8M20 11v2" '
            'stroke="currentColor" stroke-width="2" stroke-linecap="round" fill="none"/></svg>')


def media_listen_html(pods: list[dict]) -> str:
    if not pods:
        return ""
    cards = "".join(
        f'<li class="mpod"><a class="mpcard" href="{esc(p["url"])}" rel="noopener">'
        f'<span class="mpico">{WAVE_SVG}</span><span class="mpshow">{esc(p["outlet"])}</span>'
        f'<span class="mpt">{esc(p["title"])}</span>'
        f'<span class="mpmeta">{esc(p["date"]) + " · " if p.get("date") else ""}Listen<span aria-hidden="true"> ↗</span></span></a></li>'
        for p in pods)
    return (f'<section class="mwatch" aria-labelledby="h-listen"><h2 id="h-listen" class="msub">Listen</h2>'
            f'<ul class="mvrow mprow">{cards}</ul></section>')


PRESS_SKIP_DEFAULT = ["Radiating Hope", "Cincinnati Children's", "YouTube", "SIIM", "PR Newswire", "GlobeNewswire",
                      "Virtus", "Vega"]


def media_press_html(rows: list[dict], skip: list[str] | None = None, top: int = 8) -> str:
    """"As featured in": the outlets with the most coverage, as a quiet row of names at the head of
    the coverage list, just above its search (owner chose, 2026-12-06, over a bar chart). Leaves out the owner's own channels, platforms and reposts
    (config "press_skip", matched at the start of the name). Tapping a name filters the list."""
    skip = [x.lower() for x in (PRESS_SKIP_DEFAULT if skip is None else skip)]
    counts: dict[str, int] = {}
    for r in rows:
        g = outlet_group(r["outlet"])
        if g and not any(g.lower().startswith(x) for x in skip):
            counts[g] = counts.get(g, 0) + 1
    ranked = [k for k, _ in sorted(counts.items(), key=lambda x: (-x[1], x[0].lower()))][:top]
    if len(ranked) < 3:
        return ""
    names = "".join(f'<li><button type="button" class="mob" data-o="{esc(n)}" '
                    f'aria-label="{esc(n)}: show its coverage">{esc(n)}</button></li>' for n in ranked)
    return (f'<div class="mpress" role="group" aria-labelledby="h-press"><h3 id="h-press">As featured in</h3>'
            f'<ul>{names}</ul></div>')


def featured_with_pictures(media: list[dict], assets: dict, today: date | None = None) -> list[dict]:
    """The featured choices that have a picture (owner's rule, 2026-12-06: only feature items with images)."""
    return [r for r in featured_pool(media, today) if assets.get("feat", {}).get(r["url"], {}).get("img")]


def media_body(media: list[dict], blog: list[dict], assets: dict | None = None,
               press_skip: list[str] | None = None) -> str:
    assets = assets or {}
    secs = [("news", "In the media", media), ("blog", "Blog posts", blog)]
    secs = [s for s in secs if s[2]]
    tabs = "".join(f'<a href="#{sid}" class="mtab" data-s="{sid}">{label}<span class="cn">{len(rows)}</span></a>'
                   for sid, label, rows in secs)
    out = [f'<nav class="mtabs" aria-label="Sections">{tabs}</nav>' if len(secs) > 1 else ""]
    tools = ('<div class="mtools" hidden><input type="search" id="msearch" placeholder="Search titles and outlets" '
             'aria-label="Search" autocomplete="off"><div class="quick" id="mkinds" role="group" aria-label="Type"></div>'
             '<div class="mfilters"><label><span class="sr">Outlet</span><select id="moutlet"></select></label>'
             '<label><span class="sr">Year</span><select id="myear"></select></label>'
             '<button type="button" class="qchip qclear" id="mclear" hidden>Clear all ×</button></div>'
             '<p class="count" id="mcount" aria-live="polite"></p></div>')
    for i, (sid, label, rows) in enumerate(secs):
        kinds = [k for k, _ in MEDIA_KINDS if any(k in r["kinds"] for r in rows)]
        if any("Research" in r["kinds"] for r in rows):
            kinds.append("Research")  # stories about one of the papers (Paper column)
        top = ""
        if sid == "news":
            pool = featured_with_pictures(rows, assets)
            f = random.Random(date.today().isoformat()).choice(pool) if pool else None
            top = ((media_featured_html(f, assets, pool) if f else "") + media_watch_html(media_watch(rows), assets)
                   + media_listen_html(media_listen(rows)))
        arch = f'<h2 class="msub{"" if top else " mfirst"}" id="h-{sid}-all">{"All coverage" if sid == "news" else "All posts"}</h2>'
        out.append(f'<section class="msec" id="{sid}" aria-label="{label}" data-kinds="{esc("|".join(kinds))}">'
                   f'{top}{arch}{media_press_html(rows, press_skip) if sid == "news" else ""}'
                   f'{tools if i == 0 else ""}<div class="march">{media_list(rows)}</div></section>')
    return "".join(out)


def media_jsonld(media: list[dict], assets: dict, site_url: str) -> str:
    """schema.org VideoObject for each video with a date, so search engines can list them."""
    vids = []
    for v in media_watch(media):
        d = media_day(v)
        if not d:
            continue
        thumb = assets.get("thumbs", {}).get(v["yt"])
        vids.append({"@type": "VideoObject", "name": v["title"], "description": f'{v["title"]} ({v["outlet"]})',
                     "uploadDate": d.isoformat(),
                     "thumbnailUrl": f"{site_url}media/{thumb}" if thumb else f"https://i.ytimg.com/vi/{v['yt']}/hqdefault.jpg",
                     "embedUrl": f"https://www.youtube.com/embed/{v['yt']}", "url": v["url"]})
    if not vids:
        return ""
    data = {"@context": "https://schema.org", "@graph": vids}
    return ('<script type="application/ld+json">' + json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
            + "</script>")


def media_page(media: list[dict], blog: list[dict], cfg: dict, site_url: str, template: str, version: str,
               years: str, profiles: str, counter: str) -> str:
    vals = {
        "{{JSONLD}}": media_jsonld(media, cfg.get("_media_assets") or {}, site_url),
        "{{SITE_NAME}}": esc(cfg["title"]), "{{NAME}}": esc(cfg["name"]), "{{SITE_URL}}": esc(site_url),
        "{{PAGE_URL}}": esc(f"{site_url}media/"),
        "{{DESCRIPTION}}": esc(f"Interviews, podcasts, news coverage and blog posts by {seo_name(cfg)}."),
        "{{NAV}}": page_nav("media", "../"), "{{BODY}}": media_body(media, blog, cfg.get("_media_assets"), cfg.get("press_skip")),
        "{{PROFILES}}": profiles, "{{VERSION}}": version, "{{YEARS}}": esc(years),
        "{{COPYRIGHT}}": esc(cfg.get("copyright_holder", cfg["name"])),
        "{{PIXEL}}": count_pixel(counter, cfg.get("goatcounter_prefix", "") + "/media/"),
    }
    for k, v in vals.items():
        template = template.replace(k, v)
    return template


def demo_media() -> list[list[str]]:
    rows = [["Title", "URL", "Publication or Website", "Published Date", "Publication Year", "Featured", "Quote", "Image", "Paper"]]
    outlets = ["Radiology Business", "AuntMinnie", "RSNA News", "Health Imaging", "Diagnostic Imaging", "DOTmed"]
    notes = ["", " (podcast)", " (video)", " (interview)", " (webinar, speaker)", "", " (press release)", ""]
    for i in range(26):
        y = 2026 - i // 3
        rows.append([f"Imaging informatics story number {i + 1}{notes[i % len(notes)]}", f"https://example.org/story/{i}",
                     outlets[i % len(outlets)], f"{['Jan', 'Mar', 'Jun', 'Sep', 'Nov'][i % 5]} {1 + i % 27}, {y}", str(y)])
    for i in range(4):
        rows.append([f"Talking imaging informatics, episode {20 + i} (podcast)", f"https://example.org/pod/{i}",
                     ["SIIMcast", "AJR Podcasts", "RadioGraphics Podcast", "healthsystemCIO"][i], f"2026-0{2 + i}-10", ""])
    for i in range(7):
        rows.append([f"Notes from the society chair, part {i + 1} (author)", f"https://example.org/blog/{i}",
                     "Society Blog", f"{2026 - i // 2}-0{1 + i % 9}-15", ""])
    for i in range(15):
        rows.append([f"Conversation on imaging leadership, episode {i + 1} (video)", f"https://www.youtube.com/watch?v=demo{i:02d}abcde",
                     "YouTube (Demo Channel)", f"Oct {10 + i}, {2026 - i // 6}", ""])
    rows[3] += ["Y", "Removing friction from clinical workflows is the next big step for AI in imaging.",
                "https://example.org/featured.jpg", "PR-1"]
    rows[5] += ["", "", "", "PR-1, PR-2"]
    rows.append(["Imaging informatics story number 1 (AuntMinnie repost)", "https://example.net/repost/1", "Repost Site", "", "2026"])
    rows.append(["Title not recorded in FY16 review (Demo 1)", "https://example.org/x", "Demo", "", "2016"])
    return rows


def stats(items: list[dict], countries: dict[str, tuple[str, int]] | None = None) -> dict:
    years: dict[int, int] = {}
    for it in items:
        if it.get("year"):
            years[it["year"]] = years.get(it["year"], 0) + 1
    cites = [it["cites"] for it in items if it.get("cites") is not None]
    return {
        "total": len(items),
        "peer": sum(1 for it in items if it["kind"] == "peer"),
        "other": sum(1 for it in items if it["kind"] == "other"),
        "first": sum(1 for it in items if it["role"] == "first"),
        "senior": sum(1 for it in items if it["role"] == "senior"),
        "pdfs": sum(1 for it in items if it.get("pdf")),
        "citations": sum(cites) if cites else None,
        "h_index": h_index(cites) if cites else None,
        "years": {str(y): years[y] for y in sorted(years)},
        "trainee": sum(1 for it in items if it.get("trainee")),
        "cites_by_year": cites_by_year(items),
        # Impact (OpenAlex). FWCI is averaged the usual way (mean), over papers that have one.
        "fwci": round(sum(f) / len(f), 2) if (f := [it["fwci"] for it in items if it.get("fwci") is not None]) else None,
        "fwci_n": len(f),
        "top10": sum(1 for it in items if it.get("top") in (1, 10)) if any(it.get("fwci") is not None for it in items) else None,
        "top1": sum(1 for it in items if it.get("top") == 1),
        "countries": len(countries) if countries else None,
        "i10": sum(1 for c in cites if c >= 10),
    }


def cites_by_year(items: list[dict], span: int = 12) -> dict:
    """Citations received per year across all papers (OpenAlex), last `span` years."""
    tot: dict[int, int] = {}
    for it in items:
        for y, n in (it.get("cites_by_year") or {}).items():
            tot[int(y)] = tot.get(int(y), 0) + int(n)
    if not tot:
        return {}
    last = max(tot)
    return {str(y): tot.get(y, 0) for y in range(last - span + 1, last + 1)}


# ---------------------------------------------------------------- awards

# The publications sheet's Awards tab (owner asked, 2026-12-14): one row per award, the
# owner's whole list from the CV. Paper (CV numbers, several allowed) links it to papers;
# rows with no Paper get suggestions once a matching paper is in the sheet (see link_awards).
AWARD_COLUMNS = {"year": "year", "award": "award", "organization": "org", "organisation": "org",
                 "work": "work", "title": "work", "recipient": "recipient", "details": "details",
                 "paper": "paper", "papers": "paper", "link": "link", "url": "link", "source": "link"}
AWARD_SUGGEST = 0.6    # a Work title this close to a paper's title is suggested in the run summary


def parse_awards_tab(values: list[list[str]]) -> list[dict]:
    if not values:
        return []
    head = [AWARD_COLUMNS.get(_norm_header(h), "") for h in values[0]]
    out = []
    for i, raw in enumerate(values[1:], start=2):
        r = {}
        for k, f in enumerate(head):
            if f and k < len(raw) and f not in r:
                r[f] = re.sub(r"\s+", " ", str(raw[k])).strip()
        if not r.get("award"):
            continue
        y = re.search(r"\b(19[5-9]\d|20\d\d)\b", r.get("year", ""))
        paper = r.get("paper", "")
        out.append({"row": i, "year": int(y.group(1)) if y else None, "award": r["award"][:160],
                    "org": r.get("org", "")[:120], "work": r.get("work", "")[:300],
                    "recipient": r.get("recipient", "")[:80], "details": r.get("details", "")[:160],
                    "link": safe_url(r.get("link", "")),
                    "papers": paper_ids(paper), "unlinked": paper.strip().lower() in ("none", "no", "n")})
    return out


def title_key(t: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", (t or "").lower().replace("&", " and "))).strip()


def link_awards(awards: list[dict], items: list[dict]) -> tuple[dict[str, list[dict]], list[tuple]]:
    """Which papers each award belongs to: only its Paper column (CV numbers; owner's rule,
    2026-12-14). For awards with no Paper, a paper whose title is close to the award's Work is
    suggested in the run summary; nothing is linked by title. Returns ({paper id: [awards]}, suggestions)."""
    from difflib import SequenceMatcher
    ids = {it["id"]: it for it in items}
    keys = [(it, title_key(it.get("title", ""))) for it in items]
    linked: dict[str, list[dict]] = {}
    sugg = []
    for a in awards:
        for pid in a["papers"]:
            if pid in ids:
                linked.setdefault(pid, []).append(a)
        wk = title_key(a["work"])
        if not a["papers"] and not a["unlinked"] and len(wk.split()) >= 3:
            best, score = None, 0.0
            for it, k in keys:
                sc = (1.0 if k == wk else SequenceMatcher(None, wk, k).ratio()) if k else 0.0
                if sc > score:
                    best, score = it, sc
            if best and score >= AWARD_SUGGEST:
                sugg.append((a, best, score))
    for pid in linked:
        linked[pid].sort(key=lambda a: (-(a["year"] or 0), a["row"]))
    return linked, sugg


def public_award(a: dict) -> dict:
    return {k: v for k, v in (("y", a["year"]), ("t", a["award"]), ("o", a["org"]),
                              ("r", a["recipient"]), ("d", a["details"]),
                              ("u", a.get("link", ""))) if v}


def report_awards(awards: list[dict], sugg: list[tuple], linked: dict, env=os.environ) -> None:
    ids = {p for a in awards for p in a["papers"]}
    unknown = sorted(p for p in ids if not any(a in linked.get(p, []) for a in awards if p in a["papers"]))
    log(f"Awards: {len(awards)} in the Awards tab, {sum(len(v) for v in linked.values())} links to "
        f"{len(linked)} papers, {len(sugg)} suggestions"
        + (f"; Paper numbers not in the sheet: {', '.join(p.upper() for p in unknown)}" if unknown else ""))
    for a, it, sc in sugg:
        log(f"  award suggestion row {a['row']} → {KINDS[it['kind']]}-{it['n']} ({sc:.0%}): {a['award'][:60]}")
    path = env.get("GITHUB_STEP_SUMMARY")
    if path and (sugg or unknown):
        rows = ["## Awards", ""]
        if unknown:
            rows += [f"The Awards tab's *Paper* column names CV numbers that aren't in the sheet: "
                     f"{', '.join(p.upper() for p in unknown)}.", ""]
        if sugg:
            rows += ["Possible matches (not linked). If one is right, put its CV number in the Awards tab's *Paper* "
                     "column; `none` stops the suggestion.", "",
                     "| Row | Award | Work | Maybe | Match |", "|---|---|---|---|---|"]
            rows += [f"| {a['row']} | {a['year'] or ''} {a['award'][:50].replace('|', '/')} | {a['work'][:70].replace('|', '/')} | "
                     f"{KINDS[it['kind']]}-{it['n']} {str(it['title'][:70]).replace('|', '/')} | {sc:.0%} |" for a, it, sc in sugg]
        with open(path, "a") as f:
            f.write("\n".join(rows) + "\n")


# Fields published in pubs.json (sheet notes, Drive data, etc. never are).
PUBLIC_FIELDS = ("id", "kind", "n", "title", "authors", "me", "journal", "journal_full", "year", "volume",
                 "issue", "pages", "citation", "epub", "status", "abstract", "doi", "pmid", "pmcid", "url",
                 "pdf", "cites", "fwci", "top", "topics", "atype", "role", "is_oa", "trainee", "featured", "new", "page", "news", "awards")


def public_item(it: dict) -> dict:
    it = dict(it)
    # The sheet's Article link wins; else the DOI, else PubMed.
    it["url"] = "" if it.get("no_link") else it.get("link") or (
        f"https://doi.org/{it['doi']}" if it.get("doi") else
        f"https://pubmed.ncbi.nlm.nih.gov/{it['pmid']}/" if it.get("pmid") else "")
    it.setdefault("pdf", "")
    it["page"] = f"p/{it['id']}/"
    return {k: it.get(k) for k in PUBLIC_FIELDS if it.get(k) not in (None, "", [], False)} | {"cites": it.get("cites")}


# ---------------------------------------------------------------- demo data

def demo_items(count: int, names: list[str]) -> list[dict]:
    rnd = random.Random(7)
    journals = ["Pediatr Radiol", "AJR Am J Roentgenol", "Radiographics", "J Digit Imaging", "Radiology",
                "J Am Coll Radiol", "Acad Radiol", "Hepatology", "J Pediatr", "Appl Radiol", "Abdom Radiol (NY)",
                "Eur Radiol", "Clin Imaging", "Pediatrics", "J Pediatr Surg", "Pediatr Blood Cancer", "Liver Transpl",
                "Radiol Clin North Am", "Semin Ultrasound CT MR", "Insights Imaging", "Emerg Radiol", "Clin Radiol",
                "J Magn Reson Imaging", "Magn Reson Imaging Clin N Am", "Br J Radiol", "Cancer", "Gastroenterology"]
    words = ["liver", "MR elastography", "informatics", "workflow", "children", "hepatoblastoma", "ultrasound",
             "radiology report", "machine learning", "quality improvement", "fibrosis", "fatty liver disease",
             "imaging", "dashboard", "enterprise imaging", "resident education", "social media", "CT dose",
             "appendicitis", "kidney stones", "craniosynostosis", "radiation safety"]
    surnames = ["Dillman JR", "Trout AT", "Zhang B", "Smith EA", "Lee J", "Patel S", "Garcia M", "Nguyen T",
                "Brown K", "Kim H", "Rossi L", "Chen W", "Ali N", "Moore P"]
    items = []
    for i in range(count):
        kind = "peer" if rnd.random() < 0.6 else "other"
        year = rnd.choice(range(1998, 2027)) if rnd.random() < 0.3 else rnd.choice(range(2010, 2027))
        k = rnd.randint(2, 8)
        authors = rnd.sample(surnames, k)
        pos = rnd.random()
        role = "first" if pos < 0.3 else "senior" if pos < 0.6 else "co"
        idx = 0 if role == "first" else k if role == "senior" else rnd.randint(1, k - 1)
        authors.insert(idx, names[0])
        w = rnd.sample(words, 3)
        title = f"{w[0].capitalize()} and {w[1]} in pediatric {w[2]}: a {rnd.choice(['review', 'retrospective study', 'pictorial essay', 'single-center experience', 'case report'])}"
        n = i + 1
        pid = f"{'pr' if kind == 'peer' else 'npr'}-{n}"
        cites = rnd.choice([0, 1, 2, 3, 5, 8, 12, 20, 35, 60, 110]) if rnd.random() < 0.9 else None
        has_pdf = rnd.random() < 0.35
        items.append({
            "id": pid, "kind": kind, "n": n, "title": title, "authors": authors,
            "me": [authors.index(names[0])], "journal": rnd.choice(journals), "year": year,
            "volume": str(rnd.randint(10, 60)), "issue": str(rnd.randint(1, 12)),
            "pages": f"{(p := rnd.randint(100, 2000))}-{p + rnd.randint(3, 12)}",
            "citation": "", "status": "Final",
            "abstract": [{"label": "Background", "text": "Placeholder abstract for the layout preview. " * 3},
                         {"label": "Results", "text": "Demo data only; the real site uses PubMed abstracts. " * 2}],
            "doi": f"10.0000/demo.{n}", "pmid": str(10000000 + n), "pmcid": "",
            "url": f"https://doi.org/10.0000/demo.{n}", "pdf": "pdf/demo.pdf" if has_pdf else "",
            "cites": cites, "topics": [t for t in DEMO_TAGS if rnd.random() < 0.15], "role": role,
            "atype": (["Original research"] * 5 + ARTICLE_TYPES[1:6])[i % 10] if kind == "peer" else ["Case report", "Case report", "Abstract", "Preprint", "Other"][i % 5], "atype_set": True, "is_oa": has_pdf,
            "mesh": [], "keywords": w, "topics_override": [],
            "trainee": rnd.random() < 0.25, "featured": i in (3, 11, 24, 40, 45, 50, 55, 58),
            "awards": [{"y": 2015, "t": "Certificate of Merit", "o": "RSNA", **({"u": "https://example.org/"} if i == 5 else {})}] if i in (5, 17, 30) else [],
            "new": year >= 2025 and rnd.random() < 0.5,
            "cites_by_year": {str(y): rnd.randint(0, 6) for y in range(max(year, 2014), 2027)} if cites else {},
            "fwci": round(rnd.lognormvariate(0.3, 0.8), 2) if cites is not None else None,
            "top": rnd.choice([0] * 12 + [10] * 4 + [1]) if cites else 0,
        })
    return items


DEMO_PDF = (b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj 2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj "
            b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n")


# ---------------------------------------------------------------- site output

def esc(s) -> str:
    return html.escape(str(s if s is not None else ""), quote=True)


def static_list(items: list[dict]) -> str:
    """Plain HTML list for search engines and no-JS visitors (app.js replaces it)."""
    out, year = [], None
    for it in items:
        if it.get("year") != year:
            if year is not None:
                out.append("</ol>")
            year = it.get("year")
            out.append(f'<h2 class="yr">{esc(year or "Undated")}</h2><ol class="static">')
        authors = ", ".join(it.get("authors", []))
        t = f'<a href="p/{esc(it["id"])}/">{esc(it["title"])}</a>'
        out.append(f'<li id="{esc(it["id"])}">{t}. {esc(authors)}. <i>{esc(it.get("journal", ""))}</i> {esc(it.get("year") or "")}.</li>')
    if year is not None or items:
        out.append("</ol>")
    return "\n".join(out)


def person_ld(cfg: dict, site_url: str) -> dict:
    """The owner as a schema.org Person, with the full name and its variants so search
    engines connect "Alex Towbin", "Alexander J. Towbin" and "Towbin AJ" (owner asked, 2026-12-16)."""
    full = cfg.get("full_name") or cfg["name"]
    p = {"@type": "Person", "name": full, "url": site_url}
    alt = [n for n in dict.fromkeys([cfg["name"]] + list(cfg.get("alternate_names") or [])) if n and n != full]
    if alt:
        p["alternateName"] = alt
    parts = full.replace(".", "").split()
    if len(parts) >= 2:
        p["givenName"], p["familyName"] = parts[0], parts[-1]
    for k, f in (("honorificSuffix", "honorific_suffix"), ("jobTitle", "job_title")):
        if cfg.get(f):
            p[k] = cfg[f]
    if cfg.get("affiliations"):
        p["affiliation"] = [{"@type": "Organization", "name": a} for a in cfg["affiliations"]]
    return p


def seo_name(cfg: dict) -> str:
    return cfg.get("seo_name") or cfg.get("full_name") or cfg["name"]


def json_ld(cfg: dict, site_url: str) -> str:
    data = {"@context": "https://schema.org", "@type": "ProfilePage", "url": site_url,
            "name": f"{seo_name(cfg)}: Publications",
            "mainEntity": person_ld(cfg, site_url)}
    same = [p["url"] for p in cfg.get("profiles", []) if isinstance(p, dict) and safe_url(p.get("url", ""))]
    if same:
        data["mainEntity"]["sameAs"] = same  # ORCID etc.: helps search engines link the profiles
    return json.dumps(data).replace("</", "<\\/")


def sort_items(items: list[dict]) -> list[dict]:
    return sorted(items, key=lambda it: (-(it.get("year") or 0), it["kind"] != "peer", -it["n"]))


def link_media_papers(media: list[dict], blog: list[dict], ids, labels: dict | None = None) -> dict[str, list[dict]]:
    """Media rows whose Paper column names papers on the site → {paper id: rows}; a story about
    two papers counts for both. Those media rows get the *Research* type (a chip on the Media
    page). Unknown papers are dropped with a warning. `labels` ({id: "Journal 2021"}) names the
    papers when a story links to more than one."""
    news: dict[str, list[dict]] = {}
    for r in media + blog:
        keep = []
        for pid in r.get("papers") or []:
            if pid not in ids:
                warn(f"Media sheet: Paper {pid.upper()} isn't on the site; link dropped ({r['title'][:60]})")
            else:
                keep.append(pid)
                news.setdefault(pid, []).append(r)
        r["papers"] = keep
        if keep:
            r["paper_labels"] = {p: (labels or {}).get(p, "") for p in keep}
            if not r.get("blog") and "Research" not in r["kinds"]:
                r["kinds"].append("Research")
    return news


def write_site(items: list[dict], cfg: dict, site_url: str, demo: bool = False) -> None:
    if OUT.exists():
        shutil.rmtree(OUT)
    shutil.copytree(SITE, OUT, ignore=shutil.ignore_patterns("index.html", "404.html", "paper.html", "impact.html", "about.html", "media.html", "*.md"))
    media, blog = cfg.get("_media") or ([], [])
    media_on = bool(media or blog)
    if media_on:
        NAV_HIDE.discard("media")
    else:
        NAV_HIDE.add("media")
    items = sort_items(items)
    st = stats(items, cfg.get("_countries"))
    for r in media + blog:
        r["papers"] = follow_moves(r.get("papers") or [], cfg.get("_moved") or {})
    cfg["_news"] = link_media_papers(media, blog, {it["id"] for it in items}, {
        it["id"]: " ".join(str(x) for x in (it.get("journal"), it.get("year")) if x) for it in items})
    pub = [public_item(it) | ({"news": [{"t": r["title"], "o": r["outlet"], "d": r.get("date", ""), "u": r["url"]}
                                        for r in cfg["_news"][it["id"]]]} if it["id"] in cfg["_news"] else {})
           for it in items]
    topics = sorted({t for it in pub for t in it.get("topics", [])})
    colors = topic_colors(cfg.get("tags", []))
    payload = {"generated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ"), "demo": demo,
               "stats": st, "topics": topics, "topic_colors": {t: colors[t] for t in topics if t in colors},
               "atypes": type_order(cfg, pub), "items": pub}
    # The page's code version, also in pubs.json (always fetched fresh): a page a browser kept
    # from before an update sees the mismatch and loads the new page once.
    code = hashlib.sha1(b"".join((SITE / f).read_bytes() for f in ("index.html", "app.js", "cite.js", "style.css"))).hexdigest()[:8]
    payload["code"] = code
    (OUT / "pubs.json").write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
    if demo:
        (OUT / "pdf").mkdir(exist_ok=True)
        (OUT / "pdf" / "demo.pdf").write_bytes(DEMO_PDF)

    year = date.today().year
    start = cfg.get("copyright_start_year") or year
    years = f"{start}–{year}" if start < year else str(year)
    counter = goatcounter_url(cfg)
    profiles = profile_links(cfg)
    all_icons = load_icons()
    used = {ICON_FOR.get(p["name"].lower()) for p in profiles}
    icons = {k: v for k, v in all_icons.items() if k in used}
    page_cfg = {"name": cfg["name"], "sites": cfg.get("sites", []), "home_url": cfg.get("home_url", ""),
                "profiles": profiles, "icons": icons, "goatcounter": counter, "goatcounter_prefix": cfg.get("goatcounter_prefix", ""), "code": code}
    desc = cfg.get("description", "")
    subs = {
        "{{TITLE}}": esc(f"{seo_name(cfg)} · Publications" if cfg.get("seo_name") else cfg["title"]),
        "{{NAME}}": esc(cfg["name"]), "{{PORTRAIT}}": portrait_img(cfg, "about/"),
        **{"{{%s}}" % k.upper(): header_line(cfg, k) for k in ("credentials", "role")},
        "{{DESCRIPTION}}": esc(desc), "{{SITE_URL}}": esc(site_url), "{{YEARS}}": esc(years),
        "{{COPYRIGHT}}": esc(cfg.get("copyright_holder", cfg["name"])),
        "{{STATIC_LIST}}": static_list(items), "{{JSONLD}}": json_ld(cfg, site_url),
        "{{CONFIG}}": json.dumps(page_cfg).replace("</", "<\\/"),
        "{{NF_CONFIG}}": json.dumps({"goatcounter": counter, "prefix": cfg.get("goatcounter_prefix", "")}).replace("</", "<\\/"),
        "{{COUNT}}": str(st["total"]), "{{VERSION}}": (version := hashlib.sha1(json.dumps(payload).encode() + b"".join(
            (SITE / f).read_bytes() for f in ("style.css", "app.js", "cite.js", "paper.html", "impact.html", "about.html", "media.html", "../scripts/icons.json"))).hexdigest()[:8]),
    }
    for name in ("index.html", "404.html"):
        t = (SITE / name).read_text().replace("{{NAV}}", page_nav("home" if name == "index.html" else "", "" if name == "index.html" else "/"))
        for k, v in subs.items():
            t = t.replace(k, v)
        (OUT / name).write_text(t)
    (OUT / "robots.txt").write_text(f"User-agent: *\nAllow: /\n\nSitemap: {site_url}sitemap.xml\n")
    # One page per paper (share links, Google Scholar), plus the sitemap and feed.
    pcfg = dict(cfg, _topic_colors=colors, _years=years, _profiles=profiles_html(cfg, all_icons))
    template = (SITE / "paper.html").read_text()
    for it in pub:
        d = OUT / "p" / it["id"]
        d.mkdir(parents=True, exist_ok=True)
        (d / "index.html").write_text(paper_page(it, pcfg, site_url, template, version))
    moved = cfg.get("_moved") or {}
    for old, new in moved.items():  # renumbered papers: the old address forwards
        (OUT / "p" / old).mkdir(parents=True, exist_ok=True)
        (OUT / "p" / old / "index.html").write_text(moved_page(old, new, site_url))
    (OUT / "moved.json").write_text(json.dumps(moved, sort_keys=True))
    (OUT / "impact").mkdir(exist_ok=True)
    (OUT / "impact" / "index.html").write_text(impact_page(
        items, st, cfg.get("_countries"), cfg, site_url, (SITE / "impact.html").read_text(), version, years,
        profiles_html(cfg, all_icons, root="../"), counter))
    (OUT / "about").mkdir(exist_ok=True)
    if cfg.get("_portrait"):
        (OUT / "about" / f"{PORTRAIT_FILE}.jpg").write_bytes(cfg["_portrait"][0])
        (OUT / "about" / f"{PORTRAIT_FILE}@2x.jpg").write_bytes(cfg["_portrait"][1])
    (OUT / "about" / "index.html").write_text(about_page(
        items, st, cfg, site_url, (SITE / "about.html").read_text(), version, years,
        profiles_html(cfg, all_icons, root="../"), counter))
    if media_on:
        (OUT / "media").mkdir(exist_ok=True)
        for name, data in (cfg.get("_media_assets") or {}).get("files", {}).items():
            (OUT / "media" / name).parent.mkdir(parents=True, exist_ok=True)
            (OUT / "media" / name).write_bytes(data)
        (OUT / "media" / "index.html").write_text(media_page(
            media, blog, cfg, site_url, (SITE / "media.html").read_text(), version, years,
            profiles_html(cfg, all_icons, root="../"), counter))
    today = date.today().isoformat()
    urls = [site_url, f"{site_url}impact/", f"{site_url}about/"] + ([f"{site_url}media/"] if media_on else [])
    urls += [f"{site_url}p/{it['id']}/" for it in pub]
    (OUT / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        + "".join(f"<url><loc>{esc(u)}</loc><lastmod>{today}</lastmod></url>" for u in urls) + "</urlset>\n")
    (OUT / "feed.xml").write_text(atom_feed(items, cfg, site_url))
    log(f"Built {OUT} — {st['total']} publications ({st['peer']} peer-reviewed), {st['pdfs']} PDFs")


# ---------------------------------------------------------------- "new" papers

NEW_DAYS = 60


def paper_keys(it: dict) -> list[str]:
    """What identifies a paper whatever its CV number: DOI, PMID, and its title within its tab."""
    keys = []
    if it.get("doi"):
        keys.append("doi:" + str(it["doi"]).lower())
    if it.get("pmid"):
        keys.append(f"pmid:{it['pmid']}")
    if title_key(it.get("title", "")):
        keys.append(f"t:{it.get('kind', '')}:{title_key(it['title'])}")
    return keys


def track_moves(items: list[dict], cache: "Cache", earlier: list[dict] | None = None) -> dict[str, str]:
    """Renumbered papers (owner, 2026-12-24: a CV number can change, rarely). Each paper is
    remembered by its DOI / PMID / title; when one comes back under a new id, the old page
    forwards to the new one ({old id: new id}, kept for good in the cache as `_moved` and
    published as moved.json). `earlier` (the live site's pubs.json items) stands in for the
    cache's `_ids` if the Actions cache was lost. A paper's first-seen date moves with it."""
    live = {it["id"] for it in items}
    prev = cache.data.get("_ids")
    if not isinstance(prev, dict):
        prev = {k: e["id"] for e in earlier or [] if e.get("id") for k in paper_keys(e)}
    cur: dict[str, str] = {}
    dup = set()
    for it in items:
        for k in paper_keys(it):
            if cur.get(k, it["id"]) != it["id"]:
                dup.add(k)
            cur[k] = it["id"]
    for k in dup:
        cur.pop(k)
    moved = dict(cache.data.get("_moved") or {})
    fresh = {}
    for k, new in cur.items():
        old = prev.get(k)
        if old and old != new and old not in live:
            if moved.get(old) != new:
                fresh[old] = new
            moved[old] = new
    for old in list(moved):  # follow chains (a → b, then b → c)
        n, hops = moved[old], 0
        while n in moved and n not in live and hops < 20:
            n, hops = moved[n], hops + 1
        moved[old] = n
    moved = {o: n for o, n in moved.items() if o not in live and n in live and o != n}
    seen = cache.data.get("_seen")
    if isinstance(seen, dict):
        for o, n in moved.items():
            if o in seen:
                seen.setdefault(n, seen[o])
    cache.data["_ids"] = {k: v for k, v in prev.items() if v not in live and k not in cur} | cur
    cache.data["_moved"] = moved
    for o, n in sorted(fresh.items()):
        warn(f"Renumbered: {o.upper()} is now {n.upper()}; p/{o}/ forwards to p/{n}/. "
             "Update any media or award row that names the old number.")
    return moved


def follow_moves(ids: list[str], moved: dict[str, str]) -> list[str]:
    """Paper columns that still name an old number point at the paper's new number."""
    out = []
    for p in ids:
        p = moved.get(p, p)
        if p not in out:
            out.append(p)
    return out


def moved_page(old: str, new: str, site_url: str) -> str:
    url = f"{site_url}p/{new}/"
    return (f'<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8"><title>Moved</title>'
            f'<meta name="robots" content="noindex"><link rel="canonical" href="{esc(url)}">'
            f'<meta http-equiv="refresh" content="0; url=../{esc(new)}/"></head>'
            f'<body><p>This paper\'s page moved: <a href="../{esc(new)}/">{esc(url)}</a></p></body></html>\n')


def mark_new(items: list[dict], cache: "Cache", now: float | None = None) -> int:
    """Remember when each paper first appeared (kept in the metadata cache).
    'New' = first seen in the last NEW_DAYS days and from this year or last
    (so old papers added to the sheet later aren't flagged). The first run
    records everything as already known."""
    now = now or time.time()
    seen = cache.data.get("_seen")
    first_run = not isinstance(seen, dict)
    if first_run:
        seen = {}
    this_year = datetime.fromtimestamp(now, timezone.utc).year
    n = 0
    for it in items:
        t = seen.setdefault(it["id"], 0 if first_run else now)
        it["first_seen"] = t
        it["new"] = bool(t and now - t < NEW_DAYS * 86400 and (it.get("year") or 0) >= this_year - 1)
        n += it["new"]
    cache.data["_seen"] = seen
    return n


# ---------------------------------------------------------------- link check

LINK_OK_TTL = 3 * 86400
LINK_BAD_TTL = 86400


def link_status(url: str) -> str:
    """'ok', 'broken' (404/410, or the site doesn't exist) or 'unknown'
    (blocked, rate-limited, timed out, server error: not reported)."""
    try:
        r = requests.get(url, timeout=20, allow_redirects=True, stream=True,
                         headers={"User-Agent": "Mozilla/5.0 (compatible; link-check; +https://publications.alextowbin.com/)"})
        r.close()
    except requests.exceptions.ConnectionError as e:
        return "broken" if "Name or service not known" in str(e) or "NameResolution" in str(e) or "getaddrinfo" in str(e) else "unknown"
    except requests.RequestException:
        return "unknown"
    if r.status_code in (404, 410):
        return "broken"
    if r.status_code < 400 and moved_to_home(url, r.url):
        return "broken"  # the article is gone and the site sends visitors to its home page
    return "ok" if r.status_code < 400 else "unknown"


def moved_to_home(url: str, final: str) -> bool:
    """True when a link to an article page ended up at a site's home page after redirects."""
    from urllib.parse import urlparse
    a, b = urlparse(url), urlparse(final or url)
    return a.path.strip("/") != "" and b.path.strip("/") == "" and not b.query


def check_links(items: list[dict], cache: "Cache", check=link_status, workers: int = 12) -> list[dict]:
    """Check each sheet Article link (cached for days); return broken items."""
    from concurrent.futures import ThreadPoolExecutor
    urls = sorted({it["link"] for it in items if it.get("link")})
    status, todo = {}, []
    for u in urls:
        st = cache.get(f"lk2:{u}", LINK_OK_TTL)
        if st == "broken" and cache.get(f"lk2:{u}", LINK_BAD_TTL) is None:
            st = None  # re-check broken ones daily
        if st is None:
            todo.append(u)
        else:
            status[u] = st
    if todo:
        with ThreadPoolExecutor(workers) as ex:
            for u, st in zip(todo, ex.map(check, todo)):
                status[u] = st
                cache.put(f"lk2:{u}", st)
    return [it for it in items if it.get("link") and status.get(it["link"]) == "broken"]


def check_media_links(rows: list[dict], cache: "Cache", check=link_status) -> list[dict]:
    """Check every media link (main and "Also at"). Returns the broken ones as
    {title, outlet, url}; drop_dead_media() then takes them off the page."""
    links = [{"link": r["url"], "r": r, "outlet": r["outlet"]} for r in rows]
    links += [{"link": a["url"], "r": r, "outlet": a["outlet"]} for r in rows for a in r.get("also", [])]
    return [{"title": b["r"]["title"], "outlet": b["outlet"], "url": b["link"]} for b in check_links(links, cache, check)]


def drop_dead_media(rows: list[dict], dead: list[dict]) -> list[dict]:
    """Leave out links that are gone (owner's rule, 2026-12-06: flagged in the run summary,
    not shown). A row whose main link is gone but has a working "Also at" link moves to it."""
    gone = {d["url"] for d in dead}
    out = []
    for r in rows:
        also = [a for a in r.get("also", []) if a["url"] not in gone]
        if r["url"] in gone:
            if not also:
                continue
            first, also = also[0], also[1:]
            r = {**r, "url": first["url"], "outlet": first["outlet"], "yt": youtube_id(first["url"])}
        out.append({**r, "also": also})
    return out


def report_media_links(dead: list[dict], env=os.environ) -> None:
    if not dead:
        log("Media links: none broken")
        return
    warn(f"{len(dead)} media link(s) look broken (404 or site gone); they're left off the Media page. See the run summary.")
    for r in dead:
        log(f"  Broken: {r['title'][:90]} | {r['outlet'][:40]} | {r['url']}")
    path = env.get("GITHUB_STEP_SUMMARY")
    if path:
        def cell(x):
            return str(x).replace("|", "\\|").replace("\n", " ")
        rows = ["## Broken media links", "", f"{len(dead)} link(s) in the media sheet returned 404 or point to a site that "
                "no longer exists. They're left off the Media page until the link works again; update the URL in the sheet "
                "if the story moved (the Internet Archive may have a copy).", "", "| Title | Outlet | Link |", "|---|---|---|"]
        rows += [f"| {cell(r['title'][:90])} | {cell(r['outlet'])} | {cell(r['url'])} |" for r in dead]
        with open(path, "a") as f:
            f.write("\n".join(rows) + "\n")


def fetch_page(url: str) -> str | None:
    """The page's text (HTML, or a PDF's raw text), or None if it can't be read (403, timeout,
    not a page…). Sent with the site's own User-Agent: sites that turn away automated visits
    are read from the Internet Archive instead, never by posing as a browser."""
    try:
        r = requests.get(url, timeout=20, allow_redirects=True, stream=True,
                         headers={"User-Agent": UA, "Accept": "text/html,*/*;q=0.8", "Accept-Language": "en"})
        if r.status_code != 200:
            r.close()
            return None
        ctype = r.headers.get("content-type", "")
        data = b""
        for chunk in r.iter_content(65536):
            data += chunk
            if len(data) > 3_000_000:
                break
        r.close()
    except requests.RequestException:
        return None
    if "pdf" in ctype:
        return data.decode("latin-1", "ignore")
    if "html" in ctype or "xml" in ctype or not ctype:
        return data.decode(r.encoding or "utf-8", "ignore")
    return None


def page_mentions(url: str, words: list[str], fetch=None) -> str:
    """'yes' if the page contains one of `words` (case-insensitive), 'no' if it loads without
    them, 'blocked' if it can't be read. Only the page is fetched; nothing about the owner is sent."""
    text = (fetch or fetch_page)(url)
    if text is None:
        return "blocked"
    low = text.lower()
    return "yes" if any(w in low for w in words) else "no"


def archive_mentions(url: str, words: list[str]) -> str:
    """Same test on the Internet Archive's latest copy of the page (for sites that turn away
    automated visits). 'yes', 'no' or 'blocked' (no copy)."""
    return page_mentions("https://web.archive.org/web/2id_/" + url, words)


def check_media_mentions(rows: list[dict], cache: "Cache", names: list[str], check=page_mentions,
                         workers: int = 12, archive=archive_mentions) -> dict[str, list[dict]]:
    """Does each media page mention the owner? Rows marked Verified = Y in the sheet are skipped.
    A 'yes' is kept for good (once confirmed it's done); 'no' and 'blocked' are retried after
    30 days until the owner checks them and marks them Verified. Returns {'yes'|'no'|'blocked': rows}."""
    from concurrent.futures import ThreadPoolExecutor
    words = sorted({n.split()[0].lower() for n in names if n.strip()})
    out: dict[str, list[dict]] = {"yes": [], "no": [], "blocked": []}
    todo = []
    for r in rows:
        if r.get("verified"):
            continue
        st = cache.get("mn:" + r["url"], 3650 * 86400)
        if st in ("no", "blocked") and cache.get("mn:" + r["url"], 30 * 86400) is None:
            st = None
        if st is None:
            todo.append(r)
        else:
            out[st].append(r)
    if todo:
        with ThreadPoolExecutor(workers) as ex:
            for r, st in zip(todo, ex.map(lambda x: check(x["url"], words), todo)):
                cache.put("mn:" + r["url"], st)
                out[st].append(r)
    # Pages the site wouldn't serve: read the Internet Archive's copy instead (once per page).
    retry = [r for r in out["blocked"] if cache.get("ma:" + r["url"], 30 * 86400) is None]
    if retry:
        with ThreadPoolExecutor(min(workers, 6)) as ex:
            for r, st in zip(retry, ex.map(lambda x: archive(x["url"], words), retry)):
                cache.put("ma:" + r["url"], st)
                if st == "yes":
                    cache.put("mn:" + r["url"], "yes")
                    out["blocked"].remove(r)
                    out["yes"].append(r)
                    r["via_archive"] = True
    return out


def hide_unconfirmed_media(rows: list[dict], no_mention: list[dict]) -> tuple[list[dict], list[dict]]:
    """Leave out entries whose page loads but doesn't name the owner (owner's rule, 2026-12-06:
    wrong links aren't shown), unless the sheet says Verified = Y or the title notes "not named"
    (research coverage the owner knows doesn't mention them). Returns (kept, hidden)."""
    bad = {r["url"] for r in no_mention}
    keep, hidden = [], []
    for r in rows:
        (hidden if r["url"] in bad and not r.get("verified") and not r.get("not_named") else keep).append(r)
    return keep, hidden


def report_media_mentions(res: dict[str, list[dict]], env=os.environ) -> None:
    n = sum(len(res[k]) for k in ("yes", "no", "blocked"))
    log(f"Media name check ({n} rows not marked Verified): {len(res['yes'])} have your name, {len(res['no'])} load "
        f"without it, {len(res['blocked'])} couldn't be read (blocked, sign-in or video pages)")
    for st, label in (("no", "No mention"), ("blocked", "Couldn't read")):
        for r in res[st]:
            log(f"  {label}: {r['title'][:90]} | {r['outlet'][:40]} | {r['url']}")
    for r in res.get("hidden", []):
        log(f"  Hidden (page doesn't name you; put Y in its Verified column to show it): {r['title'][:90]} | {r['url']}")
    for r in res["yes"]:
        if r.get("via_archive"):
            log(f"  Confirmed from the Internet Archive copy: {r['title'][:90]} | {r['url']}")
    path = env.get("GITHUB_STEP_SUMMARY")
    if path and (res["no"] or res["blocked"]):
        def cell(x):
            return str(x).replace("|", "\\|").replace("\n", " ")
        rows = ["## Media pages to check", "", "Pages that load but don't contain your name are hidden from the Media page (unless the title "
                "says \"not named\"); your name may be in a photo, video or audio only. Then pages that couldn't be "
                "read (they block automated visits); those stay on the page.", "",
                "Once you've checked one, put Y in its Verified column (F); it will show and won't be listed again, even if the column is later wiped.", "",
                "| Result | Title | Outlet | Link |", "|---|---|---|---|"]
        hidden = {r["url"] for r in res.get("hidden", [])}
        rows += [f"| {'Hidden: no mention' if r['url'] in hidden else label} | {cell(r['title'][:90])} | "
                 f"{cell(r['outlet'])} | {cell(r['url'])} |"
                 for st, label in (("no", "No mention (shown: not named)"), ("blocked", "Couldn't read (shown)"))
                 for r in res[st]]
        with open(path, "a") as f:
            f.write("\n".join(rows) + "\n")


DOI_RX = re.compile(r"10\.\d{4,9}/[^\s\"'<>&]+")
PMID_RX = re.compile(r"(?:pubmed\.ncbi\.nlm\.nih\.gov/|ncbi\.nlm\.nih\.gov/pubmed/)(\d{5,9})", re.I)
PMC_RX = re.compile(r"\bPMC\d{5,9}\b", re.I)


def norm_words(t: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", (t or "").lower()).split())


def paper_refs(text: str, papers: list[dict]) -> list[tuple[str, str]]:
    """Which of the owner's papers does a news page point to? A DOI, PubMed or PMC link to the
    paper, or the paper's full title (6+ words) in the page. Returns [(paper id, how)], no repeats."""
    from urllib.parse import unquote
    raw = unquote(text or "")
    dois = {d.lower().rstrip(".,;:)]}'\"") for d in DOI_RX.findall(raw)}
    pmids = set(PMID_RX.findall(raw))
    pmcs = {m.upper() for m in PMC_RX.findall(raw)}
    words = None
    out, seen = [], set()
    for p in papers:
        how = ""
        if p.get("doi") and p["doi"].lower() in dois:
            how = "DOI link"
        elif p.get("pmid") and str(p["pmid"]) in pmids:
            how = "PubMed link"
        elif p.get("pmcid") and p["pmcid"].upper() in pmcs:
            how = "PubMed Central link"
        else:
            t = norm_words(p.get("title", ""))
            if len(t.split()) >= 6:
                if words is None:
                    import html as _html
                    words = " " + norm_words(_html.unescape(re.sub(r"<[^>]+>", " ", raw))) + " "
                if f" {t} " in words:
                    how = "paper title"
        if how and p["id"] not in seen:
            seen.add(p["id"])
            out.append((p["id"], how))
    return out


def suggest_media_papers(rows: list[dict], papers: list[dict], cache: "Cache", fetch=fetch_page,
                         workers: int = 12, archive=None) -> list[dict]:
    """For media rows with no Paper yet, look for links to (or titles of) the owner's papers on
    the story's page, so the owner can fill in the Paper column. Suggestions only; nothing is
    linked automatically. A find is kept for good, a miss is retried after 30 days.
    Returns [{title, outlet, url, papers: [(id, how)]}]."""
    from concurrent.futures import ThreadPoolExecutor
    archive = archive or (lambda u: fetch("https://web.archive.org/web/2id_/" + u))
    ids = {p["id"] for p in papers}
    # "mp2:" (was "mp:"): finds are stored as CV ids, and the Non-peer-reviewed numbers
    # shifted on 2026-12-14, so every page is looked at once more.
    todo, found = [], {}
    for r in rows:
        if r.get("papers") or r.get("blog"):
            continue
        got = cache.get("mp2:" + r["url"], 3650 * 86400)
        if got == [] and cache.get("mp2:" + r["url"], 30 * 86400) is None:
            got = None
        if got is None:
            todo.append(r)
        else:
            found[r["url"]] = got

    def look(r):
        text = fetch(r["url"])
        if text is None:
            text = archive(r["url"])
        return [list(x) for x in paper_refs(text or "", papers)]
    if todo:
        with ThreadPoolExecutor(workers) as ex:
            for r, got in zip(todo, ex.map(look, todo)):
                cache.put("mp2:" + r["url"], got)
                found[r["url"]] = got
    out = []
    for r in rows:
        got = [tuple(x) for x in found.get(r["url"]) or [] if x[0] in ids]
        if got and not r.get("papers") and not r.get("blog"):
            out.append({"title": r["title"], "outlet": r["outlet"], "url": r["url"], "papers": got})
    return out


def report_media_papers(sugg: list[dict], papers: list[dict], env=os.environ) -> None:
    titles = {p["id"]: p.get("title", "") for p in papers}
    log(f"Paper suggestions: {len(sugg)} media stories look like they're about one of your papers "
        "(put the CV number in the media sheet's Paper column to link them)")
    for s in sugg:
        ids = ", ".join(f"{i.upper()} ({how})" for i, how in s["papers"])
        log(f"  Suggest: {ids} for: {s['title'][:80]} | {s['url']}")
    path = env.get("GITHUB_STEP_SUMMARY")
    if path and sugg:
        def cell(x):
            return str(x).replace("|", "\\|").replace("\n", " ")
        rows = ["## Media stories that look like they're about a paper", "",
                "Found from a DOI or PubMed link on the story's page, or the paper's full title. To link one, "
                "put the CV number in the media sheet's **Paper** column (G): the story gets a *Read the paper* "
                "link and the paper gets an *In the news* badge. Check it first; nothing is linked automatically.", "",
                "| Story | Outlet | Paper | Found by |", "|---|---|---|---|"]
        rows += [f"| [{cell(s['title'][:80])}](<{s['url']}>) | {cell(s['outlet'])} | "
                 f"{cell(i.upper())}: {cell(titles.get(i, '')[:70])} | {how} |"
                 for s in sugg for i, how in s["papers"]]
        with open(path, "a") as f:
            f.write("\n".join(rows) + "\n")


def report_links(broken: list[dict], env=os.environ) -> None:
    """Warnings on the Actions run, plus a table in the run's summary page."""
    if not broken:
        log("Links: no broken Article links found")
        return
    broken = sorted(broken, key=lambda it: (it["kind"], it["n"]))
    warn(f"{len(broken)} Article link(s) in the sheet look broken (404 or site gone); see the run summary.")
    for it in broken[:20]:
        print(f"::warning::Broken link {KINDS[it['kind']]}-{it['n']}: {it['link']}", flush=True)
    path = env.get("GITHUB_STEP_SUMMARY")
    if path:
        def cell(s):
            return str(s).replace("|", "\\|").replace("\n", " ")
        rows = ["## Broken Article links", "", f"{len(broken)} link(s) returned 404 or point to a site that no longer exists. "
                "Fix them in the sheet's *Article link* column (or add the PDF to the Drive folder).", "",
                "| CV # | Title | Link | PDF on site |", "|---|---|---|---|"]
        rows += [f"| {KINDS[it['kind']]}-{it['n']} | {cell(it['title'][:90])} | {cell(it['link'])} | {'yes' if it.get('pdf') else 'no'} |"
                 for it in broken]
        with open(path, "a") as f:
            f.write("\n".join(rows) + "\n")


# ---------------------------------------------------------------- profile icons

ICON_FOR = {"orcid": "orcid", "google scholar": "scholar", "scholar": "scholar", "scopus": "scopus", "pubmed": "pubmed",
            "doximity": "doximity", "linkedin": "linkedin", "instagram": "instagram", "x": "x", "twitter": "x"}


def load_icons(path: Path = ROOT / "scripts" / "icons.json") -> dict:
    """{key: [viewBox, path d]}: Academicons (SIL OFL) and others; see site/ICONS-LICENSE.txt."""
    return json.loads(path.read_text())


def profile_links(cfg: dict) -> list[dict]:
    return [{"name": str(p["name"])[:40], "url": p["url"]} for p in cfg.get("profiles", [])
            if isinstance(p, dict) and p.get("name") and safe_url(p.get("url", ""))
            and p["url"].startswith("https://")]


def profiles_html(cfg: dict, icons: dict, root: str = "../../") -> str:
    """Static icon links for pages without app.js (same look as the main page)."""
    def svg(key):
        vb, d = icons[key]
        return f'<svg viewBox="{esc(vb)}" aria-hidden="true" focusable="false"><path d="{esc(d)}"/></svg>'
    out = []
    for p in profile_links(cfg):
        key = ICON_FOR.get(p["name"].lower())
        if key in icons:
            out.append(f'<a class="plink i-{key}" href="{esc(p["url"])}" target="_blank" rel="noopener me" '
                       f'aria-label="{esc(p["name"])}" title="{esc(p["name"])}">{svg(key)}</a>')
        else:
            out.append(f'<a class="pill" href="{esc(p["url"])}" target="_blank" rel="noopener me">{esc(p["name"])} ↗</a>')
    return "".join(out)


def report_top_cited(items: list[dict], env=os.environ, n: int = 25) -> None:
    """Most-cited papers in the log and run summary (to help pick Featured rows)."""
    top = sorted((it for it in items if it.get("cites")), key=lambda it: -it["cites"])[:n]
    if not top:
        return
    feat = sum(1 for it in items if it.get("featured"))
    log(f"Most cited ({feat} marked Featured in the sheet):")
    for it in top:
        log(f"  {KINDS[it['kind']]}-{it['n']} {it['cites']} cites {it.get('year') or ''} {it.get('role', '')}"
            f"{' [featured]' if it.get('featured') else ''}: {it['title'][:100]}")
    path = env.get("GITHUB_STEP_SUMMARY")
    if path:
        rows = ["## Most cited", "", "Mark up to six rows `Featured` = Y in the sheet to choose the *Selected publications* strip.", "",
                "| CV # | Citations | Year | Role | Featured | Title |", "|---|---|---|---|---|---|"]
        rows += [f"| {KINDS[it['kind']]}-{it['n']} | {it['cites']} | {it.get('year') or ''} | {it.get('role', '')} | "
                 f"{'Y' if it.get('featured') else ''} | {str(it['title'][:100]).replace('|', '/')} |" for it in top]
        with open(path, "a") as f:
            f.write("\n".join(rows) + "\n")


def report_partial_authors(items: list[dict], env=os.environ) -> list[dict]:
    """Papers whose full author list is unknown: no PubMed or Crossref record
    was found and the sheet's Authors column is empty, so only the first author
    and the owner are shown. The fix is the Authors column, or a PMID or DOI in the sheet (owner wants every author listed, 2026-12-05)."""
    part = sorted((it for it in items if "…" in it.get("authors", [])), key=lambda it: (it["kind"], it["n"]))
    if not part:
        log("Authors: every paper has its full author list")
        return part
    warn(f"{len(part)} paper(s) show only part of the author list (no PubMed/Crossref record); see the run summary.")
    for it in part:
        log(f"  incomplete authors {KINDS[it['kind']]}-{it['n']} {it.get('year') or ''} {it.get('journal', '')}: {it['title'][:90]}")
    path = env.get("GITHUB_STEP_SUMMARY")
    if path:
        rows = ["## Incomplete author lists", "", f"{len(part)} paper(s) have no PubMed or Crossref record, so the site shows "
                "only the first author and you. Fill in the sheet's *Authors* column (as in the CV: \"Smith A, Towbin AJ\"), or add the PMID or DOI.", "",
                "| CV # | Year | Journal | Title |", "|---|---|---|---|"]
        rows += [f"| {KINDS[it['kind']]}-{it['n']} | {it.get('year') or ''} | {str(it.get('journal', ''))[:40].replace('|', '/')} | "
                 f"{str(it['title'][:100]).replace('|', '/')} |" for it in part]
        with open(path, "a") as f:
            f.write("\n".join(rows) + "\n")
    return part


# ---------------------------------------------------------------- per-paper pages + feed

GOATCOUNTER_RE = re.compile(r"[a-z0-9][a-z0-9-]{1,48}")


def goatcounter_url(cfg: dict) -> str:
    code = str(cfg.get("goatcounter") or "").strip().lower()
    return f"https://{code}.goatcounter.com/count" if GOATCOUNTER_RE.fullmatch(code) else ""


def scholar_name(a: str) -> str:
    """'Towbin AJ' -> 'Towbin, AJ' (Google Scholar's citation_author)."""
    m = re.match(r"^(.*\S)\s+([A-Z]{1,4})$", a.strip())
    return f"{m.group(1)}, {m.group(2)}" if m else a.strip()


def paper_news_html(rows: list[dict]) -> str:
    """'In the news' on a paper's page: media rows whose Paper column names it."""
    if not rows:
        return ""
    lis = "".join(f'<li><a href="{esc(r["url"])}" rel="noopener">{esc(r["title"])}</a> '
                  f'<span class="pnm">{esc(r["outlet"])}{" · " + esc(r["date"]) if r.get("date") else ""}</span></li>'
                  for r in rows)
    return f'<section class="pnews" aria-labelledby="h-news"><h2 id="h-news">In the news</h2><ul>{lis}</ul></section>'


def paper_awards_html(awards: list[dict]) -> str:
    """'Awards' on a paper's page, from the sheet's Awards tab."""
    if not awards:
        return ""
    def name(a):
        u = safe_url(a.get("u", ""))
        return f'<a href="{esc(u)}" rel="noopener">{esc(a["t"])}</a>' if u else esc(a["t"])
    lis = "".join(f'<li>{name(a)}<span class="pnm">{esc(award_meta(a))}</span></li>' for a in awards)
    return f'<section class="pnews pawards" aria-labelledby="h-awards"><h2 id="h-awards">Awards</h2><ul>{lis}</ul></section>'


def award_meta(a: dict) -> str:
    return " · ".join(str(x) for x in (a.get("o"), a.get("y"), a.get("r") and f"Awarded to {a['r']}", a.get("d")) if x)


def paper_page(it: dict, cfg: dict, site_url: str, template: str, version: str) -> str:
    authors = [a for a in it.get("authors", []) if a and a != "…"]
    page_url = f"{site_url}p/{it['id']}/"
    kind = " · ".join(x for x in ("Peer-reviewed" if it["kind"] == "peer" else "", it.get("atype") or "") if x) or "Publication"
    venue_bits = [it.get("journal") or ""]
    if it.get("year"):
        venue_bits.append(str(it["year"]))
    src = ""
    if it.get("volume"):
        src = it["volume"] + (f"({it['issue']})" if it.get("issue") else "") + (f":{it['pages']}" if it.get("pages") else "")
    abstract_txt = " ".join(s["text"] for s in it.get("abstract", []))
    desc = (abstract_txt[:290].rsplit(" ", 1)[0] + "…") if len(abstract_txt) > 300 else abstract_txt
    desc = desc or f"{', '.join(authors[:4])}{' et al.' if len(authors) > 4 else ''}. {it.get('journal', '')} {it.get('year') or ''}."
    mine = {a for i, a in enumerate(it.get("authors", [])) if i in set(it.get("me", []))}
    full = cfg.get("full_name") or ""
    fm = re.match(r"^(\S+)\s+(.*\S)\s+(\S+)$", full) or re.match(r"^(\S+)()\s+(\S+)$", full)
    me_scholar = f"{fm.group(3)}, {fm.group(1)} {fm.group(2)}".strip() if fm else ""
    meta = [("citation_title", it["title"])] + [("citation_author", me_scholar if (a in mine and me_scholar) else scholar_name(a))
                                                for a in authors]
    if it.get("year"):
        meta.append(("citation_publication_date", str(it["year"])))
    for k, v in (("citation_journal_title", it.get("journal_full") or it.get("journal")),
                 ("citation_journal_abbrev", it.get("journal")), ("citation_volume", it.get("volume")),
                 ("citation_issue", it.get("issue")), ("citation_doi", it.get("doi")), ("citation_pmid", it.get("pmid")),
                 ("citation_abstract_html_url", page_url), ("citation_pdf_url", it.get("pdf"))):
        if v:
            meta.append((k, v))
    pg = (it.get("pages") or "").split("-")
    if pg[0]:
        meta.append(("citation_firstpage", pg[0]))
    if len(pg) > 1 and pg[1]:
        meta.append(("citation_lastpage", pg[1]))
    scholar = "\n".join(f'<meta name="{k}" content="{esc(v)}">' for k, v in meta)
    ld = {"@context": "https://schema.org", "@type": "ScholarlyArticle", "headline": it["title"][:250], "url": page_url,
          "author": [person_ld(cfg, site_url) if (a in mine and full) else {"@type": "Person", "name": a}
                     for a in authors[:50]],
          "isPartOf": {"@type": "Periodical", "name": it.get("journal_full") or it.get("journal") or ""}}
    if it.get("year"):
        ld["datePublished"] = str(it["year"])
    if it.get("doi"):
        ld["sameAs"] = f"https://doi.org/{it['doi']}"
    if abstract_txt:
        ld["abstract"] = abstract_txt[:5000]
    me = set(it.get("me", []))
    au_html = ", ".join(f'<strong class="me">{esc(a)}</strong>' if i in me else esc(a)
                        for i, a in enumerate(it.get("authors", [])))
    venue = f"<i>{esc(it.get('journal', ''))}</i>" + (" · " + esc("; ".join(x for x in [str(it.get('year') or ''), src] if x)) if it.get("year") or src else "")
    acts = []
    pdf = it.get("pdf") or ""
    if pdf and not re.match(r"^https?://", pdf):
        pdf = "../../" + pdf  # demo builds use a relative path
    if pdf:
        acts.append(f'<a class="btn primary b-pdf" href="{esc(pdf)}">Read PDF</a>')
    if it.get("url"):
        acts.append(f'<a class="btn{" primary" if not it.get("pdf") else ""}" href="{esc(it["url"])}" rel="noopener">View at journal ↗</a>')
    acts.append(f'<a class="btn ghost" href="../../#{esc(it["id"])}">Cite &amp; share</a>')
    abstract = ""
    if it.get("abstract"):
        ps = "".join(f"<p>{'<b>' + esc(s['label']) + '.</b> ' if s.get('label') else ''}{esc(s['text'])}</p>" for s in it["abstract"])
        abstract = f'<section class="abstract"><h2>Abstract</h2>{ps}</section>'
    topics = "".join(f'<a class="chip t{cfg["_topic_colors"].get(t, 7)}" href="../../?topic={esc(requests.utils.quote(t))}">{esc(t)}</a>'
                     for t in it.get("topics", []))
    ids = []
    if it.get("doi"):
        ids.append(f'<a class="id" href="https://doi.org/{esc(it["doi"])}">DOI {esc(it["doi"])}</a>')
    if it.get("pmid"):
        ids.append(f'<a class="id" href="https://pubmed.ncbi.nlm.nih.gov/{esc(it["pmid"])}/">PMID {esc(it["pmid"])}</a>')
    if it.get("pmcid"):
        ids.append(f'<a class="id" href="https://pmc.ncbi.nlm.nih.gov/articles/{esc(it["pmcid"])}/">{esc(it["pmcid"])}</a>')
    if it.get("cites") is not None:
        ids.append(f'<span class="id">{it["cites"]:,} citations</span>')
    if it.get("fwci") is not None:
        ids.append(f'<span class="id" title="Field-weighted citation impact: 1.0 = world average for similar papers (OpenAlex)">'
                   f'{it["fwci"]:.1f}× field average</span>')
    counter = goatcounter_url(cfg)
    prefix = cfg.get("goatcounter_prefix", "")
    title = f"{it['title']} · {cfg.get('full_name') or cfg['name']}"
    # Same rules as app.js: skip Do Not Track, local previews and the owner's browser (#nocount).
    pixel = count_pixel(counter, prefix + "/p/" + it["id"] + "/")
    badges = []
    if it.get("top") in (1, 10):
        badges.append(f'<span class="tag top" title="Among the most cited {it["top"]}% of papers in its field and year (OpenAlex)">Top {it["top"]}%</span>')
    if it.get("trainee"):
        badges.append('<span class="tag trainee" title="Written with a trainee I mentored">Mentor</span>')
    if it.get("new"):
        badges.append('<span class="tag new">New</span>')
    vals = {
        "{{PAGE_TITLE}}": esc(title), "{{DESCRIPTION}}": esc(desc), "{{PAGE_URL}}": esc(page_url), "{{SITE_URL}}": esc(site_url),
        "{{SITE_NAME}}": esc(cfg["title"]), "{{NAME}}": esc(cfg["name"]), "{{OG_TITLE}}": esc(it["title"]),
        "{{SCHOLAR}}": scholar, "{{JSONLD}}": json.dumps(ld, ensure_ascii=False).replace("</", "<\\/"),
        "{{EYEBROW}}": esc(" · ".join(x for x in [kind, str(it.get("year") or "")] if x)),
        "{{TITLE}}": esc(it["title"]), "{{AUTHORS}}": au_html, "{{VENUE}}": venue, "{{BADGES}}": "".join(badges),
        "{{ACTIONS}}": "".join(acts), "{{ABSTRACT}}": abstract or '<p class="noabs">No abstract available.</p>',
        "{{NEWS}}": paper_awards_html(it.get("awards", [])) + paper_news_html(cfg.get("_news", {}).get(it["id"], [])),
        "{{TOPICS}}": topics, "{{IDS}}": "".join(ids), "{{ID}}": esc(it["id"]), "{{PIXEL}}": pixel,
        "{{VERSION}}": version, "{{COPYRIGHT}}": esc(cfg.get("copyright_holder", cfg["name"])),
        "{{NAV}}": page_nav("", "../../"),
        "{{YEARS}}": esc(cfg["_years"]), "{{PROFILES}}": cfg.get("_profiles", ""),
    }
    out = template
    for k, v in vals.items():
        out = out.replace(k, v)
    return out


def atom_feed(items: list[dict], cfg: dict, site_url: str, limit: int = 40) -> str:
    """Newest papers first (first seen, then year)."""
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    top = sorted(items, key=lambda it: (-(it.get("first_seen") or 0), -(it.get("year") or 0), it["kind"] != "peer", -it["n"]))[:limit]

    def ts(it):
        t = it.get("first_seen") or 0
        if t:
            return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        return f"{it.get('year') or 2000}-01-01T00:00:00Z"
    entries = []
    for it in top:
        url = f"{site_url}p/{it['id']}/"
        au = [a for a in it.get("authors", []) if a != "…"]
        summ = f"{', '.join(au[:6])}{' et al.' if len(au) > 6 else ''}. {it.get('journal', '')} {it.get('year') or ''}."
        entries.append(f"<entry><title>{esc(it['title'])}</title><link href=\"{esc(url)}\"/><id>{esc(url)}</id>"
                       f"<updated>{ts(it)}</updated><summary>{esc(summ)}</summary></entry>")
    return ('<?xml version="1.0" encoding="utf-8"?>\n<feed xmlns="http://www.w3.org/2005/Atom">'
            f"<title>{esc(cfg['title'])}</title><link href=\"{esc(site_url)}\"/>"
            f"<link rel=\"self\" href=\"{esc(site_url)}feed.xml\"/><id>{esc(site_url)}</id><updated>{now}</updated>"
            f"<author><name>{esc(cfg['name'])}</name></author>" + "".join(entries) + "</feed>\n")


# ---------------------------------------------------------------- main

def enrich(recs: list[dict], cfg: dict, cache: Cache, offline: bool) -> list[dict]:
    names = cfg["author_names"]
    pm, cr, oa = {}, {}, {}
    if not offline:
        pm = fetch_pubmed(sorted({r["pmid"] for r in recs if r["pmid"]}), cache)
        cr = fetch_crossref(sorted({r["doi"] for r in recs if r["doi"] and not r["pmid"]}), cache)
        oa = fetch_openalex(recs, cache)
    items = []
    for r in recs:
        o = oa.get(f"pmid:{r['pmid']}") if r["pmid"] else None
        if o is None and r["doi"]:
            o = oa.get(f"doi:{r['doi'].lower()}")
        it = merge(r, pm.get(r["pmid"]), cr.get(r["doi"].lower()) if r["doi"] else None, o, names)
        # Topics are the owner's tags (owner's choice, 2026-12-05); an old
        # "Topics" column counts as more tags.
        it["topics"] = clean_tags(r.get("tags_raw", []) + r.get("topics_override", []), cfg.get("tags", []),
                                  f"{KINDS[r['kind']]}-{r['n']}")
        # Article type (owner asked, 2026-12-16); "Whitepaper" is a type, not a topic.
        it["atype"] = article_type(it, r.get("atype_sheet", ""), r.get("tags_raw", []), cfg,
                                   f"{KINDS[r['kind']]}-{r['n']}")
        it["topics"] = [t for t in it["topics"] if _tkey(t) not in TYPE_TAGS]
        apply_journal_rules(it, r["journal"], cfg)
        items.append(it)
    dedupe_openalex(items)
    if not offline:
        cfg["_countries"] = fetch_citing_countries([it.get("oa_id", "") for it in items], cache)
    return items


# Article types, in the order the filter lists them (owner asked, 2026-12-16).
ARTICLE_TYPES = ["Original research", "Review", "Perspective", "Quality improvement report", "Applied informatics report", "Guideline / consensus", "White paper", "Case report",
                 "Editorial / commentary", "Abstract", "Preprint", "Book chapter", "Other"]
TYPE_TAGS = {"whitepaper": "White paper", "white paper": "White paper", "white paper consensus": "White paper"}
PREPRINT_SERVERS = {"medrxiv", "biorxiv", "res sq", "research square", "arxiv", "ssrn", "preprints"}
CASE_JOURNALS = {"appl radiol", "j pediatr case rep"}   # educational case series
REVIEW_JOURNALS = {"radiographics"}                      # educational reviews
PM_TYPES = [  # PubMed publication types, most specific first
    ("Preprint", {"preprint"}),
    ("Guideline / consensus", {"practice guideline", "guideline", "consensus development conference",
                               "consensus development conference, nih"}),
    ("Case report", {"case reports"}),
    ("Review", {"review", "systematic review", "meta-analysis", "scoping review"}),
    ("Editorial / commentary", {"editorial", "comment", "letter", "news", "interview", "introductory journal article"}),
]
OA_TYPES = {"preprint": "Preprint", "review": "Review", "editorial": "Editorial / commentary",
            "letter": "Editorial / commentary", "book-chapter": "Book chapter", "book": "Book chapter",
            "dataset": "Other", "erratum": "Other"}


# Titles that say what a paper is (added 2026-12-16: PubMed lists the 2021 TSC diagnostic
# criteria and recommendations only as "Journal Article"). Titles that merely mention
# guidelines in a study ("Implementation of … Guidelines", "Guidelines Can Reduce …") don't count.
TITLE_WHITEPAPER = re.compile(r"\bwhite ?papers?\b", re.I)
TITLE_GUIDELINE = re.compile(r"\b(guidelines?|recommendations|consensus|diagnostic criteria|"
                             r"appropriateness criteria|practice parameters?|position statement)\b", re.I)
TITLE_REPLY = re.compile(r"^\s*(response|reply|comment|re:|erratum|correction)\b", re.I)
TITLE_STUDY = re.compile(r"\b(implementation|adherence|compliance|impact|effects?|analysis|outcomes?|"
                         r"agreement|can|reduces?|reduced|using|survey|evaluation|assessment|validation|"
                         r"variation|utilization|accuracy|performance|cohort|trial)\b", re.I)
NOT_BY_TITLE = {"preprint", "editorial", "comment", "letter", "news", "interview", "published erratum"}


def type_choices(cfg: dict | None) -> list[str]:
    """The allowed article types: the sheet's dropdown (read_type_options), else ARTICLE_TYPES."""
    got = [str(t).strip() for t in (cfg or {}).get("article_types") or [] if str(t).strip()]
    return got or list(ARTICLE_TYPES)


def match_type(value: str, allowed: list[str]) -> str:
    """A sheet value -> one of the allowed types: same words ignoring case and punctuation,
    or the first word ("Guideline" -> "Guideline / consensus"), or a Whitepaper spelling."""
    k = _tkey(value)
    if not k:
        return ""
    hit = next((t for t in allowed if _tkey(t) == k), None) or \
        next((t for t in allowed if _tkey(t).split(" ")[0] == k), None)
    if not hit and k in TYPE_TAGS:
        hit = next((t for t in allowed if _tkey(t) == _tkey(TYPE_TAGS[k])), None)
    return hit or ""


def type_order(cfg: dict, pub: list[dict]) -> list[str]:
    """The Type filter's order: the dropdown's order, then any other type in use."""
    out = type_choices(cfg)
    seen = {_tkey(t) for t in out}
    for it in pub:
        t = it.get("atype")
        if t and _tkey(t) not in seen:
            out.append(t)
            seen.add(_tkey(t))
    return out


def report_article_types(items: list[dict], cfg: dict | None = None, env=os.environ) -> list[dict]:
    """Papers with an empty Article type cell: the build guessed the type (PubMed, title,
    journal…). Listed in the run summary so the owner can confirm it in the sheet."""
    auto = sorted((it for it in items if not it.get("atype_set")), key=lambda it: (it["kind"], it["n"]))
    if not auto:
        log("Article types: every paper has one in the sheet")
        return auto
    log(f"Article types: {len(auto)} paper(s) have no Article type in the sheet; the automatic type is used")
    for it in auto:
        log(f"  automatic type {KINDS[it['kind']]}-{it['n']}: {it.get('atype')} ({it['title'][:80]})")
    path = env.get("GITHUB_STEP_SUMMARY")
    if path:
        rows = ["## Article types to confirm", "", f"{len(auto)} paper(s) have an empty *Article type* cell, so the site "
                "guessed the type. Pick one in the sheet's dropdown to make it final.", "",
                "| CV # | Guessed type | Journal | Title |", "|---|---|---|---|"]
        rows += [f"| {KINDS[it['kind']]}-{it['n']} | {it.get('atype', '')} | {str(it.get('journal', ''))[:40].replace('|', '/')} | "
                 f"{str(it['title'][:100]).replace('|', '/')} |" for it in auto]
        with open(path, "a") as f:
            f.write("\n".join(rows) + "\n")
    return auto


def title_type(title: str) -> str:
    t = title or ""
    if TITLE_REPLY.search(t):
        return ""
    if TITLE_WHITEPAPER.search(t):
        return "White paper"
    if TITLE_GUIDELINE.search(t) and not TITLE_STUDY.search(t):
        return "Guideline / consensus"
    return ""


def _tkey(t: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z]+", " ", (t or "").lower())).strip()


def article_type(it: dict, sheet: str, tags: list[str], cfg: dict | None = None, where: str = "") -> str:
    """One article type per paper. The sheet's optional Article type column wins, then a
    Whitepaper tag, then the title (white paper, guidelines / recommendations / consensus,
    unless PubMed calls it a preprint or a letter), then PubMed's publication types, preprint servers and abstracts,
    OpenAlex / Crossref types, journal rules (case series, RadioGraphics), and finally
    Original research (peer-reviewed) or Other."""
    allowed = type_choices(cfg)
    if sheet:
        hit = match_type(sheet, allowed)
        if hit:
            it["atype_set"] = True
            return hit
        warn(f"{where}: article type '{sheet[:40]}' isn't in the Article type dropdown ({', '.join(allowed)}); "
             "using the automatic type")
    if any(_tkey(t) in TYPE_TAGS for t in tags):
        return "White paper"
    pm = {t.strip().lower() for t in it.get("types") or [] if t}
    by_title = "" if pm & NOT_BY_TITLE else title_type(it.get("title") or "")
    if by_title:
        return by_title
    for name, keys in PM_TYPES:
        if pm & keys:
            return name
    j = (it.get("journal") or "").strip().lower().rstrip(".")
    if j in PREPRINT_SERVERS or "posted-content" in pm:
        return "Preprint"
    where_txt = " ".join(str(it.get(k) or "") for k in ("doi", "volume", "issue")).lower()
    if "suppl" in where_txt and it.get("kind") != "peer":
        return "Abstract"
    if "book-chapter" in pm:
        return "Book chapter"
    oa = OA_TYPES.get(it.get("oa_type") or "")
    if oa:
        return oa
    if j in CASE_JOURNALS:
        return "Case report"
    if j in REVIEW_JOURNALS:
        return "Review"
    return "Original research" if it.get("kind") == "peer" else "Other"


def dedupe_openalex(items: list[dict]) -> list[tuple[dict, dict]]:
    """OpenAlex merges a preprint into its published version, so both rows get the same
    work and the same citations (found 2026-12-16: a medRxiv preprint and its Nature Health
    paper were both "top 1%" with the same 43 citations). Keep the citation numbers on one
    row (peer-reviewed first, then the newest) and clear them on the others, so totals,
    top 1%/10% and FWCI count the work once. Returns (kept, cleared) pairs."""
    groups: dict[str, list[dict]] = {}
    for it in items:
        if re.fullmatch(r"W\d+", it.get("oa_id") or ""):
            groups.setdefault(it["oa_id"], []).append(it)
    pairs = []
    for same in groups.values():
        if len(same) < 2:
            continue
        same.sort(key=lambda it: (it.get("kind") != "peer", -(it.get("year") or 0), it.get("n") or 0))
        for other in same[1:]:
            other.update(cites=None, cites_by_year={}, fwci=None, top=0, oa_id="")
            pairs.append((same[0], other))
    for keep, other in pairs:
        log(f"OpenAlex counts {other['id'].upper()} as the same work as {keep['id'].upper()}; "
            f"its citations are counted once, on {keep['id'].upper()}.")
    return pairs


def _jkey(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def apply_journal_rules(it: dict, sheet_journal: str, cfg: dict) -> None:
    """Owner's per-journal rule from config.json: share_pdf_journals = the
    owner may share these PDFs (like PDF OK = Y, unless the row says
    PDF OK = N). Links always come from the sheet's Article link column."""
    names = {_jkey(sheet_journal), _jkey(it.get("journal")), _jkey(it.get("journal_full"))} - {""}
    if names & {_jkey(j) for j in cfg.get("share_pdf_journals", [])} and it.get("pdf_ok") != "no":
        it["pdf_ok"] = "yes"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--demo", type=int, metavar="N", help="build with N synthetic publications (no network)")
    ap.add_argument("--rows", type=Path, help="JSON file {tab name: [[header…], [row…]…]} instead of the sheet")
    ap.add_argument("--offline", action="store_true", help="skip PubMed/Crossref/OpenAlex lookups")
    args = ap.parse_args(argv)
    cfg = load_config()
    site_url = (os.environ.get("SITE_URL") or cfg.get("site_url") or "/").rstrip("/") + "/"
    site_url = re.sub(r"^http://", "https://", site_url)  # Pages reports http:// until HTTPS is enforced

    if args.demo:
        items = demo_items(args.demo, cfg["author_names"])
        cfg["_countries"] = {c: (nm, k) for c, nm, k in [
            ("AU", "Australia", 640), ("BR", "Brazil", 410), ("CA", "Canada", 1300), ("CN", "China", 2100),
            ("EG", "Egypt", 35), ("FR", "France", 520), ("DE", "Germany", 980), ("IN", "India", 760),
            ("IL", "Israel", 90), ("IT", "Italy", 700), ("JP", "Japan", 450), ("KR", "Korea", 380),
            ("MX", "Mexico", 60), ("NL", "Netherlands", 330), ("SG", "Singapore", 25), ("ES", "Spain", 290),
            ("SE", "Sweden", 120), ("CH", "Switzerland", 210), ("TR", "Turkey", 180), ("GB", "United Kingdom", 1500),
            ("US", "United States", 12000), ("IS", "Iceland", 4), ("KE", "Kenya", 8)]}
        from io import BytesIO
        from PIL import Image
        b = BytesIO()
        Image.new("RGB", (600, 800), (120, 132, 150)).save(b, "JPEG")
        cfg["_portrait"] = make_portrait(b.getvalue(), cfg["name"])
        cfg["_media"] = parse_media(demo_media())

        def fake_get(url, n=[0]):  # placeholder pictures, no network
            n[0] += 1
            im = Image.new("RGB", (480, 360), (40 + 25 * (n[0] % 5), 70 + 18 * (n[0] % 4), 110 + 20 * (n[0] % 3)))
            buf = BytesIO()
            im.save(buf, "JPEG")
            return type("R", (), {"status_code": 200, "content": buf.getvalue(), "text": "", "headers": {}})()
        import tempfile
        cfg["_media_assets"] = media_assets(cfg["_media"][0], Cache(path=Path("/nonexistent/x.json")), get=fake_get,
                                            folder=Path(tempfile.mkdtemp()))
        write_site(items, cfg, site_url, demo=True)
        return 0

    gs = None
    if args.rows:
        tabs = json.loads(args.rows.read_text())
        cfg["_bio"] = clean_bio(tabs.get(cfg.get("bio_tab", "About")))
        cfg["_awards"] = parse_awards_tab(tabs.get(cfg.get("awards_tab", "Awards")) or [])
        if tabs.get(cfg.get("media_tab") or "Media"):
            cfg["_media"] = parse_media(tabs[cfg.get("media_tab") or "Media"])
    else:
        sheet_id = google_id(os.environ.get("PUBS_SHEET_ID"))
        gs = google_session()
        if not sheet_id or gs is None:
            raise SystemExit("Missing PUBS_SHEET_ID or GOOGLE_SERVICE_ACCOUNT (repo secrets). "
                             "For a preview without them: python scripts/build.py --demo 120")
        tabs = read_sheet(gs, sheet_id, cfg["tabs"])
        opts = read_tag_options(gs, sheet_id, tabs)
        if opts:  # the sheet's dropdown is the tag list; config.json "tags" is the fallback
            cfg["tags"] = opts
            log(f"Tags (from the sheet's dropdown): {', '.join(opts)}")
        check_headers(tabs)
        types = read_type_options(gs, sheet_id, tabs)
        if types:  # the sheet's Article type dropdown is the type list; ARTICLE_TYPES is the fallback
            cfg["article_types"] = types
            log(f"Article types (from the sheet's dropdown): {', '.join(types)}")
        bio = read_bio(gs, sheet_id, cfg.get("bio_tab", "About"))
        if bio:
            cfg["_bio"] = bio
        cfg["_awards"] = parse_awards_tab(read_awards(gs, sheet_id, cfg.get("awards_tab", "Awards")) or [])
        media_id = google_id(os.environ.get("PUBS_MEDIA_SHEET_ID"))
        if media_id:
            got = read_media(gs, media_id, cfg.get("media_tab", ""))
            if got is not None:
                cfg["_media"] = parse_media(got)
                cfg["_media_bad"] = media_marked_bad(got)
                log(f"Media sheet: {len(cfg['_media_bad'])} links marked Dead or Incorrect in Verified (not shown)")
                log(f"Media sheet: {len(cfg['_media'][0])} media items, {len(cfg['_media'][1])} blog posts")
        else:
            log("Media page: off (no PUBS_MEDIA_SHEET_ID secret)")
    recs = []
    for tab, kind in cfg["tabs"].items():
        got = parse_rows(tabs.get(tab, []), kind)
        log(f"{tab}: {len(got)} publications")
        recs += got
    if not recs:
        raise SystemExit("No publications found in the sheet (check the tab names in config.json).")

    cache = Cache()
    items = enrich(recs, cfg, cache, args.offline)
    earlier = None
    if not isinstance(cache.data.get("_ids"), dict) and not args.offline and site_url.startswith("https://"):
        try:  # the Actions cache was lost: the live site still knows each paper's number
            r = requests.get(f"{site_url}pubs.json", headers={"User-Agent": UA}, timeout=30)
            earlier = r.json().get("items") if r.ok else None
            r = requests.get(f"{site_url}moved.json", headers={"User-Agent": UA}, timeout=30)
            if r.ok and isinstance(r.json(), dict):
                cache.data.setdefault("_moved", r.json())
        except Exception as e:
            warn(f"Earlier paper numbers not read: {type(e).__name__}")
    moved = cfg["_moved"] = track_moves(items, cache, earlier)
    for a in cfg.get("_awards", []):
        a["papers"] = follow_moves(a["papers"], moved)
    n_new = mark_new(items, cache)
    linked, sugg = link_awards(cfg.get("_awards", []), items)
    for it in items:
        it["awards"] = [public_award(a) for a in linked.get(it["id"], [])]
    if cfg.get("_media"):
        log(f"Verified: {remember_verified(cfg['_media'], cache, cfg.pop('_media_bad', set()))} entries remembered "
            "from earlier runs (Y, Dead and Incorrect are kept by link even if the column is wiped; N forgets)")
        gone = sum(1 for x in cfg["_media"] for r in x if r.get("bad"))
        cfg["_media"] = tuple([r for r in x if not r.get("bad")] for x in cfg["_media"])
        if gone:
            log(f"Verified: {gone} entries hidden because an earlier run saw them marked Dead or Incorrect")
        log(f"Paper links: {remember_papers(cfg['_media'], cache)} remembered from earlier runs "
            "(kept by link even if the column is wiped; none unlinks)")
    log(f"New papers (first seen in the last {NEW_DAYS} days): {n_new}")
    broken = None
    dead_media = mentions = paper_sugg = None
    if not args.offline:
        try:
            broken = check_links(items, cache)
        except Exception as e:  # never fail the build over the link report
            warn(f"Link check skipped: {type(e).__name__}")
        if cfg.get("_media"):
            try:
                dead_media = check_media_links(cfg["_media"][0] + cfg["_media"][1], cache)
                cfg["_media"] = tuple(drop_dead_media(x, dead_media) for x in cfg["_media"])
            except Exception as e:
                warn(f"Media link check skipped: {type(e).__name__}")
            try:
                mentions = check_media_mentions(cfg["_media"][0] + cfg["_media"][1], cache, cfg["author_names"])
                split = [hide_unconfirmed_media(x, mentions["no"]) for x in cfg["_media"]]
                cfg["_media"] = tuple(k for k, _ in split)
                mentions["hidden"] = [r for _, h in split for r in h]
            except Exception as e:
                warn(f"Media mention check skipped: {type(e).__name__}")
            try:
                paper_sugg = suggest_media_papers(cfg["_media"][0], items, cache)
            except Exception as e:
                warn(f"Paper suggestions skipped: {type(e).__name__}")
            try:
                cfg["_media_assets"] = media_assets(cfg["_media"][0], cache)
                a = cfg["_media_assets"]
                log(f"Media pictures: {sum(1 for e in a['feat'].values() if e.get('img'))} of {len(a['feat'])} past-year "
                    f"items (only those can be featured), "
                    f"{len(a['thumbs'])} video thumbnails ({len(media_watch(cfg['_media'][0]))} videos)")
            except Exception as e:  # never fail the build over pictures
                warn(f"Media images skipped: {type(e).__name__}")
    cache.save()

    folder = google_id(os.environ.get("PUBS_DRIVE_FOLDER"))
    client, bucket = r2_client()
    if gs and folder and client and cfg.get("pdf_url"):
        port = find_portrait(gs, folder)
        data = download_portrait(gs, port["id"]) if port else None
        if data:
            cfg["_portrait"] = make_portrait(data, cfg["name"])
            cfg["_portrait_from"] = "the Drive folder"
        drive, moved = match_pdfs_by_title(list_drive_pdfs(gs, folder), items)
        log(f"Drive: {len(drive)} PDFs named PR-/NPR-; {len(moved)} matched to a paper by title, not number"
            + (f" (e.g. {', '.join(f'{a.upper()} → {b.upper()}' for a, b in moved[:5])})" if moved else ""))
        n = sync_pdfs(items, drive, cfg, gs, client, bucket)
        log(f"PDFs published: {n}")
    elif not args.rows:
        warn("PDFs skipped: needs PUBS_DRIVE_FOLDER, the R2_* secrets and config pdf_url.")
    if not cfg.get("_portrait") and cfg.get("portrait_url") and not args.offline:
        data = fetch_portrait_url(cfg["portrait_url"])
        cfg["_portrait"] = make_portrait(data, cfg["name"]) if data else None
        cfg["_portrait_from"] = "portrait_url"
    log("Portrait: " + (f"from {cfg.get('_portrait_from')}" if cfg.get("_portrait") else "none"))
    if broken is not None:
        report_links(broken)
    if dead_media is not None:
        report_media_links(dead_media)
    if mentions is not None:
        report_media_mentions(mentions)
    if paper_sugg is not None:
        report_media_papers(paper_sugg, items)
    report_top_cited(items)
    report_partial_authors(items)
    report_article_types(items, cfg)
    report_awards(cfg.get("_awards", []), sugg, linked)
    write_site(items, cfg, site_url)
    return 0


if __name__ == "__main__":
    sys.exit(main())
