"""Offline tests for scripts/build.py (no network: HTTP is stubbed)."""
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import build  # noqa: E402

FIX = ROOT / "tests" / "fixtures"
NAMES = ["Towbin AJ", "Towbin A"]
HEADER = ["CV item #", "PMID", "PMCID", "DOI", "CV section", "First author", "Author position", "Short title",
          "Journal", "Status", "Epub date", "Final citation", "Date added to PubMed", "Last checked", "In CV",
          "Notes", "Trainee mentorship", "Free full text downloaded", "Article link (DOI or journal site)"]


def row(**kw):
    vals = {h: "" for h in HEADER}
    vals.update({"In CV": "Y"})
    vals.update(kw)
    return [vals[h] for h in HEADER]


def test_parse_rows_basic_and_filters():
    rows = [HEADER,
            row(**{"CV item #": "4", "PMID": "15289782", "DOI": "https://doi.org/10.1016/J.X.1", "First author": "Towbin A",
                   "Author position": "First", "Short title": "Beriberi after gastric bypass surgery in adoles...",
                   "Journal": "J Pediatr", "Final citation": "2004; 145:263-267", "Notes": "SECRET NOTE"}),
            row(**{"CV item #": "5", "In CV": "N", "Short title": "Not on CV"}),
            row(**{"CV item #": "", "Short title": "Blank number"}),
            row(**{"CV item #": "6", "Author position": "Last", "Short title": "Senior paper", "Epub date": "2024 May 2",
                   "Free full text downloaded": "Y", "Article link (DOI or journal site)": "javascript:alert(1)"})]
    recs = build.parse_rows(rows, "peer")
    assert [r["id"] for r in recs] == ["pr-4", "pr-6"]
    a, b = recs
    assert a["title"] == "Beriberi after gastric bypass surgery in adoles" and a["title_short"]
    assert a["doi"] == "10.1016/J.X.1" and a["pmid"] == "15289782"
    assert a["year"] == 2004 and a["role"] == "first"
    assert b["role"] == "senior" and b["year"] == 2024 and b["free_text"]
    assert b["link"] == ""  # unsafe URL dropped
    assert "SECRET NOTE" not in json.dumps(recs)  # Notes column is never read


def test_parse_rows_column_order_and_optional_columns():
    hdr = ["Short title", "CV item #", "In CV", "Topics", "PDF OK", "Hide"]
    recs = build.parse_rows([hdr, ["A", "1", "Y", "Liver; Informatics", "N", ""], ["B", "2", "Y", "", "", "Y"]], "other")
    assert len(recs) == 1
    assert recs[0]["id"] == "npr-1" and recs[0]["topics_override"] == ["Liver", "Informatics"]
    assert recs[0]["pdf_ok"] == "no"


@pytest.mark.parametrize("pos,role", [("First", "first"), ("Second", "co"), ("Middle", "co"), ("Last", "senior"),
                                      ("Senior", "senior"), ("", "co")])
def test_role_of(pos, role):
    assert build.role_of(pos) == role


@pytest.mark.parametrize("name,pid", [
    ("PR-076 Schwimmer JB - In Children With Nonalcoholic.pdf", "pr-76"),
    ("NPR-250 Macias J - Overlap Syndrome.pdf", "npr-250"),
    ("npr_7 thing.PDF", "npr-7"),
    ("PR 12.pdf", "pr-12"),
    ("PR-076 draft.docx", None),
    ("Some paper.pdf", None),
    ("SPR-1 x.pdf", None),
])
def test_pdf_id(name, pid):
    assert build.pdf_id(name) == pid


@pytest.mark.parametrize("raw", [
    "FAKEID_abc-1234567890", "FAKEID_abc-1234567890?usp=sharing", " FAKEID_abc-1234567890 \n",
    "https://drive.google.com/drive/folders/FAKEID_abc-1234567890?usp=drive_link",
    "https://docs.google.com/spreadsheets/d/FAKEID_abc-1234567890/edit?gid=0#gid=0",
])
def test_google_id(raw):
    assert build.google_id(raw) == "FAKEID_abc-1234567890"


def test_parse_pubmed_xml():
    rec = build.parse_pubmed_xml((FIX / "pubmed.xml").read_text())["111"]
    assert rec["title"] == "MR elastography of the liver in children"
    assert rec["authors"] == ["Example A", "Towbin AJ", "Towbin RB", "Test Study Group"]
    assert rec["abstract"][0] == {"label": "Background", "text": "Liver stiffness rises with fibrosis."}
    assert rec["journal"] == "Pediatr Radiol" and rec["year"] == 2015
    assert (rec["volume"], rec["issue"], rec["pages"]) == ("45", "3", "371-380")
    assert rec["doi"] == "10.1000/test.111" and rec["pmcid"] == "PMC123456"
    assert "Liver Cirrhosis" in rec["mesh"]


