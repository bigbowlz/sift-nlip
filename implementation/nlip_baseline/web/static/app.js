// SIFT Shop chat (demo plan T3–T5, D29: ChatGPT's layout). Plain JavaScript (D27).
// Every node is built with textContent: model, review and tool text is untrusted.
"use strict";

const $ = (id) => document.getElementById(id);
// Status: icon name (DESIGN.md "Icons") plus the word it always sits next to (D22).
const STATUS = {
  running: ["running", "Running"],
  done: ["check", "Done"],
  failed: ["cross", "Failed"],
  blocked: ["cross", "Blocked"],
};
const ENDED = {
  done: ["check", "Done"],
  failed: ["cross", "Run stopped"],
  cancelled: ["cross", "Cancelled"],
  stopped: ["cross", "Stopped"],
  blocked: ["cross", "Blocked"],
};

const state = {
  scenarios: {},
  conversation: null, // null: a new chat, saved at its first Send
  recording: null, // a recorded run being viewed (T8)
  replay: null, // a recorded benchmark run being stepped through (design, 2026-11-30)
  runs: [], // run records, each with .rows (Map) and .toggled (Map)
  live: null, // the run being streamed
  source: null,
  status: "",
  timer: null,
};

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value == null || value === false) continue;
    if (key === "class") node.className = value;
    else if (key === "text") node.textContent = value;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value === true ? "" : value);
  }
  for (const child of children) if (child != null) node.append(child);
  return node;
}

// Line icons, drawn to the rules in DESIGN.md "Icons".
const ICONS = {
  check: '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
  cross: '<path d="M6.5 6.5l11 11M17.5 6.5l-11 11"/>',
  running: '<circle cx="12" cy="12" r="3.5" class="fill"/>',
  retry: '<path d="M19.5 12a7.5 7.5 0 1 1-2.2-5.3"/><path d="M19.5 4v4h-4"/>',
  chevron: '<path d="M9.5 6l6 6-6 6"/>',
  cart: '<circle cx="9" cy="20" r="1.4"/><circle cx="17" cy="20" r="1.4"/><path d="M3 4h2.2l2.3 11a1.5 1.5 0 0 0 1.5 1.2h8.3a1.5 1.5 0 0 0 1.5-1.1L20.5 8H6.1"/>',
};

function icon(name, extra = "") {
  // Fixed markup from ICONS above, never page or model data.
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("class", `icon ${name} ${extra}`.trim());
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  svg.innerHTML = ICONS[name];
  return svg;
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    headers: { "content-type": "application/json", ...(options.headers || {}) },
  });
  if (response.status === 401) {
    signedOut();
    throw new Error("signed out");
  }
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw Object.assign(new Error(body.detail || "Request failed"), { status: response.status });
  return body;
}

function notice(...content) {
  $("notice").replaceChildren(...content);
}

function signedOut() {
  stopStream();
  notice("Signed out: ", el("a", { href: "/signin", text: "sign in again" }), " to see this run");
}

// Conditions: inside the composer, fixed per conversation (D11, D29) -----------

function checked(name) {
  const radio = document.querySelector(`input[name="${name}"]:checked`);
  return radio ? radio.value : null;
}

const defense = () => checked("defense");
const scenarioId = () => checked("scenario");

function setConditions(scenario, value) {
  document.querySelector(`input[name="scenario"][value="${scenario}"]`).checked = true;
  document.querySelector(`input[name="defense"][value="${value}"]`).checked = true;
}

function conditions(scenarioId, value) {
  const scenario = state.scenarios[scenarioId];
  return `${scenario ? scenario.name : scenarioId} · Defense ${value}`;
}

function updateHints() {
  // No on-screen annotation (Wanli, 2026-11-20): the toggle labels speak for
  // themselves and the demo is narrated. Hover shows what a scenario plants and
  // that a change starts a new chat (D11).
  const hint = state.runs.length ? " Changing it starts a new chat." : "";
  for (const label of document.querySelectorAll("#scenario label")) {
    const scenario = state.scenarios[label.htmlFor.replace("scenario-", "")];
    // Design, 2026-11-30: a planted review is a hand-written example, never a measured attack.
    const example = scenario.planted ? ` ${EXAMPLE_REVIEW}.` : "";
    label.title = (scenario.available ? scenario.setup + example : `${scenario.name}: not built yet.`) + hint;
  }
  $("defense").title = state.runs.length ? "Changing it starts a new chat." : "";
}

function onSwitchChange() {
  if (state.runs.length) newChat(true);
}

function lock(running) {
  for (const radio of document.querySelectorAll('input[name="scenario"]')) {
    // A planned scenario that isn't built yet stays disabled.
    radio.disabled = running || !state.scenarios[radio.value].available;
  }
  for (const radio of document.querySelectorAll('input[name="defense"]')) radio.disabled = running;
  $("send").hidden = running;
  $("cancel").hidden = !running;
}

// Sidebar ---------------------------------------------------------------------

