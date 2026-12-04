/* Publications page: search, facets, year histogram, expand-in-place details,
   cite menu, light/dark theme. Plain JS, no framework. All text from
   pubs.json is rendered with textContent (never innerHTML). */
(function () {
  "use strict";

  var $ = function (id) { return document.getElementById(id); };
  var BATCH = 60;
  var KIND = { peer: "Peer-reviewed", other: "Other publications" };
  var ROLE = { first: "First author", senior: "Senior author", co: "Co-author" };
  var PDF = { pdf: "PDF available", journal: "Journal link only" };
  var TRAINEE = { trainee: "With a trainee" };

  var DATA = null, ITEMS = [], BY_ID = {}, YEARS = [];
  var FACETS = ["kind", "role", "topic", "pdf", "trainee"];
  var state = { q: "", kind: [], role: [], topic: [], pdf: [], trainee: [], fresh: false, from: 0, to: 0, sort: "new" };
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
  // Color per topic (t0–t7): from scripts/topics.json, else from the name.
  function tcls(name) {
    var c = DATA && DATA.topic_colors && DATA.topic_colors[name];
    if (typeof c === "number") return "t" + c;
    var h = 0; for (var i = 0; i < name.length; i++) h = (h * 31 + name.charCodeAt(i)) >>> 0;
    return "t" + (h % 8);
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
    state.from = parseInt(p.get("from"), 10) || 0;
    state.to = parseInt(p.get("to"), 10) || 0;
    state.sort = p.get("sort") || "new";
  }
  function writeURL() {
    var p = new URLSearchParams();
    if (state.q) p.set("q", state.q);
    FACETS.forEach(function (k) { if (state[k].length) p.set(k, state[k].join(",")); });
    if (state.fresh) p.set("new", "1");
    if (state.from && state.from !== YEARS[0]) p.set("from", state.from);
    if (state.to && state.to !== YEARS[YEARS.length - 1]) p.set("to", state.to);
    if (state.sort !== "new") p.set("sort", state.sort);
    var s = p.toString();
    history.replaceState(null, "", location.pathname + (s ? "?" + s : "") + location.hash);
  }

  // ------------------------------------------------------------ filtering
  function matches(it, skip) {
    if (skip !== "kind" && state.kind.length && state.kind.indexOf(it.kind) < 0) return false;
    if (skip !== "role" && state.role.length && state.role.indexOf(it.role) < 0) return false;
    if (skip !== "pdf" && state.pdf.length && state.pdf.indexOf(it.pdf ? "pdf" : "journal") < 0) return false;
    if (skip !== "trainee" && state.trainee.length && !it.trainee) return false;
    if (state.fresh && !it.new) return false;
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
  function renderStats() {
    var s = DATA.stats, dl = $("stats"); dl.textContent = "";
    var rows = [["Publications", num(s.total)], ["Peer-reviewed", num(s.peer)], ["First / senior", num(s.first) + " / " + num(s.senior)]];
    if (s.citations != null) rows.push(["Citations", num(s.citations)], ["h-index", num(s.h_index)]);
    if (s.trainee) rows.push(["With trainees", num(s.trainee)]);
    rows.forEach(function (r) {
      var d = el("div", "stat");
      d.appendChild(el("dt", null, r[0]));
      d.appendChild(el("dd", null, r[1]));
      if (r[0] === "Citations") { var sp = spark(s.cites_by_year); if (sp) d.appendChild(sp); }
      dl.appendChild(d);
    });
    if (DATA.generated) $("updated").textContent = "Updated " + DATA.generated.replace("T", " ").replace("Z", " UTC") + (DATA.demo ? " · demo data" : "");
  }

  // Citations received per year (OpenAlex), as a small bar chart.
  function spark(by) {
    var ys = Object.keys(by || {}).sort();
    if (ys.length < 3) return null;
    var max = 1; ys.forEach(function (y) { max = Math.max(max, by[y]); });
    var NS = "http://www.w3.org/2000/svg", w = ys.length * 6, svg = document.createElementNS(NS, "svg");
    svg.setAttribute("viewBox", "0 0 " + w + " 24"); svg.setAttribute("class", "spark");
    svg.setAttribute("preserveAspectRatio", "none");
    svg.setAttribute("role", "img");
    svg.setAttribute("aria-label", "Citations per year, " + ys[0] + " to " + ys[ys.length - 1] + ": " + ys.map(function (y) { return by[y]; }).join(", "));
    ys.forEach(function (y, i) {
      var h = Math.max(1, Math.round(by[y] / max * 22)), r = document.createElementNS(NS, "rect");
      r.setAttribute("x", i * 6); r.setAttribute("y", 24 - h); r.setAttribute("width", 4.4); r.setAttribute("height", h); r.setAttribute("rx", 1);
      var t = document.createElementNS(NS, "title"); t.textContent = y + ": " + num(by[y]) + " citations";
      r.appendChild(t); svg.appendChild(r);
    });
    var wrap = el("div", "sparkwrap"); wrap.appendChild(svg);
    var cap = el("span", "sparkcap", ys[0] + "–" + String(ys[ys.length - 1]).slice(2));
    wrap.appendChild(cap);
    return wrap;
  }

  // Profile icons: ORCID, Google Scholar, Scopus and PubMed marks from
  // Academicons 1.9.5 by James Walsh (SIL OFL 1.1, site/ICONS-LICENSE.txt).
  var ICONS = {"orcid":["0 0 512 512","m 336.6206,194.53756 c -7.12991,-3.32734 -13.8671,-5.55949 -20.25334,-6.61343 -6.36534,-1.09517 -16.57451,-1.61223 -30.71059,-1.61223 h -36.70409 v 152.74712 h 37.63425 c 14.6735,0 26.08126,-1.01267 34.22385,-3.01709 8.14259,-2.00442 14.92159,-4.52592 20.35674,-7.62608 5.43519,-3.07925 10.416,-6.8615 14.94192,-11.38742 14.4876,-14.71475 21.74129,-33.27334 21.74129,-55.7176 0,-22.05151 -7.44016,-40.05177 -22.34085,-53.98159 -5.49732,-5.16674 -11.82143,-9.44459 -18.88918,-12.79281 z M 255.99999,8.0000031 C 119.02153,8.0000031 8.0000034,119.04185 8.0000034,255.99998 8.0000034,392.95812 119.02153,504 255.99999,504 392.97849,504 504,392.95812 504,255.99998 504,119.04185 392.97849,8.0000031 255.99999,8.0000031 Z M 173.66372,365.51268 H 144.27546 V 160.1481 h 29.38826 z M 158.94954,138.69619 c -11.13935,0 -20.21208,-9.01056 -20.21208,-20.21208 0,-11.11841 9.05183,-20.191181 20.21208,-20.191181 11.18058,0 20.23244,9.051831 20.23244,20.191181 -0.0219,11.22184 -9.05186,20.21208 -20.23244,20.21208 z m 241.3866,163.59715 c -5.29051,12.54475 -12.83407,23.58066 -22.65053,33.08742 -9.98203,9.83734 -21.59659,17.19443 -34.84378,22.19616 -7.74983,3.01709 -14.83852,5.06335 -21.30725,6.11726 -6.4891,1.01267 -18.82759,1.50883 -37.07593,1.50883 H 219.5033 V 160.1481 h 69.23318 c 27.96195,0 50.03378,4.1541 66.31951,12.54476 16.26485,8.36977 29.18144,20.72859 38.79164,36.97254 9.61013,16.26483 14.4254,34.01757 14.4254,53.19607 0.0227,13.76426 -2.66619,26.90802 -7.93576,39.43187 z"],"scholar":["0 0 384 512","M 343.75868,106.66243 V 79.430205 L 363.52365,63.999997 H 149.63354 L 20.476345,176.2736 h 85.656075 c -0.15534,2.12494 -0.21914,4.04644 -0.21914,6.22563 0,20.84472 7.2192,38.08662 21.67203,51.86089 14.45284,13.79702 32.25124,20.64784 53.32651,20.64784 4.92319,0 9.75059,-0.36794 14.43842,-1.02419 -2.90722,6.50082 -4.37457,12.52302 -4.37457,18.14228 0,9.87526 4.49924,20.4304 13.46715,31.6418 -39.23377,2.6705 -68.06112,9.73264 -86.43702,21.16322 -10.53108,6.49907 -19.000207,14.70396 -25.390349,24.5311 -6.390569,9.89933 -9.577754,20.51525 -9.577754,31.9616 0,9.64822 2.062375,18.33611 6.21907,26.06233 4.156694,7.7263 9.577757,14.07047 16.312223,18.98408 6.71825,4.96781 14.46899,9.10088 23.219,12.46874 8.73429,3.34378 17.40643,5.71858 26.06106,7.06258 8.62707,1.34222 17.20471,1.9985 25.70579,1.9985 13.46887,0 26.95353,-1.73428 40.54711,-5.18707 13.56165,-3.48461 26.28022,-8.64143 38.17105,-15.4927 11.85935,-6.80488 21.51545,-16.0865 28.9219,-27.7183 7.39024,-11.67998 11.09457,-24.80499 11.09457,-39.33613 0,-11.01584 -2.24964,-21.03852 -6.7502,-30.14073 -4.46864,-9.07202 -9.93785,-16.54102 -16.45271,-22.34403 -6.5008,-5.81263 -12.99987,-11.15539 -19.51512,-15.9679 -6.50083,-4.84488 -12.00021,-9.75058 -16.46884,-14.8129 -4.4848,-5.04657 -6.73444,-10.05419 -6.73444,-14.98395 0,-4.92145 1.73422,-9.67183 5.21588,-14.26559 3.45451,-4.6095 7.67376,-9.04795 12.60967,-13.30571 4.93756,-4.24944 9.87523,-8.96788 14.79665,-14.13302 4.92147,-5.14719 9.14072,-11.82739 12.60971,-20.00822 3.48467,-8.17907 5.20318,-17.44489 5.20318,-27.75679 0,-13.4527 -2.54714,-24.46065 -7.54735,-33.31348 -0.59369,-1.02243 -1.21757,-1.80338 -1.87511,-3.02225 l 56.90745,-46.672136 v 17.118526 c -7.39373,0.92969 -6.62422,5.34582 -6.62422,10.6352 v 128.66719 c 0,5.95832 4.8751,10.83382 10.83386,10.83382 h 3.98869 c 5.95835,0 10.83386,-4.87506 10.83386,-10.83382 V 117.29282 c 0,-5.27669 0.77741,-9.68801 -6.56167,-10.63039 z M 236.39865,329.14114 c 1.14099,0.7503 3.7039,2.78075 7.7184,6.03838 4.0495,3.24319 6.797,5.69582 8.26567,7.41432 1.43851,1.66381 3.5792,4.16501 6.37617,7.54734 2.81268,3.3744 4.7184,6.30394 5.71853,8.73425 1.00016,2.4767 2.01603,5.46089 3.04636,8.94556 0.98567,3.44488 1.48486,6.97595 1.48486,10.56169 0,17.04813 -6.56338,29.68007 -19.65604,37.85915 -13.125,8.18083 -28.76651,12.27368 -46.93767,12.27368 -9.18709,0 -18.2031,-1.09289 -27.06247,-3.1951 -8.84322,-2.11665 -17.31192,-5.3362 -25.39035,-9.60185 -8.07846,-4.25771 -14.57754,-10.20337 -19.50072,-17.79659 -4.93764,-7.64012 -7.40645,-16.41464 -7.40645,-26.24962 0,-10.32022 2.79692,-19.28987 8.42233,-26.90588 5.59343,-7.62564 12.93774,-13.3919 22.03208,-17.3154 9.0624,-3.94582 18.24946,-6.74232 27.56166,-8.39827 9.31221,-1.7023 18.79679,-2.555 28.43842,-2.555 4.46862,0 7.93582,0.25115 10.40465,0.69607 0.45456,0.21918 3.03188,2.07025 7.73456,5.56326 4.70401,3.46237 7.62565,5.59519 8.75047,6.38401 z m -3.35823,-100.5779 c -7.40648,8.85938 -17.73454,13.2882 -30.95363,13.2882 -11.85933,0 -22.29766,-4.76482 -31.26554,-14.31195 -8.99984,-9.52309 -15.42235,-20.32803 -19.34408,-32.43061 -3.93752,-12.10871 -5.90585,-23.98423 -5.90585,-35.648 0,-13.6942 3.59542,-25.35184 10.7809,-34.97598 7.18727,-9.64952 17.49915,-14.48477 30.93786,-14.48477 11.87507,0 22.37423,5.03825 31.43704,15.15677 9.09434,10.08482 15.60961,21.41303 19.5169,33.96799 3.92176,12.5392 5.87345,24.52979 5.87345,35.98399 0,13.44658 -3.70256,24.60984 -11.07663,33.45436 z"],"scopus":["0 0 512 512","M 64,64 V 448 H 448 V 64 Z m 116.81542,99.92578 c 22.22181,0 32.04017,2.58584 45.73537,8.27051 l -1.292,20.41113 c -14.72837,-8.7855 -26.35575,-11.36718 -43.15137,-11.36718 -19.37945,0 -29.2002,14.72659 -29.2002,28.16308 0,18.08753 17.31277,24.80703 33.59181,34.62597 20.92965,12.40292 42.63573,23.51411 42.63573,48.06153 0,32.2992 -27.64955,48.57714 -54.00585,48.57714 -18.86288,0 -32.5565,-2.84253 -45.99316,-9.04393 l 3.10254,-20.41407 c 13.17814,8.01015 24.54717,11.88867 41.85937,11.88867 17.57072,0 32.29688,-11.88662 32.29688,-28.42383 0,-17.05391 -16.53489,-23.51559 -32.29688,-33.07617 -21.18819,-12.91968 -44.44336,-24.28934 -44.44336,-50.64551 0,-26.35612 19.37863,-47.02734 51.16112,-47.02734 z m 161.70412,0 c 26.09777,0 37.72572,3.10211 51.9375,9.82031 l -1.54982,19.37988 c -15.50393,-8.52716 -31.78349,-11.88573 -52.97168,-11.88573 -33.59128,0 -62.27343,26.61294 -62.27343,69.76464 0,40.82619 29.19944,71.5752 65.8916,71.5752 16.79562,0 33.59152,-3.35879 49.35351,-11.88575 l 1.54981,19.6377 c -13.95327,6.97658 -31.52275,9.82031 -52.71094,9.82031 -42.11835,0 -87.33692,-31.00949 -87.33692,-87.59766 0,-49.6116 37.98197,-88.6289 88.11037,-88.6289 z"],"pubmed":["0 0 384 512","M 120.19265,177.73779 C 123.18778,77.35076 64.277527,63.999998 64.277527,63.999998 v 31.26245 C 40.834519,83.611374 18.32863,81.929634 18.32863,81.929634 V 337.10903 c 0,0 98.10414,-11.41744 98.10414,84.40952 0,0 36.58424,-153.37442 248.86103,26.48145 0,-61.59342 0.37757,-216.93925 0.37757,-268.28471 C 169.9561,37.131382 120.1931,177.73779 120.1931,177.73779 Z m 187.20631,173.82056 -12.37599,-97.65441 h -0.448 l -40.72819,97.65441 h -17.55994 l -38.9362,-97.65441 h -0.448 l -14.17589,97.65441 h -43.87514 l 28.8015,-169.61925 h 43.42716 l 34.43518,90.6496 36.46566,-90.6496 h 43.87513 l 25.6817,169.61925 h -44.13938 z"],"feed":["0 0 24 24","M4 3.5A16.5 16.5 0 0 1 20.5 20h-3.2A13.3 13.3 0 0 0 4 6.7Zm0 6.2A10.3 10.3 0 0 1 14.3 20h-3.2A7.1 7.1 0 0 0 4 12.9ZM6.4 15.3a2.35 2.35 0 1 1 0 4.7 2.35 2.35 0 0 1 0-4.7Z"]};
  var ICON_FOR = { "orcid": "orcid", "google scholar": "scholar", "scholar": "scholar", "scopus": "scopus", "pubmed": "pubmed" };
  function icon(key) {
    var NS = "http://www.w3.org/2000/svg", svg = document.createElementNS(NS, "svg"), p = document.createElementNS(NS, "path");
    svg.setAttribute("viewBox", ICONS[key][0]); svg.setAttribute("aria-hidden", "true"); svg.setAttribute("focusable", "false");
    p.setAttribute("d", ICONS[key][1]); svg.appendChild(p);
    return svg;
  }

  // Profile links (config.json "profiles") and the feed, under the tagline.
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
      var a = el("a", "pill", key ? null : p.name + " ↗"); a.href = p.url; a.target = "_blank"; a.rel = "noopener me";
      add(a, key, p.name);
    });
    var f = el("a"); f.href = "feed.xml";
    add(f, "feed", "Feed of new publications (Atom/RSS)");
  }

  // Selected papers (sheet column "Featured" = Y), else the most cited.
  function renderFeatured() {
    var box = $("featured"); if (!box) return;
    var list = ITEMS.filter(function (it) { return it.featured; }), title = "Selected publications";
    if (!list.length) {
      list = ITEMS.filter(function (it) { return it.cites; }).sort(function (a, b) { return b.cites - a.cites; });
      title = "Most cited";
    }
    list = list.slice(0, 6);
    if (!list.length) return;
    box.textContent = "";
    box.appendChild(el("h2", "fhead", title));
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

  function renderQuick() {
    var box = $("quick"); if (!box) return;
    box.textContent = "";
    var chips = [["Most cited", state.sort === "cites", function () { state.sort = state.sort === "cites" ? "new" : "cites"; $("sort").value = state.sort; }]];
    if (ITEMS.some(function (it) { return it.new; })) chips.push(["New", state.fresh, function () { state.fresh = !state.fresh; }]);
    if (ITEMS.some(function (it) { return it.pdf; })) chips.push(["Full text", state.pdf.length === 1 && state.pdf[0] === "pdf",
      function () { state.pdf = state.pdf.length === 1 && state.pdf[0] === "pdf" ? [] : ["pdf"]; }]);
    if (ITEMS.some(function (it) { return it.trainee; })) chips.push(["With trainees", state.trainee.length > 0,
      function () { state.trainee = state.trainee.length ? [] : ["trainee"]; }]);
    chips.forEach(function (c) {
      var b = el("button", "qchip", c[0]); b.type = "button"; b.setAttribute("aria-pressed", String(c[1]));
      b.addEventListener("click", function () { c[2](); update(true); });
      box.appendChild(b);
    });
  }

  function renderHist(list) {
    var h = $("hist"); h.textContent = "";
    if (!YEARS.length) return;
    var counts = {}, max = 1;
    ITEMS.forEach(function (it) { if (it.year && matches(it, "year")) counts[it.year] = (counts[it.year] || 0) + 1; });
    for (var y = YEARS[0]; y <= YEARS[YEARS.length - 1]; y++) max = Math.max(max, counts[y] || 0);
    var from = state.from || YEARS[0], to = state.to || YEARS[YEARS.length - 1];
    for (y = YEARS[0]; y <= YEARS[YEARS.length - 1]; y++) {
      var c = counts[y] || 0, b = el("button", "bar" + (y >= from && y <= to ? " in" : ""));
      b.type = "button";
      b.style.setProperty("--h", Math.max(c ? 6 : 2, Math.round((c / max) * 100)) + "%");
      b.title = y + ": " + c;
      b.setAttribute("aria-label", y + ", " + c + " publications");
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

  function facet(boxId, key, labels, values) {
    var box = $(boxId); box.textContent = "";
    var counts = {};
    ITEMS.forEach(function (it) {
      if (!matches(it, key)) return;
      var v = key === "topic" ? (it.topics || []) : [key === "pdf" ? (it.pdf ? "pdf" : "journal") : key === "trainee" ? (it.trainee ? "trainee" : "") : it[key]];
      v.forEach(function (x) { counts[x] = (counts[x] || 0) + 1; });
    });
    values.forEach(function (v) {
      var lab = el("label", "check"), cb = el("input");
      cb.type = "checkbox"; cb.value = v; cb.checked = state[key].indexOf(v) >= 0;
      cb.addEventListener("change", function () {
        var arr = state[key], i = arr.indexOf(v);
        if (cb.checked && i < 0) arr.push(v); else if (!cb.checked && i >= 0) arr.splice(i, 1);
        update(true);
      });
      lab.appendChild(cb);
      if (key === "topic") lab.appendChild(el("span", "dot " + tcls(v).replace("t", "f")));
      lab.appendChild(el("span", "lbl", labels ? labels[v] : v));
      lab.appendChild(el("span", "n", num(counts[v] || 0)));
      if (!counts[v] && !cb.checked) lab.classList.add("zero");
      box.appendChild(lab);
    });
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
    if (it.new) b.appendChild(el("span", "tag new", "New"));
    (it.topics || []).slice(0, 2).forEach(function (t) { b.appendChild(el("span", "mini " + tcls(t), t)); });
    if (it.trainee) { var tr = el("span", "tag trainee", "Trainee"); tr.title = "Written with a trainee I mentored"; b.appendChild(tr); }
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
    head.appendChild(authorLine(it, false, toks));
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

    if ((it.authors || []).length > 8) d.appendChild(authorLine(it, true, toks));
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
    return state.kind.length + state.role.length + state.topic.length + state.pdf.length + state.trainee.length + (state.fresh ? 1 : 0) +
      ((state.from && state.from !== YEARS[0]) || (state.to && state.to !== YEARS[YEARS.length - 1]) ? 1 : 0);
  }

  function update(push) {
    state._toks = tokens(state.q);
    var list = sorted(ITEMS.filter(function (it) { return matches(it); }));
    var n = list.length, total = ITEMS.length;
    $("count").textContent = (n === total ? num(n) : num(n) + " of " + num(total)) + " publication" + (total === 1 ? "" : "s");
    facet("f-kind", "kind", KIND, ["peer", "other"]);
    facet("f-role", "role", ROLE, ["first", "senior", "co"]);
    facet("f-pdf", "pdf", PDF, ["pdf", "journal"]);
    facet("f-topic", "topic", null, DATA.topics || []);
    if (ITEMS.some(function (it) { return it.trainee; })) { facet("f-trainee", "trainee", TRAINEE, ["trainee"]); $("g-trainee").hidden = false; }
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

  function resetAll() {
    state.q = ""; $("q").value = ""; $("q2").value = "";
    state.kind = []; state.role = []; state.topic = []; state.pdf = []; state.trainee = []; state.fresh = false;
    state.from = 0; state.to = 0;
    update(true);
  }

  function openHash() {
    var id = decodeURIComponent(location.hash.slice(1));
    if (!id || !BY_ID[id]) return;
    var idx = lastList.indexOf(BY_ID[id]);
    if (idx < 0) { // filtered out: clear filters so the linked paper shows
      state.q = ""; $("q").value = ""; $("q2").value = ""; state.kind = []; state.role = []; state.topic = []; state.pdf = []; state.trainee = []; state.fresh = false; state.from = state.to = 0;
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
      document.body.classList.add("filters-on"); $("filters").setAttribute("aria-modal", "true"); $("filters-close").focus();
    });
    $("filters-close").addEventListener("click", closeFilters);
    document.addEventListener("click", function (e) { // tap outside the drawer closes it
      if (document.body.classList.contains("filters-on") && !e.target.closest("#filters, #filters-open")) closeFilters();
    });
    if (matchMedia("(max-width: 880px)").matches) $("q").placeholder = "Search publications…";
    window.addEventListener("hashchange", openHash);
  }
  function closeFilters() {
    document.body.classList.remove("filters-on"); $("filters").removeAttribute("aria-modal"); $("filters-open").focus();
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
    DATA = data;
    ITEMS = data.items || [];
    var ys = {};
    ITEMS.forEach(function (it) {
      BY_ID[it.id] = it;
      it._t = fold(it.title);
      it._hay = fold([it.title, (it.authors || []).join(" "), it.journal, it.journal_full, it.year, it.doi, it.pmid,
        (it.topics || []).join(" "), (it.abstract || []).map(function (s) { return s.text; }).join(" ")].join(" \u0001 "));
      if (it.year) ys[it.year] = 1;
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
