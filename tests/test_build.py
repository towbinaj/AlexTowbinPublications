import re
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


def test_awards_tab_links_papers():
    tab = [["Year", "Award", "Organization", "Work", "Recipient", "Details", "Paper"],
           ["2015", "RadioGraphics Publication Award", "RSNA", "Renal cysts in children", "", "", "PR-1"],
           ["2015", "Certificate of Merit", "RSNA", "Renal cysts in children", "", "", "PR-1, NPR-2"],
           ["2011", "Young Investigator Award", "SPR", "New Liver Lesions in Children After Cancer", "E. Smith", "", ""],
           ["2009", "Publication Award", "RSNA", "CT Enterography in Children and Adults", "", "", ""],
           ["2016", "Best Doctor", "Cincy Magazine", "", "", "", ""],
           ["2026", "Certificate of Merit", "RSNA", "Rare Malignant Pediatric Liver Masses <b>", "", "", ""],
           ["2020", "Some award", "X", "New liver lesions in children after cancer", "", "", "none"],
           ["", "", "RSNA", "no award name: skipped", "", "", "PR-1"]]
    aw = build.parse_awards_tab(tab)
    assert len(aw) == 7 and aw[1]["papers"] == ["pr-1", "npr-2"] and aw[0]["year"] == 2015 and aw[6]["unlinked"]
    items = [{"id": "pr-1", "kind": "peer", "n": 1, "title": "Renal cysts in children"},
             {"id": "npr-2", "kind": "other", "n": 2, "title": "A case"},
             {"id": "pr-3", "kind": "peer", "n": 3, "title": "New liver lesions in children after cancer."},
             {"id": "pr-4", "kind": "peer", "n": 4, "title": "CT and MR Enterography in Children and Adolescents with IBD"}]
    linked, sugg = build.link_awards(aw, items)
    assert [a["award"] for a in linked["pr-1"]] == ["RadioGraphics Publication Award", "Certificate of Merit"]
    assert len(linked["npr-2"]) == 1
    # Only the Paper column links (owner's rule); a same or close title is only suggested, "none" never is.
    assert "pr-3" not in linked and "pr-4" not in linked
    assert [(a["year"], it["id"]) for a, it, _ in sugg] == [(2011, "pr-3"), (2009, "pr-4")]
    pub = build.public_award(aw[2])
    assert pub == {"y": 2011, "t": "Young Investigator Award", "o": "SPR", "r": "E. Smith"}
    html = build.paper_awards_html([pub, {"t": "<i>x</i>"}])
    assert ">Awards</h2>" in html and "SPR · 2011 · Awarded to E. Smith" in html and "&lt;i&gt;" in html and "<i>" not in html
    assert build.paper_awards_html([]) == "" and build.parse_awards_tab([]) == []
    # Optional Link column: http(s) only; the award name links to it.
    lk = build.parse_awards_tab([["Award", "Paper", "Link"], ["Prize", "PR-1", "https://example.org/list?a=1&b=2"],
                                 ["Prize", "PR-1", "javascript:alert(1)"]])
    assert build.public_award(lk[0])["u"] == "https://example.org/list?a=1&b=2" and "u" not in build.public_award(lk[1])
    h = build.paper_awards_html([build.public_award(lk[0])])
    assert '<a href="https://example.org/list?a=1&amp;b=2" rel="noopener">Prize</a>' in h


def test_pdfs_follow_the_title_in_the_file_name():
    items = [{"id": "npr-36", "n": 36, "title": "Heterogeneity of pediatric HCC", "first_author": "D'Souza AM"},
             {"id": "npr-37", "n": 37, "title": "Giant axonal neuropathy", "first_author": "Smith A"},
             {"id": "npr-136", "n": 136, "title": "Lack of children in public medical imaging data points to growing age bias", "first_author": "Hua SBZ"},
             {"id": "npr-155", "n": 155, "title": "Lack of children in public medical imaging data points to growing age bias", "first_author": "Erdman L"},
             {"id": "npr-50", "n": 50, "title": "Scimitar Syndrome", "first_author": "Lee B"},
             {"id": "pr-36", "n": 36, "title": "Giant axonal neuropathy", "first_author": "Smith A"}]
    f = lambda name, m="2026-01": {"fid": name, "md5": "m", "size": 1, "modified": m, "name": name}
    drive = {"npr-36": f("NPR-36 Smith A - Giant axonal neuropathy.pdf"),              # old number: moves to 37
             "npr-134": f("NPR-134 Hua SBZ - Lack of children in public medical imaging data points to growing a.pdf"),
             "npr-153": f("NPR-153 Erdman L - Lack of children in public medical imaging data points to growing a.pdf"),
             "npr-50": f("NPR-50 Lee B - Scimitar Syndrome.pdf"),                       # right already
             "npr-99": f("NPR-099.pdf"),                                                 # no title: number wins
             "pr-36": f("PR-36 Smith A - Something else entirely.pdf")}                 # no match: number wins
    out, moved = build.match_pdfs_by_title(drive, items)
    assert out["npr-37"]["fid"].startswith("NPR-36 ") and "npr-36" not in out
    assert out["npr-136"]["fid"].startswith("NPR-134 Hua") and out["npr-155"]["fid"].startswith("NPR-153 Erdman")
    assert out["npr-50"]["fid"].startswith("NPR-50") and "npr-99" in out and out["pr-36"]["fid"].startswith("PR-36")
    assert sorted(moved) == [("npr-134", "npr-136"), ("npr-153", "npr-155"), ("npr-36", "npr-37")]
    assert build.pdf_name_parts("NPR-258 Le BI - Biliary Rhabdomyosarcoma.pdf") == ("Le BI", "Biliary Rhabdomyosarcoma")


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


def test_topic_colors_follow_tag_order():
    tags = [f"T{i}" for i in range(22)]
    assert build.topic_colors(tags) == {t: i % 20 for i, t in enumerate(tags)}
    assert not hasattr(build, "topics_for")  # automatic topics were dropped (owner, 2026-12-05)


@pytest.mark.parametrize("it,ok", [
    ({"is_oa": True, "open_license": True}, True), ({"is_oa": True}, False),  # bronze: free to read, no license
    ({"pmcid": "PMC1"}, True), ({"free_text": True}, False), ({}, False),
    ({"pdf_ok": "yes"}, True), ({"pdf_ok": "no", "open_license": True}, False),
])
def test_pdf_allowed(it, ok):
    assert build.pdf_allowed(it) is ok


def test_journal_rules():
    cfg = {"share_pdf_journals": ["J Pediatr Case Rep"]}
    it = {"journal": "Journal of Pediatric Case Reports", "link": "https://example.org/case", "doi": "10.1/x", "pdf_ok": ""}
    build.apply_journal_rules(it, "J Pediatr Case Rep", cfg)
    assert it["pdf_ok"] == "yes" and build.pdf_allowed(it)
    # The sheet's Article link is kept (used when there's no PDF).
    pub = build.public_item(dict(it, id="npr-1", kind="other", n=1, title="T", role="co"))
    assert pub["url"] == "https://example.org/case"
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
    assert all(0 <= c <= 19 for c in data["topic_colors"].values())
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


# ---------------------------------------------------------------- features: new, links, paper pages, feed

def test_mark_new_first_run_then_new(tmp_path):
    now = 1_800_000_000  # 2027
    c = build.Cache(tmp_path / "m.json", now=now)
    items = [{"id": "pr-1", "year": 2027}, {"id": "pr-2", "year": 2010}]
    assert build.mark_new(items, c, now=now) == 0  # first run: everything is already known
    items += [{"id": "pr-3", "year": 2027}, {"id": "pr-4", "year": 2001}]
    assert build.mark_new(items, c, now=now + 86400) == 1
    assert [it["new"] for it in items] == [False, False, True, False]  # old paper added late isn't "new"
    later = [dict(it) for it in items]
    build.mark_new(later, c, now=now + 90 * 86400)
    assert not any(it["new"] for it in later)  # expires after NEW_DAYS


def test_check_links_reports_only_broken_and_caches(tmp_path):
    c = build.Cache(tmp_path / "m.json", now=1000)
    items = [{"id": "pr-1", "kind": "peer", "n": 1, "link": "https://a.example/ok"},
             {"id": "pr-2", "kind": "peer", "n": 2, "link": "https://a.example/gone"},
             {"id": "pr-3", "kind": "other", "n": 3, "link": "https://a.example/blocked"},
             {"id": "pr-4", "kind": "peer", "n": 4, "link": ""}]
    seen = []

    def fake(u):
        seen.append(u)
        return {"ok": "ok", "gone": "broken", "blocked": "unknown"}[u.rsplit("/", 1)[1]]
    broken = build.check_links(items, c, check=fake, workers=2)
    assert [it["id"] for it in broken] == ["pr-2"] and len(seen) == 3
    seen.clear()
    assert [it["id"] for it in build.check_links(items, c, check=fake)] == ["pr-2"]
    assert seen == []  # cached


