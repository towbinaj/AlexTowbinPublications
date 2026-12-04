/* Citation formats (AMA, APA, BibTeX, RIS) for one publication record from
   pubs.json. Pure functions: used by app.js and tested with node. */
(function (root) {
  "use strict";

  function clean(s) { return String(s == null ? "" : s).replace(/\s+/g, " ").trim(); }
  function stop(s) { s = clean(s); return s && !/[.?!]$/.test(s) ? s + "." : s; }
  function realAuthors(p) { return (p.authors || []).filter(function (a) { return a && a !== "…"; }); }

  // "Towbin AJ" -> {last: "Towbin", ini: "AJ"}; group names stay whole.
  function splitName(a) {
    var m = /^(.*\S)\s+([A-Z]{1,4})$/.exec(clean(a));
    return m ? { last: m[1], ini: m[2] } : { last: clean(a), ini: "" };
  }

  // Volume(issue):pages, or the sheet's own citation text when that's all we have.
  function source(p, sep) {
    var v = clean(p.volume), i = clean(p.issue), pg = clean(p.pages), s = "";
    if (v) s = v + (i ? "(" + i + ")" : "") + (pg ? (sep || ":") + pg : "");
    else if (pg) s = pg;
    return s;
  }

  function ama(p) {
    var au = realAuthors(p), names = au.length > 6 ? au.slice(0, 3).concat(["et al"]) : au;
    var out = [];
    if (names.length) out.push(names.join(", ") + ".");
    out.push(stop(p.title));
    var tail = clean(p.journal) ? clean(p.journal) + "." : "";
    var src = source(p, ":");
    if (p.year && src) tail += " " + p.year + ";" + src + ".";
    else if (p.citation) tail += " " + stop(p.citation);
    else if (p.year) tail += " " + p.year + ".";
    if (tail.trim()) out.push(tail.trim());
    if (p.doi) out.push("doi:" + p.doi);
    return out.join(" ");
  }

  function apaName(a) {
    var n = splitName(a);
    return n.ini ? n.last + ", " + n.ini.split("").join(". ") + "." : n.last;
  }

  function apa(p) {
    var au = realAuthors(p).map(apaName), list;
    if (au.length > 20) list = au.slice(0, 19).join(", ") + ", … " + au[au.length - 1];
    else if (au.length > 1) list = au.slice(0, -1).join(", ") + ", & " + au[au.length - 1];
    else list = au[0] || "";
    var out = (list ? list + " " : "") + "(" + (p.year || "n.d.") + "). " + stop(p.title);
    if (p.journal) {
      out += " " + clean(p.journal_full || p.journal);
      if (p.volume) out += ", " + clean(p.volume) + (p.issue ? "(" + clean(p.issue) + ")" : "");
      if (p.pages) out += ", " + clean(p.pages);
      out += ".";
    }
    if (p.doi) out += " https://doi.org/" + p.doi;
    return out;
  }

  function bibKey(p) {
    var first = splitName(realAuthors(p)[0] || "anon").last.toLowerCase().replace(/[^a-z]/g, "") || "anon";
    var word = (clean(p.title).toLowerCase().match(/[a-z]{4,}/) || ["paper"])[0];
    return first + (p.year || "") + word;
  }

  function bibEsc(s) { return clean(s).replace(/([{}\\])/g, "\\$1").replace(/([&%$#_])/g, "\\$1"); }

  function bibtex(p) {
    var au = realAuthors(p).map(function (a) {
      var n = splitName(a);
      return n.ini ? n.last + ", " + n.ini.split("").join(". ") + "." : "{" + n.last + "}";
    });
    var f = [["author", au.join(" and ")], ["title", "{" + bibEsc(p.title) + "}"], ["journal", bibEsc(p.journal_full || p.journal)],
      ["year", p.year], ["volume", p.volume], ["number", p.issue], ["pages", clean(p.pages).replace(/-/g, "--")],
      ["doi", p.doi], ["pmid", p.pmid]];
    var lines = f.filter(function (x) { return x[1]; }).map(function (x) { return "  " + x[0] + " = {" + x[1] + "}"; });
    return "@article{" + bibKey(p) + ",\n" + lines.join(",\n") + "\n}";
  }

  function ris(p) {
    var L = ["TY  - JOUR"];
    realAuthors(p).forEach(function (a) { var n = splitName(a); L.push("AU  - " + (n.ini ? n.last + ", " + n.ini : n.last)); });
    L.push("TI  - " + clean(p.title));
    if (p.journal) L.push("JO  - " + clean(p.journal));
    if (p.journal_full) L.push("T2  - " + clean(p.journal_full));
    if (p.year) L.push("PY  - " + p.year);
    if (p.volume) L.push("VL  - " + clean(p.volume));
    if (p.issue) L.push("IS  - " + clean(p.issue));
    var pg = clean(p.pages).split("-");
    if (pg[0]) L.push("SP  - " + pg[0]);
    if (pg[1]) L.push("EP  - " + pg[1]);
    if (p.doi) L.push("DO  - " + p.doi);
    if (p.pmid) L.push("AN  - PMID:" + p.pmid);
    (p.abstract || []).forEach(function (s) { L.push("AB  - " + (s.label ? s.label + ": " : "") + clean(s.text)); });
    L.push("ER  - ");
    return L.join("\r\n") + "\r\n";
  }

  var Cite = { ama: ama, apa: apa, bibtex: bibtex, ris: ris, bibKey: bibKey };
  if (typeof module === "object" && module.exports) module.exports = Cite;
  else root.Cite = Cite;
})(this);