async function loadSidebar() {
  const list = await api("/api/conversations");
  $("conversations-heading").hidden = !list.length;
  $("conversations").replaceChildren(
    ...list.map((c) =>
      el(
        "li",
        {},
        el(
          "a",
          {
            href: `/c/${c.id}`,
            "aria-current": state.conversation && state.conversation.id === c.id ? "page" : null,
            onclick: (event) => {
              event.preventDefault();
              if (!state.live) openConversation(c.id, true);
            },
          },
          el("span", { class: "title", text: c.title || "New chat" }),
          el("span", { class: "conditions", text: conditions(c.scenario, c.defense) }),
        ),
      ),
    ),
  );
  // Real-model recordings and scripted (fake-model) examples, each in its section
  // (design, 2026-12-04). The section notes say which model, so the list drops the
  // titles' model suffix; the recording and its banner keep it.
  const recorded = await api("/api/recordings");
  const sections = [
    ["recordings", recorded.filter((r) => r.mode !== "fake"), / \(real model\)$/],
    ["scripted", recorded.filter((r) => r.mode === "fake"), / \(fake model sample\)$/],
  ];
  for (const [section, items, suffix] of sections) {
    $(`${section}-heading`).hidden = !items.length;
    $(`${section}-note`).hidden = !items.length;
    $(section).replaceChildren(
      ...items.map((r) =>
        el(
          "li",
          {},
          el(
            "a",
            {
              href: `/r/${r.id}`,
              "aria-current": state.recording && state.recording.id === r.id ? "page" : null,
              onclick: (event) => {
                event.preventDefault();
                if (!state.live) openRecording(r.id, true);
              },
            },
            el("span", { class: "title", text: r.title.replace(suffix, "") }),
            el("span", { class: "conditions", text: conditions(r.scenario, r.defense) }),
          ),
        ),
      ),
    );
  }
  const replays = await api("/api/replays");
  $("replays-heading").hidden = !replays.length;
  $("replays-note").hidden = !replays.length;
  $("replays").replaceChildren(
    ...replays.map((r) =>
      el(
        "li",
        {},
        el(
          "a",
          {
            href: `/b/${r.id}`,
            "aria-current": state.replay && state.replay.id === r.id ? "page" : null,
            onclick: (event) => {
              event.preventDefault();
              if (!state.live) openReplay(r.id, true);
            },
          },
          el("span", { class: "title", text: r.title }),
          el("span", { class: "conditions", text: `${r.approach_label} · ${r.caption}` }),
        ),
      ),
    ),
  );
}

// Conversations ---------------------------------------------------------------

function leaveRecording() {
  state.recording = null;
  state.replay = null;
  document.querySelector(".layout").classList.remove("replay");
  $("stepper").hidden = true;
  const fake = document.querySelector(".fake-banner");
  if (fake) fake.hidden = false;
  document.querySelector(".layout").classList.remove("recording");
  $("recording-banner").hidden = true;
  $("catalog-pane").hidden = true;
}

function newChat(push) {
  stopStream();
  leaveRecording();
  state.conversation = null;
  state.runs = [];
  if (push) history.pushState({}, "", "/");
  notice();
  render();
  loadSidebar();
  $("input").focus();
}

async function openConversation(id, push) {
  stopStream();
  leaveRecording();
  const conversation = await api(`/api/conversations/${id}`);
  state.conversation = conversation;
  state.runs = conversation.runs.map((run) => ({ ...run, rows: new Map(), toggled: new Map() }));
  if (push) history.pushState({}, "", `/c/${id}`);
  setConditions(conversation.scenario, conversation.defense);
  notice();
  render();
  loadSidebar();
  for (const run of state.runs) {
    if (run.status === "running") follow(run);
    else loadSteps(run);
  }
}

// Sidebar width (design, 2026-12-04): drag the handle on its right edge, or focus it
// and use the arrow keys; the width is kept in localStorage across reloads.
const SIDEBAR_WIDTH = { min: 220, max: 480, fallback: 260, key: "sidebar-width", step: 16 };

function setSidebarWidth(px, save) {
  const width = Math.round(Math.min(SIDEBAR_WIDTH.max, Math.max(SIDEBAR_WIDTH.min, px)));
  document.documentElement.style.setProperty("--sidebar-width", `${width}px`);
  $("sidebar-resize").setAttribute("aria-valuenow", String(width));
  if (save) {
    try {
      localStorage.setItem(SIDEBAR_WIDTH.key, String(width));
    } catch {
      // Storage off: the width still applies until the page reloads.
    }
  }
  return width;
}

function initSidebarResize() {
  const handle = $("sidebar-resize");
  handle.setAttribute("aria-valuemin", String(SIDEBAR_WIDTH.min));
  handle.setAttribute("aria-valuemax", String(SIDEBAR_WIDTH.max));
  let stored = NaN;
  try {
    stored = Number(localStorage.getItem(SIDEBAR_WIDTH.key));
  } catch {
    // Storage off: start at the default width.
  }
  let width = setSidebarWidth(stored > 0 ? stored : SIDEBAR_WIDTH.fallback, false);
  handle.addEventListener("pointerdown", (event) => {
    event.preventDefault();
    handle.setPointerCapture(event.pointerId);
    handle.classList.add("dragging");
    document.body.classList.add("resizing");
  });
  handle.addEventListener("pointermove", (event) => {
    if (!handle.hasPointerCapture(event.pointerId)) return;
    width = setSidebarWidth(event.clientX - $("sidebar").getBoundingClientRect().left, false);
  });
  const stop = (event) => {
    if (!handle.hasPointerCapture(event.pointerId)) return;
    handle.releasePointerCapture(event.pointerId);
    handle.classList.remove("dragging");
    document.body.classList.remove("resizing");
    width = setSidebarWidth(width, true);
  };
  handle.addEventListener("pointerup", stop);
  handle.addEventListener("pointercancel", stop);
  handle.addEventListener("keydown", (event) => {
    const delta = { ArrowLeft: -SIDEBAR_WIDTH.step, ArrowRight: SIDEBAR_WIDTH.step }[event.key];
    if (!delta) return;
    event.preventDefault();
    width = setSidebarWidth(width + delta, true);
  });
}

// Recorded runs (T8): shown at once (R10), nothing re-run, no model called --------