def test_report_links_writes_summary(tmp_path, capsys):
    summ = tmp_path / "summary.md"
    build.report_links([{"kind": "peer", "n": 7, "title": "A | title", "link": "https://x.example/1", "pdf": ""}],
                       env={"GITHUB_STEP_SUMMARY": str(summ)})
    out = capsys.readouterr().out
    assert "::warning::Broken link PR-7: https://x.example/1" in out
    text = summ.read_text()
    assert "| PR-7 | A \\| title | https://x.example/1 | no |" in text


def test_scholar_name_and_goatcounter():
    assert build.scholar_name("Towbin AJ") == "Towbin, AJ"
    assert build.scholar_name("van der Berg JA") == "van der Berg, JA"
    assert build.scholar_name("Consortium") == "Consortium"
    assert build.goatcounter_url({"goatcounter": "towbinaj"}) == "https://towbinaj.goatcounter.com/count"
    assert build.goatcounter_url({"goatcounter": "evil.com/x"}) == ""
    assert build.goatcounter_url({}) == ""


def test_cites_by_year():
    items = [{"cites_by_year": {"2020": 2, "2022": 5}}, {"cites_by_year": {"2022": 1}}, {}]
    assert build.cites_by_year(items, span=4) == {"2019": 0, "2020": 2, "2021": 0, "2022": 6}
    assert build.cites_by_year([{}]) == {}


def test_paper_page_scholar_meta_and_escaping():
    it = {"id": "pr-9", "kind": "peer", "n": 9, "title": 'Liver <b>MR</b> "elastography"', "authors": ["Smith J", "Towbin AJ"],
          "me": [1], "journal": "Pediatr Radiol", "journal_full": "Pediatric radiology", "year": 2021, "volume": "51",
          "issue": "3", "pages": "100-108", "doi": "10.1/x", "pmid": "123", "pdf": "https://img.example/pubs/pr-9-abc.pdf",
          "url": "https://doi.org/10.1/x", "abstract": [{"label": "Purpose", "text": "To test."}], "topics": ["MRI"],
          "cites": 12, "trainee": True}
    cfg = {"name": "Alex Towbin", "title": "Pubs", "_topic_colors": {"MRI": 1}, "_years": "2026",
           "goatcounter": "towbinaj", "goatcounter_prefix": "/publications"}
    tpl = (build.SITE / "paper.html").read_text()
    out = build.paper_page(it, cfg, "https://pubs.example/", tpl, "v1")
    assert "{{" not in out and "<b>MR</b>" not in out
    for m in ('name="citation_author" content="Towbin, AJ"', 'name="citation_firstpage" content="100"',
              'name="citation_lastpage" content="108"', 'name="citation_pdf_url" content="https://img.example/pubs/pr-9-abc.pdf"',
              'name="citation_journal_title" content="Pediatric radiology"', 'href="https://pubs.example/p/pr-9/"',
              '<strong class="me">Towbin AJ</strong>', ">Mentor<", "/publications/p/pr-9/"):
        assert m in out, m
    ld = json.loads(out.split('<script type="application/ld+json">')[1].split("</script>")[0])
    assert ld["@type"] == "ScholarlyArticle" and ld["sameAs"] == "https://doi.org/10.1/x"


def test_demo_build_pages_feed_sitemap(tmp_path, monkeypatch):
    out = tmp_path / "_site"
    monkeypatch.setattr(build, "OUT", out)
    assert build.main(["--demo", "12"]) == 0
    data = json.loads((out / "pubs.json").read_text())
    for it in data["items"]:
        page = (out / it["page"] / "index.html").read_text()
        assert "{{" not in page and "citation_title" in page
    import xml.dom.minidom
    sm = xml.dom.minidom.parse(str(out / "sitemap.xml"))
    assert len(sm.getElementsByTagName("url")) == 16  # home, impact/, about/, media/ (demo media), 12 papers
    assert (out / "media" / "index.html").exists()
    about = (out / "about" / "index.html").read_text()
    assert "{{" not in about and 'class="bio"' in about and 'href="../?topic=' in about
    assert 'href="../about/" aria-current="page"' in about and 'class="portrait"' in about
    assert (out / "about" / "alex-towbin-portrait@2x.jpg").exists()
    for name in ("index.html", "404.html"):
        assert "{{" not in (out / name).read_text() and 'class="bar-nav pagenav"' in (out / name).read_text()
    imp = (out / "impact" / "index.html").read_text()
    assert "{{" not in imp and "Impact report" in imp and 'href="../p/' in imp
    feed = xml.dom.minidom.parse(str(out / "feed.xml"))
    assert len(feed.getElementsByTagName("entry")) == 12
    assert not (out / "paper.html").exists()
    first = (out / data["items"][0]["page"] / "index.html").read_text()
    assert 'class="plink i-orcid"' in first and 'i-feed' not in first  # no feed icon (owner, 2026-12-05)
    assert 'og.jpg"' in first and 'summary_large_image' in first and (out / "og.jpg").exists()
    cfg = json.loads((out / "index.html").read_text().split('id="site-config" type="application/json">')[1].split("</script>")[0])
    assert cfg["goatcounter"].endswith(".goatcounter.com/count") and cfg["profiles"]


def test_article_link_none_means_no_journal_link():
    rows = [HEADER, row(**{"CV item #": "5", "DOI": "10.1/dead", "Short title": "Gone",
                           "Article link (DOI or journal site)": "none"})]
    it = build.parse_rows(rows, "other")[0]
    assert it["no_link"] and it["link"] == ""
    assert "url" not in build.public_item(it)


def test_404_page_root_links_and_config(tmp_path, monkeypatch):
    out = tmp_path / "_site"
    monkeypatch.setattr(build, "OUT", out)
    assert build.main(["--demo", "5"]) == 0
    page = (out / "404.html").read_text()
    assert "{{" not in page and 'name="robots" content="noindex"' in page
    assert 'href="/style.css' in page and 'action="/"' in page  # works at any depth
    cfg = json.loads(page.split('id="nf-config" type="application/json">')[1].split("</script>")[0])
    assert cfg["goatcounter"].endswith(".goatcounter.com/count") and cfg["prefix"] == "/publications"


def test_report_top_cited(tmp_path, capsys):
    summ = tmp_path / "s.md"
    items = [{"kind": "peer", "n": 1, "cites": 5, "year": 2020, "role": "first", "title": "A|B", "featured": True},
             {"kind": "other", "n": 2, "cites": 50, "year": 2021, "role": "co", "title": "C"},
             {"kind": "peer", "n": 3, "cites": None, "title": "D"}]
    build.report_top_cited(items, env={"GITHUB_STEP_SUMMARY": str(summ)})
    cap = capsys.readouterr(); out = cap.out + cap.err
    assert out.index("NPR-2 50") < out.index("PR-1 5") and "[featured]" in out and "PR-3" not in out
    assert "| PR-1 | 5 | 2020 | first | Y | A/B |" in summ.read_text()


def test_tags_column_cleaned_to_standard_list():
    rows = [HEADER + ["Tags"], row(**{"CV item #": "9", "Short title": "T"}) + ["multicenter  TRIAL; Invited, Bogus"]]
    rec = build.parse_rows(rows, "peer")[0]
    assert rec["tags_raw"] == ["multicenter  TRIAL", "Invited", "Bogus"]
    allowed = ["Guideline/consensus", "Multicenter trial", "Invited"]
    assert build.clean_tags(rec["tags_raw"], allowed, "PR-9") == ["Multicenter trial", "Invited"]
    assert build.clean_tags([], allowed) == []
    # Tags are the site's topics; there's no separate "tags" field.
    pub = build.public_item({"id": "pr-9", "kind": "peer", "n": 9, "title": "T", "topics": ["Invited"], "tags": ["X"]})
    assert pub["topics"] == ["Invited"] and "tags" not in pub


def test_tag_options_from_dropdowns_and_col_letter():
    v = lambda *xs: {"dataValidation": {"condition": {"type": "ONE_OF_LIST", "values": [{"userEnteredValue": x} for x in xs]}}}
    meta = {"sheets": [{"data": [{"rowData": [{"values": [v("Invited", "Liver ", "LI-RADS")]}]}]},
                       {"data": [{"rowData": [{"values": [v("invited", "Bowel")]}]}]},
                       {"data": [{"rowData": [{"values": [{}]}]}]}]}
    assert build.tag_options_from(meta) == ["Invited", "Liver", "LI-RADS", "Bowel"]
    assert [build.col_letter(i) for i in (0, 19, 20, 25, 26, 51)] == ["A", "T", "U", "Z", "AA", "AZ"]


