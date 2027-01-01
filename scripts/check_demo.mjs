// Checks the read-only dashboard in docs/demo in a real browser: over HTTP below /DataPilot/, and as a file.
//   node scripts/check_demo.mjs OUTPUT_FOLDER
// Needs Node 22 or later and an installed Chrome (set CHROME if it is somewhere else). All other addresses are blocked.
import { spawn } from "node:child_process";
import { createServer } from "node:http";
import { mkdirSync, mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { extname, join, resolve } from "node:path";
import { pathToFileURL } from "node:url";

const output = process.argv[2];
if (!output) throw new Error("usage: node scripts/check_demo.mjs OUTPUT_FOLDER");
mkdirSync(output, { recursive: true });
const folder = resolve("docs/demo");
const temporary = mkdtempSync(join(tmpdir(), "datapilot-demo-")), downloads = join(temporary, "downloads");
mkdirSync(downloads);
const pause = (ms) => new Promise((done) => setTimeout(done, ms));
const types = { ".html": "text/html; charset=utf-8", ".js": "text/javascript", ".css": "text/css", ".png": "image/png", ".ttf": "font/ttf" };
const server = createServer((request, response) => {
  const path = decodeURIComponent(new URL(request.url, "http://x").pathname);
  const name = path === "/DataPilot/" ? "index.html" : path.replace("/DataPilot/", "");
  try {
    if (!path.startsWith("/DataPilot/") || name.includes("..")) throw new Error("outside");
    const data = readFileSync(join(folder, name));
    response.writeHead(200, { "Content-Type": types[extname(name)] ?? "application/octet-stream" }).end(data);
  } catch { response.writeHead(404).end(); }
});
await new Promise((done) => server.listen(0, "127.0.0.1", done));
const site = `http://127.0.0.1:${server.address().port}/DataPilot/`;

let socket, sessionId, next = 1, network = [], problems = [], results = [];
const waiting = new Map();
function send(method, params = {}, session = sessionId) {
  const id = next++;
  socket.send(JSON.stringify({ id, method, params, sessionId: session }));
  return new Promise((done, failed) => waiting.set(id, { done, failed, method }));
}
async function js(expression) {
  const reply = await send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
  if (reply.exceptionDetails) throw new Error(`${expression}: ${JSON.stringify(reply.exceptionDetails)}`);
  return reply.result.value;
}
function check(name, passed, detail = "") {
  results.push(Boolean(passed));
  console.log(`${passed ? "ok  " : "FAIL"} ${name}${passed || !detail ? "" : `: ${detail}`}`);
}
const text = (id) => js(`document.getElementById("${id}").innerText`);
const size = (width, height, mobile = false) => send("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 2, mobile });
async function open(url) {
  await send("Page.navigate", { url });
  for (let i = 0; i < 100; i++) {
    if (await js(`location.href === ${JSON.stringify(url)} && document.readyState === "complete" && !!window.DATAPILOT`)) break;
    await pause(50);
  }
  await js("document.fonts.ready.then(() => 1)");
  await pause(100);
}
async function click(selector) {
  const spot = await js(`(() => { const e = document.querySelector(${JSON.stringify(selector)});
    e.scrollIntoView({ block: "center", inline: "center", behavior: "instant" }); const b = e.getBoundingClientRect();
    return { x: b.x + b.width / 2, y: b.y + b.height / 2 }; })()`);
  for (const type of ["mousePressed", "mouseReleased"]) await send("Input.dispatchMouseEvent", { type, ...spot, button: "left", clickCount: 1 });
  await pause(40);
}
async function key(name, code) {
  const base = { key: name, code: name, windowsVirtualKeyCode: code };
  await send("Input.dispatchKeyEvent", { type: "keyDown", ...base, ...(name === "Enter" ? { text: "\r" } : {}) });
  await send("Input.dispatchKeyEvent", { type: "keyUp", ...base });
  await pause(40);
}
const choose = (id, value) => js(`(() => { const e = document.getElementById("${id}"); e.value = ${JSON.stringify(value)}; e.dispatchEvent(new Event("change")); })()`);
async function picture(name, whole = true) {
  await js("window.scrollTo(0, 0)");
  const clip = whole ? { clip: { ...(await send("Page.getLayoutMetrics")).cssContentSize, scale: 1 }, captureBeyondViewport: true } : {};
  writeFileSync(join(output, name), Buffer.from((await send("Page.captureScreenshot", { format: "png", ...clip })).data, "base64"));
}
const totals = () => js(`["net", "gross", "orders", "aov", "returnRate"].map((id) => document.getElementById(id).title || document.getElementById(id).innerText).join(" ")`);
const view = () => js(`[...document.querySelectorAll(".view")].filter((e) => !e.hidden).map((e) => e.id).join()`);
const all = "£18,981,298.10 £19,700,954.44 39,516 £498.56 3.65%";
const views = ["overview", "products", "customers", "forecast", "reports", "assistant", "method"];

async function checks() {
  await size(1440, 900);
  await open(site);
  check("the address opens the overview directly", (await view()) === "overview" && (await js("location.href")) === site);
  check("the totals equal the database", (await totals()) === all, await totals());
  check("the fonts of the page are loaded", await js(`[...document.fonts].filter((f) => f.status === "loaded").length === 3`));
  await picture("demo-overview.png");
  await picture("demo-overview-window.png", false);

  await choose("country", "Germany");
  check("a country changes the totals", (await totals()).startsWith("£375,132.18 £383,847.67 753 £509.76"), await totals());
  await choose("period", "second");
  const part = await js(`(() => { const s = (i) => DATAPILOT.sales.filter((r) => r[1] === "Germany" && r[0] >= "2010-12-01" && r[0] < "2011-12-01").reduce((a, r) => a + r[i], 0);
    return [s(4).toFixed(2), String(s(5))]; })()`);
  const both = (await totals()).replaceAll(",", "");
  check("country and period work together", both.startsWith(`£${part[0]} `) && both.includes(` ${part[1]} `), both);
  await click("#resetFilters");
  check("Reset shows everything again", (await totals()) === all && (await js(`country.value + period.value`)) === "");
  await choose("period", "complete");
  check("complete months leave out December 2011", (await totals()).startsWith("£18,539,931.59") && !(await text("chartScope")).includes("nine days"));
  await choose("period", "");
  check("the short December 2011 is named", (await text("chartScope")).includes("December 2011 has only nine days"));
  const none = await js(`(() => { const c = new Set(DATAPILOT.sales.filter((r) => r[0] < "2010-12-01").map((r) => r[1])); return DATAPILOT.sales.find((r) => !c.has(r[1]))[1]; })()`);
  await choose("country", none);
  await choose("period", "first");
  check("a choice without sales shows no invented figures", (await totals()) === "£0.00 £0.00 0 — —" && (await text("countryBars")).includes("No matching data"), `${none}: ${await totals()}`);
  await click("#resetFilters");
  await choose("country", "Nigeria");
  check("a negative value is written correctly", (await text("net")).startsWith("-£"), await text("net"));
  await click("#resetFilters");
  const spot = await js(`(() => { const b = salesChart.getBoundingClientRect(); return { x: b.x + b.width / 2, y: b.y + 90 }; })()`);
  await send("Input.dispatchMouseEvent", { type: "mouseMoved", ...spot });
  check("the chart shows the value under the mouse", /Net sales: £[\d,]+\.\d\d/.test(await text("chartTooltip")));
  await send("Input.dispatchMouseEvent", { type: "mouseMoved", x: 5, y: 5 });

  const reached = [];
  for (const name of views) { await click(`#nav [data-view=${name}]`); reached.push(await view()); await picture(`demo-${name}.png`); }
  check("all seven sections open", reached.join() === views.join(), reached.join());
  const linked = [];
  for (let i = 0; i < 4; i++) {
    await click("#nav [data-view=overview]");
    await js(`document.querySelectorAll("#overview [data-go]")[${i}].id = "link${i}"`);
    await click(`#link${i}`);
    linked.push(await view());
  }
  check("the findings lead to their sections", linked.join() === "method,customers,forecast,reports", linked.join());

  await click("#nav [data-view=products]");
  const ranks = (column) => js(`[...document.querySelectorAll("#productTable tbody tr")].map((r) => Number(r.cells[${column}].innerText.replaceAll(",", "")))`);
  const falling = (list) => list.length === 12 && list.every((v, i) => !i || list[i - 1] >= v);
  const gross = falling(await ranks(1));
  const craft = await js(`[...document.querySelectorAll("#productTable tr")].map((r) => r.innerText).find((t) => t.includes("(23843)"))`);
  await choose("prodSort", "net");
  check("products are ranked by gross and by net units", gross && falling(await ranks(3)));
  check("the cancelled product shows its returned units", /80,995\s+80,995\s+0\s/.test(craft), craft);
  await click("#nav [data-view=forecast]");
  check("six forecast methods are compared", (await js(`document.querySelectorAll("#forecastBars .bar-row").length`)) === 6 && (await text("forecastBars")).includes("£41,866"));

  await click("#nav [data-view=assistant]");
  const shown = [];
  for (let i = 1; i <= 5; i++) { await click(`#questions button:nth-child(${i})`); shown.push(await text("answer")); }
  check("each AI example shows exactly its saved answer", await js(`DATAPILOT.ai.every((e, i) => e[2].every((t) => ${JSON.stringify(shown)}[i].includes(t)))`));
  check("nothing looks like a live chat", (await js(`document.querySelectorAll("input, textarea, form").length`)) === 0);

  await click("#nav [data-view=reports]");
  check("all pictures of the reports load", await js(`Promise.all([...document.querySelectorAll("[data-image]")].map((e) => e.decode())).then(() => document.querySelectorAll("[data-image]").length === 4)`));
  await js(`document.querySelector("[data-image]").focus()`);
  await key("Enter", 13);
  const large = await js("modal.open && modalImg.naturalWidth > 1000");
  await key("Escape", 27);
  check("a picture opens and closes with the keyboard", large && !(await js("modal.open")));
  for (const [name, place] of [["DataPilot_Retail_Analytics.twbx", "artifacts/bi"], ["retail_report_final.xlsx", "artifacts/excel"]]) {
    await click(`a[href="files/${name}"]`);
    for (let i = 0; i < 60 && !readdirSync(downloads).includes(name); i++) await pause(50);
    await pause(100);
    check(`the download ${name} is the checked file`, readdirSync(downloads).includes(name) && readFileSync(join(downloads, name)).equals(readFileSync(join(place, name))));
  }

  await click("#themeButton");
  check("the dark theme can be switched on", (await js(`document.body.classList.contains("dark") && themeButton.getAttribute("aria-pressed") === "true"`)));
  await click("#nav [data-view=overview]");
  await picture("demo-dark.png");
  await click("#themeButton");
  await js(`document.querySelector("#nav [data-view=customers]").focus()`);
  await key("Enter", 13);
  check("a section opens with the keyboard", (await view()) === "customers");

  await size(375, 812, true);
  const wide = [];
  for (const name of views) {
    await click(`#nav [data-view=${name}]`);
    if (await js("document.documentElement.scrollWidth > window.innerWidth")) wide.push(name);
    await picture(`demo-phone-${name}.png`);
  }
  check("nothing is wider than a phone", !wide.length, wide.join());
  check("every button and choice has a name", await js(`[...document.querySelectorAll("button, select, a, img")].every((e) => e.id === "modalImg" || (e.innerText || e.alt || e.getAttribute("aria-label") || e.labels?.[0]?.innerText || e.textContent).trim())`));

  await size(1440, 900);
  const file = pathToFileURL(join(folder, "index.html")).href;
  await open(file);
  check("it also works as a file, without a server", (await view()) === "overview" && (await totals()) === all && await js(`document.fonts.check("12px Inter")`));
  check("only the page's own files were loaded", network.every((url) => url.startsWith(site) || url.startsWith(pathToFileURL(folder).href) || /^(data:|about:)/.test(url)), network.join(" "));
  check("no browser errors", !problems.length, problems.join(" | "));
}

let chrome, failure;
try {
  chrome = spawn(process.env.CHROME ?? "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", ["--headless=new", "--remote-debugging-port=0",
    `--user-data-dir=${join(temporary, "profile")}`, "--no-first-run", "--no-default-browser-check", "--disable-background-networking",
    "--disable-component-update", "--disable-sync", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1", "about:blank"]);
  const address = await new Promise((found, failed) => {
    const timer = setTimeout(() => failed(new Error("Chrome did not start")), 20000);
    chrome.on("error", failed);
    chrome.stderr.on("data", (data) => { const match = String(data).match(/listening on (ws:\S+)/); if (match) { clearTimeout(timer); found(match[1]); } });
  });
  socket = new WebSocket(address);
  await new Promise((done, failed) => { socket.onopen = done; socket.onerror = failed; });
  socket.onmessage = ({ data }) => {
    const message = JSON.parse(data);
    if (message.id) {
      const { done, failed, method } = waiting.get(message.id);
      waiting.delete(message.id);
      if (message.error) failed(new Error(`${method}: ${message.error.message}`)); else done(message.result);
    } else if (message.method === "Network.requestWillBeSent") network.push(message.params.request.url);
    else if (message.method === "Log.entryAdded" && message.params.entry.level === "error") problems.push(`${message.params.entry.text} ${message.params.entry.url ?? ""}`);
    else if (message.method === "Runtime.exceptionThrown") problems.push(JSON.stringify(message.params.exceptionDetails));
  };
  console.log(`${(await send("Browser.getVersion", {}, undefined)).product}, Node ${process.version}`);
  const { targetId } = await send("Target.createTarget", { url: "about:blank" }, undefined);
  ({ sessionId } = await send("Target.attachToTarget", { targetId, flatten: true }, undefined));
  await send("Browser.setDownloadBehavior", { behavior: "allow", downloadPath: downloads }, undefined);
  for (const domain of ["Page", "Runtime", "Network", "Log"]) await send(`${domain}.enable`);
  await checks();
} catch (error) {
  failure = error;
  console.log(`STOPPED: ${error.message}`);
} finally {
  chrome?.kill();
  server.close();
  await pause(500);
  rmSync(temporary, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
}
console.log(`${results.filter(Boolean).length} of ${results.length} checks passed`);
process.exit(!failure && results.every(Boolean) ? 0 : 1);