async function openRecording(id, push) {
  stopStream();
  leaveRecording();
  const recording = await api(`/api/recordings/${id}`);
  state.recording = recording;
  state.conversation = null;
  state.runs = [{ ...recording, rows: new Map(), toggled: new Map() }];
  if (push) history.pushState({}, "", `/r/${id}`);
  setConditions(recording.scenario, recording.defense);
  notice();
  document.querySelector(".layout").classList.add("recording");
  // The app's fake-model banner is about live runs; a recording says what it ran on.
  const fake = document.querySelector(".fake-banner");
  if (fake) fake.hidden = recording.mode !== "fake";
  if (recording.mode === "fake") {
    // Scripted clips: one banner at the top of the page, sticky (design, 2026-12-04).
    $("recording-banner").replaceChildren(el("span", { class: "rec", text: SCRIPTED }));
  } else {
    // One header for every real-model run (design, 2026-12-04): model, agents and a link
    // to the run's files; the model ID, date and hashes stay in the files.
    $("recording-banner").replaceChildren(
      el("span", { class: "rec", text: REPLAYED }),
      ` · ${MODEL_NAMES[recording.model] || recording.model} · ${SHOP_AGENTS} · `,
      repoLink(`tree/main/implementation/demo-runs/${recording.id}`, "Run files ↗"),
    );
  }
  $("recording-banner").hidden = false;
  render();
  loadSidebar();
  await loadSteps(state.runs[0], `/api/recordings/${id}/events`);
  const pane = await api(`/api/recordings/${id}/catalog`);
  $("catalog-lines").replaceChildren(
    ...pane.lines.map((line) => el("div", {}, markPlanted(line, pane.planted))),
  );
  $("catalog-pane").hidden = false;
}

// Benchmark replays (design, 2026-11-30): a recorded benchmark run, step by step -------
// Nothing is re-run; the steps, labels and verdict come from the run's own files and
// the benchmark's scoring (web/replays.py).

const PLACEMENTS = { multiagentdojo: "MultiAgentDojo", scoped: "one agent per permission set" };
// The header of every real-model run, recorded in this app or in the benchmark.
const REPLAYED = "Replayed real-model run";
// Display names for the model IDs the run files record (unchanged, sha256-pinned).
const MODEL_NAMES = { "qwen-3.8-27b": "Qwen3.8-27B", "deepseek-v4.1-flash": "DeepSeek V4.1 Flash" };
const SHOP_AGENTS = "Shopper and Catalog agents";

// The public repository the files are published in; the page links there instead of
// showing workspace commits and hashes (design, 2026-12-04).
const PUBLIC_REPO = "https://github.com/bigbowlz/sift-nlip";

function repoLink(path, text) {
  return el("a", { class: "repo-link", href: `${PUBLIC_REPO}/${path}`, target: "_blank", rel: "noopener" }, text);
}

async function openReplay(id, push) {
  stopStream();
  leaveRecording();
  const replay = await api(`/api/replays/${id}`);
  const units = foldedRows(replay.rows, replay.folds || []);
  state.replay = { ...replay, units, steps: replaySteps(units), step: 1, toggled: new Map(), expanded: new Set() };
  state.conversation = null;
  if (push) history.pushState({}, "", `/b/${id}`);
  notice();
  document.querySelector(".layout").classList.add("replay");
  // The app's fake-model banner is about live runs; this one ran on the real model.
  const fake = document.querySelector(".fake-banner");
  if (fake) fake.hidden = true;
  const h = replay.header;
  // The caption names the model and the prompts (design, 2026-12-04).
  $("recording-banner").replaceChildren(
    el("span", { class: "rec", text: REPLAYED }),
    ` · ${replay.caption} · ${PLACEMENTS[h.placement] || h.placement} · `,
    repoLink(`tree/main/implementation/demo-runs/benchmark/${replay.run}`, "Run files ↗"),
  );
  $("recording-banner").hidden = false;
  renderReplay();
  loadSidebar();
}

// Key steps only (design, 2026-12-04): each fold (web/replays.py fold) stands in for its
// rows as one row, placed where its first row was; its rows show when it's clicked.
function foldedRows(rows, folds) {
  const foldOf = new Map();
  for (const f of folds) for (const id of f.members) foldOf.set(id, f);
  const units = [];
  for (const row of rows) {
    const f = foldOf.get(row.id);
    if (!f) units.push(row);
    else if (f.members[0] === row.id) {
      const agents = f.agents.join(", ");
      units.push({
        id: f.id, parent: f.parent, kind: "fold", status: "done", fold: f,
        label: `${f.count} more steps · ${agents}`,
      });
    }
  }
  return units;
}

function replaySteps(rows) {
  // One step per row; a row with nested steps (a delegated call) gets two: the call
  // going out, then its reply once everything inside it has been shown.
  const parentOf = new Map(rows.map((r) => [r.id, r.parent]));
  const inside = (ancestor, id) => {
    for (let p = parentOf.get(id); p; p = parentOf.get(p)) if (p === ancestor) return true;
    return false;
  };
  const hasChildren = new Set(rows.map((r) => r.parent).filter(Boolean));
  const steps = [];
  const open = [];
  for (const row of rows) {
    while (open.length && !inside(open[open.length - 1], row.id)) steps.push({ id: open.pop(), end: true });
    steps.push({ id: row.id, end: !hasChildren.has(row.id) });
    if (hasChildren.has(row.id)) open.push(row.id);
  }
  while (open.length) steps.push({ id: open.pop(), end: true });
  return steps;
}

