/* Publications page: search, facets, year histogram, expand-in-place details,
   cite menu, light/dark theme. Plain JS, no framework. All text from
   pubs.json is rendered with textContent (never innerHTML). */
(function () {
  "use strict";

  var $ = function (id) { return document.getElementById(id); };
  var BATCH = 60;
  var KIND = { peer: "Peer-reviewed", other: "Other publications" };
  // Fallback order; pubs.json "atypes" follows the sheet's Article type dropdown.
  var ATYPES = ["Original research", "Review", "Perspective", "Quality improvement report", "Applied informatics report", "Guideline / consensus", "White paper", "Case report",
    "Editorial / commentary", "Abstract", "Preprint", "Book chapter", "Other"];
  var ROLE = { first: "First author", senior: "Senior author", co: "Co-author" };
  var PDF = { pdf: "PDF available", journal: "Journal link only" };
  var TRAINEE = { trainee: "Formal mentor" };

  var DATA = null, ITEMS = [], BY_ID = {}, YEARS = [], JOURNALS = [], JFULL = {};
  var FACETS = ["kind", "atype", "role", "topic", "journal", "pdf", "trainee"];
  var state = { q: "", kind: [], atype: [], role: [], topic: [], pdf: [], trainee: [], journal: [], fresh: false, top: 0, c100: false, sel: false, news: false, award: false, from: 0, to: 0, sort: "new" };
  var CFG = {};
  try { CFG = JSON.parse($("site-config").textContent || "{}"); } catch (e) {}
  var shown = BATCH, lastList = [];
  var reduceMotion = window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches;

  // ------------------------------------------------------------ helpers
  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }
  function fold(s) {
    return String(s || "").toLowerCase().normalize("NFD").replace(/[̀-ͯ]/g, "");
  }
  function num(n) { return n == null ? "–" : Number(n).toLocaleString("en-US"); }
  // Color per topic (t0–t19): by its place in the sheet's Tags list, else from the name.
  function tcls(name) {
    var c = DATA && DATA.topic_colors && DATA.topic_colors[name];
    if (typeof c === "number") return "t" + c;
    var h = 0; for (var i = 0; i < name.length; i++) h = (h * 31 + name.charCodeAt(i)) >>> 0;
    return "t" + (h % 20);
  }
  // "2026-12-28T01:03Z" → "27 December 2026, 8:03 PM Eastern" (Cincinnati time, owner, 2026-12-28)
  function cincinnati(iso) {
    var d = new Date(iso), z = "America/New_York";
    if (isNaN(d)) return "";
    return d.toLocaleDateString("en-GB", { timeZone: z, day: "numeric", month: "long", year: "numeric" }) + ", " +
      d.toLocaleTimeString("en-US", { timeZone: z, hour: "numeric", minute: "2-digit" }) + " Eastern";
  }
  function safeHref(u) { return /^(https?:\/\/|pdf\/)/.test(u || "") ? u : ""; }
  function toast(msg) {
    var t = $("toast"); t.textContent = msg; t.classList.add("on");
    clearTimeout(toast._t); toast._t = setTimeout(function () { t.classList.remove("on"); }, 1800);
  }
  function copy(text, msg) {
    var done = function () { toast(msg || "Copied"); };
    if (navigator.clipboard && window.isSecureContext) navigator.clipboard.writeText(text).then(done, fallback);
    else fallback();
    function fallback() {
      var ta = el("textarea"); ta.value = text; ta.setAttribute("readonly", ""); ta.style.position = "fixed"; ta.style.opacity = "0";
      document.body.appendChild(ta); ta.select();
      try { document.execCommand("copy"); done(); } catch (e) { toast("Couldn't copy"); }
      ta.remove();
    }
  }

  // ------------------------------------------------------------ visit counts
  // GoatCounter, same as photo.alextowbin.com: no cookies, no script, just an
  // image request. Not counted: Do Not Track, local previews, and browsers
  // marked as the owner's (visit with #nocount once).
  var counter = (function () {
    var url = /^https:\/\/[a-z0-9-]+\.goatcounter\.com\/count$/.test(CFG.goatcounter || "") ? CFG.goatcounter : "";
    var prefix = /^\/[a-z0-9-]+$/.test(CFG.goatcounter_prefix || "") ? CFG.goatcounter_prefix : "";
    function off() {
      try { if (localStorage.getItem("at-no-count") === "1") return true; } catch (e) {}
      return navigator.doNotTrack === "1" || window.doNotTrack === "1" || /^(localhost|127\.|\[::1\])/.test(location.hostname);
    }
    function send(path, title, event) {
      if (!url || off()) return;
      var q = new URLSearchParams({ p: path, t: title || "", s: screen.width + "," + screen.height + "," + (window.devicePixelRatio || 1), rnd: Math.random().toString(36).slice(2) });
      if (event) q.set("e", "true"); else q.set("r", document.referrer || "");
      var img = new Image();
      img.referrerPolicy = "no-referrer-when-downgrade";
      img.src = url + "?" + q;
    }
    return {
      page: function () { send(prefix + location.pathname, document.title, false); },
      event: function (name, title) { send(prefix + "/" + name, title, true); }
    };
  })();
  if (location.hash === "#nocount") {
    try { localStorage.setItem("at-no-count", "1"); } catch (e) {}
    history.replaceState(null, "", location.pathname + location.search);
    alert("Visits from this browser won't be counted.");
  }

  function download(text, name, type) {
    var blob = new Blob([text], { type: type });
    var a = el("a"); a.href = URL.createObjectURL(blob); a.download = name;
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(function () { URL.revokeObjectURL(a.href); }, 1000);
  }

  // Search tokens: words, or "quoted phrases".
  function tokens(q) {
    var out = [], re = /"([^"]+)"|(\S+)/g, m;
    while ((m = re.exec(fold(q)))) out.push((m[1] || m[2]).trim());
    return out.filter(Boolean);
  }

  // Append text to `parent`, wrapping search matches in <mark>.
  function marked(parent, text, toks) {
    text = String(text || "");
    if (!toks.length) { parent.appendChild(document.createTextNode(text)); return parent; }
    var f = fold(text), ranges = [];
    toks.forEach(function (t) {
      var i = 0;
      while (t && (i = f.indexOf(t, i)) !== -1) { ranges.push([i, i + t.length]); i += t.length; }
    });
    ranges.sort(function (a, b) { return a[0] - b[0]; });
    var pos = 0;
    ranges.forEach(function (r) {
      if (r[0] < pos) return;
      parent.appendChild(document.createTextNode(text.slice(pos, r[0])));
      parent.appendChild(el("mark", null, text.slice(r[0], r[1])));
      pos = r[1];
    });
    parent.appendChild(document.createTextNode(text.slice(pos)));
    return parent;
  }

  // ------------------------------------------------------------ URL state
  function readURL() {
    var p = new URLSearchParams(location.search);
    state.q = p.get("q") || "";
    FACETS.forEach(function (k) { state[k] = p.get(k) ? p.get(k).split(",") : []; });
    state.fresh = p.get("new") === "1";
    state.top = p.get("top") === "1" ? 1 : p.get("top") === "10" ? 10 : 0;
    state.c100 = p.get("cites") === "100";
    state.sel = p.get("selected") === "1";
    state.news = p.get("news") === "1";
    state.award = p.get("awards") === "1";
    state.from = parseInt(p.get("from"), 10) || 0;
    state.to = parseInt(p.get("to"), 10) || 0;
    state.sort = p.get("sort") || "new";
  }
  function writeURL() {
    var p = new URLSearchParams();
    if (state.q) p.set("q", state.q);
    FACETS.forEach(function (k) { if (state[k].length) p.set(k, state[k].join(",")); });
    if (state.fresh) p.set("new", "1");
    if (state.top) p.set("top", String(state.top));
    if (state.c100) p.set("cites", "100");
    if (state.sel) p.set("selected", "1");
    if (state.news) p.set("news", "1");
    if (state.award) p.set("awards", "1");
    if (state.from && state.from !== YEARS[0]) p.set("from", state.from);
    if (state.to && state.to !== YEARS[YEARS.length - 1]) p.set("to", state.to);
    if (state.sort !== "new") p.set("sort", state.sort);
    var s = p.toString();
    history.replaceState(null, "", location.pathname + (s ? "?" + s : "") + location.hash);
  }

  // ------------------------------------------------------------ filtering
  function matches(it, skip) {
    if (skip !== "kind" && state.kind.length && state.kind.indexOf(it.kind) < 0) return false;
    if (skip !== "atype" && state.atype.length && state.atype.indexOf(it.atype) < 0) return false;
    if (skip !== "role" && state.role.length && state.role.indexOf(it.role) < 0) return false;
    if (skip !== "pdf" && state.pdf.length && state.pdf.indexOf(it.pdf ? "pdf" : "journal") < 0) return false;
    if (skip !== "trainee" && state.trainee.length && !it.trainee) return false;
    if (skip !== "journal" && state.journal.length && state.journal.indexOf(it.journal) < 0) return false;
    if (state.fresh && !it.new) return false;
    if (state.top && !(it.top && it.top <= state.top)) return false;
    if (state.c100 && !((it.cites || 0) >= 100)) return false;
    if (state.sel && !it.featured) return false;
    if (state.news && !it.news) return false;
    if (state.award && !it.awards) return false;
    if (skip !== "topic" && state.topic.length) {
      var t = it.topics || [], any = false;
      for (var i = 0; i < state.topic.length; i++) if (t.indexOf(state.topic[i]) >= 0) { any = true; break; }
      if (!any) return false;
    }
    if (skip !== "year" && (state.from || state.to)) {
      if (!it.year) return false;
      if (state.from && it.year < state.from) return false;
      if (state.to && it.year > state.to) return false;
    }
    if (state._toks.length) {
      for (var j = 0; j < state._toks.length; j++) if (it._hay.indexOf(state._toks[j]) < 0) return false;
    }
    return true;
  }

  function sorted(list) {
    var by = {
      new: function (a, b) { return (b.year || 0) - (a.year || 0) || (a.kind === b.kind ? b.n - a.n : a.kind === "peer" ? -1 : 1); },
      old: function (a, b) { return (a.year || 9999) - (b.year || 9999) || a.n - b.n; },
      cites: function (a, b) { return (b.cites || 0) - (a.cites || 0) || (b.year || 0) - (a.year || 0); },
      title: function (a, b) { return a._t.localeCompare(b._t); }
    }[state.sort] || null;
    return by ? list.slice().sort(by) : list;
  }

  // ------------------------------------------------------------ rendering: header
  // The impact strip is written by the build (stats_html in build.py).
  function renderStats() {
    if (DATA.generated) $("updated").textContent = "Updated " + cincinnati(DATA.generated) + (DATA.demo ? " · demo data" : "");
  }

  // Profile icons (scripts/icons.json, put in the page config by the build):
  // ORCID, Google Scholar, Scopus and PubMed marks from Academicons (SIL OFL
  // 1.1), LinkedIn from Font Awesome (CC BY 4.0); see site/ICONS-LICENSE.txt.
  var ICONS = CFG.icons || {};
  var ICON_FOR = { "orcid": "orcid", "google scholar": "scholar", "scholar": "scholar", "scopus": "scopus", "pubmed": "pubmed", "doximity": "doximity", "linkedin": "linkedin", "instagram": "instagram", "x": "x", "twitter": "x" };
  function icon(key) {
    var NS = "http://www.w3.org/2000/svg", svg = document.createElementNS(NS, "svg"), p = document.createElementNS(NS, "path");
    svg.setAttribute("viewBox", ICONS[key][0]); svg.setAttribute("aria-hidden", "true"); svg.setAttribute("focusable", "false");
    p.setAttribute("d", ICONS[key][1]); svg.appendChild(p);
    return svg;
  }

  // Profile links (config.json "profiles"), under the tagline. The feed has
  // no icon (owner's choice); it's advertised in <head> for feed readers.
  function renderProfiles() {
    var box = $("profiles"); if (!box) return;
    // Known profiles show as icons (name in the tooltip and for screen readers); others as text.
    function add(a, key, label) {
      if (key) { a.className = "plink i-" + key; a.appendChild(icon(key)); a.setAttribute("aria-label", label); a.title = label; }
      box.appendChild(a);
    }
    (CFG.profiles || []).forEach(function (p) {
      if (!p || !p.name || !/^https:\/\//.test(p.url || "")) return;
      var key = ICON_FOR[String(p.name).toLowerCase()];
      if (key && !ICONS[key]) key = "";
      var a = el("a", "pill", key ? null : p.name + " ↗"); a.href = p.url; a.target = "_blank"; a.rel = "noopener me";
      add(a, key, p.name);
    });
  }

  // Selected papers (sheet column "Featured" = Y), else the most cited.
  var featPick = null;
  function renderFeatured() {
    var box = $("featured"); if (!box) return;
    var list = ITEMS.filter(function (it) { return it.featured; }), title = "Selected publications";
    if (!list.length) {
      list = ITEMS.filter(function (it) { return it.cites; }).sort(function (a, b) { return b.cites - a.cites; });
      title = "Most cited";
    }
    var total = list.length;
    if (title === "Selected publications") {
      // A random six of the Featured papers, picked once per visit (owner's choice).
      if (!featPick) {
        featPick = list.slice();
        for (var i = featPick.length - 1; i > 0; i--) {
          var j = Math.floor(Math.random() * (i + 1)), t = featPick[i]; featPick[i] = featPick[j]; featPick[j] = t;
        }
      }
      list = featPick;
    }
    list = list.slice(0, 6);
    if (!list.length) return;
    box.textContent = "";
    var hd = el("div", "fhd");
    hd.appendChild(el("h2", "fhead", title));
    if (title === "Selected publications" && total > 6) {
      var all = el("button", "fall", "All selected →"); all.type = "button";
      all.addEventListener("click", function () {
        state.sel = true; update(true);
        window.scrollTo({ top: $("results").offsetTop - 70, behavior: reduceMotion ? "auto" : "smooth" });
      });
      hd.appendChild(all);
    }
    box.appendChild(hd);
    var row = el("div", "frow");
    list.forEach(function (it) {
      var a = el("a", "fcard k-" + it.kind); a.href = "#" + it.id;
      a.appendChild(el("span", "ftitle", it.title));
      var m = el("span", "fmeta", [it.journal, it.year].filter(Boolean).join(" · "));
      a.appendChild(m);
      var b = el("span", "fbadges");
      if (it.cites) b.appendChild(el("span", "cites", num(it.cites)));
      if (it.pdf) b.appendChild(el("span", "tag pdf", "PDF"));
      a.appendChild(b);
      row.appendChild(a);
    });
    box.appendChild(row);
    box.dataset.ready = "1";
  }

  // Quick chips: Lead author, Last 5 years, Top 10%, Top 1%, 100+ citations, Full text (owner asked, 2026-12-05;
  // Most cited, New and With trainees were dropped).
  var quickClear = false;
  function renderQuick() {
    var box = $("quick"); if (!box) return;
    box.textContent = "";
    var chips = [];
    // Every paper marked Featured (also reached from "All selected →").
    if (ITEMS.some(function (it) { return it.featured; }))
      chips.push(["Selected", state.sel, function () { state.sel = !state.sel; }]);
    var lead = state.role.length === 2 && state.role.indexOf("first") >= 0 && state.role.indexOf("senior") >= 0;
    if (ITEMS.some(function (it) { return it.role === "first" || it.role === "senior"; }))
      chips.push(["Lead author", lead, function () { state.role = lead ? [] : ["first", "senior"]; }]);
    // Original research (article type; owner asked, 2026-12-16).
    var orig = state.atype.length === 1 && state.atype[0] === "Original research";
    if (ITEMS.some(function (it) { return it.atype === "Original research"; }))
      chips.push(["Original research", orig, function () { state.atype = orig ? [] : ["Original research"]; }]);
    // Last 5 years: this year and the four before, counted from today's date.
    var y5 = YEARS.filter(function (y) { return y >= new Date().getFullYear() - 4; })[0];
    if (y5 && y5 !== YEARS[0]) {
      var last = YEARS[YEARS.length - 1], on5 = state.from === y5 && (!state.to || state.to === last);
      chips.push(["Last 5 years", on5, function () { state.from = on5 ? 0 : y5; state.to = 0; }]);
    }
    [10, 1].forEach(function (k) {
      if (ITEMS.some(function (it) { return it.top && it.top <= k; }))
        chips.push(["Top " + k + "%", state.top === k, function () { state.top = state.top === k ? 0 : k; }]);
    });
    // Papers with news coverage (media sheet's Paper column; owner asked, 2026-12-07).
    if (ITEMS.some(function (it) { return it.news; }))
      chips.push(["In the news", state.news, function () { state.news = !state.news; }]);
    // Papers with awards (sheet's Awards column; owner asked, 2026-12-14).
    if (ITEMS.some(function (it) { return it.awards; }))
      chips.push(["Award-winning", state.award, function () { state.award = !state.award; }]);
    if (ITEMS.some(function (it) { return (it.cites || 0) >= 100; }))
      chips.push(["100+ citations", state.c100, function () { state.c100 = !state.c100; }]);
    if (ITEMS.some(function (it) { return it.pdf; })) chips.push(["Full text", state.pdf.length === 1 && state.pdf[0] === "pdf",
      function () { state.pdf = state.pdf.length === 1 && state.pdf[0] === "pdf" ? [] : ["pdf"]; }]);
    // "Clear all": first in the row whenever a search, filter or year range is on.
    var hasClear = !!(activeCount() || state.q);
    if (hasClear) {
      var clr = el("button", "qchip qclear", "Clear all ×"); clr.type = "button";
      clr.setAttribute("aria-label", "Clear all filters and search");
      clr.addEventListener("click", resetAll);
      box.appendChild(clr);
    }
    chips.forEach(function (c) {
      var b = el("button", "qchip", c[0]); b.type = "button"; b.setAttribute("aria-pressed", String(c[1]));
      b.addEventListener("click", function () { c[2](); update(true); });
      box.appendChild(b);
    });
    if (hasClear !== quickClear) { quickClear = hasClear; box.scrollLeft = 0; }  // keep "Clear all" in view when it appears
  }

  function renderHist(list) {
    var h = $("hist"); h.textContent = "";
    if (!YEARS.length) return;
    var counts = {}, max = 1;
    ITEMS.forEach(function (it) { if (it.year && matches(it, "year")) counts[it.year] = (counts[it.year] || 0) + 1; });
    for (var y = YEARS[0]; y <= YEARS[YEARS.length - 1]; y++) max = Math.max(max, counts[y] || 0);
    var from = state.from || YEARS[0], to = state.to || YEARS[YEARS.length - 1];
    for (y = YEARS[0]; y <= YEARS[YEARS.length - 1]; y++) {
      // Mouse shortcut only (hidden from screen readers); the From/To menus
      // below are the accessible control.
      var c = counts[y] || 0, b = el("span", "bar" + (y >= from && y <= to ? " in" : ""));
      b.style.setProperty("--h", Math.max(c ? 6 : 2, Math.round((c / max) * 100)) + "%");
      b.title = y + ": " + c;
      b.dataset.year = y;
      b.appendChild(el("span"));
      h.appendChild(b);
    }
  }

  function fillYears() {
    [$("from"), $("to")].forEach(function (s, idx) {
      s.textContent = "";
      var list = idx ? YEARS.slice().reverse() : YEARS;
      list.forEach(function (y) { var o = el("option", null, String(y)); o.value = y; s.appendChild(o); });
    });
  }
  function syncYears() {
    $("from").value = state.from || YEARS[0];
    $("to").value = state.to || YEARS[YEARS.length - 1];
  }

  // Long lists (topics, journals) show the most common few, then "Show all".
  var FOLD = 8, facetOpen = {}, facetFind = {}, TOTALS = {};
  function facetValues(it, key) {
    if (key === "topic") return it.topics || [];
    if (key === "pdf") return [it.pdf ? "pdf" : "journal"];
    if (key === "trainee") return [it.trainee ? "trainee" : ""];
    return [it[key]];
  }
  function byTotal(key, values) {
    if (!TOTALS[key]) {
      var t = TOTALS[key] = {};
      ITEMS.forEach(function (it) { facetValues(it, key).forEach(function (x) { if (x) t[x] = (t[x] || 0) + 1; }); });
    }
    var t2 = TOTALS[key];
    return values.slice().sort(function (a, b) { return (t2[b] || 0) - (t2[a] || 0) || String(a).localeCompare(String(b)); });
  }

  function facet(boxId, key, labels, values, opts) {
    var box = $(boxId); box.textContent = "";
    opts = opts || {};
    var counts = {};
    ITEMS.forEach(function (it) {
      if (!matches(it, key)) return;
      facetValues(it, key).forEach(function (x) { counts[x] = (counts[x] || 0) + 1; });
    });
    var folds = opts.fold && values.length > FOLD + 2, open = !!facetOpen[key];
    if (opts.fold) values = byTotal(key, values);
    var shownVals = values;
    if (folds && !open) {
      shownVals = values.slice(0, FOLD);
      state[key].forEach(function (v) { if (shownVals.indexOf(v) < 0 && values.indexOf(v) >= 0) shownVals.push(v); });
    }
    var find = null;
    if (folds && open && values.length > 20) {
      find = el("input", "ffind"); find.type = "search"; find.placeholder = "Find " + (opts.noun || "") + "…";
      find.setAttribute("aria-label", "Find " + (opts.noun || "item")); find.value = facetFind[key] || "";
      box.appendChild(find);
    }
    var labs = [];
    shownVals.forEach(function (v) {
      var lab = el("label", "check"), cb = el("input");
      cb.type = "checkbox"; cb.value = v; cb.checked = state[key].indexOf(v) >= 0;
      cb.addEventListener("change", function () {
        var arr = state[key], i = arr.indexOf(v);
        if (cb.checked && i < 0) arr.push(v); else if (!cb.checked && i >= 0) arr.splice(i, 1);
        update(true);
      });
      lab.appendChild(cb);
      if (key === "topic") lab.appendChild(el("span", "dot " + tcls(v).replace("t", "f")));
      var name = labels ? (typeof labels === "function" ? labels(v) : labels[v]) : v;
      var l = lab.appendChild(el("span", "lbl", name));
      if (opts.title) { var tt = opts.title(v); if (tt && tt !== name) lab.title = tt; }
      lab.appendChild(el("span", "n", num(counts[v] || 0)));
      if (!counts[v] && !cb.checked) lab.classList.add("zero");
      lab._hay = fold(name + " " + (opts.title ? opts.title(v) : ""));
      labs.push(lab); box.appendChild(lab);
    });
    if (find) {
      var filt = function () {
        var q = fold(find.value.trim()); facetFind[key] = find.value;
        labs.forEach(function (lab) { lab.hidden = !!q && lab._hay.indexOf(q) < 0; });
      };
      find.addEventListener("input", filt); filt();
    }
    if (folds) {
      var b = el("button", "fmore", open ? "Show fewer" : "Show all " + num(values.length));
      b.type = "button"; b.setAttribute("aria-expanded", open ? "true" : "false");
      b.addEventListener("click", function () {
        facetOpen[key] = !open; if (open) facetFind[key] = "";
        facet(boxId, key, labels, values, opts);
        var nb = box.querySelector(open ? ".fmore" : ".ffind") || box.querySelector(".fmore");
        if (nb) nb.focus();
      });
      box.appendChild(b);
    }
  }

  // ------------------------------------------------------------ rendering: list
  function authorLine(it, full, toks) {
    var p = el("p", "authors"), au = it.authors || [], me = it.me || [];
    var idx = au.map(function (_, i) { return i; });
    if (!full && au.length > 8) {
      // First 3, me, and the last author.
      var keep = {}; [0, 1, 2, au.length - 1].concat(me).forEach(function (i) { keep[i] = 1; });
      idx = idx.filter(function (i) { return keep[i]; });
    }
    var prev = -1;
    idx.forEach(function (i, k) {
      if (k) p.appendChild(document.createTextNode(i - prev > 1 ? ", … " : ", "));
      else if (i > 0) p.appendChild(document.createTextNode("… "));
      var name = au[i];
      if (me.indexOf(i) >= 0) marked(p.appendChild(el("strong", "me")), name, toks);
      else marked(p, name, toks);
      prev = i;
    });
    return p;
  }

  function venue(it, toks) {
    var p = el("p", "venue");
    if (it.journal) marked(p.appendChild(el("i")), it.journal, toks);
    var bits = [];
    if (it.year) bits.push(String(it.year));
    if (it.volume) bits.push(it.volume + (it.issue ? "(" + it.issue + ")" : "") + (it.pages ? ":" + it.pages : ""));
    else if (it.citation && !/^\d{4}$/.test(it.citation)) bits.push(it.citation.replace(/^\s*\d{4}\s*;?\s*/, ""));
    var s = bits.filter(Boolean).join("; ");
    if (s) p.appendChild(document.createTextNode((it.journal ? " · " : "") + s));
    return p;
  }

  function badges(it) {
    var b = el("div", "badges");
    // Topics as quiet text, not colored pills (owner chose, 2026-12-05); the colored badges stay.
    if ((it.topics || []).length) b.appendChild(el("span", "ttext", it.topics.slice(0, 2).join(" · ")));
    if (it.top) { var tp1 = el("span", "tag top", "Top " + it.top + "%"); tp1.title = "Among the most cited " + it.top + "% of papers in its field and year (OpenAlex)"; b.appendChild(tp1); }
    if (it.new) b.appendChild(el("span", "tag new", "New"));
    if (it.awards) { var aw = el("span", "tag award", "Award-winning"); aw.title = it.awards.map(function (a) { return a.t + (a.o ? ", " + a.o : "") + (a.y ? " (" + a.y + ")" : ""); }).join("\n"); b.appendChild(aw); }
    if (it.news) { var nw = el("span", "tag news", "In the news"); nw.title = "Covered in " + it.news.length + " news stor" + (it.news.length === 1 ? "y" : "ies") + " (listed in the details)"; b.appendChild(nw); }
    if (it.trainee) { var tr = el("span", "tag trainee", "Mentor"); tr.title = "Written with a trainee I mentored"; b.appendChild(tr); }
    if (it.kind === "other") b.appendChild(el("span", "tag other", "Other"));
    if (it.status && /epub|ahead|press|accepted/i.test(it.status)) b.appendChild(el("span", "tag warn", "Ahead of print"));
    if (it.cites) {
      var c = el("span", "cites", num(it.cites));
      c.title = it.cites + " citation" + (it.cites === 1 ? "" : "s") + " (OpenAlex)";
      c.setAttribute("aria-label", c.title);
      b.appendChild(c);
    }
    if (it.pdf) b.appendChild(el("span", "tag pdf", "PDF"));
    else if (it.url) b.appendChild(el("span", "tag ext", "Journal ↗"));
    return b;
  }

  function card(it, toks) {
    var art = el("article", "pub k-" + it.kind); art.id = it.id;
    var head = el("button", "pub-head"); head.type = "button";
    head.setAttribute("aria-expanded", "false");
    head.setAttribute("aria-controls", it.id + "-d");
    var h = el("h3", "title"); marked(h, it.title, toks);
    head.appendChild(h);
    head.appendChild(authorLine(it, true, toks));  // every author, never shortened (owner asked, 2026-12-05)
    var row = el("div", "meta");
    row.appendChild(venue(it, toks));
    row.appendChild(badges(it));
    head.appendChild(row);
    head.addEventListener("click", function () { toggle(art, it); });
    art.appendChild(head);
    var d = el("div", "details"); d.id = it.id + "-d"; d.hidden = true;
    art.appendChild(d);
    return art;
  }

  function linkBtn(cls, text, href, primary) {
    var a = el("a", "btn " + cls + (primary ? " primary" : ""), text);
    a.href = href; a.target = "_blank"; a.rel = "noopener";
    return a;
  }

  function details(it, d) {
    d.textContent = "";
    var toks = state._toks;
    var acts = el("div", "actions");
    var pdf = safeHref(it.pdf), url = safeHref(it.url);
    if (pdf) acts.appendChild(linkBtn("b-pdf", "Read PDF", pdf, true)).addEventListener("click", function () { counter.event("pdf/" + it.id, it.title); });
    if (url) acts.appendChild(linkBtn("b-ext", "View at journal ↗", url, !pdf)).addEventListener("click", function () { counter.event("journal/" + it.id, it.title); });
    var cite = el("button", "btn", "Cite"); cite.type = "button";
    cite.setAttribute("aria-expanded", "false");
    acts.appendChild(cite);
    var link = permalink(it);
    var shareBtn = el("button", "btn", "Share"); shareBtn.type = "button";
    shareBtn.setAttribute("aria-expanded", "false");
    acts.appendChild(shareBtn);
    var copyBtn = el("button", "btn ghost", "Copy link"); copyBtn.type = "button";
    copyBtn.addEventListener("click", function () { copy(link, "Link copied"); });
    acts.appendChild(copyBtn);
    d.appendChild(acts);

    var sharePanel = el("div", "sharebox"); sharePanel.hidden = true;
    shareBtn.addEventListener("click", function () {
      counter.event("share/" + it.id, it.title);
      // The device's share sheet where there is one (phones, Safari, Edge…); else the panel.
      if (navigator.share && sharePanel.hidden) {
        navigator.share({ title: it.title, text: shareText(it), url: link }).catch(function (e) {
          if (!e || e.name !== "AbortError") openPanel();
        });
        return;
      }
      if (sharePanel.hidden) openPanel(); else { sharePanel.hidden = true; shareBtn.setAttribute("aria-expanded", "false"); }
    });
    function openPanel() {
      if (!sharePanel.childNodes.length) buildShare(sharePanel, it, link);
      sharePanel.hidden = false; shareBtn.setAttribute("aria-expanded", "true");
    }
    d.appendChild(sharePanel);

    var panel = el("div", "citebox"); panel.hidden = true;
    cite.addEventListener("click", function () {
      panel.hidden = !panel.hidden; cite.setAttribute("aria-expanded", String(!panel.hidden));
      if (!panel.hidden && !panel.childNodes.length) buildCite(panel, it);
    });
    d.appendChild(panel);

    if (it.journal_full && it.journal_full !== it.journal) d.appendChild(el("p", "jfull", it.journal_full));

    if ((it.abstract || []).length) {
      var ab = el("section", "abstract");
      ab.appendChild(el("h4", null, "Abstract"));
      it.abstract.forEach(function (s) {
        var p = el("p");
        if (s.label) p.appendChild(el("b", null, s.label + ". "));
        marked(p, s.text, toks);
        ab.appendChild(p);
      });
      d.appendChild(ab);
    } else {
      d.appendChild(el("p", "noabs", "No abstract available."));
    }

    // Awards, from the sheet's Awards column (owner asked, 2026-12-14).
    if ((it.awards || []).length) {
      var aws = el("section", "dnews dawards");
      aws.appendChild(el("h4", null, "Awards"));
      var aul = el("ul");
      it.awards.forEach(function (a) {
        var li = el("li"), href = /^https?:\/\//.test(a.u || "") ? a.u : "",
          meta = [a.o, a.y, a.r ? "Awarded to " + a.r : "", a.d].filter(Boolean).join(" · ");
        if (href) {
          var al = el("a", null, a.t); al.href = href; al.rel = "noopener"; al.target = "_blank";
          li.appendChild(al);
        } else li.appendChild(document.createTextNode(a.t));
        if (meta) li.appendChild(el("span", "pnm", meta));
        aul.appendChild(li);
      });
      aws.appendChild(aul);
      d.appendChild(aws);
    }

    // Stories about this paper, from the media sheet's Paper column (owner asked, 2026-12-07).
    if ((it.news || []).length) {
      var nw = el("section", "dnews");
      nw.appendChild(el("h4", null, "In the news"));
      var ul = el("ul");
      it.news.forEach(function (n) {
        var li = el("li"), href = /^https?:\/\//.test(n.u || "") ? n.u : "";
        if (href) {
          var a = el("a", null, n.t); a.href = href; a.rel = "noopener"; a.target = "_blank";
          li.appendChild(a);
        } else li.appendChild(el("span", null, n.t));
        li.appendChild(el("span", "pnm", n.o + (n.d ? " · " + n.d : "")));
        ul.appendChild(li);
      });
      nw.appendChild(ul);
      d.appendChild(nw);
    }

    if ((it.topics || []).length) {
      var tp = el("div", "topics");
      it.topics.forEach(function (t) {
        var b = el("button", "chip " + tcls(t), t); b.type = "button";
        b.title = "Show papers on " + t;
        b.addEventListener("click", function () {
          state.topic = [t]; update(true); window.scrollTo({ top: $("results").offsetTop - 70, behavior: reduceMotion ? "auto" : "smooth" });
        });
        tp.appendChild(b);
      });
      d.appendChild(tp);
    }

    var ids = el("p", "ids");
    if (it.doi) ids.appendChild(linkBtn("id", "DOI " + it.doi, "https://doi.org/" + it.doi));
    if (it.pmid) ids.appendChild(linkBtn("id", "PMID " + it.pmid, "https://pubmed.ncbi.nlm.nih.gov/" + it.pmid + "/"));
    if (it.pmcid) ids.appendChild(linkBtn("id", it.pmcid, "https://pmc.ncbi.nlm.nih.gov/articles/" + it.pmcid + "/"));
    if (it.cites != null) ids.appendChild(el("span", "id plain", num(it.cites) + " citations"));
    if (it.fwci != null) { var fw = ids.appendChild(el("span", "id plain", it.fwci.toFixed(1) + "× field average")); fw.title = "Field-weighted citation impact: 1.0 = world average for similar papers (OpenAlex)"; }
    if (it.atype) ids.appendChild(el("span", "id plain", it.atype));
    ids.appendChild(el("span", "id plain", (it.kind === "peer" ? "PR-" : "NPR-") + it.n));
    var pg = el("a", "id", "Paper page"); pg.href = "p/" + it.id + "/"; ids.appendChild(pg);
    d.appendChild(ids);
  }

  // Share links go to the paper's own page (title, abstract and preview card).
  function permalink(it) { return location.origin + location.pathname.replace(/[^/]*$/, "") + "p/" + it.id + "/"; }

  // "Title. Smith A, Towbin AJ, et al. Journal 2020."
  function shareText(it) {
    var au = (it.authors || []).filter(function (a) { return a && a !== "…"; });
    var who = au.length > 3 ? au.slice(0, 2).join(", ") + ", et al" : au.join(", ");
    return [it.title.replace(/\.$/, "") + ".", who ? who + "." : "", [it.journal, it.year].filter(Boolean).join(" ") + "."]
      .filter(function (s) { return s && s !== "."; }).join(" ");
  }

  function buildShare(panel, it, link) {
    var text = shareText(it), e = encodeURIComponent;
    var targets = [
      ["Email", "mailto:?subject=" + e(it.title) + "&body=" + e(text + "\n\n" + link)],
      ["LinkedIn", "https://www.linkedin.com/sharing/share-offsite/?url=" + e(link)],
      ["X", "https://x.com/intent/post?text=" + e(it.title) + "&url=" + e(link)],
      ["Bluesky", "https://bsky.app/intent/compose?text=" + e(it.title + " " + link)],
      ["Facebook", "https://www.facebook.com/sharer/sharer.php?u=" + e(link)]
    ];
    var row = el("div", "srow");
    targets.forEach(function (t) {
      var a = el("a", "btn ghost", t[0]); a.href = t[1];
      if (t[0] !== "Email") { a.target = "_blank"; a.rel = "noopener"; }
      row.appendChild(a);
    });
    panel.appendChild(row);
  }

  function buildCite(panel, it) {
    var fmts = [["AMA", Cite.ama(it)], ["APA", Cite.apa(it)], ["BibTeX", Cite.bibtex(it)]];
    var tabs = el("div", "ctabs"), pre = el("pre", "ctext"), cur = 0;
    tabs.setAttribute("role", "tablist");
    fmts.forEach(function (f, i) {
      var t = el("button", "ctab", f[0]); t.type = "button"; t.setAttribute("role", "tab");
      t.addEventListener("click", function () { cur = i; show(); });
      tabs.appendChild(t);
    });
    function show() {
      pre.textContent = fmts[cur][1];
      Array.prototype.forEach.call(tabs.children, function (t, i) { t.setAttribute("aria-selected", String(i === cur)); });
    }
    var row = el("div", "crow");
    var cp = el("button", "btn primary", "Copy"); cp.type = "button";
    cp.addEventListener("click", function () { copy(fmts[cur][1], fmts[cur][0] + " citation copied"); });
    var dl = el("button", "btn ghost", "Download .ris"); dl.type = "button";
    dl.title = "For EndNote, Zotero, Mendeley…";
    dl.addEventListener("click", function () {
      download(Cite.ris(it), Cite.bibKey(it) + ".ris", "application/x-research-info-systems");
    });
    row.appendChild(cp); row.appendChild(dl);
    panel.appendChild(tabs); panel.appendChild(pre); panel.appendChild(row);
    show();
  }

  function toggle(art, it, force) {
    var head = art.querySelector(".pub-head"), d = art.querySelector(".details");
    var open = force != null ? force : head.getAttribute("aria-expanded") !== "true";
    head.setAttribute("aria-expanded", String(open));
    art.classList.toggle("open", open);
    if (open) {
      details(it, d);
      d.hidden = false;
      if (location.hash !== "#" + it.id) history.replaceState(null, "", location.pathname + location.search + "#" + it.id);
    } else {
      d.hidden = true;
      if (location.hash === "#" + it.id) history.replaceState(null, "", location.pathname + location.search);
    }
  }

  function renderList(list, keepShown) {
    var box = $("list"); box.textContent = "";
    if (!keepShown) shown = BATCH;
    lastList = list;
    var grouped = state.sort === "new" || state.sort === "old", year = null, ol = null, toks = state._toks;
    list.slice(0, shown).forEach(function (it) {
      if (!ol || (grouped && it.year !== year)) {
        if (grouped) {
          year = it.year;
          var h = el("h2", "yr"); h.appendChild(el("span", null, year ? String(year) : "Undated"));
          box.appendChild(h);
        }
        ol = el("div", "group"); box.appendChild(ol);
      }
      ol.appendChild(card(it, toks));
    });
    if (!list.length) {
      var e = el("div", "empty");
      e.appendChild(el("p", null, "No publications match."));
      var r = el("button", "btn", "Clear search and filters"); r.type = "button";
      r.addEventListener("click", resetAll);
      e.appendChild(r);
      box.appendChild(e);
    }
    var more = $("more"), left = Math.max(0, list.length - shown);
    more.hidden = left === 0;
    more.textContent = "Show more (" + num(left) + " left)";
  }

  // ------------------------------------------------------------ update loop
  function activeCount() {
    var n = 0; FACETS.forEach(function (k) { n += state[k].length; });
    return n + (state.fresh ? 1 : 0) + (state.top ? 1 : 0) + (state.c100 ? 1 : 0) + (state.sel ? 1 : 0) + (state.news ? 1 : 0) + (state.award ? 1 : 0) +
      ((state.from && state.from !== YEARS[0]) || (state.to && state.to !== YEARS[YEARS.length - 1]) ? 1 : 0);
  }

  function update(push) {
    state._toks = tokens(state.q);
    var list = sorted(ITEMS.filter(function (it) { return matches(it); }));
    var n = list.length, total = ITEMS.length;
    $("count").textContent = (n === total ? num(n) : num(n) + " of " + num(total)) + " publication" + (total === 1 ? "" : "s");
    facet("f-kind", "kind", KIND, ["peer", "other"]);
    // Article type (owner asked, 2026-12-16), in the build's order, only types in use.
    facet("f-atype", "atype", null, ((DATA && DATA.atypes) || ATYPES).filter(function (t) { return ITEMS.some(function (it) { return it.atype === t; }); }));
    facet("f-role", "role", ROLE, ["first"]);  // then Formal mentor, then senior/co (owner asked, 2026-12-05)
    facet("f-role2", "role", ROLE, ["senior", "co"]);
    facet("f-pdf", "pdf", PDF, ["pdf", "journal"]);
    facet("f-topic", "topic", null, DATA.topics || [], { fold: true, noun: "topic" });
    facet("f-journal", "journal", null, JOURNALS, { fold: true, noun: "journal", title: function (v) { return JFULL[v] || ""; } });
    if (ITEMS.some(function (it) { return it.trainee; })) facet("f-trainee", "trainee", TRAINEE, ["trainee"]);  // under Role (owner asked, 2026-12-05)
    renderQuick();
    var f = $("featured"); if (f && f.dataset.ready) f.hidden = !!(activeCount() || state.q || state.sort !== "new");
    renderHist();
    syncYears();
    var a = activeCount();
    $("reset").hidden = !a && !state.q;
    $("fcount").textContent = a ? " · " + a : "";
    renderList(list);
    if (push) writeURL();
  }

  // Phone filter drawer: everything else is inert while it's open.
  function drawerInert(on) {
    document.querySelectorAll("#bar, .masthead, #results, .foot").forEach(function (e) { e.inert = on; });
  }

  function clearFacets() { FACETS.forEach(function (k) { state[k] = []; }); state.fresh = false; state.top = 0; state.c100 = false; state.sel = false; state.news = false; state.award = false; }

  function resetAll() {
    state.q = ""; $("q").value = ""; $("q2").value = "";
    clearFacets(); state.from = 0; state.to = 0;
    update(true);
  }

  function openHash() {
    var id = decodeURIComponent(location.hash.slice(1));
    if (!id || !BY_ID[id]) return;
    var idx = lastList.indexOf(BY_ID[id]);
    if (idx < 0) { // filtered out: clear filters so the linked paper shows
      state.q = ""; $("q").value = ""; $("q2").value = ""; clearFacets(); state.from = state.to = 0;
      update(true); idx = lastList.indexOf(BY_ID[id]);
    }
    if (idx >= shown) { shown = idx + BATCH; renderList(lastList, true); }
    var art = document.getElementById(id);
    if (!art) return;
    toggle(art, BY_ID[id], true);
    art.scrollIntoView({ block: "start", behavior: reduceMotion ? "auto" : "smooth" });
    art.querySelector(".pub-head").focus({ preventScroll: true });
  }

  // ------------------------------------------------------------ theme + site bar
  function setupTheme() {
    var btn = $("theme"), root = document.documentElement;
    function current() {
      return root.dataset.theme || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
    }
    function label() { btn.setAttribute("aria-label", current() === "dark" ? "Switch to light theme" : "Switch to dark theme"); }
    btn.addEventListener("click", function () {
      var next = current() === "dark" ? "light" : "dark";
      root.dataset.theme = next;
      try { localStorage.setItem("theme", next); } catch (e) {}
      label();
    });
    label();
  }

  // Hook for linking the alextowbin.com sites later: config.json "sites" /
  // "home_url" fill this bar; it stays hidden while both are empty.
  function setupSitebar() {
    var cfg = CFG;
    if (/^https:\/\//.test(cfg.home_url || "")) $("bar-name").href = cfg.home_url;  // name links to alextowbin.com
    var sites = (cfg.sites || []).filter(function (s) { return s && s.name && /^https:\/\//.test(s.url || ""); });
    if (!sites.length) return;
    var nav = $("sitebar");
    sites.forEach(function (s) {
      var a = el("a", null, s.name); a.href = s.url;
      if (s.current || (location.hostname && s.url.indexOf("//" + location.hostname) > 0)) a.setAttribute("aria-current", "page");
      nav.appendChild(a);
    });
    nav.hidden = false;
    document.body.classList.add("has-sites");
  }

  // Compact search in the fixed bar, shown once the big search box scrolls away.
  function setupBarSearch() {
    var box = $("bar-search"), q2 = $("q2"), t;
    q2.addEventListener("input", function () {
      clearTimeout(t);
      t = setTimeout(function () { $("q").value = q2.value; state.q = q2.value; update(true); }, 120);
    });
    q2.addEventListener("keydown", function (e) {
      if (e.key === "Enter") { e.preventDefault(); window.scrollTo({ top: $("results").offsetTop - 70, behavior: reduceMotion ? "auto" : "smooth" }); }
    });
    if (!("IntersectionObserver" in window)) return;
    new IntersectionObserver(function (ents) {
      var off = !ents[0].isIntersecting;
      if (off) q2.value = $("q").value;
      box.hidden = !off;
      document.body.classList.toggle("bar-searching", off);
    }, { rootMargin: "-60px 0px 0px 0px" }).observe($("search-form"));
  }

  // Export the current results (search + filters) for a reference manager or a CV.
  function setupExport() {
    var btn = $("export"), menu = $("export-menu");
    btn.addEventListener("click", function (e) {
      e.stopPropagation();
      menu.hidden = !menu.hidden; btn.setAttribute("aria-expanded", String(!menu.hidden));
    });
    document.addEventListener("click", function (e) {
      if (!menu.hidden && !e.target.closest("#export-menu")) { menu.hidden = true; btn.setAttribute("aria-expanded", "false"); }
    });
    var name = "towbin-publications";
    var fmts = {
      bib: function (l) {
        var seen = {};  // keep citation keys unique (Towbin2020, Towbin2020b…)
        var out = l.map(function (it) {
          var k = Cite.bibKey(it), n = seen[k] = (seen[k] || 0) + 1;
          return n > 1 ? Cite.bibtex(it).replace("{" + k + ",", "{" + k + String.fromCharCode(96 + n) + ",") : Cite.bibtex(it);
        });
        return [out.join("\n\n") + "\n", name + ".bib", "application/x-bibtex"];
      },
      ris: function (l) { return [l.map(Cite.ris).join("\n"), name + ".ris", "application/x-research-info-systems"]; },
      txt: function (l) { return [l.map(function (it, i) { return (i + 1) + ". " + Cite.ama(it); }).join("\n") + "\n", name + ".txt", "text/plain"]; }
    };
    menu.addEventListener("click", function (e) {
      var b = e.target.closest("button[data-f]"); if (!b) return;
      var out = fmts[b.dataset.f](lastList);
      download(out[0], out[1], out[2] + ";charset=utf-8");
      counter.event("export/" + b.dataset.f, "Export " + lastList.length);
      toast("Exported " + num(lastList.length) + " publication" + (lastList.length === 1 ? "" : "s"));
      menu.hidden = true; btn.setAttribute("aria-expanded", "false");
    });
  }

  // ------------------------------------------------------------ events
  function bind() {
    var t;
    $("q").value = state.q; $("q2").value = state.q;
    setupBarSearch();
    setupExport();
    $("q").addEventListener("input", function () {
      clearTimeout(t);
      t = setTimeout(function () { state.q = $("q").value; $("q2").value = state.q; update(true); }, 120);
    });
    document.addEventListener("keydown", function (e) {
      if (e.key === "/" && !/INPUT|TEXTAREA|SELECT/.test((document.activeElement || {}).tagName)) { e.preventDefault(); $("q").focus(); }
      if (e.key === "Escape" && document.body.classList.contains("filters-on")) closeFilters();
    });
    $("sort").value = state.sort;
    $("sort").addEventListener("change", function () { state.sort = this.value; update(true); });
    $("from").addEventListener("change", function () {
      state.from = +this.value; if (state.to && state.to < state.from) state.to = state.from; update(true);
    });
    $("to").addEventListener("change", function () {
      state.to = +this.value; if (state.from && state.from > state.to) state.from = state.to; update(true);
    });
    // Histogram: click a bar for that year; shift-click (or a second click) extends the range.
    var anchor = null;
    $("hist").addEventListener("click", function (e) {
      var b = e.target.closest(".bar"); if (!b) return;
      var y = +b.dataset.year;
      if ((e.shiftKey || anchor) && anchor !== y && anchor != null) {
        state.from = Math.min(anchor, y); state.to = Math.max(anchor, y); anchor = null;
      } else if (state.from === y && state.to === y) {
        state.from = state.to = 0; anchor = null;
      } else {
        state.from = state.to = y; anchor = y;
      }
      update(true);
    });
    $("reset").addEventListener("click", resetAll);
    $("more").addEventListener("click", function () { shown = Math.min(shown + BATCH * 2, lastList.length); renderList(lastList, true); });
    $("filters-open").addEventListener("click", function () {
      document.body.classList.add("filters-on"); drawerInert(true); $("filters-close").focus();
    });
    $("filters-close").addEventListener("click", closeFilters);
    document.addEventListener("click", function (e) { // tap outside the drawer closes it
      if (document.body.classList.contains("filters-on") && !e.target.closest("#filters, #filters-open")) closeFilters();
    });
    window.addEventListener("hashchange", openHash);
  }
  function closeFilters() {
    document.body.classList.remove("filters-on"); drawerInert(false); $("filters-open").focus();
  }

  // ------------------------------------------------------------ start
  setupTheme();
  setupSitebar();
  renderProfiles();
  counter.page();
  readURL();
  fetch("pubs.json", { cache: "no-cache" }).then(function (r) {
    if (!r.ok) throw new Error(r.status);
    return r.json();
  }).then(function (data) {
    // A page the browser kept from before a site update (Home Screen apps keep pages for a
    // long time) loads the new one, once per update, at an address no cache has seen.
    if (data.code && CFG.code && data.code !== CFG.code) {
      var key = "pubs-updated-" + data.code, done = false;
      try { done = !!sessionStorage.getItem(key); sessionStorage.setItem(key, "1"); } catch (e) { done = true; }
      if (!done) {
        var q = new URLSearchParams(location.search); q.set("v", data.code);
        location.replace(location.pathname + "?" + q.toString() + location.hash);
        return;
      }
    }
    DATA = data;
    ITEMS = data.items || [];
    var ys = {};
    ITEMS.forEach(function (it) {
      BY_ID[it.id] = it;
      it._t = fold(it.title);
      it._hay = fold([it.title, (it.authors || []).join(" "), it.journal, it.journal_full, it.year, it.doi, it.pmid,
        (it.topics || []).join(" "), it.atype || "", (it.awards || []).map(function (a) { return a.t + " " + (a.o || ""); }).join(" "), (it.abstract || []).map(function (s) { return s.text; }).join(" ")].join(" \u0001 "));
      if (it.year) ys[it.year] = 1;
      if (it.journal) { if (!(it.journal in JFULL)) JOURNALS.push(it.journal); if (it.journal_full) JFULL[it.journal] = it.journal_full; else if (!JFULL[it.journal]) JFULL[it.journal] = ""; }
    });
    var yl = Object.keys(ys).map(Number).sort(function (a, b) { return a - b; });
    if (yl.length) for (var y = yl[0]; y <= yl[yl.length - 1]; y++) YEARS.push(y);
    fillYears();
    renderStats();
    renderFeatured();
    bind();
    update(false);
    $("results").setAttribute("aria-busy", "false");
    document.body.classList.add("ready");
    openHash();
  }).catch(function () {
    $("results").setAttribute("aria-busy", "false");
    toast("Couldn't load the publication list");
  });
})();