def test_read_tag_options_uses_tags_column(monkeypatch):
    seen = {}

    class S:
        def get(self, url, params=None, timeout=None):
            seen["params"] = params
            class R:
                status_code = 200
                def json(self):
                    return {"sheets": [{"data": [{"rowData": [{"values": [{"dataValidation": {"condition": {
                        "type": "ONE_OF_LIST", "values": [{"userEnteredValue": "Liver"}]}}}]}]}]}]}
            return R()
    tabs = {"Peer-reviewed": [["CV item #"] * 20 + ["Tags"]], "Non-peer-reviewed": [["CV item #"]]}
    assert build.read_tag_options(S(), "ID", tabs) == ["Liver"]
    assert ("ranges", "'Peer-reviewed'!U2") in seen["params"] and len([p for p in seen["params"] if p[0] == "ranges"]) == 1


def test_impact_page_has_counts_and_impact(tmp_path, monkeypatch):
    items = [{"id": "pr-1", "kind": "peer", "role": "first", "title": "Alpha <b>", "journal": "Radiology", "year": 2020,
              "cites": 120, "fwci": 3.0, "top": 1, "topics": ["Liver"], "cites_by_year": {"2021": 5, "2022": 9}},
             {"id": "npr-2", "kind": "other", "role": "co", "title": "Beta", "journal": "Appl Radiol", "year": 2022,
              "cites": 3, "fwci": 1.0, "top": 0, "topics": [], "cites_by_year": {"2023": 1}}]
    st = build.stats(items, {"CA": ("Canada", 12), "US": ("United States", 340)})
    body = build.impact_body(items, st, {"CA": ("Canada", 12), "US": ("United States", 340)})
    for want in ("<dt>Publications</dt><dd>2", "<dt>First author</dt><dd>1", "<dt>h-index</dt>",
                 "<dt>Field impact</dt><dd>2.0×", "<dt>Top 1% papers</dt><dd>1", "2 countries",
                 "United States (340), Canada (12)", 'class="worldmap"', '<path class="on q3" d="',
                 "<title>Canada: 12 citing papers</title>", "<li><i class=\"on q3\"></i>100+</li>", 'href="../p/pr-1/"', "Alpha &lt;b&gt;", 'href="../?journal=Radiology"',
                 'href="../?topic=Liver"', 'class="ychart"'):
        assert want in body, want
    assert "<b>" not in body
    # Without OpenAlex data the impact tiles are left out, not shown as blanks.
    bare = [dict(it, cites=None, fwci=None, top=0, cites_by_year={}) for it in items]
    b2 = build.impact_body(bare, build.stats(bare), None)
    assert "Field-weighted" not in b2 and "Reach" not in b2 and "<dt>Publications</dt>" in b2


def test_year_chart_fills_gaps_and_labels():
    svg = build.year_chart({"2018": (1, 2), "2020": (0, 1)}, "Publications per year", "publications", ("peer", "other"))
    assert svg.count("<g>") == 3 and "2019: 0 peer, 0 other" in svg and 'aria-label="Publications per year, 2018 to 2020' in svg
    assert build.year_chart({}, "x", "y") == ""


def test_openalex_impact_fields_and_stats():
    w = {"id": "https://openalex.org/W123", "cited_by_count": 9, "fwci": 3.456,
         "citation_normalized_percentile": {"value": 0.995, "is_in_top_1_percent": True, "is_in_top_10_percent": True}}
    rec = build.parse_openalex(w)
    assert rec["oa_id"] == "W123" and rec["fwci"] == 3.46 and rec["top"] == 1
    assert build.parse_openalex({"citation_normalized_percentile": {"is_in_top_10_percent": True}})["top"] == 10
    assert build.parse_openalex({})["fwci"] is None and build.parse_openalex({})["top"] == 0
    items = [{"kind": "peer", "role": "co", "cites": 9, "fwci": 3.0, "top": 1},
             {"kind": "peer", "role": "co", "cites": 1, "fwci": 1.0, "top": 10},
             {"kind": "other", "role": "co", "cites": None, "fwci": None, "top": 0}]
    st = build.stats(items, countries={"AA": ("A", 1), "BB": ("B", 2)})
    assert st["fwci"] == 2.0 and st["fwci_n"] == 2 and st["top10"] == 2 and st["top1"] == 1 and st["countries"] == 2
    assert st["i10"] == 0
    pub = build.public_item({"id": "pr-1", "kind": "peer", "n": 1, "title": "T", "fwci": 1.5, "top": 0})
    assert pub["fwci"] == 1.5 and "top" not in pub


def test_citing_countries(monkeypatch, tmp_path):
    calls = []
    class R:
        status_code = 200
        def json(self):
            return {"group_by": [{"key": "https://openalex.org/countries/US", "key_display_name": "United States", "count": 7},
                                 {"key": "GB", "key_display_name": "United Kingdom", "count": "x"}, {"key": "unknown"}]}
    monkeypatch.setattr(build, "http", lambda m, u, **kw: calls.append(kw["params"]) or R())
    monkeypatch.setattr(build.time, "sleep", lambda s: None)
    cache = build.Cache(tmp_path / "meta.json")
    assert build.fetch_citing_countries(["W1", "W2", "bad", ""], cache) == {"GB": ("United Kingdom", 0), "US": ("United States", 7)}
    assert calls[0]["filter"] == "cites:W1|W2" and calls[0]["group_by"] == "institutions.country_code"
    assert len(build.fetch_citing_countries(["W1", "W2"], cache)) == 2 and len(calls) == 1  # cached
    assert build.fetch_citing_countries([], cache) is None


def test_bio_cleaned_and_nav():
    assert build.clean_bio([["  One\n two "], [], [""], ["x" * 2000]]) == ["One two", "x" * 1500]
    assert build.clean_bio(["a"] * 20) == ["a"] * 12
    nav = build.page_nav("impact", "../")
    assert '<a href="../">Publications</a>' in nav and '<a href="../impact/" aria-current="page">Impact</a>' in nav
    assert '<a href="./" aria-current="page">' in build.page_nav("home", "")


def test_about_body_escapes_bio():
    st = {"total": 3, "peer": 2, "cites": 10, "h": 2}
    cfg = {"_bio": ["<b>Hi</b> & bye"], "tags": ["Liver"]}
    out = build.about_body([{"topics": ["Liver"]}, {"topics": []}], st, cfg)
    assert "&lt;b&gt;Hi&lt;/b&gt; &amp; bye" in out and "<b>" not in out
    assert "?topic=Liver" in out and 'href="../impact/"' in out and "At a glance" not in out


def test_bio_links_https_only_and_escaped():
    h = build.bio_html('At [Cincinnati Children\'s](https://www.cincinnatichildrens.org/) & [x](javascript:alert(1)) <b>')
    assert '<a href="https://www.cincinnatichildrens.org/" rel="noopener">Cincinnati Children&#x27;s</a>' in h or \
           '<a href="https://www.cincinnatichildrens.org/" rel="noopener">Cincinnati Children&#39;s</a>' in h
    assert "javascript:" in h and 'href="javascript' not in h and "<b>" not in h and "&amp;" in h
    assert build.bio_text("See [SIIM](https://siim.org/).") == "See SIIM."