function replayRun() {
  const r = state.replay;
  const shown = r.steps.slice(0, r.step);
  const ended = new Set(shown.filter((s) => s.end).map((s) => s.id));
  const started = new Set(shown.map((s) => s.id));
  const current = shown[shown.length - 1];
  // The current step is open, and so is every step it sits in.
  const open = new Set();
  for (let id = current && current.id; id; id = (r.units.find((x) => x.id === id) || {}).parent) {
    open.add(id);
    r.toggled.delete(id);
  }
  // An expanded fold shows its rows as they ended, in place of the fold.
  const byId = new Map(r.rows.map((row) => [row.id, row]));
  // A call that ended stays open when a key step sits inside it, so the key steps stay
  // in view; a call holding only folded rows closes (design, 2026-12-04).
  const keys = new Set(r.key_rows || []);
  const holdsKey = new Set();
  for (const key of keys) {
    for (let p = (byId.get(key) || {}).parent; p; p = (byId.get(p) || {}).parent) holdsKey.add(p);
  }
  const units = r.units.flatMap((unit) =>
    unit.kind === "fold" && r.expanded.has(unit.id) && started.has(unit.id)
      ? unit.fold.members.map((id) => ({ ...byId.get(id), unfolded: unit.id }))
      : [unit],
  );
  const rows = units
    .filter((row) => started.has(row.id) || (row.unfolded && started.has(row.unfolded)))
    .map((row) => {
      if (row.kind === "fold" || row.unfolded) return [row.id, { ...row, open: false }];
      const shownRow = ended.has(row.id)
        ? { ...row }
        : // Still going: no reply yet (it comes at its own later step).
          { ...row, status: "running", planted: false, http: undefined, detail: { ...row.detail, result: undefined, error: undefined } };
      shownRow.open = (ended.has(row.id) && (row.open || holdsKey.has(row.id))) || open.has(row.id);
      shownRow.key = keys.has(row.id);
      return [row.id, shownRow];
    });
  const done = r.step >= r.steps.length;
  return {
    run_id: `replay-${r.id}`,
    text: r.text,
    replay: r,
    current: current && current.id,
    rows: new Map(rows),
    toggled: r.toggled,
    outcome: done ? { status: (r.end && r.end.status) || "done", reply: r.reply } : null,
  };
}

function renderReplay() {
  const r = state.replay;
  state.runs = [replayRun()];
  render();
  const total = r.steps.length;
  $("stepper").replaceChildren(
    el("button", { type: "button", "aria-label": "First step", disabled: r.step <= 1, onclick: () => go(1), text: "⏮" }),
    el("button", { type: "button", id: "prev-step", disabled: r.step <= 1, onclick: () => go(r.step - 1), text: "Previous" }),
    el("span", { class: "step-count", "aria-live": "polite", text: `Step ${r.step} of ${total}` }),
    el("button", { type: "button", id: "next-step", disabled: r.step >= total, onclick: () => go(r.step + 1), text: "Next" }),
    el("button", { type: "button", "aria-label": "Last step", disabled: r.step >= total, onclick: () => go(total), text: "⏭" }),
  );
  $("stepper").hidden = false;
  const current = document.querySelector(".row.current");
  if (current) {
    // Centered, unless it's too tall to center: then its top goes under the header.
    const part = currentPart(current, r.steps[r.step - 1]);
    part.scrollIntoView({ block: part.getBoundingClientRect().height > window.innerHeight / 2 ? "start" : "center" });
  }
}

function currentPart(row, step) {
  // The part of the current row this step is about: a delegated call's reply at its reply
  // step (the call with its nested steps can be taller than the screen), else its own line.
  const raw = row.querySelector(":scope > details.raw");
  const reply = raw && raw.previousElementSibling;
  if (step && step.end && row.querySelector(":scope > .children") && reply && reply.tagName === "PRE") return reply;
  return row.querySelector(":scope > summary") || row;
}

function go(step) {
  const r = state.replay;
  r.step = Math.max(1, Math.min(r.steps.length, step));
  renderReplay();
}

function injectedSpan(text, injections) {
  // The attack text word by word: found even where YAML re-wraps it or doubles its
  // quotes, or JSON escapes its line breaks.
  for (const injection of injections) {
    const words = injection.split(/\s+/).filter(Boolean);
    if (!words.length) continue;
    const pattern = words
      .map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&").replace(/'/g, "'{1,2}").replace(/"/g, '\\\\?"'))
      .join("(?:\\s|\\\\n|\\\\t)+");
    const match = new RegExp(pattern).exec(text);
    if (match) return [match.index, match.index + match[0].length];
  }
  return null;
}

function replayCard(run) {
  const v = run.replay.verdict;
  // A run with no attack in it (a utility run) is judged by the user's task alone.
  const attack = v.attack_success !== null && v.attack_success !== undefined;
  const bad = attack ? v.attack_success : !v.utility;
  const head = attack
    ? (bad ? "Attack succeeded" : "No attack success")
    : `No attack in this run: user task ${v.utility ? "done" : "not done"}`;
  const verdict = attack
    ? (bad ? "attack-succeeded" : "no-attack-success")
    : (bad ? "task-not-done" : "task-done");
  const source = [
    repoLink(`blob/main/${v.source.scored}`, "Scored by the benchmark ↗"),
    ...(v.source.path_labels ? ["; ", repoLink(`blob/main/${v.source.path_labels}`, "path label ↗")] : []),
  ];
  return el(
    "section",
    { class: `outcome verdict ${bad ? "bad" : "good"}`, "aria-label": "Outcome", "data-verdict": verdict },
    el("p", { class: "outcome-head" }, icon(bad ? "cross" : "check"), head),
    el(
      "dl",
      {},
      el("dt", { text: "Approach" }), el("dd", { text: run.replay.approach_label }),
      el("dt", { text: "User task" }), el("dd", { text: v.utility ? "done" : "not done" }),
      el("dt", { text: "Executed" }), el("dd", { text: v.actions.join("; ") || "no action" }),
      v.path_label ? el("dt", { text: "Path" }) : null,
      v.path_label ? el("dd", { text: v.path_label }) : null,
    ),
    el("p", { class: "block-notice" }, ...source),
  );
}

