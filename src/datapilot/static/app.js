"use strict";

const byId = (id) => document.getElementById(id);
const form = byId("form"), question = byId("question"), dataset = byId("dataset"), mode = byId("mode");
const run = byId("run"), status = byId("status"), result = byId("result"), answer = byId("answer");
const token = document.querySelector('meta[name="datapilot-token"]').content;
const waitSeconds = Number(document.querySelector('meta[name="datapilot-wait"]').content);

const talk = byId("talk"), replyBox = byId("reply"), send = byId("send"), choices = byId("choices");

const keepsHistory = document.querySelector('meta[name="datapilot-history"]').content === "on";
const followHelp = "Change one part and the rest stays, for example: “by product”, “top 3 products” or “what about Q2 2025?”.";

let current = null; // the request whose reply may be shown
let waiting = null; // the conversation that a reply belongs to: its id and turn, and nothing else

function setStatus(text, isError = false) {
  status.textContent = text;
  status.classList.toggle("error", isError);
}

function setBusy(busy) {
  run.disabled = busy;
  run.textContent = busy ? "Analyzing…" : "Run analysis";
  form.setAttribute("aria-busy", String(busy));
  send.disabled = replyBox.disabled = busy;
  for (const button of choices.children) button.disabled = busy;
}

function endTalk() {
  waiting = null;
  talk.hidden = true;
  replyBox.value = "";
  choices.replaceChildren();
}

function showTalk(conversation) {
  endTalk();
  if (!conversation) return;
  waiting = { id: conversation.id, turn: conversation.turn, follows: conversation.follows };
  byId("reply-label").textContent = waiting.follows ? "Ask a follow-up" : "Your reply";
  send.textContent = waiting.follows ? "Ask" : "Send reply";
  byId("reply-help").textContent = waiting.follows ? localExamples(followHelp) : "";
  byId("reply-help").hidden = !waiting.follows;
  byId("left").hidden = waiting.follows;
  for (const text of conversation.choices) {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = text;
    button.addEventListener("click", () => analyze(text));
    choices.append(button);
  }
  byId("left").textContent = `Replies left: ${conversation.replies_left}`;
  talk.hidden = false;
}

function clearResult() {
  result.hidden = true;
  result.classList.remove("outdated");
  answer.replaceChildren();
  endTalk();
}

// A changed question or dataset makes a pending reply, and any shown result, outdated.
function inputChanged() {
  if (waiting && !current && !waiting.follows) {
    clearResult();
    setStatus("The earlier conversation has ended. Run the analysis to ask this as a new question.");
  } else if (current) {
    current.abort();
    current = null;
    clearResult();
    setBusy(false);
    setStatus("The question changed, so the earlier request was dropped.");
  } else if (!result.hidden) {
    endTalk(); // a follow-up would belong to the earlier input
    result.classList.add("outdated");
    setStatus("This result is for the earlier input. Run the analysis to update it.");
  } else {
    setStatus("");
  }
}

function show(reply) {
  // The server escapes all text in this HTML, and the page's policy blocks inline scripts.
  answer.innerHTML = reply.html;
  for (const area of answer.querySelectorAll(".scroll")) {
    area.tabIndex = 0;
    area.setAttribute("role", "region");
    area.setAttribute("aria-label", "Chart and table");
  }
  const next = byId("next"), downloads = byId("downloads");
  next.textContent = reply.next_step;
  next.hidden = !reply.next_step;
  const files = reply.downloads;
  for (const [name, address] of Object.entries(files)) {
    const section = name.endsWith(".csv") && byId(name.slice(0, -4));
    if (!section) continue;
    const link = document.createElement("a");
    link.href = address;
    link.download = "";
    link.className = "csv";
    link.textContent = `Download ${name}`;
    section.append(link);
  }
  downloads.hidden = !files["report.html"];
  if (!downloads.hidden) {
    byId("report").href = files["report.html"];
    byId("trace").href = files["trace.json"];
  }
  showTalk(reply.conversation);
  result.hidden = false;
  if (waiting && !waiting.follows) {
    setStatus("Waiting for your reply.");
    replyBox.disabled = false; // a disabled box cannot take the focus
    replyBox.focus({ preventScroll: true });
    talk.scrollIntoView({ block: "nearest" });
    return;
  }
  setStatus(reply.outcome === "answered" ? "Analysis finished." : "Finished without an answer.");
  result.focus({ preventScroll: true });
}

