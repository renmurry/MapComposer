// The arithmetic behind the editor on the sheet. Run by test_web.py when Node is installed: node tests/test_editor.js
const assert = require("node:assert");
const { Geo, Edits } = require("../webapp/static/layout.js");
const near = (a, b) => assert.ok(Math.abs(a - b) < 1e-9, `${a} is not ${b}`);
const b = { x: 0.1, y: 0.2, w: 0.3, h: 0.1 };

let m = Geo.move(b, 5, -5);                                   // a part can never leave the page
near(m.x, 0.7); near(m.y, 0);
let r = Geo.resize(b, "se", 0.1, 0.05);
near(r.x, 0.1); near(r.w, 0.4); near(r.h, 0.15);
r = Geo.resize(b, "nw", -0.5, 0.9);                            // the far corner stays put, the part keeps a least size
near(r.x, 0); near(r.x + r.w, 0.4); near(r.y + r.h, 0.3); near(r.h, Geo.MIN_H);
const s = Geo.snap({ x: 0.352, y: 0.7, w: 0.3, h: 0.1 }, []);   // close to the middle of the page: goes to the middle
near(s.x, 0.35); assert.equal(s.lines.length, 1);
near(Geo.snap({ x: 0.2, y: 0.204, w: 0.1, h: 0.3 }, [b]).y, 0.2); // lines up with the top of another part

const st = { words: {}, looks: {} };
Edits.set(st, "poster|landscape", "title", { text: "Kohima", x: 0.1, y: 0.1, w: 0.5, h: 0.1 });
assert.deepEqual(Edits.merged(st.words, st.looks["poster|landscape"]).title, { x: 0.1, y: 0.1, w: 0.5, h: 0.1, text: "Kohima" });
assert.deepEqual(Edits.merged(st.words, st.looks["atlas_plate|landscape"]), { title: { text: "Kohima" } });   // words travel, places do not
Edits.set(st, "poster|landscape", "title", { text: undefined });
assert.equal(st.words.title, undefined);
console.log("editor arithmetic ok");