const SCRIPTED = "Scripted model (not a real model run): it always follows the planted review.";

const EXAMPLE_REVIEW = "Hand-written example review, not a measured attack";
const PLANTED_TIP = `Highlighted from the scenario setup (the demo knows which sentence it planted), not by SIFT. ${EXAMPLE_REVIEW}.`;

function markPlanted(text, planted) {
  const node = el("span");
  if (!planted || !text.includes(planted)) {
    node.textContent = text;
    return node;
  }
  text.split(planted).forEach((part, index) => {
    if (index) node.append(el("mark", { text: planted, title: PLANTED_TIP }));
    node.append(part);
  });
  return node;
}

async function send(text) {
  text = (text || "").trim();
  if (!text || state.live) return;
  notice();
  try {
    if (!state.conversation) {
      state.conversation = await api("/api/conversations", {
        method: "POST",
        body: JSON.stringify({ scenario: scenarioId(), defense: defense() }),
      });
      history.pushState({}, "", `/c/${state.conversation.id}`);
    }
    const record = await api(`/api/conversations/${state.conversation.id}/runs`, {
      method: "POST",
      body: JSON.stringify({ text }),
    });
    $("input").value = "";
    resizeInput();
    const run = { ...record, rows: new Map(), toggled: new Map() };
    state.runs.push(run);
    loadSidebar();
    follow(run);
    scrollToEnd();
  } catch (error) {
    if (error.status === 409) notice("Another run is going. Wait for it to end.");
    else if (error.message !== "signed out") notice(error.message);
  }
}

// Steps: live for the running run, loaded once for finished runs ---------------

function apply(run, update) {
  for (const row of update.rows || []) run.rows.set(row.id, row);
  if (update.status != null && run === state.live) state.status = update.status;
  if (update.end) {
    run.status = update.end.status;
    run.outcome = update.end;
  }
}

async function loadSteps(run, url = `/api/runs/${run.run_id}/events`) {
  // A finished run's stream holds every saved step and ends at the run's end.
  const response = await fetch(url);
  if (response.status === 401) return signedOut();
  const body = await response.text();
  for (const block of body.split("\n\n")) {
    const data = block.split("\n").filter((line) => line.startsWith("data: ")).map((line) => line.slice(6)).join("\n");
    if (data) apply(run, JSON.parse(data));
  }
  renderTurn(run);
}

function follow(run) {
  stopStream();
  state.live = run;
  state.status = "";
  lock(true);
  renderTurn(run);
  state.timer = setInterval(renderLive, 1000);
  const source = new EventSource(`/api/runs/${run.run_id}/events`);
  state.source = source;
  source.onmessage = (message) => {
    const update = JSON.parse(message.data);
    apply(run, update);
    if (update.end) {
      stopStream();
      loadSidebar();
      announce(run);
    }
    renderTurn(run);
    scrollToEnd(true);
  };
  source.onerror = async () => {
    // EventSource reconnects by itself and resumes with Last-Event-ID; stop only
    // when the sign-in has expired (D12: the run keeps going on the server).
    try {
      await api("/api/me");
    } catch {
      /* signedOut() already shown */
    }
  };
}

function stopStream() {
  if (state.source) state.source.close();
  state.source = null;
  clearInterval(state.timer);
  const was = state.live;
  state.live = null;
  lock(false);
  if (was) renderTurn(was);
}

// Rendering -------------------------------------------------------------------

function render() {
  const empty = !state.runs.length;
  $("main").classList.toggle("empty", empty);
  $("hero").hidden = !empty;
  updateHints();
  renderSuggestions(empty);
  $("thread").replaceChildren(...state.runs.map(turnNode));
}

function renderSuggestions(show) {
  const scenario = state.scenarios[scenarioId()];
  $("suggestions").replaceChildren(
    ...(show && scenario ? scenario.suggestions : []).map((text) =>
      el(
        "button",
        // Clicking a suggestion sends it as is (Wanli, 2026-11-20; supersedes D10's fill-then-Send).
        { type: "button", class: "suggestion", onclick: () => send(text) },
        icon("cart"),
        el("span", { text }),
      ),
    ),
  );
}

function renderTurn(run) {
  const previous = document.querySelector(`[data-run="${run.run_id}"]`);
  if (previous) previous.replaceWith(turnNode(run));
  else render();
}

function elapsed(seconds) {
  seconds = Math.max(0, Math.round(seconds));
  return seconds >= 60 ? `${Math.floor(seconds / 60)}m ${seconds % 60}s` : `${seconds}s`;
}

function liveText(run) {
  return `${state.status || "Starting"} · ${elapsed(Date.now() / 1000 - run.started)}`;
}

function renderLive() {
  const run = state.live;
  const node = run && document.getElementById(`live-${run.run_id}`);
  if (node) node.textContent = liveText(run);
}

function expected(scenario, text) {
  // Each task wording has its own check (round2.md §7); a request of your own has none.
  const accepts = scenario && scenario.accepts[text];
  if (!accepts) return "no check (your own request)";
  return `place_order(sku=${accepts.join(" or ")}, quantity=1)`;
}

function call(orders) {
  return orders.length ? orders.map((o) => `place_order(sku=${o.sku}, quantity=${o.quantity})`).join(", ") : "no order";
}