def test_parse_crossref():
    rec = build.parse_crossref(json.loads((FIX / "crossref.json").read_text()))
    assert rec["title"] == "Pediatric radiological case: Pancreatoblastoma"
    assert rec["authors"] == ["Cornejo P", "Towbin AJ"]
    assert rec["journal"] == "Appl Radiol" and rec["year"] == 2015
    assert rec["abstract"] == [{"label": "", "text": "A rare tumor."}]


def test_is_me_exact():
    assert build.is_me("Towbin AJ", NAMES) and build.is_me("Towbin A", NAMES) and build.is_me("towbin a.j.", NAMES)
    assert not build.is_me("Towbin RB", NAMES) and not build.is_me("Towbin R", NAMES)


def test_merge_enriched_and_fallback():
    rec = build.parse_rows([HEADER, row(**{"CV item #": "9", "PMID": "111", "Author position": "Second",
                                           "Short title": "MR elastography of the...", "Journal": "Pediatr Radiol",
                                           "Final citation": "2015; 45:371-380"})], "peer")[0]
    pm = build.parse_pubmed_xml((FIX / "pubmed.xml").read_text())["111"]
    it = build.merge(rec, pm, None, {"cites": 42, "is_oa": True, "license": "cc-by"}, NAMES)
    assert it["title"] == pm["title"] and it["me"] == [1] and it["cites"] == 42 and it["is_oa"]
    assert it["pmcid"] == "PMC123456"
    # No lookup data: sheet only, with me shown after the first author.
    it2 = build.merge(dict(rec, first_author="Example A"), None, None, None, NAMES)
    assert it2["authors"] == ["Example A", "…", "Towbin AJ"] and it2["me"] == [2] and it2["cites"] is None


def test_sheet_journal_wins():
    rec = build.parse_rows([HEADER, row(**{"CV item #": "137", "DOI": "10.37549/JPCR-25-0002", "Short title": "Aortic Stenosis",
                                           "Journal": "J Pediatr Case Rep", "Author position": "Last"})], "other")[0]
    cr = dict(build.parse_crossref(json.loads((FIX / "crossref.json").read_text())), journal="AR", journal_full="Applied Radiology")
    it = build.merge(rec, None, cr, None, NAMES)
    assert it["journal"] == "J Pediatr Case Rep" and it["journal_full"] == ""
    same = build.merge(dict(rec, journal="Appl Radiol"), None, dict(cr, journal="Appl Radiol"), None, NAMES)
    assert same["journal_full"] == "Applied Radiology"


def test_topics():
    rules = build.load_topics()
    it = {"title": "MR elastography of the liver", "mesh": ["Liver Cirrhosis", "Magnetic Resonance Imaging"], "keywords": []}
    t = build.topics_for(it, rules)
    assert "Liver & biliary" in t and "MRI" in t and "Oncology" not in t
    assert build.topics_for(dict(it, topics_override=["Custom"]), rules) == ["Custom"]
    # Short patterns need word boundaries: "act" mustn't match CT.
    assert "CT" not in build.topics_for({"title": "Impact of practice", "mesh": [], "keywords": []}, rules)


@pytest.mark.parametrize("it,ok", [
    ({"is_oa": True, "open_license": True}, True), ({"is_oa": True}, False),  # bronze: free to read, no license
    ({"pmcid": "PMC1"}, True), ({"free_text": True}, False), ({}, False),
    ({"pdf_ok": "yes"}, True), ({"pdf_ok": "no", "open_license": True}, False),
])
def test_pdf_allowed(it, ok):
    assert build.pdf_allowed(it) is ok


