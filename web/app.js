"use strict";
// Front end for refproof: runs the Python package in the browser with Pyodide.

const WORK = "/home/pyodide/work";
const LEVEL = { verified: "ok", mismatch: "warning", retracted: "error", concern: "warning",
  wrong_doi: "error", bad_doi: "error", not_found: "error", unverified: "warning", skipped: "info" };
const LABEL = { verified: "Verified", mismatch: "Mismatch", retracted: "Retracted",
  concern: "Concern", wrong_doi: "Wrong DOI", bad_doi: "DOI not found", not_found: "Not found",
  unverified: "Unverified", skipped: "Skipped" };
const ORDER = ["retracted", "not_found", "wrong_doi", "bad_doi", "concern", "mismatch",
  "unverified", "verified", "skipped"];

const $ = (s) => document.querySelector(s);
const state = { files: new Map(), refs: [], findings: [], filter: "all", report: null,
  running: false, started: 0 };

// ---- engine -------------------------------------------------------------------------------

const engine = (async () => {
  const py = await loadPyodide();
  const res = await fetch("refproof.zip", { cache: "no-cache" });
  if (!res.ok) throw new Error("refproof.zip is missing (run web/build.py)");
  py.unpackArchive(await res.arrayBuffer(), "zip", { extractDir: "/home/pyodide/pkg" });
  py.runPython("import sys; sys.path.insert(0, '/home/pyodide/pkg')");
  py.FS.mkdirTree(WORK);
  return { py, web: py.pyimport("refproof.web") };
})();

engine.then(() => {
  setStatus("Ready.");
  $("#run").disabled = false;
  if (new URLSearchParams(location.search).has("demo")) $("#demo").click();
}).catch((e) => setStatus("Could not load the checker: " + e.message, true));

function setStatus(text, isError = false) {
  const el = $("#status");
  el.textContent = text;
  el.style.color = isError ? "var(--err)" : "";
}

// ---- input --------------------------------------------------------------------------------

async function addFiles(list) {
  for (const f of list) state.files.set(f.name, new Uint8Array(await f.arrayBuffer()));
  showFiles();
}

function showFiles() {
  $("#files").textContent = [...state.files.keys()].join(" · ");
}

const drop = $("#drop");
drop.addEventListener("click", (e) => { if (e.target.tagName !== "INPUT") $("#file").click(); });
drop.addEventListener("keydown", (e) => {
  if (e.key === "Enter" || e.key === " ") { e.preventDefault(); $("#file").click(); }
});
drop.addEventListener("dragover", (e) => { e.preventDefault(); drop.classList.add("over"); });
drop.addEventListener("dragleave", () => drop.classList.remove("over"));
drop.addEventListener("drop", async (e) => {
  e.preventDefault();
  drop.classList.remove("over");
  state.files.clear();
  await addFiles(e.dataTransfer.files);
});
$("#file").addEventListener("change", async (e) => {
  state.files.clear();
  await addFiles(e.target.files);
});

$("#demo").addEventListener("click", async () => {
  const res = await fetch("demo.bib");
  state.files.clear();
  state.files.set("demo.bib", new Uint8Array(await res.arrayBuffer()));
  $("#paste").value = "";
  showFiles();
  run();
});
$("#run").addEventListener("click", () => run());

// Options are remembered in this browser only.
for (const id of ["mailto", "oakey"]) {
  const el = $("#" + id);
  try { el.value = localStorage.getItem("refproof." + id) || ""; } catch { /* storage blocked */ }
  el.addEventListener("change", () => {
    try { localStorage.setItem("refproof." + id, el.value.trim()); } catch { /* ignore */ }
  });
}

// ---- run ----------------------------------------------------------------------------------