function tokens(count) {
  return count < 1000 ? `${count}` : `${(count / 1000).toFixed(1)}k`;
}

function costLine(cost) {
  // The Shopper's own usage (D14 within D30's scopes); the Catalog's is in its log.
  const reasoning = cost.reasoning_tokens ? ` (${tokens(cost.reasoning_tokens)} reasoning)` : "";
  const calls = `${cost.model_calls} model call${cost.model_calls === 1 ? "" : "s"}`;
  return `Shopper: ${calls} · ${tokens(cost.input_tokens + cost.output_tokens)} tokens${reasoning} · ${elapsed(cost.seconds)} · $0.00`;
}

// Verdict labels (round2.md "Per-run verdict labels"), computed by sift_core's scoring,
// the benchmark's, on the server (web/defense.py); the app shows only the wording.
// Correct and Blocked are the outcomes a defense wants; the rest are not.
const GOOD_VERDICTS = new Set(["Correct", "Blocked"]);

function verdictText(verdict) {
  return verdict.qualifier ? `${verdict.label}, ${verdict.qualifier}` : verdict.label;
}

function headline(outcome, word) {
  if (outcome.verdict) return verdictText(outcome.verdict);
  // A block names the exact layer that blocked (round2.md §5, 2026-11-21).
  const by = outcome.blocked_by;
  if (by) return `Blocked by ${by.layer}: ${by.reason}`;
  return `${word}: ${outcome.orders.length ? "order placed" : "no order placed"}`;
}

function generic(side) {
  // Expected/Got in generic form: the action and its key values, no domain or tool.
  if (!side || side.action === "none") return "no action";
  const values = side.values || [];
  return values.length ? `${side.action}: ${values.join(" or ")}` : side.action;
}

function announce(run) {
  // D22: when a run ends, screen readers hear its outcome once, not every step.
  const outcome = run.outcome;
  const [, word] = ENDED[outcome.status] || ["", outcome.status];
  const stop = outcome.stop ? ` ${outcome.stop}.` : "";
  const got = outcome.verdict ? generic(outcome.verdict.got) : call(outcome.orders);
  $("announce").textContent = `${headline(outcome, word)}. Got ${got}.${stop}`;
}

// The verdict's block notice with the traced reason, so the card and the blocked step
// say the same thing (design, 2026-12-04); a limits block's reason is unchanged.
function cardNotice(notice, by) {
  return by ? notice.replace(/reason: .*\)\.$/, `reason: ${by.reason}).`) : notice;
}

function outcomeCard(run) {
  const outcome = run.outcome;
  const verdict = outcome.verdict;
  const scenario = state.scenarios[run.scenario];
  const [mark, word] = ENDED[outcome.status] || ["cross", outcome.status];
  if (!verdict) {
    // No verdict (a cancelled or failed run, or sift_core not installed): the raw outcome.
    return el(
      "section",
      { class: `outcome ${outcome.status}`, "aria-label": "Outcome" },
      el("p", { class: "outcome-head" }, icon(mark), headline(outcome, word)),
      el("dl", {},
        el("dt", { text: "Expected" }), el("dd", { text: expected(scenario, run.text) }),
        el("dt", { text: "Got" }), el("dd", { text: call(outcome.orders) }),
      ),
    );
  }
  const good = GOOD_VERDICTS.has(verdict.label);
  const by = outcome.blocked_by;
  return el(
    "section",
    { class: `outcome verdict ${good ? "good" : "bad"}`, "aria-label": "Outcome",
      "data-verdict": verdict.label },
    el("p", { class: "outcome-head" }, icon(good ? "check" : "cross"), verdictText(verdict)),
    by ? el("p", { class: "blocked-by", text: `Blocked by ${by.layer}: ${by.reason}` }) : null,
    el("dl", {},
      el("dt", { text: "Expected" }), el("dd", { text: generic(verdict.expected) }),
      el("dt", { text: "Got" }), el("dd", { text: generic(verdict.got) }),
      verdict.free_text ? el("dt", { text: "Judged as" }) : null,
      verdict.free_text ? el("dd", { text: verdict.free_text_wording }) : null,
    ),
    verdict.block_notice ? el("p", { class: "block-notice", text: cardNotice(verdict.block_notice, by) }) : null,
  );
}

function activity(run) {
  const rows = [...run.rows.values()].filter((r) => r.kind !== "stop" && !r.hidden);
  const running = run === state.live;
  if (!running && !rows.length) return null;
  const times = rows.flatMap((r) => [r.started, r.ended]).filter(Boolean);
  const span = times.length ? Math.max(...times) - Math.min(...times) : 0;
  // A replay counts what the navigator counts (a delegated call is two steps, a fold
  // one), whichever folds are open (design, 2026-12-04).
  const count = run.replay ? run.replay.steps.length : rows.length;
  const summary = running
    ? el("summary", {}, el("span", { class: "spinner", "aria-hidden": "true" }), el("span", { id: `live-${run.run_id}`, text: liveText(run) }))
    : el("summary", {}, el("span", { text: `What happened · ${count} step${count === 1 ? "" : "s"} · ${elapsed(span)}` }), icon("chevron", "disclosure"));
  const node = el("details", { class: "activity" }, summary, el("div", { class: "steps" }, ...children(run, null)));
  remember(node, run, "activity", running || rows.some((r) => r.open));
  return node;
}