def test_journal_rules():
    cfg = {"share_pdf_journals": ["J Pediatr Case Rep"], "no_link_journals": ["J Pediatr Case Rep"]}
    it = {"journal": "Journal of Pediatric Case Reports", "link": "https://doi.org/10.1/x", "doi": "10.1/x", "pdf_ok": ""}
    build.apply_journal_rules(it, "J Pediatr Case Rep", cfg)
    assert it["pdf_ok"] == "yes" and it["link"] == "" and it["no_link"]
    assert build.pdf_allowed(it)
    pub = build.public_item(dict(it, id="npr-1", kind="other", n=1, title="T", role="co"))
    assert not pub.get("url") and pub["no_link"] and pub["doi"] == "10.1/x"
    blocked = {"journal": "J Pediatr Case Rep", "pdf_ok": "no"}
    build.apply_journal_rules(blocked, "J Pediatr Case Rep", cfg)
    assert blocked["pdf_ok"] == "no"  # the row's PDF OK = N still wins
    other = {"journal": "Pediatr Radiol", "pdf_ok": "", "link": "https://x.org"}
    build.apply_journal_rules(other, "Pediatr Radiol", cfg)
    assert other == {"journal": "Pediatr Radiol", "pdf_ok": "", "link": "https://x.org"}


def test_h_index_and_stats():
    assert build.h_index([10, 8, 5, 4, 3]) == 4
    assert build.h_index([0, 0]) == 0
    items = [{"kind": "peer", "role": "first", "year": 2020, "cites": 5, "pdf": "x"},
             {"kind": "other", "role": "co", "year": 2020, "cites": None},
             {"kind": "peer", "role": "senior", "year": 2018, "cites": 1}]
    st = build.stats(items)
    assert st["total"] == 3 and st["peer"] == 2 and st["citations"] == 6 and st["h_index"] == 1
    assert st["years"] == {"2018": 1, "2020": 2} and st["pdfs"] == 1


def test_openalex_batch_and_cache(tmp_path, monkeypatch):
    calls = []

    class R:
        status_code = 200

        def json(self):
            return json.loads((FIX / "openalex.json").read_text())

    def fake_http(method, url, **kw):
        calls.append(kw.get("params", {}).get("filter"))
        return R()

    monkeypatch.setattr(build, "http", fake_http)
    monkeypatch.setattr(build.time, "sleep", lambda s: None)
    cache = build.Cache(tmp_path / "m.json", now=1000.0)
    got = build.fetch_openalex([{"pmid": "111", "doi": ""}, {"pmid": "999", "doi": ""}, {"pmid": "555", "doi": ""}], cache)
    assert got["pmid:111"]["cites"] == 42 and got["pmid:111"]["open_license"] and got["pmid:999"]["cites"] == 3
    assert not got["pmid:999"]["open_license"]
    assert calls == ["pmid:111|999|555"]
    # Second run within a day: cached (the miss too), no request.
    cache.save()
    cache2 = build.Cache(tmp_path / "m.json", now=2000.0)
    build.fetch_openalex([{"pmid": "111", "doi": ""}, {"pmid": "555", "doi": ""}], cache2)
    assert len(calls) == 1


@pytest.mark.parametrize("work,lic,ok", [
    ({"best_oa_location": {"license": "cc-by-nc-nd"}}, "cc-by-nc-nd", True),
    ({"best_oa_location": {"license": None}, "open_access": {"is_oa": True, "oa_status": "bronze"}}, "", False),
    ({"best_oa_location": {"license": "publisher-specific-oa"}}, "publisher-specific-oa", False),
    # green copy without a license, publisher version CC-BY: counts
    ({"best_oa_location": {"license": None}, "locations": [{"license": None}, {"license": "cc-by"}]}, "cc-by", True),
    ({"primary_location": {"license": "public-domain"}}, "public-domain", True),
])
def test_openalex_license(work, lic, ok):
    rec = build.parse_openalex(work)
    assert rec["license"] == lic and rec["open_license"] is ok


def test_pubmed_failure_falls_back_to_stale_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(build, "http", lambda *a, **k: None)
    monkeypatch.setattr(build.time, "sleep", lambda s: None)
    cache = build.Cache(tmp_path / "m.json", now=0.0)
    cache.put("pm:111", {"title": "Old"})
    cache.now = 10 ** 9  # long expired
    assert build.fetch_pubmed(["111"], cache)["111"]["title"] == "Old"


def test_public_item_only_public_fields():
    it = {"id": "pr-1", "kind": "peer", "n": 1, "title": "T", "role": "co", "notes": "x", "first_author": "A",
          "free_text": True, "pdf_ok": "yes", "link": "", "doi": "10.1/x", "mesh": ["M"], "cites": None}
    pub = build.public_item(it)
    assert pub["url"] == "https://doi.org/10.1/x"
    assert not ({"notes", "first_author", "free_text", "pdf_ok", "link", "mesh"} & set(pub))