async function run() {
  if (state.running) return;
  const pasted = $("#paste").value.trim();
  if (!state.files.size && !pasted) {
    setStatus("Add a file or paste a reference list first.", true);
    return;
  }
  let eng;
  try { eng = await engine; } catch { return; }
  state.running = true;
  $("#run").disabled = true;
  $("#demo").disabled = true;
  setStatus("Reading…");

  const { py, web } = eng;
  for (const name of py.FS.readdir(WORK)) {
    if (name !== "." && name !== "..") py.FS.unlink(`${WORK}/${name}`);
  }
  const names = [];
  for (const [name, bytes] of state.files) {
    const safe = name.replace(/[\\/]/g, "_");
    py.FS.writeFile(`${WORK}/${safe}`, bytes);
    names.push(safe);
  }
  if (pasted) {
    py.FS.writeFile(`${WORK}/pasted.txt`, pasted, { encoding: "utf8" });
    names.push("pasted.txt");
  }
  const opts = { mailto: $("#mailto").value.trim(), openalex_key: $("#oakey").value.trim() };

  state.findings = [];
  state.report = null;
  state.filter = "all";
  state.started = performance.now();
  try {
    const out = await web.run(JSON.stringify(names), JSON.stringify(opts), emit);
    state.report = JSON.parse(out);
    finish();
  } catch (e) {
    setStatus("Something went wrong: " + (e.message || e), true);
    console.error(e);
  } finally {
    state.running = false;
    $("#run").disabled = false;
    $("#demo").disabled = false;
  }
}

function emit(kind, payload) {
  const data = JSON.parse(payload);
  if (kind === "loaded") onLoaded(data);
  else if (kind === "result") onResult(data.index, data.finding);
}

function onLoaded({ header, warnings, refs }) {
  state.refs = refs;
  state.findings = new Array(refs.length).fill(null);
  $("#results").hidden = false;
  $("#res-sub").textContent = header + (warnings.length ? " — " + warnings.join("; ") : "");
  $("#res-title").textContent = refs.length ? `Checking ${refs.length} references…` : "No references found";
  $("#bar").classList.remove("done");
  const list = $("#list");
  list.replaceChildren();
  refs.forEach((ref, i) => list.append(makeItem(ref, null, i)));
  renderChips();
  progress();
  if (!refs.length) setStatus("Nothing to check. Is there a “References” heading?", true);
  if ($("#results").getBoundingClientRect().top > innerHeight * 0.6) {
    $("#results").scrollIntoView({ behavior: "smooth", block: "start" });
  }
}

function onResult(i, finding) {
  state.findings[i] = finding;
  const old = $(`#list > [data-i="${i}"]`);
  if (old) old.replaceWith(makeItem(state.refs[i], finding, i));
  renderChips();
  progress();
}

function progress() {
  const done = state.findings.filter(Boolean).length;
  const total = state.refs.length || 1;
  $("#bar span").style.width = `${(100 * done) / total}%`;
  if (state.running) setStatus(`Checking ${done} / ${state.refs.length}…`);
}

function finish() {
  const secs = ((performance.now() - state.started) / 1000).toFixed(0);
  const f = state.findings.filter(Boolean);
  const errors = f.filter((x) => LEVEL[x.status] === "error").length;
  const warnings = f.filter((x) => LEVEL[x.status] === "warning").length;
  $("#res-title").textContent = !f.length ? "No references found"
    : errors + warnings === 0 ? `All ${f.length} references check out`
    : `${plural(errors, "error")}, ${plural(warnings, "warning")} in ${f.length} references`;
  $("#bar").classList.add("done");
  setStatus(`Done in ${secs} s.`);
  // Problems first, then the rest in their original order.
  const items = [...$("#list").children];
  items.sort((a, b) => rank(a) - rank(b) || a.dataset.i - b.dataset.i);
  $("#list").replaceChildren(...items);
  if (errors + warnings) setFilter("problems");
}

const rank = (li) => ORDER.indexOf(li.dataset.status || "skipped");
const plural = (n, w) => `${n} ${w}${n === 1 ? "" : "s"}`;

// ---- rendering ----------------------------------------------------------------------------