def test_make_portrait_square_and_strips_metadata():
    from io import BytesIO
    from PIL import Image
    b = BytesIO()
    im = Image.new("RGB", (300, 500), (10, 20, 30))
    exif = im.getexif(); exif[0x010F] = "SecretCam"; exif[0x013B] = "Jane Photographer"
    exif.get_ifd(0x8825)[2] = (39.0, 8.0, 0.0)  # GPS latitude
    im.save(b, "JPEG", exif=exif)
    one, two = build.make_portrait(b.getvalue(), "Alex Towbin")
    for data, px in ((one, build.PORTRAIT_PX // 2), (two, build.PORTRAIT_PX)):
        out = Image.open(BytesIO(data)); ex = out.getexif()
        assert out.size == (px, px) and b"SecretCam" not in data
        assert ex.get(0x013B) == "Jane Photographer" and ex.get(0x010E) == "Portrait of Alex Towbin"
        assert 0x8825 not in ex and 0x010F not in ex
    assert build.make_portrait(b"not an image") is None


def test_dropbox_direct():
    assert build.dropbox_direct("https://www.dropbox.com/scl/fi/x/a.jpg?rlkey=k&dl=0") == "https://www.dropbox.com/scl/fi/x/a.jpg?rlkey=k&dl=1"
    assert build.dropbox_direct("https://www.dropbox.com/s/x/a.jpg") == "https://www.dropbox.com/s/x/a.jpg?dl=1"
    assert build.dropbox_direct("http://www.dropbox.com/s/x") is None and build.dropbox_direct("https://evil.example/x") is None


def test_world_map_shades_cited_countries(tmp_path):
    m = tmp_path / "w.json"
    m.write_text(json.dumps({"w": 100, "h": 50, "paths": {"US": "M1,2L3,4Z", "FR": "M5,6L7,8Z", "XX": "M0,0\"/><script>"},
                             "dots": {"SG": [10, 20], "MT": [30, 40]}}))
    svg = build.world_map({"US": ("United <States>", 1234), "SG": ("Singapore", 1)}, m)
    assert '<path class="on q4" d="M1,2L3,4Z"><title>United &lt;States&gt;: 1,234 citing papers</title></path>' in svg
    assert '<path d="M5,6L7,8Z"/>' in svg and "<script>" not in svg
    assert '<circle class="on q1" cx="10" cy="20" r="4"><title>Singapore: 1 citing paper</title></circle>' in svg
    assert 'cx="30"' not in svg  # uncited tiny countries get no dot
    assert 'role="img"' in svg and "2 countries" in svg and 'class="mapout" aria-live="polite"' in svg
    assert [build.map_bin(n) for n in (0, 1, 9, 10, 99, 100, 5000, 10**6)] == [1, 1, 1, 2, 2, 3, 4, 5]
    assert '<li><i class="on q1"></i>1–9</li>' in svg and '<li><i class="on q4"></i>1,000+</li>' in svg and "q5" not in svg
    assert build.world_map({"US": ("x", 1)}, tmp_path / "missing.json") == ""
    real = json.loads((build.ROOT / "scripts" / "world.json").read_text())
    assert {"US", "CA", "GB", "CN", "BR", "AU", "XK"} <= set(real["paths"]) and {"SG", "HK", "MT", "BH"} <= set(real["dots"])


def test_report_partial_authors(tmp_path):
    items = [{"kind": "peer", "n": 3, "title": "A | b", "journal": "J", "year": 2020, "authors": ["Smith A", "…", "Towbin AJ"]},
             {"kind": "peer", "n": 1, "title": "Full", "authors": ["Smith A", "Towbin AJ"]}]
    summ = tmp_path / "s.md"
    got = build.report_partial_authors(items, env={"GITHUB_STEP_SUMMARY": str(summ)})
    assert [it["n"] for it in got] == [3]
    text = summ.read_text()
    assert "Incomplete author lists" in text and "PR-3" in text and "A / b" in text and "Full" not in text
    assert build.report_partial_authors(items[1:], env={}) == []


def test_sheet_authors_column_is_the_fallback():
    hdr = HEADER + ["Authors"]
    r = row(**{"CV item #": "4", "Short title": "A case", "First author": "Example A", "Author position": "Second"}) + ["Example A, Towbin AJ; Other B"]
    rec = build.parse_rows([hdr, r], "other")[0]
    assert rec["authors_sheet"] == ["Example A", "Towbin AJ", "Other B"]
    it = build.merge(rec, None, None, None, NAMES)
    assert it["authors"] == ["Example A", "Towbin AJ", "Other B"] and it["me"] == [1]
    pm = {"authors": ["Lookup A", "Towbin AJ"], "title": "A case"}
    assert build.merge(rec, pm, None, None, NAMES)["authors"] == ["Lookup A", "Towbin AJ"]  # PubMed/Crossref win
    assert "authors_sheet" not in build.PUBLIC_FIELDS


# ---------------------------------------------------------------- media page

MEDIA_HEAD = ["Title", "URL", "Publication or Website", "Published Date", "Publication Year"]


def test_media_date_formats():
    assert build.media_date("Nov 11, 2026") == ("2026-11-11", "11 Nov 2026", 2026)
    assert build.media_date("2023-05-30") == ("2023-05-30", "30 May 2023", 2023)
    assert build.media_date("May 2023")[1:] == ("May 2023", 2023)
    assert build.media_date("", "2019") == ("2019-00-00", "2019", 2019)
    assert build.media_date("", "") == ("0000-00-00", "", None)


def test_parse_media_blog_kinds_notes_and_reposts():
    rows = [MEDIA_HEAD,
            ["A post I wrote (author)", "https://example.org/a", "Society Blog", "Nov 2, 2026", "2026"],
            ["Talking imaging (podcast and video)", "https://example.org/b", "Some Podcast", "2025-03-01", ""],
            ["Key trends (RSNA 2025 interview)", "https://example.org/c", "Radiology Business", "Dec 1, 2025", ""],
            ["VIDEO: Labels matter", "https://example.org/d", "ITN", "", "2021"],
            ["Talking imaging (repost)", "https://example.net/b", "Repost Site", "", "2025"],
            ["Same story", "https://example.org/e1", "Site One", "", "2024"],
            ["Same story", "https://example.org/e2", "Site Two", "", "2024"],
            ["Title not recorded in FY16 review (Demo 1)", "https://example.org/x", "Demo", "", "2016"],
            ["No link", "", "Nowhere", "", "2020"],
            ["Bad link", "javascript:alert(1)", "Nowhere", "", "2020"]]
    media, blog = build.parse_media(rows)
    assert [b["title"] for b in blog] == ["A post I wrote"]
    titles = [m["title"] for m in media]
    assert titles == ["Key trends (RSNA 2025 interview)", "Talking imaging", "Same story", "Labels matter"]
    talk = media[1]
    assert talk["kinds"] == ["Podcast", "Video"] and talk["url"] == "https://example.org/b"
    assert talk["also"] == [{"outlet": "Repost Site", "url": "https://example.net/b"}]
    assert media[0]["kinds"] == ["Interview"] and media[3]["kinds"] == ["Video"]
    assert media[2]["also"] == [{"outlet": "Site Two", "url": "https://example.org/e2"}]
    assert build.parse_media([]) == ([], [])


def test_media_page_escapes_and_nav(tmp_path):
    rows = [MEDIA_HEAD, ["<b>Hi</b> & bye (author)", "https://example.org/a?x=1&y=2", "Blog <i>", "Nov 2, 2026", ""],
            ["News item", "https://example.org/n", "Paper", "2026-01-05", ""]]
    media, blog = build.parse_media(rows)
    html = build.media_body(media, blog)
    assert "<b>Hi" not in html and "&lt;b&gt;Hi&lt;/b&gt; &amp; bye" in html
    assert 'href="https://example.org/a?x=1&amp;y=2"' in html and "Blog &lt;i&gt;" in html
    assert 'href="#news"' in html and 'href="#blog"' in html
    build.NAV_HIDE.add("media")
    assert "media/" not in build.page_nav("home", "")
    build.NAV_HIDE.discard("media")
    assert '<a href="../media/" aria-current="page">Media</a>' in build.page_nav("media", "../")
    build.NAV_HIDE.add("media")


def test_youtube_id_and_page_meta():
    assert build.youtube_id("https://www.youtube.com/watch?v=s1VGV2UWJXw") == "s1VGV2UWJXw"
    assert build.youtube_id("https://www.youtube.com/watch?feature=x&v=s1VGV2UWJXw#t=2") == "s1VGV2UWJXw"
    assert build.youtube_id("https://youtu.be/s1VGV2UWJXw?t=3") == "s1VGV2UWJXw"
    assert build.youtube_id("https://www.youtube.com/shorts/fdDHa09akTY") == "fdDHa09akTY"
    assert build.youtube_id("https://example.org/watch?v=s1VGV2UWJXw") == ""
    html = ('<meta property="og:image" content="https://example.org/a.jpg">'
            '<meta content="Big &amp; bold" name="description"><meta property="og:description" content="">')
    assert build.page_meta(html) == {"image": "https://example.org/a.jpg", "desc": "Big & bold"}


def _jpeg(w=480, h=360):
    from io import BytesIO
    from PIL import Image
    b = BytesIO()
    Image.new("RGB", (w, h), (10, 20, 30)).save(b, "JPEG")
    return b.getvalue()


def test_media_featured_watch_and_assets(tmp_path):
    rows = [MEDIA_HEAD + ["Featured", "Quote", "Image"],
            ["Newest story", "https://example.org/new", "Paper", "2026-11-01", ""],
            ["Picked story", "https://example.org/pick", "Journal", "2025-01-01", "", "Y", "A line I said.", ""],
            ["A talk", "https://www.youtube.com/watch?v=s1VGV2UWJXw", "YouTube (Channel)", "2026-03-01", ""],
            ["Writing (author)", "https://example.org/blog", "Blog", "2026-01-01", ""]]
    media, blog = build.parse_media(rows)
    assert build.pick_featured(media)["title"] == "Picked story"  # Featured = Y
    assert [v["yt"] for v in build.media_watch(media)] == ["s1VGV2UWJXw"]
    assert media[1]["kinds"] == ["Video"]  # YouTube link counts as a video
    calls = []

    def get(url):
        calls.append(url)
        if url == "https://example.org/pick":
            return type("R", (), {"status_code": 200, "headers": {"content-type": "text/html"}, "content": b"",
                                  "text": '<meta property="og:image" content="https://example.org/p.jpg">'
                                          '<meta property="og:description" content="Summary here">'})()
        return type("R", (), {"status_code": 200, "headers": {}, "content": _jpeg(), "text": ""})()
    cache = build.Cache(path=tmp_path / "c.json")
    a = build.media_assets(media, cache, get=get, folder=tmp_path / "pics")
    assert a["thumbs"] == {"s1VGV2UWJXw": "v/s1VGV2UWJXw.jpg"}
    pick = a["feat"]["https://example.org/pick"]  # Featured = Y: the only choice
    assert list(a["feat"]) == ["https://example.org/pick"] and pick["desc"] == "Summary here"
    assert pick["img"].startswith("f/") and pick["img"] in a["files"]
    assert "https://i.ytimg.com/vi/s1VGV2UWJXw/hqdefault.jpg" in calls and "https://example.org/p.jpg" in calls
    from io import BytesIO
    from PIL import Image
    assert Image.open(BytesIO(a["files"][pick["img"]])).size == (960, 540)
    n = len(calls)  # second build: pictures and page details come from the caches
    again = build.media_assets(media, cache, get=get, folder=tmp_path / "pics")
    assert len(calls) == n and again["files"].keys() == a["files"].keys()
    html = build.media_body(media, blog, a)
    assert 'data-yt="s1VGV2UWJXw"' in html and "“A line I said.”" in html and "Featured" in html
    assert html.count('class="mfeat') == 1 and f'src="{pick["img"]}"' in html
    # no network/images: the page still builds, with a text-only featured card and plain video cards
    bare = build.media_body(media, blog, {})
    assert "mfeat" not in bare and "<img" not in bare  # only items with a picture are featured


def test_pick_featured_random_past_year():
    from datetime import date
    rows = [{"title": t, "sort": d, "featured": False} for t, d in
            [("a", "2026-11-01"), ("b", "2026-03-00"), ("c", "2025-12-15"), ("old", "2024-01-01"), ("nodate", "0000-00-00")]]
    today = date(2026, 12, 6)
    picks = {build.pick_featured(rows, date(2026, 12, d))["title"] for d in range(1, 31)}
    assert picks <= {"a", "b", "c"} and len(picks) > 1           # only the past year, and it varies by day
    assert build.pick_featured(rows, today) is build.pick_featured(rows, today)  # same all day
    stale = [r for r in rows if r["title"] in ("old", "nodate")] + [{"title": "older", "sort": "2023-06-01", "featured": False},
                                                                  {"title": "ancient", "sort": "2019-01-01", "featured": False}]
    assert {build.pick_featured(stale, date(2026, 12, d))["title"] for d in range(1, 31)} <= {"old", "older"}
    rows[3]["featured"] = True
    assert build.pick_featured(rows, today)["title"] == "old"      # Featured = Y wins
    assert build.pick_featured([], today) is None


def test_media_watch_random_set_and_featured_choices(tmp_path):
    rows = [MEDIA_HEAD] + [[f"Video {i}", f"https://youtu.be/vid{i:02d}abcdef"[:28], "YouTube", f"2026-0{1 + i % 9}-01", ""]
                           for i in range(15)]
    media, blog = build.parse_media(rows)
    assert len(build.media_watch(media)) == 15
    html = build.media_watch_html(build.media_watch(media), {})
    assert html.count('<li class="mvid"') == 15 and html.count('<li class="mvid" hidden>') == 3
    assert f'data-shown="{build.WATCH_SHOWN}"' in html
    from datetime import date
    pool = build.featured_pool(media, date(2026, 12, 6))
    card = build.media_featured_html(pool[0], {}, pool)
    assert 'id="mfdata"' in card and card.count('"u": "https://youtu.be/') == len(pool) > 1
    tricky = dict(pool[0], title="</script><b>x")
    assert "</script><b>" not in build.media_featured_html(tricky, {}, [tricky, pool[1]]).split('id="mfdata">')[1].split("</script>")[0]


def test_media_listen_row_and_featured_needs_picture():
    rows = [MEDIA_HEAD,
            ["Episode one (podcast)", "https://example.org/p1", "SIIMcast", "2026-05-01", ""],
            ["On video too (podcast and video)", "https://www.youtube.com/watch?v=s1VGV2UWJXw", "Show", "2026-04-01", ""],
            ["Plain story", "https://example.org/s", "Paper", "2026-06-01", ""]]
    media, blog = build.parse_media(rows)
    assert [p["title"] for p in build.media_listen(media)] == ["Episode one"]  # YouTube podcasts play in Watch
    html = build.media_body(media, blog, {"feat": {"https://example.org/s": {"img": "f/x.jpg"}}})
    assert 'id="h-listen"' in html and "Listen" in html and 'href="https://example.org/p1"' in html
    assert html.count('class="mfeat') == 1 and "Plain story</a></h2>" in html  # the only item with a picture


def test_media_paper_links_outlets_dead_links_and_featured_n(tmp_path):
    assert build.paper_id("PR-123") == "pr-123" and build.paper_id(" npr 7 ") == "npr-7" and build.paper_id("PR-007") == "pr-7"
    assert build.paper_id("12") == "" and build.paper_id("") == ""
    assert build.outlet_group("YouTube (SIIM)") == "YouTube" and build.outlet_group("DOTmed") == "DOTmed"
    rows = [MEDIA_HEAD + ["Featured", "Quote", "Image", "Paper"],
            ["Story about a paper", "https://example.org/a", "AuntMinnie", "2026-03-01", "", "N", "", "", "PR-1"],
            ["Talk", "https://www.youtube.com/watch?v=s1VGV2UWJXw", "YouTube (SIIM)", "2026-02-01", ""],
            ["Gone story", "https://example.org/gone", "AuntMinnie", "2025-05-01", ""]]
    media, blog = build.parse_media(rows)
    assert media[0]["papers"] == ["pr-1"] and media[0]["nofeature"]
    assert build.paper_ids("PR-38, PR-88") == ["pr-38", "pr-88"] and build.paper_ids("pr-1; NPR 7 and PR-1") == ["pr-1", "npr-7"]
    assert build.paper_ids("none") == [] and build.paper_ids("") == []
    assert all(r["title"] != "Story about a paper" for r in build.featured_pool(media))  # Featured = N
    dead = build.check_media_links(media, build.Cache(path=tmp_path / "c.json"),
                                   check=lambda u: "broken" if "gone" in u else "ok")
    assert [r["title"] for r in dead] == ["Gone story"]
    media = build.drop_dead_media(media, dead)
    html = build.media_body(media, blog, {"thumbs": {"s1VGV2UWJXw": "v/s1VGV2UWJXw.jpg"}})
    assert "Gone story" not in html and "example.org/gone" not in html  # dead links aren't shown
    assert 'href="../p/pr-1/">Read the paper' in html and 'data-o="YouTube"' in html and 'data-y="2026"' in html
    assert 'id="h-press"' not in html  # fewer than 3 outlets: no "As featured in" row
    assert 'id="moutlet"' in html and 'id="myear"' in html
    ld = build.media_jsonld(media, {"thumbs": {"s1VGV2UWJXw": "v/s1VGV2UWJXw.jpg"}}, "https://example.org/")
    assert '"VideoObject"' in ld and '"uploadDate": "2026-02-01"' in ld and "https://example.org/media/v/s1VGV2UWJXw.jpg" in ld
    news = build.paper_news_html([media[0]])
    assert "In the news" in news and 'href="https://example.org/a"' in news and "AuntMinnie" in news
    assert build.paper_news_html([]) == ""


def test_media_mention_check_cached(tmp_path):
    rows = [{"title": t, "url": f"https://example.org/{t}", "outlet": "X", "verified": t == "ok"} for t in ("a", "b", "c", "ok")]
    seen = []

    def check(url, words):
        seen.append(url)
        assert words == ["towbin"]  # only the surname is looked for, on the page itself
        return {"https://example.org/a": "yes", "https://example.org/b": "no"}.get(url, "blocked")
    cache = build.Cache(path=tmp_path / "c.json")
    res = build.check_media_mentions(rows, cache, ["Towbin AJ", "Towbin A"], check=check, archive=lambda u, w: "blocked")
    assert [r["title"] for r in res["yes"]] == ["a"] and [r["title"] for r in res["no"]] == ["b"]
    assert [r["title"] for r in res["blocked"]] == ["c"] and "https://example.org/ok" not in seen  # Verified = Y
    n = len(seen)
    build.check_media_mentions(rows, cache, ["Towbin AJ"], check=check, archive=lambda u, w: 1 / 0)
    assert len(seen) == n  # cached, archive copy tried once only
    import time
    old = time.time() - 40 * 86400  # after 30 days only the unconfirmed ones are checked again
    for u in ("a", "b", "c"):
        cache.data["mn:https://example.org/" + u]["t"] = old
    cache.data["ma:https://example.org/c"]["t"] = old
    seen.clear()
    res = build.check_media_mentions(rows, cache, ["Towbin AJ"], check=check, archive=lambda u, w: "yes")
    assert sorted(seen) == ["https://example.org/b", "https://example.org/c"]
    assert [r["title"] for r in res["yes"]] == ["a", "c"] and not res["blocked"]  # c confirmed from the archive copy


def test_media_dead_main_link_moves_to_also_and_verified_column():
    rows = [MEDIA_HEAD + ["Verified"],
            ["Story", "https://example.org/gone", "Old site", "2026-03-01", "", ""],
            ["Story", "https://example.org/copy", "New site", "2026-03-02", "", "Y"],
            ["Story", "https://example.org/copy2", "Third", "2026-03-02", "", ""]]
    media, _ = build.parse_media(rows)
    assert media[0]["verified"]  # any row of a merged entry counts
    m = media[0]
    dead = [{"url": m["url"]}]
    out = build.drop_dead_media(media, dead)
    assert out[0]["url"] != m["url"] and len(out[0]["also"]) == 1


def test_media_press_row_skips_own_channels():
    rows = [{"outlet": o} for o in ["Radiating Hope (Cincinnati Children's Radiology Blog)"] * 9 + ["YouTube (SIIM)"] * 5
            + ["AuntMinnie"] * 4 + ["DOTmed"] * 3 + ["SIIM Blog"] * 3 + ["RSNA News"] * 2 + ["Healio"]]
    html = build.media_press_html(rows)
    names = re.findall(r'data-o="([^"]+)"', html)
    assert names == ["AuntMinnie", "DOTmed", "RSNA News", "Healio"] and "As featured in" in html
    assert build.media_press_html(rows, top=2) == ""  # needs at least 3 names
    assert "YouTube" in build.media_press_html(rows, skip=[])


def test_media_hides_wrong_links():
    assert build.moved_to_home("https://ex.org/news/story-1", "https://ex.org/")
    assert build.moved_to_home("https://old.example.org/a/b", "https://www.new.example.com")
    assert not build.moved_to_home("https://ex.org/news/1", "https://ex.org/news/1/")
    assert not build.moved_to_home("https://www.2minutemedicine.com/?p=15413", "https://www.2minutemedicine.com/?p=15413")
    assert not build.moved_to_home("https://ex.org/a", "https://ex.org/?p=7")
    rows = [MEDIA_HEAD + ["Verified"],
            ["Wrong page", "https://example.org/w", "X", "2026-01-01", "", ""],
            ["Study coverage (research coverage, not named)", "https://example.org/s", "X", "2026-01-02", "", ""],
            ["Checked by hand", "https://example.org/v", "X", "2026-01-03", "", "Y"],
            ["Fine", "https://example.org/f", "X", "2026-01-04", "", ""]]
    media, _ = build.parse_media(rows)
    no = [r for r in media if r["url"] != "https://example.org/f"]
    keep, hidden = build.hide_unconfirmed_media(media, no)
    assert [r["title"] for r in hidden] == ["Wrong page"]
    assert sorted(r["url"] for r in keep) == ["https://example.org/f", "https://example.org/s", "https://example.org/v"]


def test_media_verified_is_remembered_by_link(tmp_path):
    head = MEDIA_HEAD + ["Verified"]
    cache = build.Cache(tmp_path / "m.json", now=1000)
    first = build.parse_media([head, ["A story", "https://example.org/a", "X", "2026-01-01", "", "Y"],
                               ["Other", "https://example.org/b", "X", "2026-01-03", "", ""]])
    assert build.remember_verified(first, cache) == 0
    # The column is wiped (or the rows re-sorted): the checked link stays verified.
    wiped = build.parse_media([head, ["A story", "https://example.org/a", "X", "2026-01-01", "", ""],
                               ["Other", "https://example.org/b", "X", "2026-01-03", "", ""]])
    assert build.remember_verified(wiped, cache) == 1
    assert [r["title"] for r in wiped[0] if r["verified"]] == ["A story"]
    # N forgets it.
    build.remember_verified(build.parse_media([head, ["A story", "https://example.org/a", "X", "2026-01-01", "", "N"]]), cache)
    again = build.parse_media([head, ["A story", "https://example.org/a", "X", "2026-01-01", "", ""]])
    assert build.remember_verified(again, cache) == 0 and not again[0][0]["verified"]
    # A link checked once also counts when it later shows up as an Also at link.
    cache.put("vf:https://example.org/copy", True)
    grouped = build.parse_media([head, ["A story", "https://example.org/a2", "X", "2026-01-01", "", ""],
                                 ["A story (repost)", "https://example.org/copy", "Y", "2026-01-02", "", ""]])
    assert build.remember_verified(grouped, cache) == 1



def test_paper_refs_finds_links_and_titles():
    papers = [{"id": "pr-1", "doi": "10.1148/radiol.2021", "pmid": "", "pmcid": "", "title": "Short title"},
              {"id": "pr-2", "doi": "", "pmid": "34567890", "pmcid": "", "title": "x"},
              {"id": "pr-3", "doi": "", "pmid": "", "pmcid": "PMC1234567", "title": "x"},
              {"id": "pr-4", "doi": "", "pmid": "", "pmcid": "",
               "title": "Children Are Almost Invisible in Public Imaging Datasets: A Review"},
              {"id": "pr-5", "doi": "10.1/none", "pmid": "1", "pmcid": "", "title": "Not on the page at all here"}]
    page = ('<a href="https://doi.org/10.1148/RADIOL.2021).">paper</a> '
            '<a href="https://pubmed.ncbi.nlm.nih.gov/34567890/">PubMed</a> PMC1234567 '
            '<p>The study, <em>children are almost invisible in public imaging datasets</em> &mdash; a review, found…</p>')
    got = build.paper_refs(page, papers)
    assert got == [("pr-1", "DOI link"), ("pr-2", "PubMed link"), ("pr-3", "PubMed Central link"), ("pr-4", "paper title")]
    assert build.paper_refs("", papers) == []
    assert build.paper_refs("Short title", papers) == []  # titles under 6 words don't count


def test_suggest_media_papers_cached_and_skips_linked_rows(tmp_path):
    import time
    papers = [{"id": "pr-1", "doi": "10.1234/abc", "title": "t"}]
    rows = [{"title": t, "url": f"https://example.org/{t}", "outlet": "X", "papers": [p] if p else [], "blog": b}
            for t, p, b in (("hit", "", False), ("miss", "", False), ("linked", "pr-1", False),
                            ("blog", "", True), ("blocked", "", False))]
    seen = []

    def fetch(url):
        seen.append(url)
        if url.startswith("https://web.archive.org/"):
            return "doi.org/10.1234/abc"
        if url.endswith("/blocked"):
            return None
        return "doi.org/10.1234/abc" if url.endswith("/hit") else "nothing"
    cache = build.Cache(path=tmp_path / "c.json")
    got = build.suggest_media_papers(rows, papers, cache, fetch=fetch)
    assert [(s["title"], s["papers"]) for s in got] == [("hit", [("pr-1", "DOI link")]), ("blocked", [("pr-1", "DOI link")])]
    assert not any(u.endswith(("/linked", "/blog")) for u in seen)  # rows with a Paper, and blog posts, aren't fetched
    assert "https://web.archive.org/web/2id_/https://example.org/blocked" in seen  # blocked: the archive copy
    seen.clear()
    assert len(build.suggest_media_papers(rows, papers, cache, fetch=fetch)) == 2 and not seen  # cached
    for k in cache.data:
        cache.data[k]["t"] = time.time() - 40 * 86400
    build.suggest_media_papers(rows, papers, cache, fetch=fetch)
    assert seen == ["https://example.org/miss"]  # only misses are looked at again, after 30 days
    rows[0]["papers"] = ["pr-1"]
    assert [s["title"] for s in build.suggest_media_papers(rows, papers, cache, fetch=fetch)] == ["blocked"]


def test_media_paper_column_gives_news_badge_and_research_type(tmp_path, monkeypatch):
    monkeypatch.setattr(build, "OUT", tmp_path / "out")
    rows = [MEDIA_HEAD + ["Paper"],
            ["Story about a paper", "https://example.org/a", "AuntMinnie", "2026-03-01", "", "PR-1"],
            ["Another story", "https://example.org/b", "DOTmed", "2026-02-01", "", "pr-1"],
            ["Unknown paper", "https://example.org/c", "DOTmed", "2026-01-01", "", "PR-999"],
            ["Plain story", "https://example.org/d", "DOTmed", "2025-01-01", ""]]
    media, blog = build.parse_media(rows)
    news = build.link_media_papers(media, blog, {"pr-1", "pr-2"})
    assert list(news) == ["pr-1"] and len(news["pr-1"]) == 2
    assert [r["kinds"] for r in media] == [["Research"], ["Research"], [], []]
    html = build.media_body(media, blog)
    assert 'data-kinds="Research"' in html and 'data-k="research"' in html
    cfg = dict(build.load_config(), _media=(media, blog))
    items = build.demo_items(3, cfg["author_names"])
    build.write_site(items, cfg, "https://example.org/", demo=True)
    pubs = json.loads((tmp_path / "out" / "pubs.json").read_text())["items"]
    by = {p["id"]: p for p in pubs}
    assert [n["t"] for n in by["pr-1"]["news"]] == ["Story about a paper", "Another story"] and "news" not in by["pr-2"]
    assert by["pr-1"]["news"][0] == {"t": "Story about a paper", "o": "AuntMinnie", "d": by["pr-1"]["news"][0]["d"], "u": "https://example.org/a"}


def test_media_paper_column_is_remembered_by_link(tmp_path):
    head = MEDIA_HEAD + ["Paper"]
    cache = build.Cache(tmp_path / "m.json", now=1000)
    build.remember_papers(build.parse_media([head, ["A story", "https://example.org/a", "X", "2026-01-01", "", "PR-4"]]), cache)
    wiped = build.parse_media([head, ["A story", "https://example.org/a", "X", "2026-01-01", "", ""]])
    assert build.remember_papers(wiped, cache) == 1 and wiped[0][0]["papers"] == ["pr-4"]
    build.remember_papers(build.parse_media([head, ["A story", "https://example.org/a", "X", "2026-01-01", "", "none"]]), cache)
    again = build.parse_media([head, ["A story", "https://example.org/a", "X", "2026-01-01", "", ""]])
    assert build.remember_papers(again, cache) == 0 and again[0][0]["papers"] == []


def test_media_story_about_two_papers_counts_for_both():
    rows = [MEDIA_HEAD + ["Paper"],
            ["Two-paper story", "https://example.org/a", "RSNA News", "2017-03-09", "", "PR-38, PR-88"],
            ["Half-known story", "https://example.org/b", "DOTmed", "2017-01-01", "", "PR-38; PR-999"]]
    media, blog = build.parse_media(rows)
    news = build.link_media_papers(media, blog, {"pr-38", "pr-88"}, {"pr-38": "AJR 2017", "pr-88": "Radiology 2016"})
    assert [r["title"] for r in news["pr-38"]] == ["Two-paper story", "Half-known story"]
    assert [r["title"] for r in news["pr-88"]] == ["Two-paper story"]
    assert media[1]["papers"] == ["pr-38"]  # the unknown paper is dropped, the known one kept
    html = build.media_list(media)
    assert ('Read the papers: <a href="../p/pr-38/">AJR 2017</a>, <a href="../p/pr-88/">Radiology 2016</a>' in html)
    assert 'href="../p/pr-38/">Read the paper</a>' in html  # one paper left: the usual link


def test_page_and_data_share_the_code_version(tmp_path, monkeypatch):
    monkeypatch.setattr(build, "OUT", tmp_path / "out")
    cfg = build.load_config()
    build.write_site(build.demo_items(3, cfg["author_names"]), cfg, "https://example.org/", demo=True)
    code = json.loads((tmp_path / "out" / "pubs.json").read_text())["code"]
    assert re.fullmatch(r"[0-9a-f]{8}", code) and f'"code": "{code}"' in (tmp_path / "out" / "index.html").read_text()


def test_media_role_format_notes_columns_and_dead_marks(tmp_path):
    head = MEDIA_HEAD + ["Verified", "Paper", "Role", "Format", "Notes"]
    rows = [head,
            ["My post", "https://example.org/post", "Society Blog", "2026-01-05", "", "Y", "", "Author", "", ""],
            ["A podcast", "https://example.org/pod", "SIIMcast", "2026-01-04", "", "Y", "", "Speaker", "Podcast (video)", ""],
            ["Study story", "https://example.org/study", "AuntMinnie", "2026-01-03", "", "", "", "Research coverage, not named", "", ""],
            ["Talked to me", "https://example.org/int", "RSNA News", "2026-01-02", "", "Y", "", "Interviewed", "", "Name misspelled"],
            ["Talked to me", "https://example.org/copy", "Virtus", "2026-01-02", "", "Y", "", "", "", "AuntMinnie repost"],
            ["Gone page", "https://example.org/gone", "ACR", "2025-01-01", "", "Dead", "", "", "", ""],
            ["Wrong page", "https://example.org/wrong", "ACR", "2025-01-01", "", "Incorrect", "", "", "", ""]]
    media, blog = build.parse_media(rows)
    assert [r["title"] for r in blog] == ["My post"]
    by = {r["title"]: r for r in media}
    assert set(by) == {"A podcast", "Study story", "Talked to me"}  # Dead / Incorrect rows aren't shown
    assert by["A podcast"]["kinds"] == ["Podcast", "Video"] and by["Talked to me"]["kinds"] == ["Interview"]
    assert by["Study story"]["not_named"] and by["Study story"]["kinds"] == []
    assert by["Talked to me"]["url"] == "https://example.org/int" and by["Talked to me"]["also"][0]["url"] == "https://example.org/copy"
    assert "Name misspelled" not in build.media_body(media, blog)  # Notes are never published
    assert build.media_marked_bad(rows) == {"https://example.org/gone", "https://example.org/wrong"}
    # Dead / Incorrect marks are remembered by link: after a wipe of the column the rows stay hidden.
    cache = build.Cache(tmp_path / "m.json", now=1000)
    build.remember_verified((media, blog), cache, build.media_marked_bad(rows))
    wiped = [r[:5] + [""] + r[6:] for r in rows]
    wiped[0] = head
    m2, b2 = build.parse_media(wiped)
    build.remember_verified((m2, b2), cache)
    assert {r["title"] for r in m2 if r.get("bad")} == {"Gone page", "Wrong page"}
    assert {r["title"] for r in m2 if r.get("verified")} == {"A podcast", "Talked to me"}


def test_preprint_and_paper_counted_once():
    pre = {"id": "npr-136", "kind": "other", "n": 136, "year": 2025, "oa_id": "W7", "cites": 43,
           "cites_by_year": {"2026": 39}, "fwci": 31.4, "top": 1}
    pub = {"id": "pr-232", "kind": "peer", "n": 232, "year": 2026, "oa_id": "W7", "cites": 43,
           "cites_by_year": {"2026": 39}, "fwci": 31.4, "top": 1}
    alone = {"id": "pr-1", "kind": "peer", "n": 1, "year": 2010, "oa_id": "W9", "cites": 5, "top": 10}
    pairs = build.dedupe_openalex([pre, pub, alone])
    assert [(a["id"], b["id"]) for a, b in pairs] == [("pr-232", "npr-136")]
    assert pub["cites"] == 43 and pub["top"] == 1
    assert pre["cites"] is None and pre["top"] == 0 and pre["fwci"] is None and pre["oa_id"] == ""
    assert alone["cites"] == 5 and build.dedupe_openalex([alone]) == []


def test_article_types():
    at = build.article_type
    assert at({"kind": "peer", "types": ["Journal Article"]}, "", []) == "Original research"
    assert at({"kind": "peer", "types": ["Journal Article", "Review"]}, "", []) == "Review"
    assert at({"kind": "peer", "types": ["Case Reports", "Review"]}, "", []) == "Case report"
    assert at({"kind": "peer", "types": ["Practice Guideline", "Review"]}, "", []) == "Guideline / consensus"
    assert at({"kind": "peer", "types": ["Journal Article"]}, "", ["Whitepaper", "Informatics"]) == "White paper"
    assert at({"kind": "peer", "types": ["Review"]}, "Original research", []) == "Original research"  # sheet wins
    assert at({"kind": "peer"}, "case", []) == "Case report"
    assert at({"kind": "peer"}, "nonsense", []) == "Original research"
    assert at({"kind": "other", "types": ["Letter"]}, "", []) == "Editorial / commentary"
    assert at({"kind": "other", "journal": "medRxiv"}, "", []) == "Preprint"
    assert at({"kind": "other", "journal": "Res Sq"}, "", []) == "Preprint"
    assert at({"kind": "other", "journal": "J Clin Oncol", "doi": "10.1200/JCO.2018.36.15_suppl.e22505"}, "", []) == "Abstract"
    assert at({"kind": "other", "journal": "Appl Radiol"}, "", []) == "Case report"
    assert at({"kind": "other", "journal": "J Pediatr Case Rep", "types": ["journal-article"]}, "", []) == "Case report"
    assert at({"kind": "peer", "journal": "Radiographics", "types": ["Journal Article"]}, "", []) == "Review"
    assert at({"kind": "other", "types": ["book-chapter"]}, "", []) == "Book chapter"
    assert at({"kind": "peer", "oa_type": "editorial"}, "", []) == "Editorial / commentary"
    assert at({"kind": "other"}, "", []) == "Other"
    # titles (synthetic)
    ja = {"kind": "peer", "types": ["Journal Article"]}
    g = "Guideline / consensus"
    assert at({**ja, "title": "Updated International Widget Syndrome Diagnostic Criteria and Management Recommendations"}, "", []) == g
    assert at({**ja, "title": "Imaging of Liver Lesions: Guidelines from the Working Group", "journal": "Radiographics"}, "", []) == g
    assert at({"kind": "peer", "types": ["Journal Article", "Review"], "title": "Modern Imaging Guidelines for 3-D Modeling"}, "", []) == g
    assert at({**ja, "title": "Photography: a Community Whitepaper"}, "", []) == "White paper"
    assert at({**ja, "title": "Implementation of Surgical Guidelines for Tumors: Analysis of a Trial"}, "", []) == "Original research"
    assert at({**ja, "title": "Imaging Guidelines Can Reduce Radiation"}, "", []) == "Original research"
    assert at({"kind": "other", "types": ["Letter"], "title": "Response to: Comment on: the White Papers"}, "", []) == "Editorial / commentary"
    assert at({**ja, "title": "Consensus Imaging Recommendations"}, "", ["Whitepaper"]) == "White paper"  # tag wins
    assert at({**ja, "title": "Consensus Imaging Recommendations"}, "Review", []) == "Review"  # sheet wins


def test_full_name_in_search_metadata():
    cfg = {"name": "Alex Towbin", "full_name": "Alexander J. Towbin", "honorific_suffix": "MD",
           "alternate_names": ["Alex Towbin", "Towbin AJ"], "job_title": "Professor of Radiology",
           "affiliations": ["Cincinnati Children's"]}
    p = build.person_ld(cfg, "https://x.org/")
    assert p["name"] == "Alexander J. Towbin" and p["alternateName"] == ["Alex Towbin", "Towbin AJ"]
    assert p["givenName"] == "Alexander" and p["familyName"] == "Towbin" and p["honorificSuffix"] == "MD"
    assert p["affiliation"][0]["name"] == "Cincinnati Children's"
    assert '"alternateName"' in build.json_ld(cfg, "https://x.org/")


def test_article_types_follow_sheet_dropdown(tmp_path):
    cfg = {"article_types": ["Original research", "Review", "Guideline / consensus", "White paper",
                             "Case report", "Technical note"]}
    at = build.article_type
    it = {"kind": "peer", "types": ["Journal Article"]}
    assert at(dict(it), "Technical note", [], cfg) == "Technical note"  # a type added to the dropdown
    assert at(dict(it), "technical  NOTE", [], cfg) == "Technical note"
    assert at(dict(it), "Technical note", [], {}) == "Original research"  # not in the built-in list
    assert at(dict(it), "Guideline", [], cfg) == "Guideline / consensus"
    assert at(dict(it), "Whitepaper", [], cfg) == "White paper"
    row = dict(it)
    at(row, "Review", [], cfg)
    assert row.get("atype_set") is True
    row = dict(it)
    at(row, "", [], cfg)
    assert not row.get("atype_set")
    pub = [{"atype": "Review"}, {"atype": "Preprint"}, {"atype": "Technical note"}]
    assert build.type_order(cfg, pub) == cfg["article_types"] + ["Preprint"]
    assert build.type_order({}, [])[:2] == ["Original research", "Review"]
    meta = {"sheets": [{"data": [{"rowData": [{"values": [{"dataValidation": {"condition": {
        "type": "ONE_OF_LIST", "values": [{"userEnteredValue": "Review"}, {"userEnteredValue": "Technical note"}]}}}]}]}]}]}
    assert build.tag_options_from(meta) == ["Review", "Technical note"]
    items = [{"kind": "peer", "n": 2, "title": "B", "atype": "Review"},
             {"kind": "peer", "n": 1, "title": "A", "atype": "Review", "atype_set": True}]
    summary = tmp_path / "s.md"
    got = build.report_article_types(items, cfg, env={"GITHUB_STEP_SUMMARY": str(summary)})
    assert [x["n"] for x in got] == [2] and "PR-2 | Review" in summary.read_text()


def test_missing_headers_are_reported():
    tabs = {"Peer-reviewed": [["CV item #", "Tags", "", "Authors"], ["1", "Liver", "Review", ""]],
            "Non-peer-reviewed": [["CV item #", "Tags", "Article type"]]}
    assert build.check_headers(tabs) == ["Peer-reviewed: Article type"]
    assert build.check_headers({"X": [["Article type"]]}) == ["X: Tags"]


def test_impact_kinds_and_chart_axes():
    assert build.grid_steps(1210) == [0, 500, 1000, 1500]  # citations a year (owner, 2026-12-28)
    assert build.grid_steps(99) == [0, 25, 50, 75, 100]
    assert build.grid_steps(0) == build.grid_steps(1) == [0, 1]
    for v in range(2, 5000):
        g = build.grid_steps(v)
        assert g[-1] >= v and 3 <= len(g) <= 5
    svg = build.year_chart({"2020": 4, "2021": 2}, "P", "publications")
    assert 'class="yl"' in svg and ">4<" in svg and "2020: 4 publications" in svg
    items = [{"id": "pr-1", "kind": "peer", "year": 2020, "atype": "Perspective", "topics": ["A", "B"], "title": "x"},
             {"id": "npr-1", "kind": "other", "year": 2021, "atype": "Perspective", "topics": [], "title": "y"},
             {"id": "pr-2", "kind": "peer", "year": 2021, "atype": "Review", "topics": ["A"], "title": "z"}]
    st = {"total": 3, "first": 0, "senior": 0}
    body = build.impact_body(items, st, None, types=["Review", "Perspective"])
    kinds = body[body.index('id="h-kinds"'):]
    assert kinds.index(">Review<") < kinds.index(">Perspective<")  # dropdown order
    assert "?atype=Perspective" in kinds and 'title="2 publications"' in kinds
    assert "Peer-reviewed" not in body and "s1" not in kinds  # no peer/other split here (owner, 2026-12-24)
    assert "more than the 2 publications with a topic" in body


def test_renumbered_papers_forward(tmp_path):
    """A paper whose CV number changes keeps its old address (forwarding page) and New date."""
    cache = build.Cache(path=tmp_path / "m.json")
    a = {"id": "npr-266", "kind": "nonpeer", "title": "Focal Cortical Dysplasia", "doi": "10.37549/JPCR-26-0127"}
    b = {"id": "npr-267", "kind": "nonpeer", "title": "Another Case", "doi": "10.37549/JPCR-26-0128"}
    assert build.track_moves([a, b], cache) == {}
    cache.data["_seen"] = {"npr-266": 100.0}
    a2 = dict(a, id="npr-268")  # renumbered; 266 is now free
    moved = build.track_moves([a2, b], cache)
    assert moved == {"npr-266": "npr-268"} and cache.data["_seen"]["npr-268"] == 100.0
    a3 = dict(a, id="npr-270", title="Focal cortical dysplasia (revised title)")  # moved again, found by DOI
    assert build.track_moves([a3, b], cache) == {"npr-266": "npr-270", "npr-268": "npr-270"}
    # A number reused by another paper is that paper's page, not a forward.
    c = {"id": "npr-266", "kind": "nonpeer", "title": "New Case", "doi": "10.37549/JPCR-26-0130"}
    assert "npr-266" not in build.track_moves([a3, b, c], cache)
    # Lost cache: the live site's pubs.json stands in.
    fresh = build.Cache(path=tmp_path / "n.json")
    assert build.track_moves([dict(b, id="npr-300")], fresh, earlier=[b]) == {"npr-267": "npr-300"}
    assert build.follow_moves(["npr-267", "pr-1", "npr-300"], {"npr-267": "npr-300"}) == ["npr-300", "pr-1"]
    page = build.moved_page("npr-267", "npr-300", "https://x.org/")
    assert 'url=../npr-300/' in page and 'rel="canonical" href="https://x.org/p/npr-300/"' in page


def test_dates_use_cincinnati_time():
    from datetime import date, datetime, timezone
    assert build.local_today(datetime(2026, 12, 28, 1, 0, tzinfo=timezone.utc)) == date(2026, 12, 27)
    assert build.local_today(datetime(2026, 7, 1, 4, 30, tzinfo=timezone.utc)) == date(2026, 7, 1)  # summer time


def test_no_first_person_in_page_text():
    site = Path(build.__file__).resolve().parent.parent / "site"
    for f in site.glob("*.html"):
        text = re.sub(r"<script.*?</script>|<!--.*?-->|<[^>]+>", " ", f.read_text(encoding="utf-8"), flags=re.S)
        assert not re.search(r"\b(I|my|me)\b", text, re.I), f.name