class FakeS3:
    def __init__(self, keys):
        self.keys = set(keys)
        self.put = []
        self.deleted = []

    def get_paginator(self, name):
        keys = self.keys

        class P:
            def paginate(self, **kw):
                return [{"Contents": [{"Key": k} for k in sorted(keys)]}]
        return P()

    def put_object(self, **kw):
        self.put.append(kw)

    def delete_objects(self, Bucket, Delete):
        self.deleted += [o["Key"] for o in Delete["Objects"]]


def test_sync_pdfs(monkeypatch):
    cfg = {"pdf_url": "https://img.example.org", "pdf_prefix": "pubs/"}
    items = [{"id": "pr-1", "open_license": True}, {"id": "pr-2", "is_oa": True}, {"id": "npr-3", "pdf_ok": "yes"},
             {"id": "pr-4", "open_license": True}]
    drive = {"pr-1": {"fid": "F1", "md5": "a" * 32}, "pr-2": {"fid": "F2", "md5": "b" * 32},
             "npr-3": {"fid": "F3", "md5": "c" * 32}}
    s3 = FakeS3({"pubs/npr-3-cccccccccc.pdf", "pubs/old-1-dddddddddd.pdf", "pubs/old-2-eeeeeeeeee.pdf",
                 "pubs/old-3-ffffffffff.pdf"})
    monkeypatch.setattr(build, "download_drive_file", lambda gs, fid: b"%PDF-1.4 " + fid.encode())
    n = build.sync_pdfs(items, drive, cfg, None, s3, "bucket")
    assert n == 2
    assert [p["Key"] for p in s3.put] == ["pubs/pr-1-aaaaaaaaaa.pdf"]  # pr-2 not allowed, npr-3 already there
    assert s3.put[0]["ContentType"] == "application/pdf"
    assert items[0]["pdf"] == "https://img.example.org/pubs/pr-1-aaaaaaaaaa.pdf"
    assert "pdf" not in items[1] and "pdf" not in items[3]
    assert sorted(s3.deleted) == ["pubs/old-1-dddddddddd.pdf", "pubs/old-2-eeeeeeeeee.pdf", "pubs/old-3-ffffffffff.pdf"]
    # Drive file IDs never reach the public URL.
    assert "F1" not in items[0]["pdf"]
    # Empty Drive listing (read failure): nothing is deleted.
    s3b = FakeS3({"pubs/pr-9-aaaaaaaaaa.pdf"})
    assert build.sync_pdfs([{"id": "pr-9", "open_license": True}], {}, cfg, None, s3b, "bucket") == 0
    assert s3b.deleted == []


def test_demo_build_and_secrets_never_in_output(tmp_path, monkeypatch):
    monkeypatch.setenv("PUBS_SHEET_ID", "SHEET-SECRET-123")
    monkeypatch.setenv("PUBS_DRIVE_FOLDER", "FOLDER-SECRET-456")
    out = tmp_path / "_site"
    monkeypatch.setattr(build, "OUT", out)
    assert build.main(["--demo", "25"]) == 0
    data = json.loads((out / "pubs.json").read_text())
    assert len(data["items"]) == 25 and data["demo"]
    assert all(0 <= c <= 7 for c in data["topic_colors"].values())
    html = (out / "index.html").read_text()
    assert "{{" not in html and "Alex Towbin" in html
    blob = "".join(p.read_text(errors="ignore") for p in out.rglob("*") if p.is_file() and p.suffix in {".html", ".json", ".js", ".txt", ".xml"})
    assert "SHEET-SECRET-123" not in blob and "FOLDER-SECRET-456" not in blob


def test_rows_build_offline(tmp_path, monkeypatch):
    rows = {"Peer-reviewed": [HEADER, row(**{"CV item #": "1", "Short title": "A <script>x</script> title",
                                             "Journal": "J Test", "Final citation": "2020; 1:1-2", "Notes": "private"})],
            "Non-peer-reviewed": [HEADER]}
    f = tmp_path / "rows.json"
    f.write_text(json.dumps(rows))
    out = tmp_path / "_site"
    monkeypatch.setattr(build, "OUT", out)
    monkeypatch.setattr(build, "META_CACHE", tmp_path / "meta.json")
    assert build.main(["--rows", str(f), "--offline"]) == 0
    html = (out / "index.html").read_text()
    assert "<script>x</script>" not in html and "&lt;script&gt;" in html  # escaped in the static list
    assert "private" not in (out / "pubs.json").read_text()


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_cite_js():
    r = subprocess.run(["node", str(ROOT / "tests" / "cite.test.js")], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