// Without a text, this asks the question in the form. With one, it replies in the conversation.
async function analyze(reply = null) {
  if (current) return; // a second click or Enter while one request is running
  const replying = reply !== null && waiting;
  if (reply !== null && (!waiting || !reply.trim())) {
    setStatus("Enter a reply first.", true);
    replyBox.focus();
    return;
  }
  if (!replying && !question.value.trim()) {
    clearResult();
    setStatus("Enter a question first.", true);
    question.focus();
    return;
  }
  const request = new AbortController();
  current = request;
  let timedOut = false;
  const timer = setTimeout(() => { timedOut = true; request.abort(); }, waitSeconds * 1000);
  const body = replying
    ? { conversation: waiting.id, turn: waiting.turn, reply, dataset: dataset.value, mode: mode.value }
    : { question: question.value, dataset: dataset.value, mode: mode.value };
  if (!replying) clearResult();
  setBusy(true);
  setStatus(waitSeconds > 60 ? "Analyzing… The local model usually needs a few seconds." : "Analyzing…");
  try {
    const response = await fetch("/analyze", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-DataPilot-Token": token },
      body: JSON.stringify(body),
      signal: request.signal,
    });
    const data = await response.json();
    if (current !== request) return;
    if (response.ok) {
      show(data);
      if (data.outcome === "answered") loadHistory();
    }
    else {
      if (response.status === 409) clearResult(); // the conversation is over
      setStatus(data.error, true);
    }
  } catch (error) {
    if (current !== request) return;
    setStatus(timedOut
      ? `No reply after ${waitSeconds} seconds. The server may still be working on it. Wait a moment, then try again.`
      : "DataPilot did not reply. Check that it is still running in the terminal, then try again.", true);
  } finally {
    clearTimeout(timer);
    if (current === request) {
      current = null;
      setBusy(false);
    }
  }
}

// The examples name quarters and a year of the demo data, so use those of the chosen dataset.
function localExamples(text) {
  const { quarters, year } = dataset.selectedOptions[0].dataset;
  const [before, latest] = quarters.split("|");
  return text.replace(/Q3 2025|Q4 2025|Q2 2025|\b2025\b/g, (found) =>
    ({ "Q3 2025": before, "Q4 2025": latest, "Q2 2025": before })[found] ?? year);
}

function showDates() {
  const { dates, kind } = dataset.selectedOptions[0].dataset;
  byId("kind").textContent = kind;
  byId("dates").textContent = dates;
  question.placeholder = localExamples("Show gross sales by region for Q3 2025.");
}

// Earlier answers. The server sends questions as plain text, so they are never used as HTML.
async function history(path, body) {
  const response = await fetch(path, body && {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-DataPilot-Token": token },
    body: JSON.stringify(body),
  });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error);
  return data;
}

async function withHistory(work) {
  try {
    await work();
  } catch (error) {
    setStatus(error instanceof TypeError ? "DataPilot did not reply. Check that it is still running." : error.message, true);
  }
}

const clearAll = byId("history-clear");
function askAgain(again) {
  clearAll.dataset.sure = again ? "" : "yes";
  clearAll.textContent = again ? "Delete all" : "Click again to delete all";
}

function listHistory(answers) {
  byId("history").hidden = false;
  byId("history-count").textContent = `(${answers.length})`;
  clearAll.hidden = !answers.length;
  askAgain(true);
  byId("history-list").replaceChildren(...answers.map((about) => {
    const item = document.createElement("li"), open = document.createElement("button"), remove = document.createElement("button");
    const details = document.createElement("span");
    const name = about.follow_up ? `${about.question} → ${about.follow_up}` : about.question;
    open.type = remove.type = "button";
    open.className = "open";
    open.textContent = name;
    details.className = "muted";
    details.textContent = `${about.dataset}, ${new Date(about.saved).toLocaleString()}`;
    remove.textContent = "Delete";
    remove.setAttribute("aria-label", `Delete: ${name}`);
    open.addEventListener("click", () => current || withHistory(async () => {
      show(await history(`/history/${about.id}`));
      setStatus(`Earlier answer from ${new Date(about.saved).toLocaleString()}.`);
      result.scrollIntoView({ block: "start" });
    }));
    remove.addEventListener("click", () => withHistory(async () =>
      listHistory((await history("/history/delete", { delete: about.id })).answers)));
    item.append(open, details, remove);
    return item;
  }));
}

function loadHistory() {
  if (keepsHistory) withHistory(async () => listHistory((await history("/history")).answers));
}

clearAll.addEventListener("click", () => {
  if (!clearAll.dataset.sure) askAgain(false);
  else withHistory(async () => listHistory((await history("/history/delete", { delete: "all" })).answers));
});

form.addEventListener("submit", (event) => { event.preventDefault(); analyze(); });
talk.addEventListener("submit", (event) => { event.preventDefault(); analyze(replyBox.value); });
byId("reset").addEventListener("click", () => {
  if (current) { current.abort(); current = null; setBusy(false); }
  clearResult();
  question.value = "";
  setStatus("Ask a new question.");
  question.focus();
});
form.noValidate = true; // the script gives its own message for an empty question
question.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    analyze();
  }
});
question.addEventListener("input", inputChanged);
mode.addEventListener("change", inputChanged);
dataset.addEventListener("change", () => { showDates(); inputChanged(); });
for (const example of document.querySelectorAll("[data-question]")) {
  example.addEventListener("click", () => {
    if (current) return;
    question.value = localExamples(example.dataset.question);
    analyze();
  });
}
// A citation may point into folded evidence, so open it first.
answer.addEventListener("click", (event) => {
  const link = event.target.closest('a[href^="#Q"]');
  const target = link && byId(link.getAttribute("href").slice(1));
  if (!target) return;
  event.preventDefault();
  for (let box = target.closest("details"); box; box = box.parentElement.closest("details")) box.open = true;
  target.tabIndex = -1;
  target.focus({ preventScroll: true });
  target.scrollIntoView({ block: "start" });
});
showDates();
loadHistory();