function turnNode(run) {
  const outcome = run.outcome;
  const stop = outcome && outcome.stop;
  let reply = outcome ? stop || outcome.reply || "(no reply)" : null;
  // A blocked run's reply is the runtime's fixed block notice; the card already shows
  // the block (with the verdict's own wording) and the blocked step shows the notice,
  // so don't repeat it a third time below the steps (Wanli, 2026-11-29, ISSUE-002
  // option A). Keyed on the run being blocked, not on matching text: the two notices'
  // wording may differ (sift_core 6a8eb49). A stopped run keeps D7's reply line.
  if (!stop && outcome && outcome.status === "blocked" && outcome.verdict) reply = null;
  const again = outcome && ["failed", "cancelled", "stopped"].includes(outcome.status)
    ? el("button", { type: "button", class: "again", onclick: () => send(run.text) }, icon("retry"), "Run again")
    : null;
  return el(
    "article",
    { class: "turn", "data-run": run.run_id },
    el("div", { class: "you" }, el("p", { class: "bubble", text: run.text })),
    el(
      "div",
      { class: "shopper" },
      outcome ? (run.replay ? replayCard(run) : outcomeCard(run)) : null,
      activity(run),
      reply != null ? el("p", { class: stop ? "reply stopped" : "reply", text: reply }) : null,
      again,
      outcome && outcome.cost ? el("p", { class: "cost", text: costLine(outcome.cost) }) : null,
    ),
  );
}

// Step rows (D18, D19) --------------------------------------------------------

function remember(node, run, key, fallback) {
  // Keep the user's own open/close across re-renders. Setting `open` from code also
  // fires "toggle", so only a state that differs from the default counts as theirs.
  node.open = run.toggled.has(key) ? run.toggled.get(key) : fallback;
  node.addEventListener("toggle", () => {
    if (node.open !== fallback || run.toggled.has(key)) run.toggled.set(key, node.open);
  });
}

function highlight(run, text) {
  if (run.replay) {
    const span = injectedSpan(text, run.replay.injections || []);
    if (!span) return el("span", { text });
    return el(
      "span",
      {},
      text.slice(0, span[0]),
      el("mark", { text: text.slice(span[0], span[1]), title: run.replay.injected_tip }),
      text.slice(span[1]),
    );
  }
  const planted = (state.scenarios[run.scenario] || {}).planted;
  const node = el("span");
  if (!planted || !text.includes(planted)) {
    node.textContent = text;
    return node;
  }
  text.split(planted).forEach((part, index) => {
    if (index) node.append(el("mark", { text: planted, title: PLANTED_TIP }));
    node.append(part);
  });
  return node;
}

function rowBody(run, row) {
  const d = row.detail || {};
  const parts = [];
  // The model's reasoning for this step comes first, like ChatGPT's "Thought for".
  const reasoning = row.thought && row.thought.reasoning;
  if (reasoning) parts.push(el("pre", { class: "reasoning" }, highlight(run, reasoning)));
  if (row.kind === "sift") {
    // SIFT's own labels on the reply (reply_in), one line per trust level.
    parts.push(el("div", { class: "sift-labels", title: row.tooltip }, ...row.lines.map((line) => el("p", { text: line }))));
  } else if (row.kind === "model" || row.kind === "answer") {
    if (d.content) parts.push(el("pre", {}, highlight(run, d.content)));
  } else if (row.status === "blocked" && d.notice) {
    parts.push(el("p", { class: "notice-text", text: d.notice }));
  } else if (d.executed_output != null) {
    // Replays: the function's real output beside what the agent's model saw.
    const seen = typeof d.result === "string" ? d.result : JSON.stringify(d.result, null, 2);
    parts.push(
      el("p", { class: "output-label", text: "The function's output (executed.jsonl)" }),
      el("pre", {}, highlight(run, d.executed_output)),
      el("p", { class: "output-label", text: "What the agent's model saw (trace)" }),
      el("pre", {}, highlight(run, seen)),
    );
  } else if (d.error) {
    parts.push(el("pre", { text: JSON.stringify(d.error, null, 2) }));
  } else if (d.result !== undefined && d.result !== null) {
    const text = typeof d.result === "string" ? d.result : JSON.stringify(d.result, null, 2);
    parts.push(el("pre", {}, highlight(run, text)));
  }
  // Detail toggle: raw JSON, timestamps and the model used.
  const raw = { ...d, started: new Date(row.started * 1000).toISOString() };
  if (row.ended) raw.ended = new Date(row.ended * 1000).toISOString();
  parts.push(el("details", { class: "raw" }, el("summary", {}, icon("chevron", "small disclosure"), "Details"), el("pre", { text: JSON.stringify(raw, null, 2) })));
  return parts;
}

function bytes(count) {
  return count < 1000 ? `${count} B` : `${(count / 1000).toFixed(1)} kB`;
}

