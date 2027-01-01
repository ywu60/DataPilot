// Checks the web page in a real browser, with mouse clicks and key presses.
//   node scripts/check_web.mjs OUTPUT_FOLDER          the page itself, with fixed rules in place of the model (no GPU)
//   node scripts/check_web.mjs OUTPUT_FOLDER local    one conversation with the local model, which must be running
// Needs Node 22 or later and an installed Chrome (set CHROME if it is somewhere else).
// It starts its own servers and a temporary browser profile, and blocks other addresses.
import { spawn } from "node:child_process";
import { mkdtempSync, mkdirSync, readFileSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const [output, kind = "rules"] = process.argv.slice(2);
if (!output || !["rules", "local"].includes(kind)) throw new Error("usage: node scripts/check_web.mjs OUTPUT_FOLDER [local]");
const chrome = process.env.CHROME ?? "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const python = process.env.PYTHON ?? "python3";
const temporary = mkdtempSync(join(tmpdir(), "datapilot-web-"));
const downloads = join(temporary, "downloads");
mkdirSync(downloads);
mkdirSync(output, { recursive: true });
const children = [];
const pause = (ms) => new Promise((done) => setTimeout(done, ms));

function start(command, args, pattern, stream) {
  const child = spawn(command, args, { env: { ...process.env, PYTHONPATH: "src", PYTHONDONTWRITEBYTECODE: "1", DATAPILOT_HOME: join(temporary, "home") } });
  children.push(child);
  return new Promise((found, failed) => {
    let text = "";
    const timer = setTimeout(() => failed(new Error(`${command} did not start: ${text}`)), 20000);
    child.on("error", failed);
    child.on("exit", (code) => failed(new Error(`${command} exited with ${code}: ${text}`)));
    child[stream].on("data", (data) => {
      text += data;
      const match = text.match(pattern);
      if (match) { clearTimeout(timer); found(match[1]); }
    });
  });
}

let socket, nextId = 1, sessionId, results = [], network = [], problems = [];
const waiting = new Map();

function send(method, params = {}, session = sessionId) {
  const id = nextId++;
  socket.send(JSON.stringify({ id, method, params, sessionId: session }));
  return new Promise((resolve, reject) => waiting.set(id, { resolve, reject, method }));
}
async function js(expression) {
  const reply = await send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
  if (reply.exceptionDetails) throw new Error(`${expression}: ${JSON.stringify(reply.exceptionDetails)}`);
  return reply.result.value;
}
async function until(expression, what = expression) {
  const tries = kind === "local" ? 2600 : 100; // a local answer may take two minutes
  for (let i = 0; i < tries; i++) { if (await js(expression)) return; await pause(50); }
  throw new Error(`timed out waiting for: ${what}`);
}
function check(name, passed, detail = "") {
  results.push({ name, passed: Boolean(passed), detail });
  console.log(`${passed ? "ok  " : "FAIL"} ${name}${passed || !detail ? "" : `: ${detail}`}`);
  if (!passed && kind === "local") throw new Error("a check failed, so no further question is asked");
}
const visible = (id) => js(`!document.getElementById("${id}").hidden`);
const text = (id) => js(`document.getElementById("${id}").innerText`);
const analyses = () => network.filter((r) => r.url.endsWith("/analyze")).length;
const idle = () => until(`document.getElementById("form").getAttribute("aria-busy") === "false"`, "the reply");

async function click(selector, times = 1) {
  const spot = await js(`(() => { const e = document.querySelector(${JSON.stringify(selector)});
    e.scrollIntoView({ block: "center", behavior: "instant" }); const b = e.getBoundingClientRect();
    return { x: b.x + Math.min(b.width, 40) / 2, y: b.y + b.height / 2 }; })()`);
  for (let i = 1; i <= times; i++) {
    for (const type of ["mousePressed", "mouseReleased"]) {
      await send("Input.dispatchMouseEvent", { type, ...spot, button: "left", clickCount: i });
    }
  }
}
async function key(name, code, extra = {}) {
  const base = { key: name, code: name, windowsVirtualKeyCode: code, ...extra };
  await send("Input.dispatchKeyEvent", { type: "keyDown", ...base, ...(name === "Enter" ? { text: "\r" } : {}) });
  await send("Input.dispatchKeyEvent", { type: "keyUp", ...base });
}
async function type(value) {
  await js(`document.getElementById("question").focus(); document.getElementById("question").select()`);
  await send("Input.insertText", { text: value });
}
async function ask(value) { await type(value); await key("Enter", 13); await idle(); }
async function choose(id, value) {
  await js(`(() => { const s = document.getElementById("${id}"); s.value = "${value}";
    s.dispatchEvent(new Event("change", { bubbles: true })); })()`);
}
async function size(width, height, mobile) {
  await send("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 2, mobile });
}
async function picture(name) {
  await js("window.scrollTo({ top: 0, behavior: 'instant' })");
  const { data } = await send("Page.captureScreenshot", { format: "png", captureBeyondViewport: true,
    clip: { ...(await send("Page.getLayoutMetrics")).cssContentSize, scale: 1 } });
  writeFileSync(join(output, name), Buffer.from(data, "base64"));
}
async function open(url) {
  await send("Page.navigate", { url });
  await until(`location.href === ${JSON.stringify(url)} && document.readyState === "complete"
    && document.getElementById("dates")?.textContent !== ""`, "the page");
}
async function download(id, ending) {
  const before = new Set(readdirSync(downloads));
  await click(`#${id}`);
  for (let i = 0; i < 100; i++) {
    const file = readdirSync(downloads).find((f) => !before.has(f) && f.endsWith(ending));
    if (file) return { file, data: readFileSync(join(downloads, file), "utf8") };
    await pause(50);
  }
  throw new Error(`no ${ending} download`);
}

// The page, the downloads and the trace must all show the same run.
async function sameRun(name, expected) {
  const answer = await text("answer"), shown = answer.match(/run ([0-9a-f]{12})/)[1];
  const report = await download("report", ".html"), trace = await download("trace", ".json");
  const saved = JSON.parse(trace.data);
  const claims = await js(`[...document.querySelectorAll("#answer > ul:first-of-type > li")].map((e) => e.firstChild.textContent.trim())`);
  const sql = await js(`[...document.querySelectorAll("#answer pre")].map((e) => e.textContent)`);
  check(`${name}: the expected answer, planned by the local model`, saved.outcome === "answered" && saved.usage.model_calls >= 1
    && saved.planner.startsWith("local:qwen3:4b@") && expected.every((v) => answer.includes(v)), answer.slice(0, 600));
  check(`${name}: page, SQL, report and trace agree`, saved.run_id === shown && report.data.includes(`run ${shown}`)
    && JSON.stringify(claims) === JSON.stringify(saved.claims.map((c) => c.text))
    && saved.queries.every((q) => sql.some((part) => part.includes(q.sql.trim())))
    && expected.every((v) => report.data.includes(v)), JSON.stringify({ claims, sql }).slice(0, 600));
  writeFileSync(join(output, `${name}.html`), report.data);
  writeFileSync(join(output, `${name}.json`), trace.data);
}

// Before anything is asked, the page must say who reads the question, and that the style is separate.
async function startChecks(name, reader) {
  const before = analyses();
  const shown = await text("reader");
  check(`${name}: the page says before the first question who reads it`, shown.includes(reader) && (await js(
    `document.getElementById("reader").compareDocumentPosition(document.getElementById("question")) & 4`)), shown);
  check(`${name}: the analysis style is named and explained separately`, (await js(`document.getElementById("mode").labels[0].innerText`))
    === "Analysis style" && (await text("style-help")).includes("does not change"));
  await picture(`desktop-${name}-start.png`);
  await size(375, 812, true);
  check(`${name}: a narrow screen does not scroll sideways at the start`, await js("document.documentElement.scrollWidth <= window.innerWidth"));
  await picture(`phone-${name}-start.png`);
  await size(1280, 900, false);
  await type("Show gross sales");
  await choose("mode", "direct");
  await choose("mode", "agent");
  check(`${name}: typing and changing the style ask nothing, and the reader stays the same`,
    analyses() === before && (await text("reader")) === shown);
  await type("");
  await js(`document.getElementById("question").value = ""; document.getElementById("question").dispatchEvent(new Event("input"))`);
}

// A clarifying question must show a place to reply, no figures, and nothing from an earlier answer.
async function waits(name, words, focus = null) {
  focus ??= await js("document.activeElement.id");
  const answer = await text("answer");
  check(`${name}: one question is asked, with a reply box and no figures`, answer.includes("Needs clarification")
    && answer.includes(words) && !answer.includes("$") && (await visible("talk")) && (await text("status")) === "Waiting for your reply."
    && focus === "reply" && (await js(`document.querySelectorAll("#answer table, #answer svg").length`)) === 0, answer);
}
async function reply(value) {
  await js(`document.getElementById("reply").focus()`);
  await send("Input.insertText", { text: value });
  await key("Enter", 13);
  await idle();
}
const savedTrace = (name) => JSON.parse(readFileSync(join(output, `${name}.json`), "utf8"));

// Longer conversations. "Latest month orders" needs a slow reply, so these run with a simulated model.
// One conversation in which the model itself must ask twice and then plan. No wording of the model is
// expected. Each reply is typed only after the check of the turn before, and the first failure stops all.
const CLARIFY = ["What revenue have we made recently from Furniture in the West? Also give the number of orders for that same selection, split by category.",
  "By revenue I mean gross sales.", "Use the newest year in the dataset, and keep Furniture and West."];
async function conversationChecks(real) {
  await size(1280, 900, false);
  await open(real);
  for (const [number, name] of [[0, "first-question"], [1, "second-question"]]) {
    await (number ? reply(CLARIFY[number]) : ask(CLARIFY[number]));
    const focus = await js("document.activeElement.id"); // before the downloads move it
    await picture(`desktop-${name}.png`);
    check(`${name}: there is a reply`, await visible("result"), await text("status"));
    const trace = JSON.parse((await download("trace", ".json")).data);
    writeFileSync(join(output, `${name}.json`), JSON.stringify(trace, null, 2) + "\n");
    writeFileSync(join(output, `${name}.html`), (await download("report", ".html")).data);
    check(`${name}: the model itself asks, and nothing is calculated`, trace.outcome === "clarify" && trace.decided_by === "model"
      && trace.usage.model_calls === 1 && trace.queries.length === 0 && trace.claims.length === 0, JSON.stringify(trace).slice(0, 1500));
    await waits(name, "The model asks:", focus);
  }
  await reply(CLARIFY[2]);
  await picture("desktop-answer.png");
  check("the last reply gets an answer", (await visible("result")) && (await text("status")) === "Analysis finished.",
    `${await text("status")} ${await text("answer")}`.slice(0, 1500));
  await sameRun("answer", ["$30,696.75", "90", "2025-01-01 to 2025-12-31", "Furniture", "West"]);
  const trace = savedTrace("answer");
  check("the trace has the whole conversation and three model requests", trace.question === CLARIFY[0] && trace.decided_by === "model"
    && trace.conversation.map((turn) => turn.reply).join("|") === CLARIFY.slice(1).join("|")
    && trace.conversation.every((turn) => turn.asked_by === "model") && trace.conversation_usage.model_calls === 3);
  const kept = trace.queries.map((query) => query.meaning);
  check("every query keeps Furniture, the West and 2025", kept.length >= 2 && kept.every((m) => m
    && JSON.stringify([...m.filters].sort()) === '[["category","Furniture"],["region","West"]]'
    && JSON.stringify(m.periods) === '[{"start":"2025-01-01","end":"2026-01-01"}]'), JSON.stringify(kept));
  check("sales are shown, and orders by category", kept.some((m) => m.metric === "gross_sales_cents")
    && kept.some((m) => m.metric === "orders" && m.groups.join() === "category"), JSON.stringify(kept));
  await size(375, 812, true);
  check("a narrow screen does not scroll sideways", await js("document.documentElement.scrollWidth <= window.innerWidth"));
  await picture("phone-answer.png");
  check("no unexpected browser errors", problems.length === 0, problems.join(" | "));
}

// Saved results, shown without a model and without any question.
async function insightsChecks(real) {
  const before = analyses(), snapshot = JSON.parse(readFileSync("artifacts/insights.json", "utf8"));
  await size(1280, 900, false);
  await open(real);
  await click('nav a[href="/insights"]');
  await until(`location.pathname === "/insights" && document.readyState === "complete"`, "the insights");
  const page = await js("document.querySelector('main').innerText"), net = snapshot.reference["Net sales, whole period"];
  check("insights: the saved figures are shown, without a question to the model", page.includes(`£${Math.round(net).toLocaleString("en-GB")}`)
    && page.includes(snapshot.raw_lines.toLocaleString("en-GB")) && !page.includes("out of date") && analyses() === before, page.slice(0, 400));
  check("insights: every chart is drawn and has a name", await js(`[...document.querySelectorAll("svg")].length === 12
    && [...document.querySelectorAll("svg")].every((e) => e.getAttribute("aria-label") && !/NaN|undefined/.test(e.outerHTML))`));
  check("insights: labels of products do not run into the bars", await js(`[...document.querySelectorAll("#products svg:not(.compact) g, #countries svg:not(.compact) g")]
    .every((g) => g.querySelector("text").getBoundingClientRect().right < (g.querySelector("path")?.getBoundingClientRect().left ?? Infinity))`));
  await click("#overview details summary");
  check("insights: the figures behind a chart can be opened", await js(`document.querySelector("#overview details").open
    && document.querySelectorAll("#overview details tbody tr").length === 25`));
  check("insights: every link to a part of the page works", await js(`[...document.querySelectorAll(".sections a")].length === 8
    && [...document.querySelectorAll(".sections a")].every((e) => document.querySelector(e.getAttribute("href")))`));
  check("insights: every offered file can be fetched", await js(`Promise.all([...document.querySelectorAll('a[href^="/files/"]')]
    .map((e) => fetch(e.href).then((r) => r.ok))).then((all) => all.length > 0 && all.every(Boolean))`));
  check("insights: both finished reports have a state", await js(`document.querySelectorAll("#files .state").length === 2
    && [...document.querySelectorAll("#files .state")].every((e) => /^(Current|Out of date|Changed|Not checked)$/.test(e.textContent))`));
  await js(`document.querySelectorAll("img").forEach((e) => { e.loading = "eager"; })`);
  await until(`[...document.querySelectorAll(".pictures img")].every((e) => e.complete)`, "the pictures");
  check("insights: the pictures are shown", await js(`[...document.querySelectorAll(".pictures img")].every((e) => e.naturalWidth > 0)`));
  await picture("desktop-insights.png");
  await size(375, 812, true);
  check("insights: a narrow screen does not scroll sideways", await js("document.documentElement.scrollWidth <= window.innerWidth"));
  const labels = `[...document.querySelectorAll("svg")].filter((e) => e.getBoundingClientRect().width)
    .flatMap((e) => [...e.querySelectorAll("text")].filter((text) => { const a = text.getBoundingClientRect(), b = e.getBoundingClientRect();
      return a.right > b.right + 1 || a.left < b.left - 1; }).map((text) => text.textContent)).join("; ")`;
  const cut = await js(labels);
  check("insights: no label is cut off on a narrow screen", cut === "", cut);
  await picture("phone-insights.png");
}

async function checks(real, faults) {
  await insightsChecks(real);
  await size(1280, 900, false);
  await open(real);
  check("starts empty, with the planner's label and the demo dataset",
    (await js(`document.querySelector(".label").innerText`)) === "Test: no LLM" && !(await visible("result"))
    && (await js(`document.getElementById("dataset").value`)) === "retail-demo"
    && (await js(`document.getElementById("mode").value`)) === "agent");
  check("every control has a name", await js(`[...document.querySelectorAll("textarea, select, button")]
    .every((e) => e.labels?.length || e.textContent.trim())`));
  await picture("desktop-empty.png");
  await startChecks("start", "fixed rules stand in");

  await click("#question");
  await key("Enter", 13);
  check("an empty question is explained without a request",
    (await text("status")).includes("Enter a question") && analyses() === 0);

  // Sales by region
  await click(".examples button:nth-of-type(1)");
  await until(`!document.getElementById("result").hidden`, "the result");
  let answer = await text("answer");
  check("sales by region: total and all five regions", answer.includes("$78,663.90")
    && ["East", "West", "North", "South", "Central"].every((r) => answer.includes(r)));
  check("sales by region: chart with five bars", (await js(`document.querySelectorAll("#answer svg:not(.compact) path").length`)) === 5);
  check("amounts are aligned right", (await js(`getComputedStyle(document.querySelector("#answer td.number")).textAlign`)) === "right");
  check("evidence starts folded", !(await js(`document.querySelector("details.evidence").open`)));
  await picture("desktop-breakdown.png");
  await click('#answer a[href="#Q1"]');
  check("a citation opens its evidence and moves the focus there", (await js(`document.querySelector("details.evidence").open`))
    && (await js("document.activeElement.id")) === "Q1");
  await click("#Q1 details summary");
  check("SQL can be opened", (await js(`document.querySelector("#Q1 details").open`))
    && (await js(`document.querySelector("#Q1 pre").innerText`)).includes("SELECT"));
  await picture("desktop-evidence.png");
  const shownRun = (await text("answer")).match(/run ([0-9a-f]{12})/)[1];
  const report = await download("report", ".html"), trace = await download("trace", ".json");
  const saved = JSON.parse(trace.data);
  check("downloads belong to the run on screen", saved.run_id === shownRun && report.data.includes(`run ${shownRun}`)
    && report.file === `datapilot-${shownRun}.html` && trace.file === `datapilot-${shownRun}.json`,
    `${report.file} ${trace.file}`);
  const claims = await js(`[...document.querySelectorAll("#answer > ul:first-of-type > li")].map((e) => e.firstChild.textContent.trim())`);
  check("the summary matches the downloaded trace",
    JSON.stringify(claims) === JSON.stringify(saved.claims.map((c) => c.text)), JSON.stringify(claims));
  writeFileSync(join(output, "sales-by-region.html"), report.data);
  writeFileSync(join(output, "sales-by-region.json"), trace.data);

  // Comparison and shares
  await click(".examples button:nth-of-type(2)");
  await until(`document.getElementById("answer").innerText.includes("How did gross sales change")`, "the comparison");
  answer = await text("answer");
  check("comparison: both quarters, the change and no cause", ["$78,663.90", "$64,233.75", "$14,430.15", "They do not show why"]
    .every((v) => answer.includes(v)));
  await picture("desktop-comparison.png");
  await click(".examples button:nth-of-type(3)");
  await until(`document.getElementById("answer").innerText.includes("What share")`, "the shares");
  answer = await text("answer");
  check("shares: total, percentages and chart", answer.includes("out of $78,663.90") && answer.includes("24.63%")
    && (await js(`document.querySelectorAll("#answer svg:not(.compact) path").length`)) === 5);
  await picture("desktop-share.png");

  // Follow-up questions, which keep the rest of the earlier question
  const talkReady = () => js(`!document.getElementById("talk").hidden && document.getElementById("reply-label").innerText === "Ask a follow-up"`);
  await ask("Show gross sales by region for Q3 2025.");
  check("an answer offers a follow-up and does not take the focus", (await talkReady())
    && (await js("document.activeElement.id")) !== "reply" && (await text("reply-help")).includes("top 3 products"));
  await reply("by product, only the West");
  answer = await text("answer");
  check("a follow-up changes only what it names", answer.includes("You then asked: by product, only the West")
    && answer.includes("Gross sales for region “West” by product in 2025-Q3") && answer.includes("$5,197.50"), answer.slice(0, 900));
  await picture("desktop-follow-up.png");
  await reply("only online orders");
  check("a follow-up that is not understood shows no figures, and another can be tried",
    !(await text("answer")).includes("$") && (await talkReady()), await text("answer"));
  await reply("top 3");
  check("the earlier answer still counts", (await text("answer")).includes("the 3 highest"));

  // Sales by month, as a line, and the rows as CSV
  await ask("Show monthly gross sales in 2025");
  check("sales by month are a line with twelve points", (await js(`document.querySelectorAll("#answer svg.line:not(.compact) .point").length`)) === 12);
  await picture("desktop-months.png");
  const existing = new Set(readdirSync(downloads));
  await click("#answer #Q1 a.csv");
  let table;
  for (let i = 0; i < 100 && !table; i++) { await pause(50); table = readdirSync(downloads).find((f) => !existing.has(f) && f.endsWith("-Q1.csv")); }
  const rows = table ? readFileSync(join(downloads, table), "utf8").trim().split(/\r?\n/) : [];
  check("the CSV file has a header and twelve months", rows.length === 13 && /month,gross_sales \(USD\)$/.test(rows[0]), rows.join(" | "));

  // Earlier answers, also after the page was loaded again
  await open(real);
  await until(`!document.getElementById("history").hidden`, "the earlier answers");
  await click("#history summary");
  const kept = () => js(`document.querySelectorAll("#history-list li").length`);
  const many = await kept();
  check("the newest answer is first in the list", (await js(`document.querySelector("#history-list .open").innerText`)) === "Show monthly gross sales in 2025");
  await picture("desktop-history.png");
  await click("#history-list .open");
  await until(`document.getElementById("status").innerText.startsWith("Earlier answer")`, "the earlier answer");
  check("an earlier answer is shown with its chart and files, without a follow-up", (await js(`document.querySelectorAll("#answer .point").length`)) > 0
    && (await visible("downloads")) && !(await visible("talk")) && (await js(`document.querySelectorAll("#answer a.csv").length`)) === 1);
  await click("#history-list li:first-child button:last-child");
  await until(`document.querySelectorAll("#history-list li").length === ${many - 1}`, "the deletion");
  await click("#history-clear");
  check("deleting all needs a second click", (await kept()) === many - 1 && (await text("history-clear")).includes("again"));
  await click("#history-clear");
  await until(`document.querySelectorAll("#history-list li").length === 0`, "an empty list");
  check("earlier answers can be deleted", readdirSync(join(temporary, "home", "history")).length === 0);

  // Questions without an answer
  await click(".examples button:nth-of-type(4)");
  await until(`document.getElementById("answer").innerText.includes("excluding online")`, "the clarification");
  answer = await text("answer");
  check("an unsupported condition is asked about, with no old chart or table", answer.includes("Needs clarification")
    && (await js(`document.querySelectorAll("#answer svg, #answer table").length`)) === 0 && !answer.includes("$")
    && (await visible("next")));
  await picture("desktop-clarify.png");
  await ask("Delete all orders from 2024.");
  check("a write request is refused", (await text("answer")).includes("only reads data"));
  await picture("desktop-refused.png");

  // The small dataset
  await choose("dataset", "retail-fixture");
  check("a changed dataset marks the old result", (await js(`document.getElementById("result").className`)) === "outdated"
    && (await text("dates")).includes("2025-06-30"));
  await ask("Show gross sales by region for Q3 2025.");
  answer = await text("answer");
  check("hand-checked dataset: $450, with zero for two regions", answer.includes("$450.00")
    && /Central\s+\$0\.00/.test(answer) && /East\s+\$0\.00/.test(answer));
  await picture("desktop-zero-groups.png");
  await ask("Gross sales for the East region in Q3 2025");
  check("no matching sales: explained, with no invented amount", (await text("next")).includes("no matching sales")
    && !(await text("answer")).includes("$"));
  await picture("desktop-no-sales.png");

  // Hostile text in the real page
  await ask(`<img src=x onerror="window.hacked=1"><script>window.hacked=1</script>‮evil​`);
  check("hostile text stays text", !(await js("window.hacked")) && (await js(`document.querySelectorAll("#answer img, #answer script").length`)) === 0
    && (await text("answer")).includes("\\u202eevil\\u200b"));
  check("the browser blocks inline scripts", await js(`(() => { const s = document.createElement("script");
    s.textContent = "window.hacked = 1"; document.body.append(s); s.remove(); return !window.hacked; })()`));
  problems = problems.filter((p) => !p.includes("Content Security Policy")); // caused by the line above

  // Keyboard only
  await open(real);
  const order = [await js("document.activeElement.id")]; // the question has the focus from the start
  for (let i = 0; i < 7; i++) { await key("Tab", 9); order.push(await js("document.activeElement.id || document.activeElement.innerText")); }
  check("Tab follows the page order", order.join("|") ===
    "question|dataset|mode|run|Sales by region|Compare two quarters|Share of sales|A question it cannot answer", order.join("|"));
  check("focus is visible", (await js(`getComputedStyle(document.activeElement).outlineStyle`)) === "solid");
  await type("Sales by region");
  await key("Enter", 13, { modifiers: 8 });
  check("Shift+Enter adds a line instead of sending", (await js(`document.getElementById("question").value`)).includes("\n") && !(await visible("result")));

  // Narrow screen
  await size(375, 812, true);
  await open(real);
  await ask("Show gross sales by region for Q3 2025.");
  check("a narrow screen does not scroll sideways", await js("document.documentElement.scrollWidth <= window.innerWidth"));
  check("controls are large enough to touch", await js(`[...document.querySelectorAll("button, select")].filter((e) => !e.closest("[hidden]")).every((e) => e.offsetHeight >= 44)`));
  const fits = `(() => { const s = [...document.querySelectorAll("#answer svg")].filter((e) => e.checkVisibility());
    return s.length > 0 && s.every((svg) => { const area = svg.closest(".scroll").getBoundingClientRect();
      return [...svg.querySelectorAll("text, path")].every((e) => { const b = e.getBoundingClientRect();
        return b.left >= area.left - 1 && b.right <= area.right + 1 && (e.tagName !== "text" || b.height >= 11); }); }); })()`;
  check("the whole chart is visible on a narrow screen", await js(fits));
  await picture("phone-breakdown.png");
  await ask("Why did gross sales fall in Q4 2025 compared with Q3 2025? Which products and regions contributed most?");
  check("a chart with falling values is fully visible too", await js(fits));
  await picture("phone-comparison.png");
  await size(1280, 900, false);

  // Slow, failing and repeated requests
  await open(faults);
  let before = analyses();
  await type("SLOW Show gross sales by region for Q3 2025.");
  await click("#run", 2);
  await key("Enter", 13);
  check("the button shows progress and is disabled", (await js(`document.getElementById("run").disabled`)) && (await text("run")) === "Analyzing…");
  await picture("desktop-loading.png");
  await until(`!document.getElementById("result").hidden`, "the slow result");
  check("a double click sends one request", analyses() - before === 1, String(analyses() - before));

  await type("SLOW Show gross sales by region for Q3 2025.");
  await key("Enter", 13);
  await pause(100);
  await choose("dataset", "retail-fixture");
  check("changing the dataset drops the pending request", !(await js(`document.getElementById("run").disabled`)));
  await key("Enter", 13);
  await js(`document.getElementById("question").focus()`);
  await ask("Show gross sales by region for Q4 2025.");
  check("a busy server is explained", (await text("status")).includes("still being analyzed"), await text("status"));
  await picture("desktop-busy.png");
  await pause(2000);
  check("the dropped reply never appears", !(await visible("result")));
  await ask("Show gross sales by region for Q3 2025.");
  check("the page works again afterwards", (await text("answer")).includes("$450.00"));

  await ask("CRASH");
  check("a crash is explained without details, and the old result is gone", (await text("status")).includes("Something went wrong")
    && !(await text("status")).includes("private") && !(await visible("result")) && !(await js(`document.getElementById("run").disabled`)));
  await picture("desktop-error.png");
  await choose("dataset", "retail-demo");
  await ask("LIMIT Show gross sales by region for Q3 2025.");
  check("a stopped query is shown as a failure", (await text("answer")).startsWith("Failed") && (await visible("next")), await text("answer"));
  await picture("desktop-failed.png");
  children[1].removeAllListeners("exit");
  children[1].kill();
  await pause(300);
  await ask("Show gross sales by region for Q3 2025.");
  check("a stopped server is explained", (await text("status")).includes("did not reply"));

  check("only this computer was contacted", network.every((r) => /^(http:\/\/127\.0\.0\.1:|data:)/.test(r.url)),
    network.map((r) => r.url).join(" "));
  const unexpected = problems.filter((p) => !/503|500|ERR_CONNECTION_REFUSED/.test(p));
  check("no unexpected browser errors", unexpected.length === 0, unexpected.join(" | "));
}

let failure;
try {
  const real = await start(python, ["-u", ...(kind === "local" ? ["-m", "datapilot", "web", "--port", "0"] : ["tests/stand_in.py"])], /(http:\/\/\S+)/, "stdout");
  const faults = await start(python, ["tests/web_faults.py"], /(http:\/\/\S+)/, "stdout");
  const address = await start(chrome, ["--headless=new", "--remote-debugging-port=0", `--user-data-dir=${join(temporary, "profile")}`,
    "--no-first-run", "--no-default-browser-check", "--disable-background-networking", "--disable-component-update",
    "--disable-sync", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1", "about:blank"],
    /DevTools listening on (ws:\S+)/, "stderr");
  socket = new WebSocket(address);
  await new Promise((done, failed) => { socket.onopen = done; socket.onerror = failed; });
  socket.onmessage = ({ data }) => {
    const message = JSON.parse(data);
    if (message.id) {
      const { resolve, reject, method } = waiting.get(message.id);
      waiting.delete(message.id);
      if (message.error) reject(new Error(`${method}: ${message.error.message}`)); else resolve(message.result);
    } else if (message.method === "Network.requestWillBeSent") network.push(message.params.request);
    else if (message.method === "Log.entryAdded" && message.params.entry.level === "error")
      problems.push(`${message.params.entry.text} ${message.params.entry.url ?? ""}`);
    else if (message.method === "Runtime.exceptionThrown") problems.push(JSON.stringify(message.params.exceptionDetails));
  };
  const { product } = await send("Browser.getVersion", {}, undefined);
  console.log(`${product}, Node ${process.version}`);
  const { targetId } = await send("Target.createTarget", { url: "about:blank" }, undefined);
  ({ sessionId } = await send("Target.attachToTarget", { targetId, flatten: true }, undefined));
  await send("Browser.setDownloadBehavior", { behavior: "allow", downloadPath: downloads }, undefined);
  for (const domain of ["Page", "Runtime", "Network", "Log"]) await send(`${domain}.enable`);
  await (kind === "local" ? conversationChecks : checks)(real, faults);
} catch (error) {
  failure = error;
  console.log(`STOPPED: ${error.message}`);
} finally {
  for (const child of children) { child.removeAllListeners("exit"); child.kill(); }
  await pause(500);
  rmSync(temporary, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
}
const passed = results.filter((r) => r.passed).length;
console.log(`${passed} of ${results.length} checks passed`);
process.exit(!failure && passed === results.length ? 0 : 1);
