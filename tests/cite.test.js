// Run by tests/test_build.py (node). Checks site/cite.js formats.
const assert = require("assert");
const Cite = require("../site/cite.js");

const p = {
  title: "MR elastography of the liver in children", authors: ["Example A", "Towbin AJ", "Test Study Group"],
  journal: "Pediatr Radiol", journal_full: "Pediatric radiology", year: 2015, volume: "45", issue: "3",
  pages: "371-380", doi: "10.1000/test.111", pmid: "111",
  abstract: [{ label: "Background", text: "Text." }],
};
assert.strictEqual(Cite.ama(p),
  "Example A, Towbin AJ, Test Study Group. MR elastography of the liver in children. Pediatr Radiol. 2015;45(3):371-380. doi:10.1000/test.111");
assert.strictEqual(Cite.apa(p),
  "Example, A., Towbin, A. J., & Test Study Group (2015). MR elastography of the liver in children. Pediatric radiology, 45(3), 371-380. https://doi.org/10.1000/test.111");
const bib = Cite.bibtex(p);
assert.ok(bib.startsWith("@article{example2015elastography,"), bib);
assert.ok(bib.includes("author = {Example, A. and Towbin, A. J. and {Test Study Group}}"), bib);
assert.ok(bib.includes("pages = {371--380}"), bib);
const ris = Cite.ris(p);
assert.ok(ris.startsWith("TY  - JOUR\r\nAU  - Example, A\r\n"), ris);
assert.ok(ris.includes("SP  - 371\r\nEP  - 380\r\n") && ris.endsWith("ER  - \r\n"), ris);

// > 6 authors: AMA lists 3 + et al; the "…" placeholder is never cited.
const many = Object.assign({}, p, { authors: ["A A", "B B", "C C", "D D", "E E", "F F", "G G"] });
assert.ok(Cite.ama(many).startsWith("A A, B B, C C, et al. "));
const sheetOnly = { title: "Short", authors: ["X Y", "…", "Towbin AJ"], journal: "Appl Radiol", year: 2014, citation: "2014; September. [Epub]" };
assert.strictEqual(Cite.ama(sheetOnly), "X Y, Towbin AJ. Short. Appl Radiol. 2014; September. [Epub].");
console.log("cite.js ok");