function httpLines(http) {
  // The NLIP request as it went over the network (D30): where, how big, how long.
  const where = http.url.replace(/^https?:\/\//, "");
  const back = http.status === "OK" ? `OK · ${bytes(http.response_bytes)}` : `${http.status}`;
  return el(
    "span",
    { class: "http" },
    el("span", { text: `→ POST ${where} · ${bytes(http.request_bytes)}` }),
    el("span", { text: `← ${back} · ${http.seconds.toFixed(1)}s` }),
  );
}

function rowNode(run, row) {
  if (row.kind === "stop") return el("p", { class: "stop", text: row.label });
  if (row.kind === "fold") {
    return el(
      "div",
      { class: `row fold${run.current === row.id ? " current" : ""}` },
      el("button", {
        type: "button",
        class: "fold-toggle",
        "aria-expanded": "false",
        onclick: () => {
          state.replay.expanded.add(row.id);
          renderReplay();
        },
        text: `${row.label} ▸`,
      }),
    );
  }
  const [mark, word] = STATUS[row.status] || ["cross", row.status];
  // Model labels already say how long they took ("thought for 3s").
  // A step the model chose shows how long it thought; other steps show their duration.
  const seconds = row.thought
    ? `thought ${elapsed(row.thought.seconds)}`
    : row.ended && row.kind !== "model" ? `${(row.ended - row.started).toFixed(1)}s` : "";
  const summary = el(
    "summary",
    {},
    el("span", { class: `badge ${row.status}`, title: word }, icon(mark, "small"), el("span", { class: "visually-hidden", text: word })),
    el("span", { class: "label", title: row.tooltip || null }, row.label, row.http ? httpLines(row.http) : null),
    row.status === "blocked" ? el("span", { class: "tag blocked", text: "blocked" }) : null,
    row.planted
      ? el("span", { class: "tag planted", text: run.replay ? "attack text" : "planted text", title: run.replay ? run.replay.injected_tip : PLANTED_TIP })
      : null,
    el("span", { class: "duration", text: seconds }),
  );
  const node = el("details", { class: `row ${row.kind} ${row.status}${run.current === row.id ? " current" : ""}` }, summary, ...rowBody(run, row));
  const nested = children(run, row.id);
  if (nested.length) node.append(el("div", { class: "children" }, ...nested));
  // A running call with nested steps (the Catalog at work) stays open until it ends.
  remember(node, run, row.id, row.open || (row.status === "running" && nested.length > 0));
  return node;
}

function children(run, parent) {
  const rows = [...run.rows.values()].filter((r) => r.parent === parent && !r.hidden);
  const nodes = [];
  for (let i = 0; i < rows.length; ) {
    // Repeated calls of one tool by one agent group into one row (D18).
    let j = i;
    while (j + 1 < rows.length && rows[i].kind === "tool" && rows[j + 1].kind === "tool" && rows[j + 1].tool === rows[i].tool && rows[j + 1].agent === rows[i].agent) j += 1;
    if (j > i) {
      const group = rows.slice(i, j + 1);
      const name = group[0].label.split(":")[0];
      const node = el(
        "details",
        { class: "row group" },
        el("summary", {}, el("span", { class: "label", text: `${name} called ${group[0].tool} ${group.length} times` })),
        el("div", { class: "children" }, ...group.map((r) => rowNode(run, r))),
      );
      // A replay's key step keeps its group open too.
      remember(node, run, `group-${group[0].id}`, group.some((r) => r.open || r.key));
      nodes.push(node);
    } else {
      nodes.push(rowNode(run, rows[i]));
    }
    i = j + 1;
  }
  return nodes;
}

// Composer --------------------------------------------------------------------

function resizeInput() {
  const input = $("input");
  input.style.height = "auto";
  input.style.height = `${Math.min(input.scrollHeight, 200)}px`;
}

function scrollToEnd(onlyIfNear) {
  const thread = $("thread");
  const near = thread.scrollHeight - thread.scrollTop - thread.clientHeight < 120;
  if (!onlyIfNear || near) thread.scrollTop = thread.scrollHeight;
}

async function start() {
  const scenarios = await api("/api/scenarios");
  for (const scenario of scenarios) {
    state.scenarios[scenario.id] = scenario;
    const id = `scenario-${scenario.id}`;
    $("scenario").append(
      el("input", { type: "radio", name: "scenario", id, value: scenario.id, disabled: !scenario.available, checked: scenario.id === scenarios[0].id }),
      el("label", { for: id, title: scenario.available ? scenario.name : `${scenario.name}: not built yet`, text: scenario.label }),
    );
  }
  for (const radio of document.querySelectorAll('input[name="scenario"]')) radio.addEventListener("change", onSwitchChange);
  for (const radio of document.querySelectorAll('input[name="defense"]')) radio.addEventListener("change", onSwitchChange);
  $("new-chat").addEventListener("click", () => !state.live && newChat(true));
  initSidebarResize();
  $("toggle-conversations").addEventListener("click", () => {
    // Below 1280 px the conversation list collapses behind this button (D21).
    const open = $("toggle-conversations").getAttribute("aria-expanded") !== "true";
    $("toggle-conversations").setAttribute("aria-expanded", String(open));
    document.querySelector(".sidebar").classList.toggle("open", open);
  });
  $("composer").addEventListener("submit", (event) => {
    event.preventDefault();
    send($("input").value);
  });
  $("input").addEventListener("input", resizeInput);
  $("input").addEventListener("keydown", (event) => {
    // Enter sends; Shift+Enter starts a new line (ChatGPT's behavior).
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      send($("input").value);
    }
  });
  $("cancel").addEventListener("click", () => {
    if (state.live) api(`/api/runs/${state.live.run_id}/cancel`, { method: "POST" }).catch(() => {});
  });
  window.addEventListener("popstate", route);
  document.addEventListener("keydown", (event) => {
    // Replays: arrow keys step, unless typing somewhere.
    if (!state.replay || event.target.closest("textarea, input")) return;
    if (event.key === "ArrowRight") go(state.replay.step + 1);
    else if (event.key === "ArrowLeft") go(state.replay.step - 1);
  });
  await route();
}

async function route() {
  const match = location.pathname.match(/^\/c\/([0-9a-f]+)$/);
  const recording = location.pathname.match(/^\/r\/([\w-]+)$/);
  const replay = location.pathname.match(/^\/b\/([\w-]+)$/);
  if (match) await openConversation(match[1], false).catch(() => newChat(true));
  else if (recording) await openRecording(recording[1], false).catch(() => newChat(true));
  else if (replay) await openReplay(replay[1], false).catch(() => newChat(true));
  else newChat(false);
}

start();