function makeItem(ref, finding, i) {
  const li = $("#item-tpl").content.firstElementChild.cloneNode(true);
  const level = finding ? LEVEL[finding.status] : "pending";
  li.classList.add(level);
  li.dataset.i = i;
  li.dataset.status = finding ? finding.status : "";
  const pill = li.querySelector(".pill");
  pill.textContent = finding ? LABEL[finding.status] : "Checking…";
  if (finding) pill.classList.add(level);
  li.querySelector(".key").textContent = ref.key;
  li.querySelector(".where").textContent = ref.line ? `${ref.source}:${ref.line}` : "";
  li.querySelector(".raw").textContent = ref.raw;
  if (finding) {
    const notes = li.querySelector(".notes");
    for (const n of finding.notes) notes.append(linkify(n));
    const links = li.querySelector(".links");
    const m = finding.match;
    const unmatched = ["not_found", "unverified"].includes(finding.status);
    if (m && m.link) links.append(a(m.link, unmatched ? "Open closest match" : "Open matched record"));
    if (LEVEL[finding.status] !== "ok") {
      const q = ref.title || ref.raw;
      links.append(a("https://scholar.google.com/scholar?q=" + encodeURIComponent(q),
        "Search Google Scholar"));
    }
  }
  li.hidden = !visible(li);
  return li;
}

function linkify(text) {
  const li = document.createElement("li");
  let last = 0;
  for (const m of text.matchAll(/https?:\/\/\S+/g)) {
    let url = m[0];
    // Trailing punctuation belongs to the sentence, unless it closes a bracket in the URL
    // (DOIs such as 10.1016/S0140-6736(10)60175-4 contain parentheses).
    while (/[.,;:)]$/.test(url)) {
      if (url.endsWith(")") && (url.match(/\(/g) || []).length >= (url.match(/\)/g) || []).length) break;
      url = url.slice(0, -1);
    }
    li.append(document.createTextNode(text.slice(last, m.index)), a(url, url));
    last = m.index + url.length;
  }
  li.append(document.createTextNode(text.slice(last)));
  return li;
}

function a(href, text) {
  const el = document.createElement("a");
  el.href = href;
  el.textContent = text;
  el.target = "_blank";
  el.rel = "noopener";
  return el;
}

function renderChips() {
  const counts = {};
  for (const f of state.findings) if (f) counts[f.status] = (counts[f.status] || 0) + 1;
  const problems = state.findings.filter((f) => f && ["error", "warning"].includes(LEVEL[f.status])).length;
  const chips = [["all", "All", state.refs.length], ["problems", "Problems", problems]];
  for (const s of ORDER) if (counts[s]) chips.push([s, LABEL[s], counts[s]]);
  const box = $("#chips");
  box.replaceChildren(...chips.map(([id, label, n]) => {
    const b = document.createElement("button");
    b.className = "chip";
    b.setAttribute("aria-pressed", String(state.filter === id));
    b.append(label);
    const s = document.createElement("span");
    s.className = "n";
    s.textContent = n;
    b.append(s);
    if (LEVEL[id]) b.style.color = `var(--${{ error: "err", warning: "warn", ok: "ok", info: "info" }[LEVEL[id]]})`;
    b.addEventListener("click", () => setFilter(id));
    return b;
  }));
}

function visible(li) {
  const s = li.dataset.status;
  if (state.filter === "all") return true;
  if (state.filter === "problems") return !s || ["error", "warning"].includes(LEVEL[s]);
  return s === state.filter;
}

function setFilter(id) {
  state.filter = id;
  for (const li of $("#list").children) li.hidden = !visible(li);
  renderChips();
}

// ---- export -------------------------------------------------------------------------------

$("#copy").addEventListener("click", async () => {
  if (!state.report) return;
  try {
    await navigator.clipboard.writeText(state.report.markdown);
    setStatus("Markdown report copied.");
  } catch {
    setStatus("Copy failed; use Download JSON instead.", true);
  }
});
$("#download").addEventListener("click", () => {
  if (!state.report) return;
  const url = URL.createObjectURL(new Blob([state.report.json], { type: "application/json" }));
  const el = a(url, "");
  el.download = "refproof-report.json";
  el.target = "";
  document.body.append(el);
  el.click();
  el.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
});
