// Ink Pad page app: hash routes #/ (sheet list) and #/sheet/<id>. No build step.

const W = 1240;
const H = 1754;
const MAX_LIVE = 6;
const PEN_SIZES = { thin: 3, medium: 6, thick: 10 };
const ERASE_RADIUS = 16;
const TEXT_SIZES = { thin: 24, medium: 32, thick: 44 }; // typed text uses the three pen sizes (agent ADR 0024)
const MAX_TEXT = 300; // code points in one typed answer
const TAP_PX = 10; // a tap moves no more than this, in CSS pixels
const TAP_MS = 300; // a finger tap lasts no longer than this
const TEXT_FONT = '"Ink Pad Text", "Ink Pad Bengali", "DejaVu Sans", sans-serif'; // the served fonts (app.css @font-face)
const MAX_POINTS = 5000; // the server rejects longer strokes
const DRAW_POINTS = 32; // most points in one draw message (the server's limit)
const PROVISIONAL_MS = 4000; // a provisional stroke with no add by then is dropped (agent ADR 0016)
const COLORS = { black: "#111111", blue: "#1a4fd6", red: "#c00000" };
const PEN_NAMES = { black: "Black pen", blue: "Blue pen", red: "Red pen" };
const MARK_COLOR = "rgba(255, 23, 68, 0.85)";
// Scratch-out detection (agent ADR 0013): a zigzag along one axis over existing ink.
const SCRATCH_MIN_LEGS = 5; // legs between direction reversals (4 reversals)
const SCRATCH_MIN_LEG = 20; // a reversal needs this much travel back along the axis, in page units
const SCRATCH_MIN_MEAN_LEG = 55; // legs of small cursive (letters 20 to 40 high) average under 50; a scratch-out over a word is longer
const SCRATCH_AXIS_DEG = 30; // a leg counts as on-axis within this angle of the main direction
const SCRATCH_AXIS_SHARE = 0.8; // share of legs that must be on-axis
const SCRATCH_COVER = 0.5; // share of a stroke's points inside the swept box for it to be a target
const SCRATCH_PAD = 12; // the swept box grows by this much on every side
const SCRATCH_INK = 0.3; // share of the stroke's own points that must lie inside the padded box of the strokes it erases (issue 53)
const SCRATCH_LOG_POINTS = 1000; // a scratch log line holds at most this many points, so it stays well under 16 KiB

/** @typedef {"black" | "blue" | "red"} PenColor */
/** @typedef {{ id: string, kind?: "stroke", color: PenColor, width: number, points: number[][] }} Stroke */
/** A typed answer: baseline-left at x, y in page units, size 24, 32 or 44 (agent ADR 0024). */
/** @typedef {{ id: string, kind: "text", color: PenColor, size: number, x: number, y: number, text: string }} TextItem */
/** An entry of a page's ink list; a kind this client does not know is skipped, never drawn. */
/** @typedef {Stroke | TextItem} Item */
/** @typedef {{ kind: "stroke", points: number[][], width?: number } | { kind: "label", x: number, y: number, text: string, size?: number }} Mark */
/** One Undo or Redo entry: something this device did. */
/** An edit holds the new item in strokes and the item it replaced in old. */
/** @typedef {{ type: "add" | "erase" | "edit", pageId: string, strokes: Item[], old?: Item }} Step */
/**
 * An op on the socket. From this device it carries an op id; forwarded ops from others do not.
 * @typedef {{ type: "add" | "restore", op?: string, after?: string, page: string, stroke: Item } | { type: "erase", op?: string, after?: string, page: string, id: string }} OpMsg
 */
/** New points of a stroke being written, sent per frame and never saved: `first` is the index of points[0]. */
/** @typedef {{ type: "draw", page: string, id: string, color: PenColor, width: number, first: number, points: number[][] }} DrawMsg */
/** @typedef {{ stroke: Stroke, timer: number }} Provisional */
/**
 * @typedef {object} PageState
 * @property {string} id
 * @property {string} sheetId
 * @property {string | null} background
 * @property {Item[]} strokes
 * @property {string | null} editing id of the text item being edited, left out of the drawing meanwhile
 * @property {Set<string>} erased ids of strokes erased on this page, so a late add stays out
 * @property {boolean} loaded
 * @property {object | null} loading token of the ink GET in flight
 * @property {OpMsg[] | null} buffer forwarded ops, and own ops acked, while that GET was in flight
 * @property {Stroke | null} active the stroke being written
 * @property {Map<string, Provisional>} prov another device's strokes still being written, by stroke id
 * @property {(() => void) | null} onGone
 * @property {boolean} dropped
 * @property {HTMLElement | null} el
 * @property {HTMLCanvasElement | null} canvas
 * @property {HTMLImageElement | null} img
 * @property {HTMLElement | null} caption
 * @property {HTMLAudioElement[]} audio the audio elements of the bars on this page while it is shown (agent ADR 0027)
 * @property {Hint[]} hints this page's hints in file order
 * @property {Hint | null} openHint the open one, at most one on the whole sheet (toggleHint)
 * @property {Sound[]} sounds this page's sounds in file order
 * @property {{ el: HTMLElement, sizes: ResizeObserver } | null} layer what shows the hints and sounds, null when the page has none
 * @property {Set<string>} panels the audio bars, recorder and camera panels this page has, as kind and id (addPanels)
 * @property {(() => void)[]} recorders what lets go of this page's recorder and camera panels (a recording, the microphone, uploads)
 */
/**
 * @typedef {object} Session
 * @property {string} id
 * @property {PageState[]} pages
 * @property {Record<string, Mark[]>} marks
 * @property {Placed} placed the audio items, recorders, cameras, hints and sounds on the pages, in step with the server (agent ADR 0079)
 * @property {number} speed the playback speed of every audio bar on the sheet, 1 whenever it is opened
 * @property {{ id: string, slow: boolean, until: number } | null} heard the sound played last and when it stopped (ms): played again soon, it changes its speed
 * @property {PenColor | "eraser" | "text"} tool
 * @property {PenColor} color the selected pen colour, also while the eraser or Text is chosen
 * @property {boolean} marksOn
 * @property {Step[]} undo
 * @property {Step[]} redo
 * @property {Set<PageState>} visible
 * @property {IntersectionObserver | null} observer
 * @property {boolean} live the socket is open and its first message arrived
 * @property {string | null} refused why the server refused this device's last op
 * @property {HTMLElement} list the element holding the page slots
 * @property {(msg: OpMsg | DrawMsg) => void} send
 * @property {() => void} refreshTools
 * @property {() => void} stopLive
 * @property {() => void} leave saves the position at once and stops watching the scroll (agent ADR 0029)
 * @property {boolean} readOnly a public sheet of the admin's: no socket, no tools, nothing written (agent ADR 0034)
 */

/** @typedef {{ id: string, background: string | null }} PageReply */
/** @typedef {{ id: string, page: string, x: number, y: number, label: string | null, file: string }} AudioItem */
/** @typedef {{ id: string, page: string, boxes: [number, number, number, number][], text: string }} HintItem */
/** A hint as its page shows it (spec #200): the label is in the page only while the hint is open. */
/** @typedef {{ item: HintItem, button: HTMLButtonElement, label: HTMLElement }} Hint */
/** @typedef {{ id: string, page: string, box: [number, number, number, number], side: "left" | "right", file: string }} SoundItem */
/** @typedef {{ item: SoundItem, button: HTMLButtonElement }} Sound */
/** A finger or mouse press; `page`: the page it is on, null for a panel or anywhere else; `hold`: a mouse pen press on a hint or a sound, no ink until it has `moved`; `barred`: never a tap. */
/** @typedef {{ page: PageState | null, x: number, y: number, t: number, moved: boolean, hold: boolean, barred: boolean }} Press */
/** @typedef {{ page: string, y: number }} Position */
/** @typedef {"de" | "en"} RecorderLang */
/** @typedef {{ file: string, lang?: RecorderLang, recorded?: string, seconds?: number, text?: string, error?: string }} Recording */
/** @typedef {{ id: string, page: string, x: number, y: number, label: string | null, lang: RecorderLang, state: "none" | "transcribing" | "done" | "failed", recording?: Recording }} RecorderItem */
/** @typedef {{ id: string, state: RecorderItem["state"], recorded?: string, text?: string, error?: string, seconds?: number }} RecorderMsg */
/** @typedef {{ id: string, file: string, uploaded: string, w: number, h: number }} PhotoItem */
/** @typedef {{ id: string, page: string, x: number, y: number, label: string | null, photos: PhotoItem[] }} CameraItem */
/** @typedef {{ id: string, name: string, pages: PageReply[], marks?: Record<string, Mark[]>, audio?: AudioItem[], recorders?: RecorderItem[], cameras?: CameraItem[], hints?: HintItem[], sounds?: SoundItem[], folder?: string | null, position?: Position | null, readOnly?: boolean }} SheetReply */
/** @typedef {{ id: string, name: string, updated: string, pageCount: number, folder: string | null, public?: boolean, state?: string, answeredPages?: number }} SheetSummary */
/** @typedef {{ id: string, name: string, created: string, public?: boolean, parent?: string }} FolderRow */
/** The admin's public sheets and folders as a member's list shows them (agent ADR 0034). */
/** @typedef {{ id: string, name: string, updated: string, pageCount: number }} PublicSheet */
/** A public folder with everything below it, each level with the admin's saved order (agent ADR 0056). */
/** @typedef {{ id: string, name: string, created: string, order: string[], folders: PublicFolder[], sheets: PublicSheet[] }} PublicFolder */
/** @typedef {{ folders: PublicFolder[], sheets: PublicSheet[] }} PublicReply */
/** @typedef {{ main: string[], folders: Record<string, string[]> }} OrderReply */
/** @typedef {{ id: string, name: string, created: string }} Notebook */
/** @typedef {{ id: string, stamp: string, folder?: FolderRow, sheet?: SheetSummary }} ListItem */
/** @typedef {{ strokes: Item[], erased: string[], rev: number }} InkReply */

class ApiError extends Error {
  /** @param {string} message @param {number} status */
  constructor(message, status) {
    super(message);
    this.status = status;
  }
}

/**
 * @param {string} method
 * @param {string} path
 * @param {unknown} [body]
 * @param {Record<string, string>} [headers] sent besides Content-Type
 * @returns {Promise<unknown>}
 */
async function api(method, path, body, headers = {}) {
  /** @type {RequestInit} */
  const init = { method };
  if (method !== "GET") init.headers = { "Content-Type": "application/json", ...headers };
  if (body !== undefined) init.body = JSON.stringify(body);
  const reply = await fetch(path, init);
  if (reply.status === 401) location.reload(); // the session ended: the server shows the login page
  if (reply.status === 429 || reply.status === 413 || reply.status === 409) {
    const why = /** @type {{ error?: unknown }} */ (await reply.json().catch(() => ({}))).error; // a limit's, a cap's or a clash's reason, shown to the writer
    throw new ApiError(typeof why === "string" ? why : "Try again later.", reply.status);
  }
  if (!reply.ok) throw new ApiError(method + " " + path + " failed: " + reply.status, reply.status);
  return reply.json();
}

/**
 * @template {keyof HTMLElementTagNameMap} K
 * @param {K} tag
 * @param {Record<string, string>} [attrs]
 * @param {...(Node | string)} kids
 * @returns {HTMLElementTagNameMap[K]}
 */
function h(tag, attrs = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) el.setAttribute(key, value);
  el.append(...kids);
  return el;
}

/** @param {string} id @returns {HTMLElement} */
function byId(id) {
  const el = document.getElementById(id);
  if (!el) throw new Error("missing #" + id);
  return el;
}

const bar = byId("bar");
const view = byId("screen");
const statusEl = h("div", { id: "status", role: "status" });
/** A short note near the bottom, read out by screen readers, that never takes a tap. */
const noticeEl = h("div", { id: "notice", "aria-live": "polite" });
document.body.append(noticeEl);
let noticeTimer = 0;
/** @param {string} text */
function notify(text) {
  noticeEl.textContent = text;
  noticeEl.style.animation = "none";
  void noticeEl.offsetWidth; // restart the fade when a second note follows the first
  noticeEl.style.animation = "";
  clearTimeout(noticeTimer);
  noticeTimer = setTimeout(() => (noticeEl.textContent = ""), 3000);
}
/** Connection dot plus how many devices have the sheet open, always shown on a sheet (textContent, never HTML). */
const hereEl = h("span", { id: "here" });
/** @param {number} n */
function showCount(n) {
  hereEl.replaceChildren(h("span", { class: "dot", "aria-hidden": "true" }), String(n), h("span", { class: "word" }, n === 1 ? " device" : " devices"));
}

// ---------------------------------------------------------------- new version (agent ADR 0080)

/** Says that the server has a newer app.js or app.css. Every bar holds it beside the title, empty while there is nothing to say. */
const versionEl = h("div", { id: "new-version", "aria-live": "polite" });
/**
 * The app.js and app.css a page links, with the content hash the server puts in the address; "" when it does not name
 * both with one (the login page, a proxy's page, a server that does not stamp them).
 * @param {Document} doc
 */
function versionOf(doc) {
  const js = doc.querySelector('script[src^="app.js?v="]')?.getAttribute("src");
  const css = doc.querySelector('link[href^="app.css?v="]')?.getAttribute("href");
  return js && css ? js + " " + css : "";
}
const runningVersion = versionOf(document);

/** Compare what this page runs with what the server links now. Without a clear answer the notice stays as it is. */
async function checkVersion() {
  const reply = await fetch("/", { cache: "no-store" }).catch(() => null);
  const html = reply?.ok ? await reply.text().catch(() => "") : "";
  const served = versionOf(new DOMParser().parseFromString(html, "text/html"));
  if (!runningVersion || !served) return;
  if (served === runningVersion) versionEl.replaceChildren();
  else if (!versionEl.firstChild) {
    const reload = h("button", { type: "button" }, "Reload");
    reload.addEventListener("click", reloadPage);
    const close = h("button", { type: "button", class: "glyph", "aria-label": "Close", title: "Close" }, "×");
    close.addEventListener("click", () => versionEl.replaceChildren());
    versionEl.append(h("span", {}, "New version"), reload, close);
  }
}
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible") void checkVersion();
});

let reloading = false; // a second tap while the server is asked starts nothing
/** Reload once the server answers: an installed web app has no way back from the browser's error page. */
async function reloadPage() {
  if (reloading) return;
  reloading = true;
  const reply = await fetch("/", { cache: "no-store", signal: AbortSignal.timeout(8000) }).catch(() => null);
  reloading = false;
  if (!reply?.ok) return notify("No answer from the server. Try again later.");
  closeText(true); // the answer being typed is queued like any ink
  const lost = [unpersisted.size ? "Some ink could not be stored on this device and will be lost. Reload anyway?" : "", leaveText()];
  if (lost.some((text) => text && !confirm(text))) return;
  unsentTakes.clear();
  unsentPhotos.clear(); // asked here, because the iPad shell shows no beforeunload question; so not twice elsewhere
  location.reload();
}

// ---------------------------------------------------------------- Ask Claude

/** What Claude is doing on the shown sheet, as the server last said over the socket. */
let agentState = "idle";
/** Every Ask Claude control of the shown sheet: all are off while Claude works, on every device. */
/** @type {Set<HTMLButtonElement>} */
const askButtons = new Set();
/** The soft moving edge glow shown while Claude works (CSS decides how it looks). */
const glowEl = h("div", { id: "glow", "aria-hidden": "true" });
const noteDismiss = h("button", { type: "button" }, "Dismiss");
const FAILED_NOTE = "The request could not be processed. Try again later.";
const agentNoteText = h("span", {}, FAILED_NOTE);
const agentNote = h("div", { id: "agent-note", role: "alert", class: "hidden" }, agentNoteText, noteDismiss);
/** A 429's reason is up: it stays through an idle message (a reconnect sends one) until the next ask, Dismiss, another screen or a state other than idle. */
let refusalUp = false;
noteDismiss.addEventListener("click", () => {
  refusalUp = false;
  agentNote.classList.add("hidden");
});
/** The agent's last answer, a fixed overlay at the bottom (agent ADR 0025). Text goes in with textContent only. */
const replyKind = h("span", { class: "kind" });
const replyText = h("div", { class: "text" });
const replyClose = h("button", { type: "button" }, "Close");
const replyEl = h("section", { id: "agent-reply", "aria-label": "Reply from Claude", class: "hidden" }, h("div", { class: "head" }, h("h2", {}, "Claude"), replyKind, replyClose), replyText);
/** @type {{ sheet: string, finished: string } | null} */
let replyShown = null;
replyClose.addEventListener("click", () => {
  if (replyShown) {
    try {
      localStorage.setItem("inkpad:agent-reply-seen:" + replyShown.sheet, replyShown.finished);
    } catch {
      /* private mode: it comes back on reload, which is harmless */
    }
  }
  hideReply();
});
document.body.append(glowEl, agentNote, replyEl);

function hideReply() {
  replyShown = null;
  replyEl.classList.add("hidden");
  document.body.style.setProperty("--reply-h", "0px");
}

/** Show the reply of the sheet's last run unless this device has closed it; null hides the panel. @param {string} sheet @param {unknown} reply */
function showReply(sheet, reply) {
  const r = /** @type {{ text?: unknown, kind?: unknown, finished?: unknown } | null} */ (reply && typeof reply === "object" ? reply : null);
  let seen = null;
  try {
    seen = r ? localStorage.getItem("inkpad:agent-reply-seen:" + sheet) : null;
  } catch {
    /* private mode */
  }
  const show = !!r && typeof r.text === "string" && typeof r.finished === "string" && r.finished !== seen;
  replyShown = show ? { sheet, finished: /** @type {string} */ (r.finished) } : null;
  if (show) {
    replyText.textContent = /** @type {string} */ (r.text);
    const kind = String(r.kind ?? "");
    replyKind.textContent = kind.charAt(0).toUpperCase() + kind.slice(1);
  }
  if (!show) return hideReply();
  replyEl.classList.remove("hidden");
  document.body.style.setProperty("--reply-h", replyEl.offsetHeight + "px"); // the failed notice sits above the panel
}

/** @param {string} state idle, working or failed */
function setAgent(state) {
  agentState = state;
  document.body.dataset.agent = state;
  for (const b of askButtons) b.disabled = state === "working";
  if (state !== "idle") refusalUp = false;
  if (!refusalUp) {
    agentNoteText.textContent = FAILED_NOTE;
    agentNote.classList.toggle("hidden", state !== "failed");
  }
  if (state === "working") hideReply();
}

const ASK_KINDS = /** @type {const} */ ([
  ["check", "Check", "Mark my answers in red"],
  ["update", "Update", "Change the pages Claude made"],
  ["make", "Make", "Prepare this sheet's pages"],
]);
const NOTE_MAX = 1000;

/**
 * The request dialog: what Claude should do (check, make or update) and an optional note, which
 * the iPad keyboard can dictate. Resolves with the choice, or null when cancelled.
 * @returns {Promise<{ kind: string, note: string } | null>}
 */
function askWhat() {
  return new Promise((resolve) => {
    const radios = ASK_KINDS.map(([kind, label, hint]) => {
      const input = h("input", { type: "radio", name: "kind", value: kind });
      input.checked = kind === "check";
      return h("label", { class: "choice" }, input, h("span", {}, h("b", {}, label), " " + hint));
    });
    const note = h("textarea", { name: "note", rows: "4", maxlength: String(NOTE_MAX) });
    const cancel = h("button", { type: "button" }, "Cancel");
    const send = h("button", { type: "submit", class: "primary" }, "Send");
    const form = h("form", {}, h("h2", {}, "Ask Claude"), h("fieldset", {}, h("legend", {}, "What should Claude do?"), ...radios), h("label", {}, "Note (optional)", note), h("div", { class: "actions" }, cancel, send));
    const dialog = h("dialog", { class: "dialog", "aria-label": "Request to Claude" }, form);
    /** @type {{ kind: string, note: string } | null} */
    let choice = null;
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      const kind = radios.map((r) => r.querySelector("input")).find((i) => i?.checked)?.value ?? "check";
      choice = { kind, note: note.value.trim() };
      dialog.close();
    });
    cancel.addEventListener("click", () => dialog.close());
    dialog.addEventListener("close", () => {
      dialog.remove();
      resolve(choice);
    });
    document.body.append(dialog);
    dialog.showModal();
    send.focus();
  });
}

/**
 * Send what an Ask Claude control's dialog chose (check, make or update, with a note) for one
 * page (or the whole sheet). The login session lets the device ask. The working state comes back
 * over the socket, never from this reply, so a fast run cannot leave it stuck.
 * @param {string} sheetId @param {string | null} pageId @param {{ kind: string, note: string }} choice
 */
async function askClaude(sheetId, pageId, choice) {
  /** @type {Record<string, string>} */
  const body = { kind: choice.kind };
  if (pageId && choice.kind !== "make") body.page = pageId; // a make is about the whole sheet
  if (refusalUp) {
    refusalUp = false; // a new ask: the old refusal no longer holds
    agentNote.classList.add("hidden");
  }
  if (choice.note) body.note = choice.note;
  try {
    await api("POST", "/api/sheets/" + sheetId + "/ask", body);
  } catch (err) {
    if (err instanceof ApiError && err.status === 409) return; // Claude is already on it; the socket says so
    if (err instanceof ApiError && (err.status === 429 || err.status === 413)) {
      agentNoteText.textContent = err.message; // the daily limit, Claude busy or a full space: nothing was queued
      agentNote.classList.remove("hidden");
      refusalUp = true;
      return;
    }
    alert(errorText(err));
  }
}

/** Make an Ask Claude control that is off while Claude works. @param {string} sheetId @param {() => string | null} pageId @param {HTMLButtonElement} b */
function wireAsk(sheetId, pageId, b) {
  b.classList.add("ask");
  b.disabled = agentState === "working";
  askButtons.add(b);
  b.addEventListener("click", async () => {
    const choice = await askWhat(); // the open dialog keeps a second press off; disabled in the middle of its press, a button can stay lit on an iPad
    if (!choice) return;
    b.disabled = true; // no second press while this one is in flight
    try {
      await askClaude(sheetId, pageId(), choice);
    } finally {
      b.disabled = agentState === "working";
    }
  });
}

// ---------------------------------------------------------------- save status

/**
 * Ops this device sent that the server has not acked yet, per sheet, in send order. Each one is
 * also kept in localStorage as `inkpad:op:<sheetId>:<opId>` = { seq, msg, v1? } until acked, so a
 * reload or a closed tab loses nothing; `v1` names the old whole-page key an op was converted from.
 * @type {Map<string, Map<string, OpMsg>>}
 */
const queues = new Map();
const OP_KEY = "inkpad:op:";
let lastSeq = 0;
/** Ops that could not be written to localStorage: only memory holds them. */
/** @type {Set<string>} */
const unpersisted = new Set();
/** Op id to the v1 key it was converted from. */
/** @type {Map<string, string>} */
const v1Of = new Map();

/** @returns {string[]} */
function storageKeys() {
  const keys = [];
  try {
    for (let i = 0; i < localStorage.length; i++) keys.push(localStorage.key(i) ?? "");
  } catch {
    /* storage unavailable: nothing is queued on disk */
  }
  return keys;
}

/** @param {string} sheetId */
function queueOf(sheetId) {
  let q = queues.get(sheetId);
  if (q) return q;
  q = new Map();
  queues.set(sheetId, q);
  /** @type {{ seq: number, msg: OpMsg, v1?: string }[]} */
  const stored = [];
  for (const key of storageKeys().filter((k) => k.startsWith(OP_KEY + sheetId + ":"))) {
    try {
      stored.push(JSON.parse(localStorage.getItem(key) ?? ""));
    } catch {
      /* a damaged record is skipped */
    }
  }
  for (const { msg, v1 } of stored.sort((a, b) => a.seq - b.seq)) {
    if (!msg?.op) continue;
    q.set(msg.op, msg);
    if (v1) v1Of.set(msg.op, v1);
  }
  return q;
}

/** @param {string} sheetId @param {OpMsg} msg @param {string} [v1] */
function persistOp(sheetId, msg, v1) {
  const op = /** @type {string} */ (msg.op);
  lastSeq = Math.max(Date.now() * 1000, lastSeq + 1);
  if (v1) v1Of.set(op, v1);
  try {
    localStorage.setItem(OP_KEY + sheetId + ":" + op, JSON.stringify({ seq: lastSeq, msg, v1 }));
  } catch {
    unpersisted.add(op);
  }
}

/** The server acked an op, or refused it for good: forget it, and the v1 key once its ops are done. */
/** @param {string} sheetId @param {string} op */
function settle(sheetId, op) {
  queueOf(sheetId).delete(op);
  unpersisted.delete(op);
  try {
    localStorage.removeItem(OP_KEY + sheetId + ":" + op);
    const v1 = v1Of.get(op);
    v1Of.delete(op);
    if (v1 && ![...v1Of.values()].includes(v1)) localStorage.removeItem(v1);
  } catch {
    /* storage unavailable */
  }
}

/** The wire form of a queued op: "after" is client-only. @param {object} msg */
const wireOp = (msg) => JSON.stringify(Object.fromEntries(Object.entries(msg).filter(([k]) => k !== "after")));
/** An op that waits for the ack of another (an edit's erase waits for its add, agent ADR 0024) is not sent before it. @param {Map<string, OpMsg>} q @param {OpMsg} msg */
const waits = (q, msg) => msg.after !== undefined && q.has(msg.after);
/** Once an op waits, every later op of the sheet waits too, so the server sees them in queue order (an Undo never overtakes an edit's erase). @param {Map<string, OpMsg>} q @param {OpMsg} msg */
function blocked(q, msg) {
  let held = false;
  for (const m of q.values()) {
    if (m === msg) return held || waits(q, m);
    if (waits(q, m)) held = true;
  }
  return false;
}
/** The queued ops waiting for the ack of op. @param {Map<string, OpMsg>} q @param {string} op */
const dependents = (q, op) => [...q.values()].filter((m) => m.after === op);
/** What waits on op: its dependents and every op queued after the first of them, in queue order. @param {Map<string, OpMsg>} q @param {string} op */
function heldBy(q, op) {
  const all = [...q.values()];
  const i = all.findIndex((m) => m.after === op);
  return i < 0 ? [] : all.slice(i);
}

function refreshStatus() {
  const q = current ? queueOf(current.id) : null;
  const waiting = q?.size ?? 0;
  const unsafe = q ? [...q.keys()].some((op) => unpersisted.has(op)) : false;
  const state = unsafe ? "unsafe" : current?.refused ? "rejected" : current && !current.live ? "offline" : waiting ? "saving" : "saved";
  statusEl.dataset.state = state;
  const label =
    state === "unsafe" ? "Not saved on this device"
    : state === "rejected" ? "Not saved: " + current?.refused
    : state === "saving" ? waiting + " waiting"
    : state === "offline" ? "Offline" + (waiting ? " (" + waiting + " waiting)" : "")
    : "Saved";
  // A fixed-size icon, so the toolbar never shifts; the words stay for screen readers and a long press.
  statusEl.setAttribute("aria-label", label);
  statusEl.title = label;
  if (statusEl.dataset.icon !== state) {
    statusEl.dataset.icon = state;
    statusEl.replaceChildren(statusIcon(state));
  }
}

const SVG = "http://www.w3.org/2000/svg";
/** @type {Record<string, string[]>} path data per icon: check, three dots, cloud with a slash, warning triangle */
const ICONS = {
  saved: ["M5 12.5l4.5 4.5L19 7.5"],
  saving: ["M6 12h.01M12 12h.01M18 12h.01"],
  offline: ["M7 18h9.5a3.5 3.5 0 0 0 .9-6.9A5.5 5.5 0 0 0 7.2 9.6 4.2 4.2 0 0 0 7 18z", "M4 4l16 16"],
  warn: ["M12 4l9 16H3z", "M12 10v4M12 17.5h.01"],
  play: ["M8 5v14l11-7z"],
  pause: ["M8 5v14M16 5v14"],
  stop: ["M7 7h10v10H7z"],
  back: ["M11 7l-5 5 5 5M18 7l-5 5 5 5"],
  forward: ["M13 7l5 5-5 5M6 7l5 5-5 5"],
  speaker: ["M3 9v6h4l5 5V4L7 9H3z", "M15 8.5a4.5 4.5 0 0 1 0 7M17.5 5.5a8.5 8.5 0 0 1 0 13"],
  sounding: ["M12 1a11 11 0 1 0 0 22a11 11 0 1 0 0-22z", "M8 8h8v8H8z"],
  record: ["M12 6a6 6 0 1 0 0 12a6 6 0 1 0 0-12z"],
  discard: ["M5 7h14M10 7V5h4v2M7 7l1 12h8l1-12"],
  eraser: ["M8 20l-4-4a2 2 0 0 1 0-2.8L13.2 4a2 2 0 0 1 2.8 0l4 4a2 2 0 0 1 0 2.8L11 20", "M8 20h12", "M9 8.2l6.8 6.8"],
  addPage: ["M6 3h12v18H6z", "M12 9v6M9 12h6"],
  deletePage: ["M6 3h12v18H6z", "M9 12h6"],
  lock: ["M6 11h12v9H6z", "M8.5 11V8a3.5 3.5 0 0 1 7 0v3"],
  fresh: ["M12 3a9 9 0 1 0 0 18a9 9 0 1 0 0-18z"],
  progress: ["M12 3a9 9 0 1 0 0 18a9 9 0 1 0 0-18z", "M12 3a9 9 0 0 1 0 18z"],
  done: ["M12 3a9 9 0 1 0 0 18a9 9 0 1 0 0-18z", "M7.8 12.4l2.9 2.9 5.5-6"],
  debug: ["M8 9h8v6a4 4 0 0 1-8 0z", "M9 9a3 3 0 0 1 6 0", "M4 13h4M16 13h4M5 7l3 3M19 7l-3 3M5 20l3-3M19 20l-3-3"],
};

// ------------------------------------------------------------ debug log (agent ADR 0026)

const DEBUG_KEY = "inkpad.debug";
const DEBUG_MAX = 5000; // entries kept in memory (the oldest drop silently)
const DEBUG_SHOWN = 15; // lines in the panel
const FLAG_BEFORE = 30000; // ms of log kept before a flag
const FLAG_AFTER = 10000; // ms after a flag, also how long the upload waits
const FLAG_RETRY = 10000; // ms between upload attempts (two retries)
const FLAG_BYTES = 240 * 1024; // upload size limit
const BEACON_BYTES = 60 * 1024; // sendBeacon budget: 64 KiB in flight, shared with keepalive fetches (issue 55)
const FLAGS_MAX = 50; // the server refuses more flags in one body
/** @typedef {{ n: number, t: number, at: string }} Flag */
// Debug is the admin's alone (agent ADR 0064): off until whoAmI says this is the admin, then allowDebug.
let debugAllowed = false;
let debugOn = false;
/** @type {{ t: number, msg: string }[]} t is ms since the page loaded */
const debugEntries = [];
/** @typedef {Flag & { sent: boolean, busy: boolean, small: boolean }} DebugFlag */
/** @type {DebugFlag[]} */
const debugFlags = [];
let flagCount = 0;
const debugLines = h("pre");
const debugNote = h("span", { "aria-live": "polite" });
const barNote = h("span", { "aria-live": "polite" });
const debugButtons = ["Copy", "Save", "Clear", "Flag", "Hide"].map((name) => h("button", { type: "button" }, name));
const barFlag = h("button", { type: "button" }, "Flag");
const barShow = h("button", { type: "button" }, "Show");
// Palm guard switch (issue 65): an A/B on the iPad without devtools; "off" in localStorage turns the guard off.
const PALM_KEY = "inkpad.palmGuard";
// Both switches act only while debug is on (issue 71): *Stored is the A/B choice, the plain name the effective value.
let palmStored = true;
let palmGuardOn = true;
try {
  palmStored = localStorage.getItem(PALM_KEY) !== "off";
} catch {
  /* storage blocked: on */
}
const palmLabel = () => (palmStored ? "Palm guard on" : "Palm guard off");
const palmSwitches = [0, 1].map(() => h("button", { type: "button", "aria-pressed": String(palmStored) }, palmLabel()));
const [panelPalm, barPalm] = palmSwitches;
const debugBar = h("div", { id: "debug-bar", class: "hidden" }, barFlag, barShow, /** @type {HTMLElement} */ (barPalm), barNote);
const debugPanel = h("div", { id: "debug", class: "hidden" }, debugLines, h("div", { class: "row" }, ...debugButtons, /** @type {HTMLElement} */ (panelPalm), debugNote));
document.body.append(debugPanel, debugBar);
const debugButton = h("button", { type: "button", class: "icon", "aria-label": "Debug", title: "Debug", "aria-pressed": String(debugOn) }, statusIcon("debug"));

/** Add a line to the log whatever the view. @param {string} msg */
function logEntry(msg) {
  const entry = { t: Math.round(performance.now() * 10) / 10, msg };
  debugEntries.push(entry);
  if (debugEntries.length > DEBUG_MAX) debugEntries.shift();
  debugLines.textContent = debugEntries.slice(-DEBUG_SHOWN).map(debugLine).join("\n");
  return entry;
}
/** Add a line to the log while Debug is on. @param {string} msg */
function dlog(msg) {
  if (debugOn) logEntry(msg);
}
/** @param {{ t: number, msg: string }} e */
const debugLine = (e) => e.t.toFixed(1) + " " + e.msg;
/** @param {string} text */
function setDebugNote(text) {
  debugNote.textContent = text;
  barNote.textContent = text;
}

/** @param {"off" | "panel" | "quiet"} view */
function setDebugView(view) {
  const wasOn = debugOn;
  debugOn = view !== "off";
  debugPanel.classList.toggle("hidden", view !== "panel");
  debugBar.classList.toggle("hidden", view !== "quiet");
  applyDebugSwitches();
  debugButton.setAttribute("aria-pressed", String(debugOn));
  try {
    if (view === "off") localStorage.removeItem(DEBUG_KEY);
    else localStorage.setItem(DEBUG_KEY, view === "quiet" ? "quiet" : "1");
  } catch {
    /* session only */
  }
  if (debugOn && !wasOn) {
    dlog("debug on");
    dlog(palmLabel().toLowerCase());
    dlog(scrollLabel().toLowerCase());
  }
}
/** The admin is logged in: show the view this device saved, once per page load. */
function allowDebug() {
  if (debugAllowed) return;
  debugAllowed = true;
  try {
    const saved = localStorage.getItem(DEBUG_KEY);
    if (saved === "1" || saved === "quiet") setDebugView(saved === "1" ? "panel" : "quiet");
  } catch {
    /* storage blocked: off */
  }
}
for (const b of palmSwitches)
  b.addEventListener("click", () => {
    palmStored = !palmStored;
    palmGuardOn = !debugOn || palmStored;
    try {
      if (palmStored) localStorage.removeItem(PALM_KEY);
      else localStorage.setItem(PALM_KEY, "off");
    } catch {
      /* session only */
    }
    for (const s of palmSwitches) {
      s.textContent = palmLabel();
      s.setAttribute("aria-pressed", String(palmStored));
    }
    dlog(palmLabel().toLowerCase());
  });
// Script scroll switch (issue 67): touch-action none on the pages, so WebKit never starts a native pan
// there while a palm rests; one finger scrolls the window from script instead (attachDrawing).
const SCROLL_KEY = "inkpad.scriptScroll";
let scrollStored = false;
let scriptScroll = false;
try {
  scrollStored = localStorage.getItem(SCROLL_KEY) === "1";
} catch {
  /* storage blocked: off */
}
const scrollLabel = () => (scrollStored ? "Script scroll on" : "Script scroll off");
const scrollSwitches = [0, 1].map(() => h("button", { type: "button", "aria-pressed": String(scrollStored) }, scrollLabel()));
const [panelScroll, barScroll] = scrollSwitches;
debugPanel.querySelector(".row")?.insertBefore(/** @type {HTMLElement} */ (panelScroll), debugNote);
debugBar.insertBefore(/** @type {HTMLElement} */ (barScroll), barNote);
/** Apply the stored switches: only while debug is on, the defaults (palm guard on, script scroll off) otherwise. */
function applyDebugSwitches() {
  palmGuardOn = !debugOn || palmStored;
  scriptScroll = scrollStored && debugOn;
  document.body.classList.toggle("script-scroll", scriptScroll);
}
for (const b of scrollSwitches)
  b.addEventListener("click", () => {
    scrollStored = !scrollStored;
    try {
      if (scrollStored) localStorage.setItem(SCROLL_KEY, "1");
      else localStorage.removeItem(SCROLL_KEY);
    } catch {
      /* session only */
    }
    for (const s of scrollSwitches) {
      s.textContent = scrollLabel();
      s.setAttribute("aria-pressed", String(scrollStored));
    }
    applyDebugSwitches();
    dlog(scrollLabel().toLowerCase());
  });
debugButton.addEventListener("click", () => setDebugView(debugOn ? "off" : "panel"));
const [debugCopy, debugSave, debugClear, debugFlag, debugHide] = debugButtons;
debugHide?.addEventListener("click", () => setDebugView("quiet"));
barShow.addEventListener("click", () => setDebugView("panel"));
debugClear?.addEventListener("click", () => {
  // keep what a flag still waiting for its upload needs
  const waiting = debugFlags.filter((f) => !f.sent);
  const keep = debugEntries.filter((e) => waiting.some((f) => inWindow(e.t, f)));
  debugEntries.splice(0, debugEntries.length, ...keep);
  debugLines.textContent = debugEntries.slice(-DEBUG_SHOWN).map(debugLine).join("\n");
  setDebugNote("");
});
debugCopy?.addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText(debugEntries.map(debugLine).join("\n"));
    setDebugNote("Copied");
  } catch {
    setDebugNote("Copy failed");
  }
});
debugSave?.addEventListener("click", async () => {
  try {
    const reply = /** @type {{ file: string }} */ (await api("POST", "/api/debug-log", { log: debugEntries, ua: navigator.userAgent, viewport: { w: window.innerWidth, h: window.innerHeight } }));
    setDebugNote("Saved " + reply.file);
  } catch (err) {
    setDebugNote("Save failed: " + errorText(err));
  }
});

/** Is time t inside the window kept around a flag? @param {number} t @param {Flag} flag */
const inWindow = (t, flag) => t >= flag.t - FLAG_BEFORE && t <= flag.t + FLAG_AFTER;
/** The newest 50 of these flags, as sent (the server refuses more). @param {Flag[]} flags */
const flagsOut = (flags) => flags.slice(-FLAGS_MAX).map(({ n, t, at }) => ({ n, t, at }));

/** The JSON of one debug upload: entries in [from, to], newest kept when over the byte limit.
 * @param {number} from @param {number} to @param {Flag[]} flags @param {number} limit */
function debugBody(from, to, flags, limit) {
  const bytes = (/** @type {unknown} */ v) => new TextEncoder().encode(JSON.stringify(v)).length;
  const head = { ua: navigator.userAgent, viewport: { w: window.innerWidth, h: window.innerHeight }, started: new Date(performance.timeOrigin).toISOString(), flags: flagsOut(flags) };
  let room = limit - bytes({ ...head, log: [] });
  const log = [];
  for (let i = debugEntries.length - 1; i >= 0; i--) {
    const e = /** @type {{ t: number, msg: string }} */ (debugEntries[i]);
    if (e.t > to || e.t < from) continue;
    room -= bytes(e) + 1;
    if (room < 0) break;
    log.unshift(e);
  }
  return { log, ...head };
}

let keepaliveBytes = 0; // body bytes of the one keepalive upload in flight, 0 when none
/** Upload one flag's window; a network error or 5xx is retried twice, a 4xx is not.
 * @param {DebugFlag} flag */
async function uploadFlag(flag) {
  const body = JSON.stringify(debugBody(flag.t - FLAG_BEFORE, flag.t + FLAG_AFTER, debugFlags.filter((f) => inWindow(f.t, flag)), FLAG_BYTES));
  const bytes = new TextEncoder().encode(body).length;
  for (let attempt = 0; attempt < 3 && !flag.sent; attempt++) {
    if (attempt) await new Promise((r) => setTimeout(r, FLAG_RETRY));
    if (flag.sent) return;
    // keepalive lets one small upload finish if the page goes away meanwhile; browsers cap all keepalive bodies in flight at 64 KiB together
    const keepalive = !keepaliveBytes && bytes < BEACON_BYTES;
    if (keepalive) keepaliveBytes = bytes;
    flag.busy = true;
    flag.small = keepalive;
    try {
      const res = await fetch("/api/debug-log", { method: "POST", headers: { "Content-Type": "application/json" }, body, keepalive });
      if (res.ok) {
        flag.sent = true;
        setDebugNote(`Flag ${flag.n} saved`);
        return;
      }
      if (res.status < 500) break;
    } catch {
      /* network error: retry */
    } finally {
      flag.busy = false;
      if (keepalive) keepaliveBytes = 0;
    }
  }
  if (!flag.sent) {
    flag.sent = true;
    setDebugNote(`Flag ${flag.n} not saved`);
  }
}

function pressFlag() {
  const n = ++flagCount;
  const entry = logEntry(`flag ${n}`);
  const flag = { n, t: entry.t, at: new Date().toISOString(), sent: false, busy: false, small: false };
  debugFlags.push(flag);
  setDebugNote(`Flag ${n} set`);
  setTimeout(() => {
    if (!flag.sent) void uploadFlag(flag);
  }, FLAG_AFTER);
}
debugFlag?.addEventListener("click", pressFlag);
barFlag.addEventListener("click", pressFlag);

/** Send every flag still waiting in one beacon when the page goes away. */
function beaconFlags() {
  // a small upload already in flight carries keepalive and finishes by itself: do not send it twice
  const waiting = debugFlags.filter((f) => !f.sent && !(f.busy && f.small));
  if (!waiting.length) return;
  for (const f of waiting) f.sent = true;
  const body = debugBody(Math.min(...waiting.map((f) => f.t)) - FLAG_BEFORE, Math.max(...waiting.map((f) => f.t)) + FLAG_AFTER, waiting, Math.max(0, BEACON_BYTES - keepaliveBytes)); // the 64 KiB budget is shared with the upload in flight
  const send = () => navigator.sendBeacon("/api/debug-log", new Blob([JSON.stringify(body)], { type: "application/json" }));
  if (!send()) {
    body.log = body.log.slice(Math.ceil(body.log.length / 2)); // halve the entries, newest kept
    send();
  }
}
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "hidden") beaconFlags();
});
window.addEventListener("pagehide", beaconFlags);

/** The page element an input event landed in, if any. @param {Event} e */
const pageOf = (e) => (e.target instanceof Element ? e.target.closest(".page") : null);
/** @param {PointerEvent} e */
function logPointer(e) {
  if (!debugOn) return;
  const page = pageOf(e);
  const on = e.target instanceof Element ? e.target.tagName.toLowerCase() : "?";
  const rest = `id=${e.pointerId} pressure=${e.pressure.toFixed(2)} primary=${Number(e.isPrimary)} buttons=${e.buttons} on=${on}`;
  if (!page) {
    dlog(`${e.type} ${e.pointerType} ${rest} outside-page cx=${Math.round(e.clientX)} cy=${Math.round(e.clientY)}`);
    return;
  }
  const rect = page.getBoundingClientRect();
  const at = (/** @type {number} */ v, /** @type {number} */ from, /** @type {number} */ size, /** @type {number} */ units) => Math.round(((v - from) * units * 10) / size) / 10;
  const x = at(e.clientX, rect.left, rect.width, W);
  const y = at(e.clientY, rect.top, rect.height, H);
  dlog(`${e.type} ${e.pointerType} id=${e.pointerId} pressure=${e.pressure.toFixed(2)} x=${x} y=${y} primary=${Number(e.isPrimary)} buttons=${e.buttons} on=${on}`);
}
/** @param {TouchEvent} e */
function logTouch(e) {
  if (!debugOn) return;
  const types = Array.from(e.changedTouches ?? [], (t) => ("touchType" in t ? String(t.touchType) : "unknown"));
  const each = Array.from(e.changedTouches ?? [], (t) => `[${"touchType" in t ? String(t.touchType) : "unknown"} r=${Math.round(t.radiusX)}x${Math.round(t.radiusY)} force=${t.force.toFixed(2)} cx=${Math.round(t.clientX)} cy=${Math.round(t.clientY)}]`);
  const on = e.target instanceof Element ? e.target.tagName.toLowerCase() : "?";
  dlog(`${e.type} touches=${e.touches.length} types=${types.join(",")} on=${on}${pageOf(e) ? "" : " outside-page"} ${each.join(" ")}`);
}
/** Throttled log of the page list's scroll: one line per 100 ms (the last position is always logged). */
let scrollTimer = 0;
let scrollLoggedAt = -Infinity;
function logScroll() {
  if (!debugOn) return;
  const now = performance.now();
  if (now - scrollLoggedAt >= 100) {
    scrollLoggedAt = now;
    dlog(`scroll top=${Math.round(window.scrollY)}`);
  } else if (!scrollTimer) {
    scrollTimer = window.setTimeout(() => {
      scrollTimer = 0;
      scrollLoggedAt = performance.now();
      dlog(`scroll top=${Math.round(window.scrollY)}`);
    }, 100);
  }
}
window.addEventListener("scroll", logScroll, { passive: true });
/** @type {Record<string, number>} */
const preventedAt = {};
/** preventDefault on an input event, logged (one line per event type per 100 ms). @param {Event} e @param {string} why */
function prevent(e, why) {
  e.preventDefault();
  const now = performance.now();
  if (now - (preventedAt[e.type] ?? -Infinity) < 100) return;
  preventedAt[e.type] = now;
  dlog(`preventDefault ${e.type} ${why}`);
}
for (const type of ["pointerdown", "pointerup", "pointercancel", "lostpointercapture"]) document.addEventListener(type, (e) => logPointer(/** @type {PointerEvent} */ (e)), true);
for (const type of ["touchstart", "touchend", "touchcancel"]) document.addEventListener(type, (e) => logTouch(/** @type {TouchEvent} */ (e)), { capture: true, passive: true });
// Issue 65: what else the browser does around a lost stroke. Each kind is logged at most once per 100 ms.
/** @type {Record<string, number>} */
const loggedAt = {};
/** Is a line of this kind due (Debug on, none in the last 100 ms)? @param {string} key */
function due(key) {
  if (!debugOn) return false;
  const now = performance.now();
  if (now - (loggedAt[key] ?? -Infinity) < 100) return false;
  loggedAt[key] = now;
  return true;
}
/** @param {string} key @param {() => string} line */
const dlogThrottled = (key, line) => {
  if (due(key)) dlog(line());
};
// per touch, so a palm's moves cannot hide the Pencil's in the same 100 ms
document.addEventListener("touchmove", (e) => {
  if (!debugOn) return;
  if (Array.from(e.changedTouches ?? []).filter((t) => due("touchmove " + t.identifier)).length) logTouch(e);
}, { capture: true, passive: true });
for (const type of ["touchend", "touchcancel"])
  document.addEventListener(type, (e) => {
    for (const t of Array.from(/** @type {TouchEvent} */ (e).changedTouches ?? [])) delete loggedAt["touchmove " + t.identifier];
  }, { capture: true, passive: true });
// a pen move with a button pressed but the pen not down: a stroke whose pointerdown never came (hover has no buttons and is not logged)
document.addEventListener("pointermove", (e) => {
  if (e.pointerType === "pen" && !penDown && e.buttons) dlogThrottled("stray", () => `stray pointermove pen id=${e.pointerId} pressure=${e.pressure.toFixed(2)} buttons=${e.buttons} cx=${Math.round(e.clientX)} cy=${Math.round(e.clientY)}`);
}, true);
for (const type of ["gesturestart", "gesturechange", "gestureend"])
  document.addEventListener(type, (e) => {
    const g = /** @type {Event & { scale?: number, rotation?: number }} */ (e);
    dlogThrottled(type, () => `${type} scale=${g.scale?.toFixed(2) ?? "?"} rotation=${g.rotation?.toFixed(1) ?? "?"}`);
  }, true);
for (const type of ["resize", "scroll"])
  window.visualViewport?.addEventListener(type, () => {
    const v = window.visualViewport;
    if (v) dlogThrottled("viewport " + type, () => `viewport ${type} scale=${v.scale.toFixed(2)} x=${Math.round(v.offsetLeft)} y=${Math.round(v.offsetTop)} w=${Math.round(v.width)} h=${Math.round(v.height)}`);
  });
document.addEventListener("selectionchange", () => dlogThrottled("selectionchange", () => `selectionchange type=${document.getSelection()?.type ?? "?"}`));
/** @param {string} state */
function statusIcon(state) {
  return icon(state === "saved" || state === "saving" || state === "offline" || state === "debug" ? state : "warn");
}

/** @param {string} name a key of ICONS */
function icon(name) {
  const svg = document.createElementNS(SVG, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  for (const d of ICONS[name] ?? []) {
    const path = document.createElementNS(SVG, "path");
    path.setAttribute("d", d);
    svg.append(path);
  }
  return svg;
}

// ------------------------------------------------------------------ audio player (agent ADR 0027)

const SKIP_SECONDS = 5;
const SPEEDS = [1, 0.9, 0.8, 0.7, 0.6, 0.5];
/** @type {HTMLAudioElement | null} the audio element that is playing, so another page's play can pause it */
let playingAudio = null;

/** @param {number} seconds @returns {string} m:ss */
function clock(seconds) {
  const whole = Number.isFinite(seconds) && seconds > 0 ? Math.floor(seconds) : 0;
  return Math.floor(whole / 60) + ":" + String(whole % 60).padStart(2, "0");
}

/** Show and use the sheet's speed in one audio bar. @param {Session} s @param {Element} bar */
function useSpeed(s, bar) {
  const audio = bar.querySelector("audio");
  const select = bar.querySelector("select");
  if (!audio || !select) return;
  select.value = String(s.speed);
  audio.defaultPlaybackRate = audio.playbackRate = s.speed; // loading resets the one to the other
}

/**
 * One audio item's bar, placed over its page at (x, y) in page units (agent ADR 0027): an optional label, four small
 * buttons, the speed and the time. The bar is a control: the page's pointer handlers never see a press that starts on it.
 * @param {Session} s @param {PageState} p @param {AudioItem} item
 */
function buildPlayer(s, p, item) {
  const audio = new Audio();
  audio.preload = "metadata";
  audio.preservesPitch = true;
  audio.src = "/files/" + p.sheetId + "/" + item.file;
  p.audio.push(audio);
  const what = item.label ?? "audio";
  const ctl = (/** @type {string} */ label, /** @type {string} */ iconName) => {
    return h("button", { type: "button", class: "icon", "aria-label": label, title: label }, icon(iconName));
  };
  const toggle = ctl("Play " + what, "play");
  const back = ctl("Back 5 seconds", "back");
  const forward = ctl("Forward 5 seconds", "forward");
  const stop = ctl("Stop", "stop");
  const speed = h("select", { class: "speed", "aria-label": "Playback speed", title: "Playback speed" }, ...SPEEDS.map((n) => h("option", { value: String(n) }, n + "×")));
  speed.addEventListener("change", () => {
    s.speed = Number(speed.value);
    for (const other of s.list.querySelectorAll(".player")) useSpeed(s, other);
  });
  const position = h("span", {}, "0:00");
  const length = h("span", {}, "0:00");
  const refresh = () => {
    const playing = !audio.paused && !audio.ended;
    toggle.setAttribute("aria-label", (playing ? "Pause " : "Play ") + what);
    toggle.title = toggle.getAttribute("aria-label") ?? "";
    toggle.replaceChildren(icon(playing ? "pause" : "play"));
    position.textContent = clock(audio.currentTime);
    length.textContent = clock(audio.duration);
  };
  for (const type of ["timeupdate", "loadedmetadata", "durationchange", "pause", "ended", "emptied"]) audio.addEventListener(type, refresh);
  audio.addEventListener("play", () => {
    if (playingAudio && playingAudio !== audio) playingAudio.pause();
    playingAudio = audio;
    refresh();
  });
  toggle.addEventListener("click", () => {
    if (audio.paused || audio.ended) audio.play().catch((err) => dlog("audio play refused: " + String(err instanceof Error ? err.name : err)));
    else audio.pause();
  });
  back.addEventListener("click", () => {
    audio.currentTime = Math.max(0, audio.currentTime - SKIP_SECONDS);
  });
  forward.addEventListener("click", () => {
    const end = Number.isFinite(audio.duration) ? audio.duration : audio.currentTime;
    audio.currentTime = Math.min(end, audio.currentTime + SKIP_SECONDS);
  });
  stop.addEventListener("click", () => {
    audio.pause();
    audio.currentTime = 0;
    refresh();
  });
  const bar = h("div", { class: "audio-bar player" + (item.label ? " labelled" : ""), role: "group", "aria-label": item.label ?? "Audio", style: "--x:" + item.x + ";--y:" + item.y });
  if (item.label) bar.append(h("span", { class: "label" }, item.label)); // textContent, never markup
  bar.append(h("div", { class: "row" }, toggle, back, forward, stop, speed, h("span", { class: "time" }, position, length)), audio);
  useSpeed(s, bar);
  // A press on the bar is for the bar: no stroke, no eraser hit, no text tap, no finger scroll by script.
  for (const type of ["pointerdown", "pointermove", "pointerup", "pointercancel"]) bar.addEventListener(type, (e) => e.stopPropagation());
  return bar;
}

/** Pause a page's audio and let go of the files (the page is removed, or the sheet is left). @param {PageState} p */
function dropAudio(p) {
  if (sounding?.p === p) {
    stopSound();
    soundPlayer.removeAttribute("src");
    soundPlayer.load();
  }
  for (const audio of p.audio) {
    audio.pause();
    audio.removeAttribute("src");
    audio.load();
    if (playingAudio === audio) playingAudio = null;
  }
  p.audio = [];
  for (const drop of p.recorders) drop(); // stops a recording and lets go of the microphone
  p.recorders = [];
}

// ------------------------------------------------------------------ sounds (spec #207, agent ADR 0072)

const SLOW = 0.65; // the speed of a sound repeated soon, its pitch kept; repeated again, it is back to normal
const REPEAT_MS = 3000; // soon: this long after the sound ended or was stopped
/** One element for all sounds, without a file until one is tapped: a page may hold 60. */
const soundPlayer = new Audio();
soundPlayer.preservesPitch = true;
/** @type {{ s: Session, p: PageState, id: string } | null} the sound playing now; a new object for each tap, so what an earlier one still reports is known as old */
let sounding = null;
/** Recorder panels using the microphone, from the press on Record until the take is there: no sound plays meanwhile. @type {Set<object>} */
const microphones = new Set();

/** Show a sound's button at rest or playing. @param {PageState} p @param {string} id */
function showSound(p, id) {
  const n = p.sounds.findIndex((sound) => sound.item.id === id);
  const button = p.sounds[n]?.button;
  if (!button) return;
  const playing = sounding?.p === p && sounding.id === id;
  button.classList.toggle("on", playing);
  button.setAttribute("aria-label", (playing ? "Stop" : "Play") + " sound " + (n + 1)); // never the words: they may be the answer
  button.replaceChildren(icon(playing ? "sounding" : "speaker"));
}

/** @param {boolean} [failed] it was never heard: its next play is at normal speed */
function stopSound(failed = false) {
  const was = sounding;
  if (!was) return;
  sounding = null;
  if (failed) was.s.heard = null;
  else if (was.s.heard) was.s.heard.until = Date.now(); // not performance.now(), which may stand still while the device sleeps
  soundPlayer.pause();
  showSound(was.p, was.id);
}

/**
 * Play a sound from its start, or stop it while it plays. Nothing may be awaited before play(): iOS lets only the
 * tap itself start audio.
 * @param {Session} s @param {PageState} p @param {Sound} sound
 */
function toggleSound(s, p, { item }) {
  if (sounding?.p === p && sounding.id === item.id) {
    stopSound();
    return;
  }
  if (microphones.size) return;
  stopSound();
  if (playingAudio !== soundPlayer) playingAudio?.pause();
  playingAudio = soundPlayer;
  const slow = s.heard?.id === item.id && !s.heard.slow && Date.now() - s.heard.until < REPEAT_MS;
  s.heard = { id: item.id, slow, until: 0 };
  const mine = { s, p, id: item.id };
  sounding = mine;
  soundPlayer.src = "/files/" + p.sheetId + "/" + item.file;
  soundPlayer.defaultPlaybackRate = soundPlayer.playbackRate = slow ? SLOW : 1; // loading resets the one to the other
  showSound(p, item.id);
  dlog(`sound ${item.id} ${slow ? "slow" : "normal"}`);
  soundPlayer.play().catch((err) => {
    if (sounding !== mine) return; // stopped, or another one plays
    dlog("sound refused: " + String(err instanceof Error ? err.name : err));
    stopSound(true);
  });
}
// The end, or a pause from outside (an audio bar, iOS). An event of an earlier clip finds the player running again.
for (const type of ["pause", "ended", "error"]) soundPlayer.addEventListener(type, () => {
  if (soundPlayer.paused || soundPlayer.ended || soundPlayer.error) stopSound(soundPlayer.error !== null);
});

// ------------------------------------------------------------------ recorder panel (spec #113, ticket #117)

const RECORD_LIMIT = 600; // s: a forgotten recorder stops itself at 10 minutes (the server refuses over 605 s)
/** @type {Record<RecorderLang, string>} */
const LANG_NAMES = { en: "English", de: "German" };
const LEAVE_TEXT = "A recording has not been sent and will be lost. Leave anyway?";
/** @type {Set<string>} recorders on the open sheet with a take that has not reached the server (recording, stopped or failed) */
const unsentTakes = new Set();
/** @type {Map<File, string>} picked photos whose upload has not ended, with their sheet: another sheet's go on after this one is left */
const unsentPhotos = new Map();
/** The question before what is unsent is lost, "" when nothing is. @param {string} [sheet] count only this sheet's photos */
function leaveText(sheet) {
  if (unsentTakes.size) return LEAVE_TEXT;
  const photos = [...unsentPhotos.values()].some((id) => !sheet || id === sheet);
  return photos ? "A photo is still uploading and may be lost. Leave anyway?" : "";
}

/** audio/mp4 when the browser can record it (so a laptop's recording replays on the iPad), else the first it can. */
function recordFormat() {
  return ["audio/mp4", "audio/webm", "audio/ogg"].find((t) => MediaRecorder.isTypeSupported(t)) ?? "";
}

/**
 * One recorder's panel at (x, y) in page units, in the audio bar's style (it is an .audio-bar, so the page treats it as a
 * control): record, pause/resume, stop, time and the EN | DE toggle; once stopped, listen back, discard and Submit; the
 * transcript box under it. Text only through textContent.
 * @param {Session} s @param {PageState} p @param {RecorderItem} item
 */
function buildRecorder(s, p, item) {
  const id = item.id;
  const { now, set, stop: unfollow } = s.placed.follow("recorders", item, () => render());
  /** @type {"idle" | "starting" | "recording" | "paused" | "stopping" | "stopped" | "sending"} */
  let mode = "idle";
  let lang = item.lang;
  /** @type {MediaRecorder | null} */
  let rec = null;
  /** @type {MediaStream | null} */
  let stream = null;
  /** @type {Blob | null} */
  let take = null;
  let takeUrl = "";
  let base = 0; // seconds recorded before the current run
  let startedAt = 0;
  let ticker = 0;
  let dropped = false;
  /** @type {string | null} why the last upload or microphone ask failed, shown in the transcript box */
  let problem = null;
  const seconds = () => base + (mode === "recording" ? (performance.now() - startedAt) / 1000 : 0);

  const player = new Audio();
  player.preload = "metadata";
  p.audio.push(player); // dropAudio pauses it and lets go of its source
  const ctl = (/** @type {string} */ label, /** @type {string} */ iconName, /** @type {() => void} */ act) => {
    const b = h("button", { type: "button", class: "icon", "aria-label": label, title: label }, icon(iconName));
    b.addEventListener("click", act);
    return b;
  };
  const time = h("span", { class: "time" }, "0:00");
  const langs = /** @type {RecorderLang[]} */ (["en", "de"]).map((code) => {
    // Visible text starts the name (axe label-content-name-mismatch): "EN, English".
    const b = h("button", { type: "button", class: "icon lang", "aria-label": code.toUpperCase() + ", " + LANG_NAMES[code], "aria-pressed": "false", "data-lang": code }, code.toUpperCase());
    b.addEventListener("click", () => {
      lang = code;
      render();
    });
    return b;
  });
  const row = h("div", { class: "row" });
  const transcript = h("div", { class: "transcript", "aria-live": "polite" });
  const panel = h("div", { class: "audio-bar recorder" + (item.label ? " labelled" : ""), role: "group", "aria-label": item.label ?? "Recorder", style: "--x:" + item.x + ";--y:" + item.y });
  if (item.label) panel.append(h("span", { class: "label" }, item.label)); // textContent, never markup
  panel.append(row, transcript, player);
  for (const type of ["pointerdown", "pointermove", "pointerup", "pointercancel"]) panel.addEventListener(type, (e) => e.stopPropagation());

  const playing = () => !player.paused && !player.ended;
  const playToggle = (/** @type {string} */ play, /** @type {string} */ pause) => ctl(playing() ? pause : play, playing() ? "pause" : "play", () => {
    if (playing()) player.pause();
    else player.play().catch((err) => dlog("recorder play refused: " + String(err instanceof Error ? err.name : err)));
  });
  const showTime = () => {
    if (mode === "recording" || mode === "paused" || mode === "stopping" || mode === "sending") time.textContent = clock(seconds());
    else if (mode === "stopped") time.textContent = playing() || player.currentTime > 0 ? clock(player.currentTime) + " / " + clock(base) : clock(base);
    else if (now().recording?.file) time.textContent = clock(player.currentTime) + " / " + clock(now().recording?.seconds ?? player.duration);
    else time.textContent = "0:00";
  };
  const want = (/** @type {string} */ src) => {
    if (player.getAttribute("src") === src) return;
    player.pause();
    if (src) player.src = src;
    else player.removeAttribute("src");
  };
  function render() {
    const cur = now();
    const file = cur.recording?.file;
    want(mode === "stopped" ? takeUrl : file ? "/files/" + p.sheetId + "/" + file + "?v=" + encodeURIComponent(cur.recording?.recorded ?? "") : "");
    for (const b of langs) {
      b.setAttribute("aria-pressed", String(b.dataset.lang === lang));
      b.disabled = mode === "sending";
    }
    /** @type {(Node | string)[]} */
    let kids;
    if (!navigator.mediaDevices || typeof MediaRecorder === "undefined") {
      const why = navigator.mediaDevices ? "Recording is not supported in this browser" : "Recording needs HTTPS";
      kids = [...(file ? [playToggle("Play my answer", "Pause my answer")] : []), h("span", { class: "note" }, why)];
    } else if (mode === "idle") kids = [ctl("Record", "record", () => void start()), ...(file ? [playToggle("Play my answer", "Pause my answer")] : []), time, ...langs];
    else if (mode === "starting") kids = [time, ...langs, h("span", { class: "note" }, "Asking for the microphone…")];
    else if (mode === "stopping") kids = [time, ...langs, h("span", { class: "note" }, "Stopping…")];
    else if (mode === "recording") kids = [ctl("Pause recording", "pause", pause), ctl("Stop recording", "stop", stop), time, ...langs];
    else if (mode === "paused") kids = [ctl("Resume recording", "record", resume), ctl("Stop recording", "stop", stop), time, ...langs];
    else if (mode === "stopped") {
      const send = h("button", { type: "button", class: "submit" }, problem ? "Retry" : "Submit");
      send.addEventListener("click", () => void submit());
      kids = [playToggle("Listen back", "Pause listening"), ctl("Discard recording", "discard", discard), time, ...langs, send];
    } else kids = [time, ...langs, h("span", { class: "note" }, "Sending…")];
    row.replaceChildren(...kids);
    showTime();
    transcript.className = "transcript";
    if (problem) {
      transcript.classList.add("failed");
      transcript.textContent = problem;
    } else if (cur.state === "transcribing") transcript.textContent = "Transcribing…";
    else if (cur.state === "done") transcript.textContent = cur.recording?.text?.trim() || "No words were heard.";
    else if (cur.state === "failed") {
      transcript.classList.add("failed");
      transcript.textContent = "Transcription failed: " + (cur.recording?.error ?? "unknown error") + ". Record again.";
    } else transcript.textContent = "";
  }
  for (const type of ["play", "pause", "ended", "emptied"]) player.addEventListener(type, render);
  for (const type of ["timeupdate", "loadedmetadata", "durationchange"]) player.addEventListener(type, showTime);
  player.addEventListener("play", () => {
    if (playingAudio && playingAudio !== player) playingAudio.pause();
    playingAudio = player;
  });

  const tick = () => {
    showTime();
    if (mode === "recording" && seconds() >= RECORD_LIMIT) stop();
  };
  const release = () => {
    for (const t of stream?.getTracks() ?? []) t.stop();
    stream = null;
  };
  /** The microphone was refused, or the recorder on it failed. @param {unknown} err */
  const refused = (err) => {
    microphones.delete(panel);
    problem = "The microphone is not available (" + String(err instanceof Error ? err.name : err) + ").";
    if (!dropped) mode = "idle";
    render();
  };
  async function start() {
    if (mode !== "idle") return; // a second press while the microphone is asked
    problem = null;
    mode = "starting";
    stopSound(); // before the microphone hears it
    microphones.add(panel);
    render();
    /** @type {MediaStream} */
    let got;
    try {
      got = await navigator.mediaDevices.getUserMedia({ audio: true }); // the browser asks for the microphone here, at the first press
    } catch (err) {
      refused(err);
      return;
    }
    if (dropped || mode !== "starting") {
      for (const t of got.getTracks()) t.stop();
      return;
    }
    stream = got;
    const type = recordFormat();
    /** @type {MediaRecorder} */
    let r;
    try {
      r = new MediaRecorder(got, type ? { mimeType: type } : undefined);
      r.start(); // its events come later, after the listeners below are there
    } catch (err) {
      release();
      refused(err);
      return;
    }
    /** @type {Blob[]} */
    const chunks = [];
    r.addEventListener("dataavailable", (e) => {
      if (e.data.size) chunks.push(e.data);
    });
    r.addEventListener("stop", () => {
      release();
      microphones.delete(panel);
      if (dropped) return;
      take = new Blob(chunks, { type: r.mimeType || type });
      takeUrl = URL.createObjectURL(take);
      mode = "stopped";
      render();
    });
    rec = r;
    base = 0;
    startedAt = performance.now();
    mode = "recording";
    unsentTakes.add(id);
    ticker = window.setInterval(tick, 250);
    dlog("recorder " + id + " recording " + (r.mimeType || type));
    render();
  }
  function pause() {
    if (rec?.state !== "recording") return;
    base = seconds();
    rec.pause();
    mode = "paused";
    render();
  }
  function resume() {
    if (rec?.state !== "paused") return;
    rec.resume();
    startedAt = performance.now();
    mode = "recording";
    render();
  }
  function stop() {
    if (!rec || rec.state === "inactive") return;
    base = seconds();
    clearInterval(ticker);
    mode = "stopping"; // until the recorder hands over the take
    rec.stop();
    rec = null;
    render();
  }
  function forget() {
    if (takeUrl) URL.revokeObjectURL(takeUrl);
    take = null;
    takeUrl = "";
    base = 0;
    problem = null;
    unsentTakes.delete(id);
  }
  function discard() {
    forget();
    mode = "idle";
    render();
  }
  async function submit() {
    if (!take) return;
    const before = now();
    const known = before.state + " " + (before.recording?.recorded ?? ""); // what the panel knew before this upload
    const body = take;
    const type = (body.type.split(";")[0] ?? "").trim() || "audio/mp4";
    mode = "sending";
    problem = null;
    render();
    /** @type {Response | null} */
    let reply = null;
    try {
      reply = await fetch("/api/sheets/" + p.sheetId + "/recorders/" + id + "/recording?lang=" + lang, { method: "POST", headers: { "Content-Type": type }, body });
    } catch {
      reply = null;
    }
    if (dropped) return;
    if (reply?.status === 401) {
      location.reload(); // the login lapsed: the login page, and the take is lost
      return;
    }
    if (!reply?.ok) {
      const why = reply ? /** @type {{ error?: unknown }} */ (await reply.json().catch(() => ({}))).error : null;
      const reason = reply === null ? "no connection" : typeof why === "string" ? why : "the server answered " + reply.status;
      problem = "Not sent: " + reason + ". The recording is kept on this device: press Retry.";
      dlog("recorder " + id + " upload failed: " + reason);
      mode = "stopped";
      render();
      return;
    }
    forget();
    mode = "idle";
    const cur = now();
    // The socket may already have told this recording's state (even its end): never step back over it. The file name
    // comes with the next sheet reply, read when the socket names the new recording.
    if (cur.state + " " + (cur.recording?.recorded ?? "") === known) {
      const { recording: _, ...rest } = cur;
      set({ ...rest, state: "transcribing" });
    }
    render();
  }
  p.recorders.push(() => {
    dropped = true;
    microphones.delete(panel);
    clearInterval(ticker);
    if (rec && rec.state !== "inactive") rec.stop();
    rec = null;
    release();
    forget();
    unfollow();
  });
  render();
  return panel;
}

// ------------------------------------------------------------------ camera panel (spec #164, ticket #165)

const PHOTO_SIDE = 2400; // px: the long side the page sends at most (the server keeps the same bound)
const FORMAT_TEXT = "This photo's format can't be read in this browser. Pick a JPEG or PNG.";

/**
 * Decode a picked file with the browser and draw it as a JPEG of at most 2400 px on its long side, so HEIC works where
 * the browser reads it and the metadata stays behind (review S5): createImageBitmap first, an <img> when that throws.
 * @param {File} file @returns {Promise<Blob | null>} null when the browser cannot read it
 */
async function photoJpeg(file) {
  /** @type {ImageBitmap | HTMLImageElement | null} */
  let src = null;
  let url = "";
  try {
    src = await createImageBitmap(file, { imageOrientation: "from-image" });
  } catch {
    url = URL.createObjectURL(file);
    const img = new Image();
    img.src = url;
    src = await img.decode().then(() => img, () => null);
  }
  try {
    const w = src instanceof HTMLImageElement ? src.naturalWidth : src?.width ?? 0;
    const hgt = src instanceof HTMLImageElement ? src.naturalHeight : src?.height ?? 0;
    if (!src || !w || !hgt) return null;
    const k = Math.min(1, PHOTO_SIDE / Math.max(w, hgt));
    const canvas = h("canvas", { width: String(Math.round(w * k)), height: String(Math.round(hgt * k)) });
    const ctx = canvas.getContext("2d");
    if (!ctx) return null;
    ctx.fillStyle = "#fff"; // a transparent PNG lands on white, not black
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.drawImage(src, 0, 0, canvas.width, canvas.height);
    return await new Promise((done) => canvas.toBlob(done, "image/jpeg", 0.9));
  } finally {
    if (src && !(src instanceof HTMLImageElement)) src.close();
    if (url) URL.revokeObjectURL(url);
  }
}

const MAX_PHOTOS = 5; // per camera (the server refuses a sixth)
const FULL_TEXT = MAX_PHOTOS + " photos is the most a camera holds. Delete one to add another.";

/**
 * One photo full size in a modal dialog: Close (or Escape) and Delete photo, which asks first. `gone` runs once the photo
 * is deleted (or turns out to be already), `closed` whenever the viewer closes. Returns what closes it.
 * @param {string} name @param {string} src @param {string} path the photo's DELETE address
 * @param {() => void} gone @param {() => void} closed @returns {() => void}
 */
function viewPhoto(name, src, path, gone, closed) {
  const problem = h("p", { role: "alert" });
  const close = h("button", { type: "button" }, "Close");
  const del = h("button", { type: "button", class: "danger" }, "Delete photo");
  const dialog = h("dialog", { class: "viewer", "aria-label": name, "aria-modal": "true" }, h("img", { src, alt: name }), problem, h("div", { class: "actions" }, del, close));
  close.addEventListener("click", () => dialog.close());
  del.addEventListener("click", async () => {
    if (!confirm("Delete this photo? It moves to the trash folder.")) return;
    del.disabled = true;
    problem.textContent = "";
    try {
      await api("DELETE", path);
    } catch (err) {
      const status = err instanceof ApiError ? err.status : 0;
      if (status !== 404) { // 404: another device deleted it first
        del.disabled = false;
        problem.textContent = "Not deleted: " + (status ? "the server answered " + status : "no connection");
        return;
      }
    }
    gone();
  });
  dialog.addEventListener("close", () => {
    dialog.remove();
    closed();
  });
  document.body.append(dialog);
  dialog.showModal();
  close.focus();
  return () => dialog.close();
}

/**
 * One camera's panel at (x, y) in page units, an .audio-bar like the recorder (so the page treats it as a control): the
 * label, Add photo (a hidden file input with no capture attribute, so iPad and Android offer camera and library), a
 * note for "Uploading…", the last problem or a full camera (Add photo is hidden then), and the thumbnails in upload order,
 * each opening the viewer. Text only through textContent.
 * @param {Session} s @param {PageState} p @param {CameraItem} item
 */
function buildCamera(s, p, item) {
  const id = item.id;
  const { now, set, stop: unfollow } = s.placed.follow("cameras", item, () => render());
  let sending = 0; // picked files waiting or on their way; a second pick waits for the first
  /** @type {string | null} */
  let problem = null;
  let queue = Promise.resolve();
  let dropped = false;
  /** @type {{ id: string, close: () => void } | null} the photo open in the viewer */
  let viewing = null;
  const input = h("input", { type: "file", accept: "image/*", hidden: "" });
  const add = h("button", { type: "button", class: "add-photo" }, "Add photo");
  const note = h("span", { class: "note", "aria-live": "polite" });
  const thumbs = h("div", { class: "thumbs" });
  /** @type {Map<string, HTMLButtonElement>} */
  const shown = new Map();
  /** @type {Set<string>} every photo id this panel has shown */
  const seen = new Set();
  let listed = ""; // the photo ids at the last render
  const panel = h("div", { class: "audio-bar camera" + (item.label ? " labelled" : ""), role: "group", "aria-label": item.label ?? "Camera", style: "--x:" + item.x + ";--y:" + item.y });
  if (item.label) panel.append(h("span", { class: "label" }, item.label)); // textContent, never markup
  panel.append(h("div", { class: "row" }, add, note), thumbs, input);
  for (const type of ["pointerdown", "pointermove", "pointerup", "pointercancel"]) panel.addEventListener(type, (e) => e.stopPropagation());

  const render = () => {
    const photos = now().photos;
    const full = photos.length >= MAX_PHOTOS;
    const ids = photos.map((ph) => ph.id).join();
    if (ids !== listed) problem = null; // it was about the photos as they were
    listed = ids;
    for (const ph of photos) seen.add(ph.id);
    note.textContent = sending ? "Uploading…" : full ? FULL_TEXT : problem ?? "";
    note.classList.toggle("failed", !sending && !full && problem !== null);
    for (const key of shown.keys()) if (!photos.some((ph) => ph.id === key)) shown.delete(key);
    thumbs.replaceChildren(...photos.map((ph, i) => {
      const name = "Photo " + (i + 1) + " of " + photos.length + (item.label ? ", " + item.label : "");
      let b = shown.get(ph.id);
      if (!b) {
        b = h("button", { type: "button", class: "thumb" }, h("img", { src: "/files/" + p.sheetId + "/" + ph.file, alt: "" }));
        b.addEventListener("click", () => open(ph));
        shown.set(ph.id, b);
      }
      b.setAttribute("aria-label", name);
      b.title = name;
      return b;
    }));
    if (full && document.activeElement === add) shown.get(photos[photos.length - 1]?.id ?? "")?.focus(); // not lost with the button
    add.classList.toggle("hidden", full);
    if (viewing && !photos.some((ph) => ph.id === viewing?.id)) viewing.close(); // deleted, here or on another device
  };

  /** @param {PhotoItem} ph */
  const open = (ph) => {
    if (viewing) return;
    const gone = () => {
      const cam = now();
      set({ ...cam, photos: cam.photos.filter((other) => other.id !== ph.id) });
      if (!dropped) render();
    };
    const closed = () => {
      viewing = null;
      const thumb = shown.get(ph.id);
      (thumb ?? add).focus(); // Safari does not focus a tapped button, so the dialog cannot give it back by itself
    };
    const close = viewPhoto(shown.get(ph.id)?.getAttribute("aria-label") ?? "Photo", "/files/" + p.sheetId + "/" + ph.file, "/api/sheets/" + p.sheetId + "/cameras/" + id + "/photos/" + ph.id, gone, closed);
    viewing = { id: ph.id, close };
  };

  /** @param {File} file */
  const send = async (file) => {
    const body = await photoJpeg(file);
    if (dropped) return;
    if (!body) problem = FORMAT_TEXT;
    else {
      /** @type {Response | null} */
      let reply = null;
      try {
        reply = await fetch("/api/sheets/" + p.sheetId + "/cameras/" + id + "/photos", { method: "POST", headers: { "Content-Type": "image/jpeg" }, body });
      } catch {
        reply = null;
      }
      if (dropped) return;
      if (reply?.status === 401) {
        unsentPhotos.clear(); // nothing more can be sent, so no question
        location.reload(); // the login lapsed: the login page
        return;
      }
      const got = reply ? /** @type {{ error?: unknown, photo?: PhotoItem }} */ (await reply.json().catch(() => ({}))) : {};
      if (reply?.ok && got.photo) {
        const photo = got.photo;
        if (!seen.has(photo.id)) set({ ...now(), photos: [...now().photos, photo] }); // the socket may have said it first, and its delete too
        problem = null;
      } else {
        const reason = reply === null ? "no connection" : typeof got.error === "string" ? got.error : "the server answered " + reply.status;
        problem = "Not sent: " + reason;
        dlog("camera " + id + " upload failed: " + reason);
      }
    }
    sending--;
    render();
  };

  add.addEventListener("click", () => input.click());
  input.addEventListener("change", () => {
    const files = [...(input.files ?? [])];
    input.value = ""; // the same file can be picked again
    for (const file of files) {
      sending++;
      unsentPhotos.set(file, p.sheetId);
      queue = queue.then(() => send(file)).catch(() => {}).finally(() => unsentPhotos.delete(file));
    }
    render();
  });
  p.recorders.push(() => {
    dropped = true;
    viewing?.close();
    unfollow();
  });
  render();
  return panel;
}

/**
 * A recorder's or camera's panel on a public sheet (spec #164): the label and the controls, every button disabled,
 * never a recording, transcript or photo (the reply holds placements only). Text only through textContent.
 * @param {"recorder" | "camera"} kind @param {{ x: number, y: number, label: string | null }} item @param {...Node} controls
 */
function readOnlyPanel(kind, item, ...controls) {
  const panel = h("div", { class: "audio-bar " + kind + (item.label ? " labelled" : ""), role: "group", "aria-label": item.label ?? (kind === "camera" ? "Camera" : "Recorder"), style: "--x:" + item.x + ";--y:" + item.y });
  if (item.label) panel.append(h("span", { class: "label" }, item.label));
  panel.append(h("div", { class: "row" }, ...controls));
  return panel;
}

/** A recorder as its idle panel shows it, read-only: Record, the time and EN | DE. @param {RecorderItem} item */
function readOnlyRecorder(item) {
  const langs = /** @type {RecorderLang[]} */ (["en", "de"]).map((code) => h("button", { type: "button", class: "icon lang", "aria-label": code.toUpperCase() + ", " + LANG_NAMES[code], "aria-pressed": String(code === item.lang), disabled: "" }, code.toUpperCase()));
  const record = h("button", { type: "button", class: "icon", "aria-label": "Record", title: "Record", disabled: "" }, icon("record"));
  return readOnlyPanel("recorder", item, record, h("span", { class: "time" }, "0:00"), ...langs);
}

// ------------------------------------------------------------------ placed items in step with the server (agent ADR 0079)

/** @typedef {{ audio: AudioItem[], recorders: RecorderItem[], cameras: CameraItem[], hints: HintItem[], sounds: SoundItem[] }} PlacedLists */
/** @typedef {keyof PlacedLists} PlacedKind */
/**
 * What a panel holds of its item: `now` is the item as last known, also once it has left the sheet's list; `set` for what
 * this device did itself (the panel redraws itself then); `stop` when the panel goes.
 * @template T @typedef {{ now: () => T, set: (item: T) => void, stop: () => void }} Followed
 */
/** @typedef {ReturnType<typeof placedItems>} Placed */

/**
 * What the open sheet has placed on its pages, kept in step with the server: the only one to take in a sheet reply or a
 * socket message about it, so the rule for which is newer stands here once, for every kind.
 * @param {SheetReply} first the reply the sheet was opened with
 * @param {() => Promise<SheetReply | null>} read reads the sheet reply again; null when that failed or the sheet was left
 * @param {() => void} showPlaced shows the shown pages' items as they are now
 */
function placedItems(first, read, showPlaced) {
  const listsOf = (/** @type {SheetReply} */ { audio = [], recorders = [], cameras = [], hints = [], sounds = [] }) => ({ audio, recorders, cameras, hints, sounds });
  /** @type {PlacedLists} */
  let lists = listsOf(first);
  let newsCount = 0; // what came since the sheet was opened, so a reply read meanwhile is not taken for newer
  let reads = 0;
  let used = 0; // the latest read whose reply is shown
  /** @type {Set<{ kind: PlacedKind, id: string, show: () => void }>} */
  const followers = new Set();

  /** Only a panel whose own item changed is told: a redraw replaces its buttons, maybe under a finger. @param {Partial<PlacedLists>} part */
  const take = (part) => {
    const next = { ...lists, ...part };
    const text = (/** @type {PlacedLists} */ from, /** @type {PlacedKind} */ kind, /** @type {string} */ id) => JSON.stringify(from[kind].find((item) => item.id === id));
    const changed = [...followers].filter(({ kind, id }) => {
      const now = text(next, kind, id);
      return now !== undefined && now !== text(lists, kind, id);
    });
    lists = next;
    for (const { show } of changed) show();
    showPlaced();
  };

  /** Read everything again: after a socket open, since messages sent while this device was away are lost, and for a new recording's file name. Never rejects; the next open tries again. */
  const catchUp = async () => {
    const mine = ++reads;
    const before = newsCount;
    const reply = await read();
    if (!reply || mine < used) return; // a later read is already shown
    if (newsCount !== before) return catchUp(); // this reply may be older than what came meanwhile
    used = mine;
    take(listsOf(reply));
  };

  return {
    catchUp,

    /** The items of a kind on a page, in file order. @template {PlacedKind} K @param {K} kind @param {string} pageId @returns {PlacedLists[K]} */
    on: (kind, pageId) => /** @type {PlacedLists[typeof kind]} */ (lists[kind].filter((item) => item.page === pageId)),

    /**
     * For a panel: `show` is called when a message or a reply changed the item.
     * @template {PlacedKind} K @param {K} kind @param {PlacedLists[K][number]} item @param {() => void} show
     * @returns {Followed<PlacedLists[K][number]>}
     */
    follow(kind, item, show) {
      let last = item;
      const mine = { kind, id: item.id, show };
      followers.add(mine);
      return {
        now: () => (last = lists[kind].find((other) => other.id === item.id) ?? last),
        set(next) {
          newsCount++; // a reply read before it must not undo it, also when the panel is gone
          last = next;
          lists = { ...lists, [kind]: lists[kind].map((other) => (other.id === next.id ? next : other)) };
        },
        stop: () => void followers.delete(mine),
      };
    },

    /** Take a socket message, if it is about placed items: the camera's, hints' and sounds' carry whole lists. @param {Record<string, unknown>} msg */
    news(msg) {
      const { type, id, photos, hints, sounds } = msg;
      if (type === "recorder" && typeof id === "string" && typeof msg.state === "string") {
        newsCount++; // also for one not known here: a reply on its way may hold it
        const { state, recorded, seconds, text, error } = /** @type {RecorderMsg} */ (/** @type {unknown} */ (msg));
        const known = lists.recorders.find((rec) => rec.id === id)?.recording;
        const recording = { file: "", ...known, recorded, seconds, text, error };
        take({ recorders: lists.recorders.map((rec) => (rec.id === id ? { ...rec, state, recording } : rec)) });
        if (known?.recorded !== recorded) void catchUp(); // a new recording: the message does not carry its file name
      } else if (type === "camera" && typeof id === "string" && Array.isArray(photos)) {
        newsCount++;
        take({ cameras: lists.cameras.map((cam) => (cam.id === id ? { ...cam, photos } : cam)) });
      } else if (type === "hints" && Array.isArray(hints)) {
        newsCount++;
        take({ hints });
      } else if (type === "sounds" && Array.isArray(sounds)) {
        newsCount++;
        take({ sounds });
      }
    },
  };
}

// ------------------------------------------------------------------ rendering

/** @param {number[]} pt */
function pressureOf(pt) {
  const raw = pt[2];
  if (raw === undefined || raw === 0) return 0.5;
  return Math.min(1, Math.max(0, raw));
}

/** @param {Item} item @returns {item is TextItem} */
const isText = (item) => item.kind === "text";
/** @param {Item} item @returns {item is Stroke} */
const isStroke = (item) => item.kind === undefined || item.kind === "stroke";

/** Text is drawn only once the served font is ready (or has failed), then every page is redrawn. */
let fontState = "loading";
const textFont = (/** @type {number} */ size) => size + "px " + TEXT_FONT;
const measureCtx = /** @type {CanvasRenderingContext2D} */ (document.createElement("canvas").getContext("2d"));

/** @param {CanvasRenderingContext2D} ctx @param {TextItem} item */
function drawText(ctx, item) {
  if (fontState === "loading") return;
  ctx.fillStyle = COLORS[item.color];
  ctx.font = textFont(item.size);
  ctx.textBaseline = "alphabetic";
  ctx.textAlign = "left";
  ctx.fillText(item.text, item.x, item.y);
}

/** Does pt lie in the item's box, [x, y - ascent, x + width, y + descent] from the font, padded by the erase radius? @param {TextItem} item @param {number[]} pt */
function inTextBox(item, pt) {
  measureCtx.font = textFont(item.size);
  const m = measureCtx.measureText(item.text);
  const [px = 0, py = 0] = pt;
  return (
    px >= item.x - ERASE_RADIUS && px <= item.x + m.width + ERASE_RADIUS &&
    py >= item.y - m.fontBoundingBoxAscent - ERASE_RADIUS && py <= item.y + m.fontBoundingBoxDescent + ERASE_RADIUS
  );
}

/** @param {CanvasRenderingContext2D} ctx @param {Item[]} strokes */
function drawStrokes(ctx, strokes) {
  ctx.lineCap = "round";
  ctx.lineJoin = "round";
  for (const stroke of strokes) {
    if (isText(stroke)) {
      drawText(ctx, stroke);
      continue;
    }
    if (!isStroke(stroke)) continue; // a kind this client does not know
    ctx.strokeStyle = ctx.fillStyle = COLORS[stroke.color];
    const pts = stroke.points;
    const first = pts[0];
    if (!first) continue;
    if (pts.length === 1) {
      ctx.beginPath();
      ctx.arc(first[0] ?? 0, first[1] ?? 0, (stroke.width * (0.3 + 1.4 * pressureOf(first))) / 2, 0, 7);
      ctx.fill();
      continue;
    }
    for (let i = 1; i < pts.length; i++) drawSegment(ctx, stroke, /** @type {number[]} */ (pts[i - 1]), /** @type {number[]} */ (pts[i]));
  }
}

/** @param {CanvasRenderingContext2D} ctx @param {Stroke} stroke @param {number[]} a @param {number[]} b */
function drawSegment(ctx, stroke, a, b) {
  ctx.strokeStyle = COLORS[stroke.color];
  ctx.lineWidth = stroke.width * (0.3 + 1.4 * pressureOf(b));
  ctx.beginPath();
  ctx.moveTo(a[0] ?? 0, a[1] ?? 0);
  ctx.lineTo(b[0] ?? 0, b[1] ?? 0);
  ctx.stroke();
}

/** @param {CanvasRenderingContext2D} ctx @param {Mark[]} marks */
function drawMarks(ctx, marks) {
  ctx.lineCap = "round";
  ctx.lineJoin = "round";
  for (const mark of marks) {
    if (mark.kind === "stroke") {
      ctx.strokeStyle = MARK_COLOR;
      ctx.lineWidth = mark.width ?? 4;
      ctx.beginPath();
      mark.points.forEach((pt, i) => (i ? ctx.lineTo(pt[0] ?? 0, pt[1] ?? 0) : ctx.moveTo(pt[0] ?? 0, pt[1] ?? 0)));
      ctx.stroke();
    } else {
      ctx.font = "600 " + (mark.size ?? 32) + 'px "Ink Pad Bengali", sans-serif'; // Bengali only, the rest as before
      ctx.textBaseline = "alphabetic";
      ctx.lineWidth = Math.max(4, (mark.size ?? 32) / 5);
      ctx.strokeStyle = "#ffffff";
      ctx.strokeText(mark.text, mark.x, mark.y);
      ctx.fillStyle = MARK_COLOR;
      ctx.fillText(mark.text, mark.x, mark.y);
    }
  }
}

/** @param {Session} s @param {PageState} p */
function redraw(s, p) {
  const ctx = p.canvas?.getContext("2d");
  if (!p.canvas || !ctx) return;
  ctx.clearRect(0, 0, W, H);
  drawStrokes(ctx, p.editing ? p.strokes.filter((it) => it.id !== p.editing) : p.strokes);
  for (const pr of p.prov.values()) drawStrokes(ctx, [pr.stroke]);
  if (s.marksOn) drawMarks(ctx, s.marks[p.id] ?? []);
}

// ---------------------------------------------------------------------- ops

const inkUrl = (/** @type {PageState} */ p) => "/api/sheets/" + p.sheetId + "/pages/" + p.id + "/ink";
const newId = () => Array.from(crypto.getRandomValues(new Uint8Array(6)), (b) => b.toString(16).padStart(2, "0")).join("");

/** Queue an op of this device and send it if the socket is live; it is resent until acked. */
/** @param {Session} s @param {OpMsg} msg */
function sendOp(s, msg) {
  msg.op = newId();
  dlog(`op send ${msg.type} op=${msg.op} id=${msg.type === "erase" ? msg.id : msg.stroke.id} ${s.live ? "live" : "socket down, queued"}`);
  queueOf(s.id).set(msg.op, msg);
  persistOp(s.id, msg);
  s.send(msg);
  refreshStatus();
}

/**
 * Apply an op to a page in memory by the server's rules: an add of a known or erased id, a
 * restore of a stroke already shown and an erase of an unknown id change nothing.
 * @param {PageState} p @param {OpMsg} msg @returns {boolean} true when the page changed
 */
function applyOp(p, msg) {
  if (msg.type === "erase") {
    const i = p.strokes.findIndex((st) => st.id === msg.id);
    if (i < 0) return false;
    p.strokes.splice(i, 1);
    p.erased.add(msg.id);
    return true;
  }
  const { stroke } = msg;
  const replaced = dropProv(p, stroke.id); // the real stroke takes over from the provisional one
  if (p.strokes.some((st) => st.id === stroke.id)) return replaced;
  if (msg.type === "add" && p.erased.has(stroke.id)) return replaced;
  p.erased.delete(stroke.id);
  p.strokes.push(stroke); // a restored stroke is drawn last, as on the server
  return true;
}

/** Forget a provisional stroke; true when there was one. */
/** @param {PageState} p @param {string} id */
function dropProv(p, id) {
  const pr = p.prov.get(id);
  if (!pr) return false;
  clearTimeout(pr.timer);
  p.prov.delete(id);
  return true;
}

/** A draw from another device: its stroke so far, shown until the add arrives (or a few seconds pass). */
/** @param {Session} s @param {DrawMsg} msg */
function onDraw(s, msg) {
  const p = s.pages.find((q) => q.id === msg.page);
  if (!p || !p.loaded || p.buffer || !p.canvas) return;
  if (p.erased.has(msg.id) || p.strokes.some((st) => st.id === msg.id)) return;
  let pr = p.prov.get(msg.id);
  if (!pr) {
    pr = { stroke: { id: msg.id, color: msg.color, width: msg.width, points: [] }, timer: 0 };
    p.prov.set(msg.id, pr);
  }
  const { stroke } = pr;
  stroke.points.length = Math.min(stroke.points.length, msg.first);
  const from = stroke.points.length;
  stroke.points.push(...msg.points);
  clearTimeout(pr.timer);
  pr.timer = window.setTimeout(() => {
    if (dropProv(p, msg.id)) redraw(s, p);
  }, PROVISIONAL_MS);
  const ctx = p.canvas.getContext("2d");
  if (!ctx || from === 0) return redraw(s, p);
  ctx.lineCap = "round";
  for (let i = from; i < stroke.points.length; i++) drawSegment(ctx, stroke, /** @type {number[]} */ (stroke.points[i - 1]), /** @type {number[]} */ (stroke.points[i]));
}

/** Another device erased a stroke: Undo or Redo here must not bring it back. */
/** @param {Session} s @param {string} id */
function dropSteps(s, id) {
  const without = (/** @type {Step[]} */ steps) => {
    for (const st of steps) {
      st.strokes = st.strokes.filter((x) => x.id !== id);
      if (st.old?.id === id) st.strokes = []; // an edit has two items: losing either ends the step
    }
    return steps.filter((st) => st.strokes.length);
  };
  s.undo = without(s.undo);
  s.redo = without(s.redo);
  s.refreshTools();
}

/** @param {Session} s @param {PageState} p @param {OpMsg} msg */
function applyRemote(s, p, msg) {
  const changed = applyOp(p, msg);
  if (changed && msg.type === "erase") dropSteps(s, msg.id);
  return changed;
}

/** An op forwarded from another device. */
/** @param {Session} s @param {OpMsg} msg */
function onRemoteOp(s, msg) {
  const p = s.pages.find((q) => q.id === msg.page);
  if (!p) return;
  if (p.buffer) p.buffer.push(msg); // replayed on top of the GET reply
  else if (p.loaded && applyRemote(s, p, msg)) redraw(s, p);
}

/**
 * Read a page's ink while the socket is live. Ops forwarded meanwhile are buffered and replayed
 * on top of the reply, then this device's unacked ops, so no stroke falls in between.
 * @param {Session} s @param {PageState} p
 */
function fetchInk(s, p) {
  const token = {};
  p.loading = token;
  p.buffer = [];
  api("GET", inkUrl(p))
    .then((reply) => {
      if (p.loading !== token) return; // a newer read superseded this one
      const ink = /** @type {InkReply} */ (reply);
      const buffered = p.buffer ?? [];
      p.loading = null;
      p.buffer = null;
      p.strokes = ink.strokes;
      p.erased = new Set(ink.erased);
      for (const msg of buffered) if (msg.op) applyOp(p, msg); else applyRemote(s, p, msg); // own acked ops carry their op id
      for (const msg of queueOf(s.id).values()) if (msg.page === p.id) applyOp(p, msg);
      if (p.active && !p.strokes.includes(p.active)) p.strokes.push(p.active);
      p.loaded = true;
      if (p.el) p.el.dataset.ink = "loaded";
      redraw(s, p);
    })
    .catch((err) => {
      if (p.loading !== token) return;
      p.loading = null;
      p.buffer = null;
      if (err instanceof ApiError && err.status === 404) {
        p.dropped = true; // deleted elsewhere: nothing to retry
        p.onGone?.();
        return;
      }
      if (p.el) p.el.dataset.ink = "error";
      window.setTimeout(() => {
        if (current === s && s.live && p.canvas && !p.loading && !p.dropped) fetchInk(s, p);
      }, 3000);
    });
}

document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "hidden") penDown = false; // the pen's pointerup may never arrive
});
window.addEventListener("pagehide", () => {
  penDown = false;
  if (current) for (const msg of queueOf(current.id).values()) current.send(msg); // only goes out while the socket is open
});

// ----------------------------------------------------------------- sheet view

/** @param {unknown} err */
const errorText = (err) => String(err instanceof Error ? err.message : err);

/** Wrap a click handler so a failed request tells the user instead of vanishing. */
/** @param {() => Promise<void>} fn */
const guarded = (fn) => async () => {
  try {
    await fn();
  } catch (err) {
    alert(errorText(err));
  }
};

let route = 0;
/** @type {Session | null} */
let current = null;

const PEN_MODE_KEY = "inkpad.penMode";
let penMode = false;
try {
  penMode = localStorage.getItem(PEN_MODE_KEY) === "1";
} catch {
  /* storage blocked: pen mode lasts for the session only */
}
/** Shown in the sheet toolbar while pen mode is on; a tap turns it off. */
const penModeButton = h("button", { type: "button", "aria-pressed": "true" }, "Pen mode");
penModeButton.addEventListener("click", () => setPenMode(false));

/** @param {boolean} on */
function setPenMode(on) {
  penMode = on;
  document.body.classList.toggle("pen-mode", on);
  penModeButton.classList.toggle("hidden", !on);
  try {
    if (on) localStorage.setItem(PEN_MODE_KEY, "1");
    else localStorage.removeItem(PEN_MODE_KEY);
  } catch {
    /* session only */
  }
}
document.body.classList.toggle("pen-mode", penMode);
penModeButton.classList.toggle("hidden", !penMode);

const SCRATCH_KEY = "inkpad.scratchOut";
let scratchOut = true; // on by default, saved per device like pen mode and pen size
try {
  scratchOut = localStorage.getItem(SCRATCH_KEY) !== "0";
} catch {
  /* storage blocked: on */
}

const FOOTER_LOCK_KEY = "inkpad.footerLock";
let footerLocked = false; // the buttons under the pages take no touch, so a resting palm cannot press them; saved per device
try {
  footerLocked = localStorage.getItem(FOOTER_LOCK_KEY) === "1";
} catch {
  /* storage blocked: unlocked */
}
document.body.classList.toggle("footer-locked", footerLocked);

/**
 * The button under a page that a pen or mouse press just began on: while locked, only that press may click it, once.
 * Any other press forgets it, a touch anywhere included: iOS can move a finger's click to a button beside its pointerdown
 * and calls that click a mouse one, and a palm that rested first can lift while the pen writes.
 * @type {Element | null}
 */
let footerPress = null;
document.addEventListener("pointerdown", (e) => {
  footerPress = e.pointerType !== "touch" && e.target instanceof Element ? e.target.closest(".caption button") : null;
}, true);

/** @typedef {keyof typeof PEN_SIZES} PenSize */
const PEN_SIZE_KEY = "inkpad.penSize";
/** @type {PenSize} */
let penSize = "thin";
try {
  const saved = localStorage.getItem(PEN_SIZE_KEY);
  if (saved && saved in PEN_SIZES) penSize = /** @type {PenSize} */ (saved);
} catch {
  /* storage blocked: thin */
}

/**
 * The Pencil's latest touch while it touches the screen: iPad PointerEvent.pressure is a constant 0.12,
 * Touch.force is real. The floor 0.01 keeps a light touch from reading as 0, which means "no pressure".
 * @type {{ force: number, x: number, y: number } | null}
 */
let stylus = null;
/** @param {TouchEvent} e */
function readStylus(e) {
  const t = Array.from(e.touches).find((t) => "touchType" in t && t.touchType === "stylus");
  stylus = t ? { force: Math.round(Math.min(1, Math.max(0.01, t.force)) * 100) / 100, x: t.clientX, y: t.clientY } : null;
}

/** iPad marks Pencil touches (touchType "stylus"): there a cancelled stroke is a system gesture. */
let stylusSeen = false;
/** The pen is touching the screen anywhere; cleared wherever it lifts. */
let penDown = false;
/** A press on an audio bar is for the bar (agent ADR 0027): the Pencil tapping Play is not writing. @param {Event} e */
const onAudioBar = (e) => e.target instanceof Element && e.target.closest(".audio-bar") !== null;
document.addEventListener(
  "touchstart",
  (e) => {
    for (const t of Array.from(e.touches)) if ("touchType" in t && t.touchType === "stylus") stylusSeen = true;
    if (stylusSeen && penMode) setPenMode(false); // iPad: fingers never draw, pen mode is not needed
  },
  { capture: true, passive: true },
);
// Native iPad shell (issue 69, agent ADR 0030): a WKWebView app with a Pencil recognizer reports through
// window.webkit.messageHandlers.inkpad and feeds Pencil touches in through window.inkpadNative.pen.
// Nothing here exists in a normal browser.
/** @typedef {{ pen(phase: string, points: number[][]): void, log(msg: string): void }} InkpadNative */
/** @typedef {{ postMessage(message: unknown): void }} NativeHandler */
const nativeWindow = /** @type {Window & { webkit?: { messageHandlers?: { inkpad?: NativeHandler } }, inkpadNative?: InkpadNative }} */ (window);
const nativeHandler = nativeWindow.webkit?.messageHandlers?.inkpad;
/** Controls that sit over a page: a Pencil touch on one is left to WebKit so it clicks (the page reports their rects). */
const NATIVE_CONTROLS = "#bar, .audio-bar, #debug, #debug-bar, #agent-reply, #agent-note, .page input";
const NATIVE_ID = 7001; // the pointer id of every native stroke
// The native side sees every Pencil touch, including the ones WebKit drops, but WebKit still delivers the ones it keeps
// (the shell cannot hide them). So while the bridge is on, only the native stream draws: WebKit's own pen events on a
// page are stopped here, before any other listener, so one Pencil touch is one stroke and no palm state hangs on them.
if (nativeHandler) {
  for (const type of ["pointerdown", "pointermove", "pointerup", "pointercancel", "lostpointercapture"]) {
    document.addEventListener(type, (e) => {
      const pe = /** @type {PointerEvent} */ (e);
      const t = e.target;
      if (pe.pointerType !== "pen" || pe.pointerId === NATIVE_ID || !(t instanceof Element) || !t.closest(".page") || t.closest(NATIVE_CONTROLS)) return;
      e.stopImmediatePropagation();
    }, true);
  }
}
/** performance.now() of the last pen pointerdown or pointermove: a pen down this long without a sign of life is stuck. */
let penSeenAt = -Infinity;
const STUCK_PEN_MS = 5000;
document.addEventListener("pointerdown", (e) => {
  if (e.pointerType === "pen" && !onAudioBar(e)) {
    penDown = true;
    penSeenAt = performance.now();
  }
}, true);
document.addEventListener("pointermove", (e) => {
  if (e.pointerType === "pen" && penDown && !onAudioBar(e)) penSeenAt = performance.now();
}, true);
/** performance.now() of the last Pencil lift. */
let penUpAt = -Infinity;
const penLifted = (/** @type {PointerEvent} */ e) => {
  if (e.pointerType === "pen") {
    penDown = false;
    penUpAt = performance.now();
  }
};
/** A finger that lands while the Pencil is down, or this soon after it lifts, is a palm (agent ADR 0005, amended). */
const PALM_MS = 600;
/** The Pencil is down and was seen moving lately, or lifted a moment ago. */
const penHeld = () => penDown && performance.now() - penSeenAt < STUCK_PEN_MS;
const penBusy = () => penHeld() || performance.now() - penUpAt < PALM_MS;
/** Controls where a finger tap must always work: the toolbar, dialogs, panels, buttons and fields. */
const TAP_TARGETS = "button, a, input, textarea, select, label, summary, dialog, .audio-bar, #bar, #debug, #agent-reply";
// On the whole document apart from controls, and not passive: a palm in a margin between pages must not
// start a native scroll that swallows the next stroke, but a tap on Undo right after writing must work.
document.addEventListener(
  "touchstart",
  (e) => {
    if (!palmGuardOn || !e.cancelable || !penBusy()) return;
    if (e.target instanceof Element && e.target.closest(TAP_TARGETS)) return;
    const fingers = Array.from(e.changedTouches ?? []).filter((t) => !("touchType" in t) || t.touchType !== "stylus");
    if (!fingers.length) return;
    prevent(e, "palm guard");
    dlog(`palm guard: finger touchstart ${penDown ? "while the pen is down" : `${Math.round(performance.now() - penUpAt)} ms after the pen lifted`}`);
  },
  { capture: true, passive: false },
);
document.addEventListener("pointerup", penLifted, true);
document.addEventListener("pointercancel", penLifted, true);
document.addEventListener("lostpointercapture", penLifted, true);

if (nativeHandler) {
  const post = (/** @type {unknown} */ m) => nativeHandler.postMessage(m);
  // Issue 69: finger scroll died now and then in the shell. While Debug is on, a finger that has moved 30 px on a page
  // asks native to log its gesture state (the web view's pan, our recognizer), once per touch.
  /** @type {Map<number, number[] | null>} touch id -> start point, null once probed */
  const probeFrom = new Map();
  document.addEventListener("touchstart", (e) => {
    for (const t of Array.from(e.changedTouches ?? [])) {
      const finger = !("touchType" in t) || t.touchType !== "stylus";
      if (debugOn && finger && t.target instanceof Element && t.target.closest(".page")) probeFrom.set(t.identifier, [t.clientX, t.clientY]);
    }
  }, { capture: true, passive: true });
  document.addEventListener("touchmove", (e) => {
    for (const t of Array.from(e.changedTouches ?? [])) {
      const from = probeFrom.get(t.identifier);
      if (!from || Math.hypot(t.clientX - (from[0] ?? 0), t.clientY - (from[1] ?? 0)) < 30) continue;
      probeFrom.set(t.identifier, null);
      post({ type: "probe" });
    }
  }, { capture: true, passive: true });
  for (const type of ["touchend", "touchcancel"])
    document.addEventListener(type, (e) => {
      for (const t of Array.from(/** @type {TouchEvent} */ (e).changedTouches ?? [])) probeFrom.delete(t.identifier);
    }, { capture: true, passive: true });
  const CONTROLS = NATIVE_CONTROLS;
  const SILENT_MS = 1000; // a native stroke with no call for this long is taken as cancelled (the native side sends heartbeats)
  /** @type {Element | null} the page element the native stroke started on */
  let nativeEl = null;
  let nativeXY = [0, 0];
  let nativeMoves = 0;
  let silence = 0;
  /** End the native stroke the way the system would: kept when it has a line, dropped when it is only a down. */
  const cancelNative = () => {
    clearTimeout(silence);
    const el = nativeEl;
    nativeEl = null;
    if (!el) return;
    if (nativeMoves === 0) el.dispatchEvent(new CustomEvent("inkpad-drop"));
    else fire("pointercancel", nativeXY[0] ?? 0, nativeXY[1] ?? 0, 0, el);
  };
  const watch = () => {
    clearTimeout(silence);
    silence = window.setTimeout(() => {
      dlog("native stroke silent for 1 s: cancelled");
      cancelNative();
    }, SILENT_MS);
  };
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "hidden") cancelNative();
  });
  window.addEventListener("pagehide", cancelNative);
  const vv = window.visualViewport;
  // The native side works in the web view's own coordinates: the visual viewport, which a pinch zoom shifts and scales.
  const toClient = (/** @type {number} */ x, /** @type {number} */ y) => [(x / (vv?.scale || 1)) + (vv?.offsetLeft ?? 0), (y / (vv?.scale || 1)) + (vv?.offsetTop ?? 0)];
  const fire = (/** @type {string} */ type, /** @type {number} */ x, /** @type {number} */ y, /** @type {number} */ pressure, /** @type {Element | null} */ target = nativeEl) => {
    nativeXY = [x, y];
    target?.dispatchEvent(
      new PointerEvent(type, { bubbles: true, cancelable: true, composed: true, pointerId: NATIVE_ID, pointerType: "pen", isPrimary: true, clientX: x, clientY: y, pressure, buttons: type === "pointerup" || type === "pointercancel" ? 0 : 1 }),
    );
  };
  nativeWindow.inkpadNative = {
    /** @param {"down" | "move" | "up" | "cancel"} phase @param {number[][]} points [clientX, clientY, force 0..1] in the web view's coordinates */
    pen(phase, points) {
      stylusSeen = true; // a native Pencil is a stylus: a cancel is a system gesture, never a pan
      const pts = points.map(([x, y, f]) => [...toClient(x ?? 0, y ?? 0), f ?? 0]);
      if (phase === "down") {
        cancelNative(); // a stroke whose end never came
        const [x = 0, y = 0] = pts[0] ?? [];
        // Backstop: the native side already skips controls and open dialogs; a touch that still lands on one draws nothing.
        // (Some panels have pointer-events none, so test the rectangles, not the element at the point.)
        const top = document.elementFromPoint(x, y);
        nativeEl = top?.closest(".page") ?? null;
        const onControl = Array.from(document.querySelectorAll(CONTROLS)).some((el) => {
          const r = el.getBoundingClientRect();
          return x >= r.left && x < r.right && y >= r.top && y < r.bottom;
        });
        if (!nativeEl || onControl || top?.closest(TAP_TARGETS) || document.querySelector("dialog[open]")) {
          nativeEl = null;
          dlog("native pencil down on a control or outside a page: ignored");
          return;
        }
        nativeMoves = 0;
        fire("pointerdown", x, y, pts[0]?.[2] ?? 0);
        for (const [mx = 0, my = 0, f = 0] of pts.slice(1)) {
          fire("pointermove", mx, my, f);
          nativeMoves++;
        }
        watch();
        return;
      }
      if (!nativeEl) return; // no live native stroke: a late move or end is dropped
      for (const [mx = 0, my = 0, f = 0] of pts) {
        fire("pointermove", mx, my, f);
        nativeMoves++;
      }
      if (phase === "move") {
        watch(); // also for an empty move: the native heartbeat while the Pencil rests
      } else if (phase === "up") {
        clearTimeout(silence);
        fire("pointerup", nativeXY[0] ?? 0, nativeXY[1] ?? 0, 0);
        nativeEl = null;
      } else cancelNative();
    },
    /** @param {string} msg a line for the debug log */
    log(msg) {
      dlog(msg);
    },
  };
  // Tell the native side where the pages are, in its coordinates, whenever they may have moved.
  let lastRects = "";
  let rectFrame = 0;
  const sendRects = () => {
    rectFrame = 0;
    const k = vv?.scale || 1;
    const rects = Array.from(document.querySelectorAll(".page"), (el) => {
      const r = el.getBoundingClientRect();
      return { x: (r.left - (vv?.offsetLeft ?? 0)) * k, y: (r.top - (vv?.offsetTop ?? 0)) * k, w: r.width * k, h: r.height * k };
    });
    // While a dialog is open nothing under it may be claimed. Hidden controls have no size and are skipped.
    const open = document.querySelector("dialog[open]") !== null;
    const holes = Array.from(document.querySelectorAll(CONTROLS), (el) => el.getBoundingClientRect())
      .filter((r) => r.width > 0 && r.height > 0)
      .map((r) => ({ x: (r.left - (vv?.offsetLeft ?? 0)) * k, y: (r.top - (vv?.offsetTop ?? 0)) * k, w: r.width * k, h: r.height * k }));
    const msg = { type: "pages", rects: open ? [] : rects, holes };
    const json = JSON.stringify(msg);
    if (json === lastRects) return;
    lastRects = json;
    post(msg);
  };
  const askRects = () => {
    if (!rectFrame) rectFrame = requestAnimationFrame(sendRects);
  };
  window.addEventListener("scroll", askRects, { passive: true });
  window.addEventListener("resize", askRects);
  vv?.addEventListener("resize", askRects);
  vv?.addEventListener("scroll", askRects);
  new ResizeObserver(askRects).observe(document.body);
  new MutationObserver(askRects).observe(document.body, { childList: true, subtree: true, attributes: true, attributeFilter: ["open", "class", "hidden"] });
  askRects();
}

/** Touch pointers down on any page (script scroll counts fingers). */
const pageTouches = new Set();
const GLIDE_MIN = 0.3; // px per ms at release that starts a glide
const GLIDE_MAX = 4; // px per ms, the fastest glide
let glideFrame = 0;
/** The short momentum glide after a script scroll: decays each frame, stops on a new touch. @param {number} vx @param {number} vy */
function glide(vx, vy) {
  let last = performance.now();
  const step = (/** @type {number} */ now) => {
    const dt = Math.max(0, now - last);
    last = now;
    window.scrollBy(vx * dt, vy * dt);
    const k = Math.pow(0.95, dt / 16);
    vx *= k;
    vy *= k;
    glideFrame = Math.hypot(vx, vy) > 0.02 ? requestAnimationFrame(step) : 0;
  };
  glideFrame = requestAnimationFrame(step);
}
document.addEventListener("touchstart", () => {
  if (!glideFrame) return;
  cancelAnimationFrame(glideFrame);
  glideFrame = 0;
}, { capture: true, passive: true });
// A pointerup lost with its page (removed mid-touch) must not count as a finger for ever.
document.addEventListener("touchend", (e) => {
  if (scriptScroll && !e.touches.length) pageTouches.clear();
}, { capture: true, passive: true });

/** @param {Session} s @param {PageState} p */
function makeLive(s, p) {
  if (p.canvas || !p.el) return;
  const canvas = h("canvas");
  canvas.width = W;
  canvas.height = H;
  p.canvas = canvas;
  p.el.append(canvas);
  if (p.background) {
    const img = h("img", { alt: "", src: "/files/" + p.sheetId + "/" + p.background });
    p.img = img;
    p.el.prepend(img);
  }
  redraw(s, p);
  if (s.live && !p.loaded && !p.loading) fetchInk(s, p); // else the socket's first message does it
}

/** @param {PageState} p */
function freeCanvas(p) {
  if (p.canvas) {
    p.canvas.width = 0;
    p.canvas.height = 0;
    p.canvas.remove();
    p.canvas = null;
  }
  p.img?.remove();
  p.img = null;
}

/** @param {Session} s */
function reconcile(s) {
  const mid = window.innerHeight / 2;
  const near = [...s.visible]
    .filter((p) => p.el)
    .sort((a, b) => dist(a, mid) - dist(b, mid))
    .slice(0, MAX_LIVE);
  for (const p of s.pages) if (!near.includes(p)) freeCanvas(p);
  for (const p of near) makeLive(s, p);
}
/** @param {PageState} p @param {number} mid */
function dist(p, mid) {
  const r = p.el?.getBoundingClientRect();
  return r ? Math.abs((r.top + r.bottom) / 2 - mid) : Infinity;
}

/** @param {number[]} pt @param {number[][]} pts */
function nearStroke(pt, pts) {
  const [px = 0, py = 0] = pt;
  for (let i = 0; i < pts.length; i++) {
    const [ax = 0, ay = 0] = pts[i] ?? [];
    const [bx = ax, by = ay] = pts[i + 1] ?? pts[i] ?? [];
    const dx = bx - ax;
    const dy = by - ay;
    const len2 = dx * dx + dy * dy;
    const t = len2 ? Math.max(0, Math.min(1, ((px - ax) * dx + (py - ay) * dy) / len2)) : 0;
    if (Math.hypot(px - (ax + t * dx), py - (ay + t * dy)) <= ERASE_RADIUS) return true;
  }
  return false;
}

/**
 * @typedef {{ zigzag: boolean, legs: number, meanLeg: number, onAxis: number, ink: number, over: number[], covered: number, targets: Stroke[] }} ScratchCheck
 * zigzag: pts passed the zigzag rule; covered: strokes the swept box covers; ink: share of pts inside the padded box of those; over: how far the stroke's bounding box sticks out of theirs (left, right, top, bottom); targets: covered, when ink is high enough.
 */
/**
 * Judges a stroke at pen up. targets are the strokes a scratch-out erases: [] when pts is not a zigzag
 * along one axis, covers no ink, or lies mostly off the ink it covers (writing that runs on past the last letter).
 * @param {number[][]} pts @param {Stroke[]} others
 * @returns {ScratchCheck}
 */
function scratchCheck(pts, others) {
  /** @type {ScratchCheck} */
  const res = { zigzag: false, legs: 0, meanLeg: 0, onAxis: 0, ink: 0, over: [], covered: 0, targets: [] };
  if (pts.length < 2) return res;
  const n = pts.length;
  const mx = pts.reduce((a, q) => a + (q[0] ?? 0), 0) / n;
  const my = pts.reduce((a, q) => a + (q[1] ?? 0), 0) / n;
  let sxx = 0, syy = 0, sxy = 0;
  for (const q of pts) {
    const dx = (q[0] ?? 0) - mx, dy = (q[1] ?? 0) - my;
    sxx += dx * dx; syy += dy * dy; sxy += dx * dy;
  }
  const th = 0.5 * Math.atan2(2 * sxy, sxx - syy);
  const ux = Math.cos(th), uy = Math.sin(th); // main direction; the normal is (-uy, ux)
  const along = (/** @type {number[]} */ q) => ((q[0] ?? 0) - mx) * ux + ((q[1] ?? 0) - my) * uy;
  const across = (/** @type {number[]} */ q) => -((q[0] ?? 0) - mx) * uy + ((q[1] ?? 0) - my) * ux;
  // Legs run between extremes of the axis projection; a reversal needs SCRATCH_MIN_LEG of travel back.
  /** @type {number[][]} */
  const legs = [];
  let from = /** @type {number[]} */ (pts[0]), ext = from, dir = 0;
  for (const q of pts) {
    const d = along(q) - along(ext);
    if (dir === 0 ? Math.abs(d) >= SCRATCH_MIN_LEG : d * dir > 0) { dir = Math.sign(d); ext = q; }
    else if (dir !== 0 && -d * dir >= SCRATCH_MIN_LEG) {
      legs.push([(ext[0] ?? 0) - (from[0] ?? 0), (ext[1] ?? 0) - (from[1] ?? 0)]);
      from = ext; ext = q; dir = -dir;
    }
  }
  legs.push([(ext[0] ?? 0) - (from[0] ?? 0), (ext[1] ?? 0) - (from[1] ?? 0)]);
  if (legs.length < SCRATCH_MIN_LEGS) return res;
  const total = legs.reduce((s, [x = 0, y = 0]) => s + Math.hypot(x, y), 0);
  const cos = Math.cos((SCRATCH_AXIS_DEG * Math.PI) / 180);
  const onAxis = legs.filter(([x = 0, y = 0]) => Math.abs(x * ux + y * uy) >= cos * Math.hypot(x, y)).length;
  Object.assign(res, { legs: legs.length, meanLeg: total / legs.length, onAxis: onAxis / legs.length });
  if (total < SCRATCH_MIN_MEAN_LEG * legs.length) return res; // handwriting, not a scratch
  if (onAxis < SCRATCH_AXIS_SHARE * legs.length) return res;
  res.zigzag = true;
  const a = pts.map(along), c = pts.map(across);
  const [a0, a1] = [Math.min(...a) - SCRATCH_PAD, Math.max(...a) + SCRATCH_PAD];
  const [c0, c1] = [Math.min(...c) - SCRATCH_PAD, Math.max(...c) + SCRATCH_PAD];
  const targets = others.filter((st) => {
    const inside = st.points.filter((q) => along(q) >= a0 && along(q) <= a1 && across(q) >= c0 && across(q) <= c1).length;
    return inside >= SCRATCH_COVER * st.points.length;
  });
  res.covered = targets.length;
  if (!targets.length) return res;
  // A scratch lands on ink: most of its own points lie in the padded box of what it would erase.
  const xs = targets.flatMap((st) => st.points.map((q) => q[0] ?? 0)), ys = targets.flatMap((st) => st.points.map((q) => q[1] ?? 0));
  const [x0, x1, y0, y1] = [Math.min(...xs) - SCRATCH_PAD, Math.max(...xs) + SCRATCH_PAD, Math.min(...ys) - SCRATCH_PAD, Math.max(...ys) + SCRATCH_PAD];
  res.ink = pts.filter((q) => (q[0] ?? 0) >= x0 && (q[0] ?? 0) <= x1 && (q[1] ?? 0) >= y0 && (q[1] ?? 0) <= y1).length / pts.length;
  const px = pts.map((q) => q[0] ?? 0), py = pts.map((q) => q[1] ?? 0);
  res.over = [x0 + SCRATCH_PAD - Math.min(...px), Math.max(...px) - (x1 - SCRATCH_PAD), y0 + SCRATCH_PAD - Math.min(...py), Math.max(...py) - (y1 - SCRATCH_PAD)];
  if (res.ink >= SCRATCH_INK) res.targets = targets;
  return res;
}

/** One debug line for a stroke that passed the zigzag rule: its verdict, metrics and points (whole units, thinned to SCRATCH_LOG_POINTS). @param {string} id @param {number[][]} pts @param {ScratchCheck} r */
function logScratch(id, pts, r) {
  const step = Math.ceil(pts.length / SCRATCH_LOG_POINTS);
  const kept = pts.filter((_, i) => i % step === 0 || i === pts.length - 1).map((q) => [Math.round(q[0] ?? 0), Math.round(q[1] ?? 0)]);
  dlog(
    `scratch-check verdict=${r.targets.length ? "scratch-out" : "ink"} id=${id} legs=${r.legs} meanLeg=${r.meanLeg.toFixed(1)} onAxis=${r.onAxis.toFixed(2)} ink=${r.ink.toFixed(2)} over=${r.over.map(Math.round).join(",")} covered=${r.covered} targets=${r.targets.length} points=${pts.length} pts=${JSON.stringify(kept)}`,
  );
}

/** @param {Session} s @param {PageState} p @param {number[]} pt */
function eraseAt(s, p, pt) {
  let hit = false;
  let textHit = false; // only the topmost text item under the eraser goes
  for (let i = p.strokes.length - 1; i >= 0; i--) {
    const stroke = /** @type {Item} */ (p.strokes[i]);
    if (isText(stroke)) {
      if (textHit || !inTextBox(stroke, pt)) continue;
      textHit = true;
    } else if (!isStroke(stroke) || !nearStroke(pt, stroke.points)) continue;
    applyOp(p, { type: "erase", page: p.id, id: stroke.id });
    s.undo.push({ type: "erase", pageId: p.id, strokes: [stroke] });
    sendOp(s, { type: "erase", page: p.id, id: stroke.id });
    hit = true;
  }
  if (hit) {
    s.redo.length = 0;
    redraw(s, p);
    s.refreshTools();
  }
}

// ----------------------------------------------------------------- typed answers

/** The server's DejaVu Sans and Noto Sans Bengali, loaded for the canvas; text appears (and every page redraws) when both settle. */
/** @param {string} state */
function fontSettled(state) {
  fontState = state;
  if (current) for (const p of current.pages) redraw(current, p);
}
Promise.all([document.fonts.load(textFont(32)), document.fonts.load(textFont(32), "ক")]).then(
  ([latin, bengali]) => fontSettled(latin.length && bengali.length ? "ready" : "failed"),
  () => fontSettled("failed"),
);

/**
 * The one open text input, if any: where it sits in page units, the item it edits and the pen it uses.
 * @type {{ s: Session, p: PageState, x: number, y: number, old: TextItem | null, color: PenColor, size: number, input: HTMLInputElement } | null}
 */
let typing = null;

/** One line of at most MAX_TEXT code points without control, format or separator characters (the zero width joiner stays, emoji need it). @param {string} raw */
const cleanText = (raw) =>
  Array.from(raw.replace(/[\p{Cc}\p{Cf}\p{Zl}\p{Zp}\p{Cs}]/gu, (c) => (c.codePointAt(0) === 0x200d ? c : "")))
    .slice(0, MAX_TEXT)
    .join("")
    .trim();

/** Commit (or drop) the open input and take it away. @param {boolean} commit */
function closeText(commit) {
  const t = typing;
  if (!t) return;
  typing = null; // first, so the blur that removing the input may cause does nothing
  const text = cleanText(t.input.value);
  t.input.remove();
  t.p.editing = null;
  if (commit && !t.p.dropped) commitText(t, text);
  redraw(t.s, t.p);
}

/** @param {NonNullable<typeof typing>} t @param {string} text */
function commitText({ s, p, x, y, color, size, old }, text) {
  // Looked up by id: a re-read of the ink replaces the objects. Someone else may have erased it meanwhile.
  const found = old && p.strokes.find((it) => it.id === old.id && isText(it));
  const was = found && isText(found) ? found : null;
  /** @param {TextItem} item @returns {string | undefined} the op id of the add */
  const add = (item) => {
    /** @type {OpMsg} */
    const msg = { type: "add", page: p.id, stroke: item };
    applyOp(p, msg);
    if (!old || item.id !== old.id) dlog(`text item placed id=${item.id} x=${item.x} y=${item.y} chars=${[...item.text].length}`);
    sendOp(s, msg);
    return msg.op;
  };
  /** @param {TextItem} item @param {string} [after] wait for the ack of this op */
  const erase = (item, after) => {
    applyOp(p, { type: "erase", page: p.id, id: item.id });
    sendOp(s, { type: "erase", page: p.id, id: item.id, after });
  };
  const fresh = () => /** @type {TextItem} */ ({ id: newId(), kind: "text", color, size, x, y, text });
  if (was && text === was.text) return;
  if (was && !text) {
    erase(was, undefined); // an empty edit deletes
    s.undo.push({ type: "erase", pageId: p.id, strokes: [was] });
  } else if (!text) return;
  else if (was) {
    const item = fresh();
    erase(was, add(item)); // the old item goes only after the new one is saved: a refused add never loses the answer
    s.undo.push({ type: "edit", pageId: p.id, strokes: [item], old: was });
  } else {
    const item = fresh();
    add(item);
    s.undo.push({ type: "add", pageId: p.id, strokes: [item] });
  }
  s.redo.length = 0;
  s.refreshTools();
}

/** Open the one-line input on a page with the text baseline at (x, y); old is the item it edits. @param {Session} s @param {PageState} p @param {number} x @param {number} y @param {TextItem | null} old */
function openText(s, p, x, y, old) {
  closeText(true);
  if (!p.el) return;
  const width = p.el.getBoundingClientRect().width;
  const scale = width / W;
  const color = old?.color ?? s.color;
  const size = old?.size ?? TEXT_SIZES[penSize];
  const font = Math.max(16, size * scale); // 16 px at least, or iOS zooms into the field
  const minW = Math.max(120 * scale, font * 4); // a caret box that grows as you type, up to the page edge
  const left = Math.min(Math.max(0, x * scale), Math.max(0, width - minW));
  const fit = (/** @type {string} */ value) => {
    measureCtx.font = font + "px " + TEXT_FONT;
    return Math.min(width - left, Math.max(minW, measureCtx.measureText(value).width + font * 1.5));
  };
  const input = h("input", {
    type: "text", class: "typed", "aria-label": "Typed answer", autocomplete: "off", autocapitalize: "off", spellcheck: "false", enterkeyhint: "done",
    style: `left:${left}px;top:${y * scale - 0.846 * font}px;width:${fit(old?.text ?? "")}px;height:${font}px;font-size:${font}px;color:${COLORS[color]}`,
  });
  input.value = old?.text ?? "";
  input.addEventListener("input", () => {
    input.style.width = fit(input.value) + "px";
  });
  for (const type of ["pointerdown", "pointermove", "pointerup"]) input.addEventListener(type, (e) => e.stopPropagation());
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.isComposing) {
      e.preventDefault();
      closeText(true);
    } else if (e.key === "Escape") closeText(false);
  });
  input.addEventListener("blur", () => {
    if (typing?.input === input) closeText(true);
  });
  p.el.append(input);
  typing = { s, p, x, y, old, color, size, input };
  p.editing = old?.id ?? null;
  redraw(s, p);
  input.focus({ preventScroll: true });
  input.scrollIntoView({ block: "nearest", inline: "nearest" });
}

// Tapping anywhere but the input commits it; a phone keyboard shrinks the visual viewport, so keep the input in sight.
/** @type {{ id: number, x: number, y: number, t: number } | null} */
let touchTap = null;
document.addEventListener("pointerdown", (e) => {
  if (!typing || e.target === typing.input || onAudioBar(e)) return;
  // A finger may start a scroll: it commits only if it turns out to be a tap. Pen and mouse commit at once.
  if (e.pointerType === "touch") touchTap = { id: e.pointerId, x: e.clientX, y: e.clientY, t: e.timeStamp };
  else closeText(true);
}, true);
document.addEventListener("pointerup", (e) => {
  const t = touchTap;
  touchTap = null;
  if (!typing || !t || t.id !== e.pointerId || e.target === typing.input) return;
  if (Math.hypot(e.clientX - t.x, e.clientY - t.y) <= TAP_PX && e.timeStamp - t.t <= TAP_MS) closeText(true);
}, true);
document.addEventListener("pointercancel", () => {
  touchTap = null;
}, true);
window.visualViewport?.addEventListener("resize", () => typing?.input.scrollIntoView({ block: "center", inline: "nearest" }));

/** A client position in page units. @param {HTMLElement} el @param {number} x @param {number} y @returns {[number, number]} */
function pageXY(el, x, y) {
  const rect = el.getBoundingClientRect();
  return [((x - rect.left) * W) / rect.width, ((y - rect.top) * H) / rect.height];
}

/** The topmost typed answer at a spot. @param {PageState} p @param {number[]} pt */
function textAt(p, pt) {
  return p.strokes.filter(isText).findLast((it) => inTextBox(it, pt));
}

// ---------------------------------------------------------------------- hints and sounds on the page

const REACH = 22; // CSS px: how far beside a hint's words or a sound's icon a finger still counts, outside Text mode
const GLIDE_STOP_MS = 100; // a finger landing this soon after the page scrolled only stops the glide

/** More than one finger was on the screen at some time since the first of them landed: none of them taps a hint or a sound. */
let fingersTogether = false;
document.addEventListener("touchstart", (e) => {
  const fingers = Array.from(e.touches ?? []).filter((t) => !("touchType" in t) || t.touchType !== "stylus").length;
  if (fingers) fingersTogether = fingers > 1;
}, { capture: true, passive: true });
/** performance.now() of the last scroll of the page. */
let scrolledAt = -Infinity;
for (const target of [window, window.visualViewport]) target?.addEventListener("scroll", () => { scrolledAt = performance.now(); }, { passive: true });

/** Open a closed hint, closing the one open anywhere on the sheet, or close an open one. @param {Session} s @param {PageState} p @param {Hint} hint */
function toggleHint(s, p, hint) {
  if (!p.layer) return;
  const { el, sizes } = p.layer;
  const { item, button, label } = hint;
  const open = p.openHint !== hint;
  if (open) {
    for (const q of s.pages) if (q.openHint) toggleHint(s, q, q.openHint);
    p.openHint = hint;
    el.append(label); // last, so on top
    placeLabel(p, hint, el);
    sizes.observe(label);
    button.setAttribute("aria-describedby", label.id);
  } else {
    p.openHint = null;
    sizes.unobserve(label);
    label.remove();
    button.removeAttribute("aria-describedby");
  }
  button.setAttribute("aria-expanded", String(open));
  dlog(`hint ${item.id} ${open ? "opened" : "closed"}`);
}

/**
 * Put the page's hints and sounds from the session between its background and its ink (agent ADRs 0070 and 0072): the
 * hints closed but for one that was open under the same id, a sound still playing if it is still there. The layer takes no pointer: the document's listeners below read the taps.
 * @param {Session} s @param {PageState} p
 */
function renderLayer(s, p) {
  const items = s.placed.on("hints", p.id);
  const sounds = s.placed.on("sounds", p.id);
  const shown = [p.hints.map((hint) => hint.item), p.sounds.map((sound) => sound.item)];
  if (!p.el || JSON.stringify([items, sounds]) === JSON.stringify(shown)) return;
  const open = p.openHint?.item.id;
  const focused = document.activeElement?.id; // a hint and a sound may share an item id, never an element id
  p.layer?.sizes.disconnect();
  const old = p.layer?.el;
  p.layer = null;
  p.hints = [];
  p.openHint = null;
  p.sounds = [];
  if (sounding?.p === p && !sounds.some((item) => item.id === sounding?.id)) stopSound();
  const inside = old?.contains(document.activeElement);
  old?.remove();
  if (!items.length && !sounds.length) return;
  const layer = h("div", { class: "hints" });
  // The label's own size follows the page's width and its fonts.
  const sizes = new ResizeObserver(() => p.openHint && placeLabel(p, p.openHint, layer));
  sizes.observe(layer);
  p.layer = { el: layer, sizes };
  p.hints = items.map((item, i) => {
    const button = h("button", { type: "button", class: "hint", id: "hint-button-" + item.id, "aria-label": "Hint " + (i + 1), "aria-expanded": "false" });
    const label = h("div", { class: "hint-text", id: "hint-" + item.id });
    label.textContent = item.text;
    const hint = { item, button, label };
    button.addEventListener("click", () => toggleHint(s, p, hint)); // only ever the keyboard or a screen reader
    item.boxes.forEach(([x, y, w, hh], n) => {
      const line = n ? h("span", { class: "hint" }) : button;
      const bottom = Math.min(H, y + hh + 4); // the dotted line runs just under the words
      line.style.cssText = `left:${(x * 100) / W}%;top:${(y * 100) / H}%;width:${(w * 100) / W}%;height:${((bottom - y) * 100) / H}%`;
      layer.append(line);
    });
    return hint;
  });
  p.sounds = sounds.map((item) => {
    const [x, y, w] = item.box;
    // Its inner edge is 1 unit beside the words and it grows outward, its middle 1 unit under their top edge (app.css).
    const at = item.side === "left" ? x - 1 : x + w + 1;
    const button = h("button", { type: "button", class: "sound " + item.side, id: "sound-button-" + item.id, style: `--x:${(at * 100) / W}%;--y:${((y + 1) * 100) / H}%` });
    const sound = { item, button };
    button.addEventListener("click", () => toggleSound(s, p, sound)); // only ever the keyboard or a screen reader
    layer.append(button);
    return sound;
  });
  for (const { item } of p.sounds) showSound(p, item.id);
  if (p.img) p.img.after(layer); // over the background, under the canvas and every panel
  else p.el.prepend(layer);
  const reopen = p.hints.find((hint) => hint.item.id === open);
  if (reopen) toggleHint(s, p, reopen);
  if (inside && focused) document.getElementById(focused)?.focus({ preventScroll: true });
}

/**
 * Just above the hint's first box, else just below its last, always inside the page; from there up until it covers no
 * sound's icon, when the page has such a place off the hint's own words. @param {PageState} p @param {Hint} hint @param {HTMLElement} layer
 */
function placeLabel(p, { item: { boxes }, label }, layer) {
  const k = layer.clientWidth / W;
  const [x, y] = boxes[0] ?? [0, 0];
  const [, lastY, , lastH] = boxes[boxes.length - 1] ?? [0, 0, 0, 0];
  const above = y * k - label.offsetHeight - 1;
  const below = (lastY + lastH + 4) * k + 1;
  const lowest = layer.clientHeight - label.offsetHeight;
  const top = above >= 0 ? above : below <= lowest ? below : 0;
  const left = Math.max(0, Math.min(x * k, layer.clientWidth - label.offsetWidth));
  const start = Math.max(0, Math.min(top, lowest));
  let clear = start;
  const icons = p.sounds.map(({ button: b }) => b).filter((b) => b.offsetLeft < left + label.offsetWidth && b.offsetLeft + b.offsetWidth > left);
  for (const b of icons.sort((one, two) => two.offsetTop - one.offsetTop)) { // from the lowest up
    if (b.offsetTop < clear + label.offsetHeight && b.offsetTop + b.offsetHeight > clear) clear = b.offsetTop - label.offsetHeight - 1;
  }
  label.style.left = left + "px";
  const onWords = boxes.some(([bx, by, bw, bh]) => bx * k < left + label.offsetWidth && (bx + bw) * k > left && by * k < clear + label.offsetHeight && (by + bh) * k > clear);
  label.style.top = (clear < 0 || onWords ? start : clear) + "px";
}

/**
 * What a tap at a client position is for: a sound's icon first, then the open label, then (unless a typed answer lies
 * there in Text mode) the smallest hint box around it, then, for a finger outside Text mode, the nearest icon or box
 * within reach.
 * @param {Session} s @param {PageState} p @param {HTMLElement} el @param {number} x @param {number} y @param {boolean} finger @returns {Hint | Sound | null}
 */
function targetAt(s, p, el, x, y, finger) {
  const icons = p.sounds.map((sound) => {
    const r = sound.button.getBoundingClientRect();
    return { sound, away: Math.hypot(Math.max(r.left - x, 0, x - r.right), Math.max(r.top - y, 0, y - r.bottom)), middle: Math.hypot((r.left + r.right) / 2 - x, (r.top + r.bottom) / 2 - y) };
  }).sort((a, b) => a.away - b.away || a.middle - b.middle);
  const icon = icons[0];
  if (icon?.away === 0) return icon.sound;
  const r = p.openHint?.label.getBoundingClientRect();
  if (r && x >= r.left && x <= r.right && y >= r.top && y <= r.bottom) return p.openHint;
  const [px, py] = pageXY(el, x, y);
  if (s.tool === "text" && textAt(p, [px, py])) return null;
  const k = el.getBoundingClientRect().width / W;
  /** @type {Hint | null} */
  let best = null;
  let bestAway = finger && s.tool !== "text" ? REACH : 0;
  let bestArea = Infinity;
  for (const hint of p.hints) {
    for (const [bx, by, w, hh] of hint.item.boxes) {
      const away = k * Math.hypot(Math.max(bx - px, 0, px - bx - w), Math.max(by - py, 0, py - by - hh));
      const area = away ? Infinity : w * hh; // the size decides only between boxes around the tap
      if (away > bestAway || (away === bestAway && area >= bestArea && best)) continue;
      best = hint;
      bestAway = away;
      bestArea = area;
    }
  }
  if (icon && (best ? icon.away < bestAway : icon.away <= bestAway)) return icon.sound;
  return best;
}

/** Fingers and the mouse that are down anywhere, by pointer id. @type {Map<number, Press>} */
const presses = new Map();
/** The shown page whose own surface an event is on, not one of its panels or the open typed answer. @param {Event} e */
const pageUnder = (e) => {
  const el = e.target instanceof Element && !e.target.closest(".audio-bar, .page input") ? e.target.closest(".page") : null;
  return (el && current?.pages.find((p) => p.el === el)) || null;
};
const far = (/** @type {Press} */ press, /** @type {PointerEvent} */ e) => Math.hypot(e.clientX - press.x, e.clientY - press.y) > TAP_PX;

// The one place that decides about taps on hints and sounds (agent ADRs 0070 and 0072): a finger tap or a mouse click
// toggles the hint or sound it is for, and closes the open hint when it is for anything else, wherever it lands; the
// Pencil does neither. On the document and in the capture phase: panels keep their events to themselves, and a page's
// drawing code must find the press (`hold` and `moved` tell a click on a hint from a stroke) and a prevented pointerup.
document.addEventListener("pointerdown", (e) => {
  presses.delete(e.pointerId); // one whose end never came
  if (!current || e.pointerType === "pen" || (e.pointerType === "mouse" && e.button !== 0)) return;
  const finger = e.pointerType === "touch";
  const { tool } = current;
  const page = pageUnder(e);
  presses.set(e.pointerId, {
    page, x: e.clientX, y: e.clientY, t: e.timeStamp, moved: false,
    hold: !finger && tool !== "eraser" && tool !== "text" && page?.el != null && targetAt(current, page, page.el, e.clientX, e.clientY, false) !== null,
    barred: finger && (penBusy() || performance.now() - scrolledAt < GLIDE_STOP_MS),
  });
}, true);
document.addEventListener("pointermove", (e) => {
  const press = presses.get(e.pointerId);
  if (!press || press.moved) return;
  const samples = typeof e.getCoalescedEvents === "function" ? e.getCoalescedEvents() : [];
  press.moved = [e, ...samples].some((ev) => far(press, ev));
}, true);
document.addEventListener("pointercancel", (e) => presses.delete(e.pointerId), true);
document.addEventListener("pointerup", (e) => {
  const press = presses.get(e.pointerId);
  presses.delete(e.pointerId);
  const s = current;
  if (!press || !s) return;
  if (far(press, e)) press.moved = true;
  const finger = e.pointerType === "touch";
  const p = press.page;
  // A mouse press was judged where it began; a finger, like the Text tool's, where it lifts.
  const target = !p?.el ? null : finger ? targetAt(s, p, p.el, e.clientX, e.clientY, true) : targetAt(s, p, p.el, press.x, press.y, false);
  const toggles = target !== null && (finger || s.tool !== "eraser"); // the mouse eraser only erases
  if (toggles) prevent(e, "pointerup (hint or sound)"); // also when it is refused as a tap: the Text tool never types there
  if (press.moved || (finger && (e.timeStamp - press.t > TAP_MS || press.barred || penBusy() || fingersTogether))) {
    if (toggles) dlog("hint or sound tap rejected");
    return;
  }
  const open = s.pages.find((q) => q.openHint);
  if (open?.openHint && open.openHint !== target) toggleHint(s, open, open.openHint);
  if (!p || !toggles) return;
  if ("label" in target) toggleHint(s, p, target);
  else toggleSound(s, p, target);
}, true);

/** @param {Session} s @param {PageState} p @param {HTMLElement} el */
function attachDrawing(s, p, el) {
  // Text mode (agent ADR 0024): a tap places the input, or edits the text item under it. A finger tap is a
  // pointerup within TAP_PX and TAP_MS of its pointerdown; a drag ends in pointercancel or moves too far and still scrolls.
  /** @type {{ id: number, x: number, y: number, t: number } | null} */
  let tap = null;
  el.addEventListener("pointerdown", (e) => {
    tap = s.tool === "text" ? { id: e.pointerId, x: e.clientX, y: e.clientY, t: e.timeStamp } : null;
  });
  el.addEventListener("pointercancel", () => {
    tap = null;
  });
  el.addEventListener("pointerup", (e) => {
    const t = tap;
    tap = null;
    if (!t || t.id !== e.pointerId || s.tool !== "text" || e.defaultPrevented) return; // prevented: it was on a hint or a sound
    if (Math.hypot(e.clientX - t.x, e.clientY - t.y) > TAP_PX || (e.pointerType === "touch" && e.timeStamp - t.t > TAP_MS)) {
      dlog("text tap rejected: moved too far or took too long");
      return;
    }
    const pt = pageXY(el, e.clientX, e.clientY);
    const round = (/** @type {number} */ v) => Math.round(v * 10) / 10;
    const old = textAt(p, pt);
    if (old) openText(s, p, old.x, old.y, old);
    else openText(s, p, round(pt[0] ?? 0), round(pt[1] ?? 0), null);
  });
  // iOS only opens the keyboard from a gesture it counts: the click after a tap is one.
  el.addEventListener("click", () => {
    if (typing && document.activeElement !== typing.input) typing.input.focus({ preventScroll: true });
  });

  /**
   * held: a mouse press on a hint or a sound, a click so far. Its stroke collects points but is on no list, canvas or socket
   * until the press has moved (agent ADR 0070).
   * @type {{ id: number, stroke: Stroke | null, held: Press | null } | null}
   */
  let active = null;

  /** Client position of the last recorded point, to match it with the stylus touch that belongs to it. */
  let lastXY = [0, 0];
  /** The last point is a pen point recorded before any stylus reading: the next stylus touch gives its force. */
  let pending = false;
  /** @param {PointerEvent} e @returns {number[]} */
  const point = (e) => {
    const rect = el.getBoundingClientRect();
    const round = (/** @type {number} */ v) => Math.round(v * 10) / 10;
    lastXY = [e.clientX, e.clientY];
    const pen = e.pointerType === "pen";
    pending = pen && !stylus;
    const raw = Math.round(e.pressure * 100) / 100;
    // The 0.01 floor keeps a light pen from reading as 0, which means "no pressure".
    const pressure = pen && stylus ? stylus.force : pen && e.pressure > 0 ? Math.max(0.01, raw) : raw;
    return [round(((e.clientX - rect.left) * W) / rect.width), round(((e.clientY - rect.top) * H) / rect.height), pressure];
  };

  // Live drawing: the points not yet sent go out once per animation frame, never saved.
  let drawFrame = 0;
  let drawId = "";
  let drawn = 0;
  const flushDraw = () => {
    drawFrame = 0;
    const stroke = active?.stroke;
    if (!stroke || !s.live) return;
    if (stroke.id !== drawId) {
      drawId = stroke.id;
      drawn = 0;
    }
    while (drawn < stroke.points.length) {
      const points = stroke.points.slice(drawn, drawn + DRAW_POINTS);
      s.send({ type: "draw", page: p.id, id: stroke.id, color: stroke.color, width: stroke.width, first: drawn, points });
      drawn += points.length;
    }
  };
  const scheduleDraw = () => {
    if (!drawFrame) drawFrame = requestAnimationFrame(flushDraw);
  };

  // Counted per stroke for its end line in the debug log.
  let moves = 0;
  let ignoredMoves = 0;
  let coalesced = 0;

  /** @param {Stroke} stroke */
  const commit = (stroke) => {
    dlog(`stroke committed id=${stroke.id} points=${stroke.points.length}`);
    s.undo.push({ type: "add", pageId: p.id, strokes: [stroke] });
    s.redo.length = 0;
    sendOp(s, { type: "add", page: p.id, stroke });
    s.refreshTools();
  };

  /** @param {PointerEvent} e */
  const extend = (e) => {
    const cur = active;
    if (!cur) return;
    // All coalesced samples share the latest stylus force: touches carry one force per frame.
    const events = typeof e.getCoalescedEvents === "function" ? e.getCoalescedEvents() : [];
    coalesced += events.length;
    for (const ev of events.length ? events : [e]) {
      const pt = point(ev);
      const stroke = cur.stroke;
      if (!stroke) {
        eraseAt(s, p, pt);
        continue;
      }
      const pts = stroke.points;
      if (cur.held) {
        if (pts.length < MAX_POINTS - 1) pts.push(pt);
        continue;
      }
      const prev = pts[pts.length - 1];
      pts.push(pt);
      const ctx = p.canvas?.getContext("2d");
      if (ctx && prev) {
        ctx.lineCap = "round";
        drawSegment(ctx, stroke, prev, pt);
      }
      if (pts.length >= MAX_POINTS) {
        // Too long for the server: close this stroke and continue from its last point.
        commit(stroke);
        cur.stroke = { id: newId(), color: stroke.color, width: stroke.width, points: [pt] };
        p.strokes.push(cur.stroke);
        p.active = cur.stroke;
      }
    }
    if (!cur.held) scheduleDraw();
  };

  /** Show the active stroke from its first point on, here and on the other devices. @param {Stroke} stroke */
  const begin = (stroke) => {
    p.strokes.push(stroke);
    p.active = stroke;
    dlog(`stroke start id=${stroke.id} tool=${s.tool} penMode=${penMode ? "on" : "off"}`);
    redraw(s, p);
    scheduleDraw();
  };
  /** The held press turned out a drag: its whole stroke becomes a normal one. */
  const release = () => {
    if (!active?.held?.moved) return;
    active.held = null;
    if (active.stroke) begin(active.stroke);
  };

  /** Pen mode and script scroll (issue 67): the canvases own all touches, so one finger scrolls by script. */
  /** @type {{ id: number, x: number, y: number, x0: number, y0: number, t0: number, t: number, vx: number, vy: number } | null} */
  let finger = null;
  el.addEventListener("pointerdown", (e) => {
    if (e.pointerType !== "touch") return;
    if (scriptScroll) pageTouches.add(e.pointerId);
    const start = { id: e.pointerId, x: e.clientX, y: e.clientY, x0: e.clientX, y0: e.clientY, t0: e.timeStamp, t: e.timeStamp, vx: 0, vy: 0 };
    if (!scriptScroll) {
      if (penMode) finger = start;
      return;
    }
    // Two fingers: no scroll and no zoom. A palm (the palm guard's rule): no scroll.
    if (pageTouches.size > 1) finger = null;
    else if (!(palmGuardOn && penBusy())) finger = start;
  });
  el.addEventListener("pointermove", (e) => {
    if (!finger || e.pointerId !== finger.id) return;
    if (scriptScroll && (penHeld() || active || (palmGuardOn && penBusy()))) {
      // A resting palm never nudges the page between words; follow it so its drift is not applied later.
      Object.assign(finger, { x: e.clientX, y: e.clientY, t: e.timeStamp, vx: 0, vy: 0 });
      return;
    }
    if (penHeld() || active) return; // pen mode: a palm while writing
    const dx = finger.x - e.clientX;
    const dy = finger.y - e.clientY;
    window.scrollBy(dx, dy);
    const dt = e.timeStamp - finger.t;
    if (dt > 0) {
      // px per ms in scroll direction, smoothed, capped so one fast sample cannot fling the page away
      const cap = (/** @type {number} */ v) => Math.max(-GLIDE_MAX, Math.min(GLIDE_MAX, v));
      finger.vx = cap(0.8 * (dx / dt) + 0.2 * finger.vx);
      finger.vy = cap(0.8 * (dy / dt) + 0.2 * finger.vy);
      finger.t = e.timeStamp;
    }
    finger.x = e.clientX;
    finger.y = e.clientY;
  });
  const fingerUp = (/** @type {PointerEvent} */ e) => {
    pageTouches.delete(e.pointerId);
    const f = finger;
    if (!f || e.pointerId !== f.id) return;
    finger = null;
    if (!scriptScroll) return;
    const fling = e.type === "pointerup" && e.timeStamp - f.t < 100 && Math.hypot(f.vx, f.vy) > GLIDE_MIN;
    if (fling) glide(f.vx, f.vy);
    if (due("script scroll drag"))
      logEntry(`script scroll drag dist=${Math.round(Math.hypot(e.clientX - f.x0, e.clientY - f.y0))} ms=${Math.round(e.timeStamp - f.t0)} glide=${fling ? "yes" : "no"}`);
  };
  el.addEventListener("pointerup", fingerUp);
  el.addEventListener("pointercancel", fingerUp);
  el.addEventListener("pointerdown", (e) => {
    if (e.pointerType === "touch" || s.tool === "text") {
      dlog(`pointerdown not drawn: ${e.pointerType === "touch" ? "finger touch" : "text tool"}`);
      return;
    }
    // A pen down while a stroke is still active means its pointerup never reached us: commit it.
    // No other early return: before the ink is read or the canvas exists the stroke is still kept
    // (fetchInk re-adds p.active, redraw runs when the canvas appears), never dropped.
    if (active) {
      dlog(`pen down while stroke ${active.stroke?.id ?? "(eraser)"} was still active: ending it first`);
      endStroke();
    }
    prevent(e, "pointerdown (stroke)");
    try {
      el.setPointerCapture(e.pointerId);
    } catch {
      /* synthetic pointers cannot be captured */
      dlog("setPointerCapture failed");
    }
    moves = 0;
    ignoredMoves = 0;
    coalesced = 0;
    if (s.tool === "eraser") {
      dlog("erase start tool=eraser");
      active = { id: e.pointerId, stroke: null, held: null };
      eraseAt(s, p, point(e));
      return;
    }
    /** @type {Stroke} */
    const stroke = { id: newId(), color: s.color, width: PEN_SIZES[penSize], points: [point(e)] };
    const press = presses.get(e.pointerId);
    active = { id: e.pointerId, stroke, held: press?.hold ? press : null };
    if (!active.held) begin(stroke);
  });
  el.addEventListener("pointermove", (e) => {
    if (!active || e.pointerId !== active.id || e.buttons === 0) {
      if (active) ignoredMoves++; // another pointer, or no button down
      return;
    }
    moves++;
    prevent(e, "pointermove (stroke)");
    release();
    extend(e);
  });
  const endStroke = () => {
    if (!active) return;
    release();
    const { stroke, held } = active;
    if (held) {
      active = null; // a click: nothing was drawn or sent
      return;
    }
    dlog(`${stroke ? "stroke" : "erase"} end id=${stroke?.id ?? "-"} moves=${moves} ignoredMoves=${ignoredMoves} coalesced=${coalesced}`);
    active = null;
    p.active = null;
    cancelAnimationFrame(drawFrame); // the add that follows replaces the provisional stroke
    drawFrame = 0;
    if (stroke) {
      const check = scratchOut ? scratchCheck(stroke.points, /** @type {Stroke[]} */ (p.strokes.filter((x) => x !== stroke && isStroke(x)))) : null;
      if (check?.zigzag && debugOn) logScratch(stroke.id, stroke.points, check);
      const hit = check?.targets ?? [];
      if (hit.length) {
        dlog(`stroke dropped id=${stroke.id} reason=scratch-out targets=${hit.length}`);
        p.strokes.splice(p.strokes.indexOf(stroke), 1); // the scratch itself is never saved
        for (const t of hit) {
          applyOp(p, { type: "erase", page: p.id, id: t.id });
          sendOp(s, { type: "erase", page: p.id, id: t.id });
        }
        s.undo.push({ type: "erase", pageId: p.id, strokes: hit });
        s.redo.length = 0;
        s.refreshTools();
      } else commit(stroke);
      redraw(s, p); // keeps the marks on top of the new ink
    }
  };
  /** @param {PointerEvent} e */
  const finish = (e) => {
    if (!active || e.pointerId !== active.id) {
      dlog(`${e.type} ignored: ${active ? `pointer ${e.pointerId} is not the active ${active.id}` : "no active stroke"}`);
      return;
    }
    // Android: the browser took the stroke for a pan. Never on iPad, where it means a system gesture.
    if (e.type === "pointercancel" && e.pointerType === "pen" && !stylusSeen) {
      dlog("pen pointercancel with no stylus seen: pen mode on");
      setPenMode(true);
    }
    endStroke();
  };
  el.addEventListener("pointerup", finish);
  el.addEventListener("pointercancel", finish);
  // The native shell cancelled a Pencil touch that never moved: drop its one-point stroke, not a dot (agent ADR 0030).
  el.addEventListener("inkpad-drop", () => {
    if (!active) return;
    const { stroke, held } = active;
    active = null;
    p.active = null;
    cancelAnimationFrame(drawFrame);
    drawFrame = 0;
    if (stroke && !held) p.strokes.splice(p.strokes.indexOf(stroke), 1);
    dlog(`stroke dropped id=${stroke?.id ?? "-"} reason=native cancel before any move`);
    penLifted(new PointerEvent("pointercancel", { pointerType: "pen" }));
    redraw(s, p);
  });
  // iPadOS can end a stroke with only this event: commit it so the next stroke starts clean.
  el.addEventListener("lostpointercapture", (e) => {
    penLifted(e);
    if (active && e.pointerId === active.id) endStroke();
    else dlog(`lostpointercapture ignored: ${active ? "not the active pointer" : "no active stroke"}`);
  });

  // The Pencil must never scroll the page; fingers keep native scrolling. iOS marks stylus touches
  // (touchType); Android Chrome does not, but fires pointerdown (pointerType "pen") before touchstart.
  /** @param {TouchEvent} e */
  const blockStylus = (e) => {
    if (onAudioBar(e)) return; // a Pencil tap on a bar button must still click
    readStylus(e);
    // The pointer event may come before its touch: give the point recorded at this spot (or with no
    // stylus reading yet) the touch's force. The live segment keeps its provisional width until the
    // redraw when the stroke ends.
    const last = active?.stroke?.points.at(-1);
    const near = stylus && Math.abs(stylus.x - (lastXY[0] ?? 0)) <= 1 && Math.abs(stylus.y - (lastXY[1] ?? 0)) <= 1;
    if (last && stylus && (pending || near)) {
      last[2] = stylus.force;
      pending = false;
    }
    if (penHeld()) prevent(e, "pen is down");
    for (const t of Array.from(e.touches)) if ("touchType" in t && t.touchType === "stylus") prevent(e, "stylus touch");
  };
  el.addEventListener("touchstart", blockStylus, { passive: false });
  el.addEventListener("touchmove", blockStylus, { passive: false });
  el.addEventListener("touchend", readStylus);
  el.addEventListener("touchcancel", readStylus);
}

/** @param {Session} s */
function renumber(s) {
  s.pages.forEach((p, i) => {
    const label = p.caption?.querySelector("span");
    if (label) label.textContent = "Page " + (i + 1) + " of " + s.pages.length;
    const [add, del] = p.caption?.querySelectorAll("button") ?? [];
    if (add) {
      add.title = "Add page below page " + (i + 1);
      add.setAttribute("aria-label", add.title);
    }
    p.caption?.querySelector("button.ask")?.setAttribute("aria-label", "Ask AI about page " + (i + 1));
    if (del) {
      del.title = "Delete page " + (i + 1);
      del.setAttribute("aria-label", del.title);
      /** @type {HTMLButtonElement} */ (del).disabled = s.pages.length === 1;
    }
  });
}

/** @param {Session} s @param {PageState} p */
function removeOps(s, p) {
  s.undo = s.undo.filter((op) => op.pageId !== p.id);
  s.redo = s.redo.filter((op) => op.pageId !== p.id);
}

/**
 * Add the audio bars, recorder and camera panels the page does not have yet: a page that came while this device was away
 * is there before the sheet reply that holds them. Never removes or rebuilds one: a take may be in progress on it.
 * @param {Session} s @param {PageState} p
 */
function addPanels(s, p) {
  const { el } = p;
  if (!el) return;
  /** @template {PlacedKind} K @param {K} kind @param {(item: PlacedLists[K][number]) => HTMLElement} build */
  const add = (kind, build) => {
    for (const item of s.placed.on(kind, p.id)) {
      const key = kind + " " + item.id; // an id may be used once per kind
      if (p.panels.has(key)) continue;
      p.panels.add(key);
      el.append(build(item));
    }
  };
  add("audio", (item) => buildPlayer(s, p, item));
  add("recorders", (item) => (s.readOnly ? readOnlyRecorder(item) : buildRecorder(s, p, item)));
  add("cameras", (item) => (s.readOnly ? readOnlyPanel("camera", item, h("button", { type: "button", class: "add-photo", disabled: "" }, "Add photo")) : buildCamera(s, p, item)));
}

/** @param {Session} s @param {PageState} p @param {HTMLElement} list @param {Element} [prev] the slot to follow, default the end */
function addPageEl(s, p, list, prev) {
  const el = h("div", { class: "page" });
  if (p.loaded) el.dataset.ink = "loaded";
  if (s.readOnly) {
    p.el = el;
    renderLayer(s, p);
    addPanels(s, p);
    list.append(h("div", { class: "slot" }, el));
    s.observer?.observe(el);
    return;
  }
  // renumber names both, with the page number.
  const del = h("button", { type: "button", class: "icon danger" }, icon("deletePage"));
  const add = h("button", { type: "button", class: "icon" }, icon("addPage"));
  const actions = h("div", { class: "actions" }, add, del);
  const ask = h("button", { type: "button" }, "Ask AI");
  wireAsk(p.sheetId, () => p.id, ask);
  actions.append(ask);
  actions.addEventListener("click", (e) => {
    if (footerLocked && e.detail !== 0 && footerPress !== e.target) e.stopPropagation(); // a keyboard click has detail 0
    footerPress = null;
  }, true); // capture: before the buttons' own listeners
  const caption = h("div", { class: "caption" }, h("span"), actions);
  p.el = el;
  renderLayer(s, p);
  addPanels(s, p);
  p.caption = caption;
  const slot = h("div", { class: "slot" }, el, caption);
  if (prev) prev.after(slot);
  else list.append(slot);
  attachDrawing(s, p, el);
  add.addEventListener("click", async () => {
    if (!confirm("Add a blank page below page " + (s.pages.indexOf(p) + 1) + "?")) return;
    let reply;
    try {
      reply = /** @type {SheetReply} */ (await api("POST", "/api/sheets/" + p.sheetId + "/pages", { after: p.id }));
    } catch (err) {
      alert(errorText(err));
      return;
    }
    // Position comes from p, not the reply's index: other devices may have changed the sheet.
    const raw = reply.pages[reply.pages.findIndex((r) => r.id === p.id) + 1];
    const slot = p.el?.parentElement;
    if (!raw || !slot || current !== s || s.pages.some((q) => q.id === raw.id)) return;
    const q = newPage(raw, p.sheetId);
    q.loaded = true;
    s.pages.splice(s.pages.indexOf(p) + 1, 0, q);
    addPageEl(s, q, list, slot);
    renumber(s);
  });
  del.addEventListener("click", async () => {
    const n = s.pages.indexOf(p) + 1;
    if (!confirm("Delete page " + n + "? It moves to the trash folder.")) return;
    try {
      await api("DELETE", "/api/sheets/" + p.sheetId + "/pages/" + p.id);
    } catch (err) {
      alert(errorText(err));
      return;
    }
    removePage(s, p)?.remove();
  });
  p.onGone = () => {
    if (current !== s) return;
    removePage(s, p)?.replaceChildren(h("p", { class: "empty", role: "alert" }, "This page no longer exists. It was deleted elsewhere."));
  };
  s.observer?.observe(el);
}

/** Forget a page everywhere; returns the slot element that held it. */
/** @param {Session} s @param {PageState} p */
function removePage(s, p) {
  p.dropped = true;
  if (typing?.p === p) closeText(false);
  for (const pr of p.prov.values()) clearTimeout(pr.timer);
  p.prov.clear();
  freeCanvas(p);
  dropAudio(p);
  if (p.el) s.observer?.unobserve(p.el);
  s.visible.delete(p);
  const i = s.pages.indexOf(p);
  if (i >= 0) s.pages.splice(i, 1);
  delete s.marks[p.id];
  removeOps(s, p);
  const slot = p.el?.parentElement;
  const ask = p.caption?.querySelector("button.ask");
  if (ask) askButtons.delete(/** @type {HTMLButtonElement} */ (ask));
  p.el = null;
  renumber(s);
  s.refreshTools();
  reconcile(s);
  return slot;
}

/**
 * Make the shown pages match the sheet's page list: remove pages that are gone (with any
 * provisional stroke on them), add new ones in place; their ink is read when they come into view.
 * @param {Session} s @param {PageReply[]} pages
 */
function applyPages(s, pages) {
  const ids = new Set(pages.map((r) => r.id));
  for (const p of [...s.pages]) if (!ids.has(p.id)) removePage(s, p)?.remove();
  pages.forEach((raw, i) => {
    const shown = s.pages.find((q) => q.id === raw.id);
    if (shown) {
      if (shown.background !== raw.background) setBackground(shown, raw.background);
      return;
    }
    const q = newPage(raw, s.id);
    s.pages.splice(i, 0, q);
    addPageEl(s, q, s.list, s.pages[i - 1]?.el?.parentElement ?? undefined);
    if (i === 0 && q.el?.parentElement) s.list.prepend(q.el.parentElement);
  });
  renumber(s);
  s.refreshTools();
}

/** A page's background was replaced (a new file name): show the new picture without a reload. @param {PageState} p @param {string | null} background */
function setBackground(p, background) {
  p.background = background;
  if (!p.canvas || !p.el) return; // not built yet: makeLive reads p.background when it is
  p.img?.remove();
  p.img = null;
  if (background) {
    p.img = h("img", { alt: "", src: "/files/" + p.sheetId + "/" + background });
    p.el.prepend(p.img);
  }
}

/** @param {PageReply} raw @param {string} sheetId @returns {PageState} */
function newPage(raw, sheetId) {
  return {
    id: raw.id, sheetId, background: raw.background, strokes: [], editing: null, erased: new Set(), loaded: false,
    loading: null, buffer: null, active: null, prov: new Map(), onGone: null, dropped: false, el: null, canvas: null, img: null, caption: null,
    audio: [], recorders: [], panels: new Set(), hints: [], openHint: null, sounds: [], layer: null,
  };
}

/** The WebSocket port, from /api/config; only plain http with a port uses it (else same-origin /ws). */
let wsPort = 0;

/** @param {string} sheetId @returns {Promise<string | null>} null when /api/config failed */
async function socketUrl(sheetId) {
  // https is always a proxy (Tailscale serve): the ws port speaks plain ws, so stay same-origin.
  const direct = location.protocol === "http:" && location.port !== "";
  if (direct && !wsPort) {
    try {
      wsPort = /** @type {{ wsPort: number }} */ (await api("GET", "/api/config")).wsPort;
    } catch {
      return null;
    }
  }
  const host = direct ? location.hostname + ":" + wsPort : location.host;
  return (location.protocol === "https:" ? "wss://" : "ws://") + host + "/ws?sheet=" + sheetId;
}

/** Sheets with a flush socket open for ops queued by an earlier load, by sheet id (value stops it). */
/** @type {Map<string, () => void>} */
const flushers = new Map();

/** Send what is queued for every sheet but `except` (the one about to be shown, whose session sends it). */
/** @param {string} [except] */
function flushQueued(except) {
  for (const id of new Set(storageKeys().map((k) => new RegExp("^" + OP_KEY + "([0-9a-f]{12}):").exec(k)?.[1]))) {
    if (id && id !== except && !flushers.has(id) && queueOf(id).size) flushSheet(id);
  }
}

/** A bare socket that sends a sheet's queued ops once registered, ends when all are settled. */
/** @param {string} id */
function flushSheet(id) {
  const q = queueOf(id);
  /** @type {WebSocket | null} */
  let ws = null;
  let timer = 0;
  let retryMs = 1000;
  let stopped = false;
  const stop = () => {
    stopped = true;
    clearTimeout(timer);
    ws?.close();
    flushers.delete(id);
  };
  flushers.set(id, stop);
  const again = () => {
    timer = window.setTimeout(() => void open(), retryMs);
    retryMs = Math.min(retryMs * 2, 30000);
  };
  const open = async () => {
    const url = await socketUrl(id);
    if (stopped) return;
    if (!url) return again();
    const sock = new WebSocket(url);
    ws = sock;
    let sent = false;
    sock.onmessage = (e) => {
      let msg;
      try {
        msg = JSON.parse(String(e.data));
      } catch {
        return;
      }
      retryMs = 1000;
      if (msg.type === "gone") stop(); // deleted sheet: the ops stay stored, nothing to retry now
      else if (msg.type === "marks" && !sent) {
        sent = true;
        for (const m of q.values()) if (!blocked(q, m)) sock.send(wireOp(m));
      } else if ((msg.type === "ack" || msg.type === "error") && msg.op && q.has(msg.op)) {
        const held = heldBy(q, msg.op);
        if (msg.type === "ack" || !msg.retry) settle(id, msg.op);
        if (msg.type === "error" && !msg.retry) for (const d of dependents(q, msg.op)) settle(id, /** @type {string} */ (d.op)); // a refused add: its erase must not go
        if (msg.type === "ack" || !msg.retry) for (const m of held) if (m.op && q.has(m.op) && !blocked(q, m)) sock.send(wireOp(m));
        if (!q.size) {
          stop();
          void relist();
        }
      }
    };
    sock.onclose = () => {
      if (ws !== sock) return;
      ws = null;
      if (!stopped) again();
    };
  };
  void open();
}

/** Same checksum as the server's stroke ids (hashlib.sha256), without crypto.subtle (needs https). */
/** @param {string} text @returns {string} */
function sha256(text) {
  /** @type {number[]} */
  const K = [];
  /** @type {number[]} */
  const init = [];
  for (let n = 2; K.length < 64; n++) {
    let prime = true;
    for (let d = 2; d * d <= n; d++) if (n % d === 0) prime = false;
    if (!prime) continue;
    if (init.length < 8) init.push((Math.pow(n, 1 / 2) % 1) * 2 ** 32 | 0);
    K.push((Math.pow(n, 1 / 3) % 1) * 2 ** 32 | 0);
  }
  const bytes = new TextEncoder().encode(text);
  const words = new Array((((bytes.length + 8) >> 6) + 1) * 16).fill(0);
  bytes.forEach((b, i) => (words[i >> 2] |= b << (24 - (i % 4) * 8)));
  words[bytes.length >> 2] |= 0x80 << (24 - (bytes.length % 4) * 8);
  words[words.length - 1] = bytes.length * 8;
  const rotr = (/** @type {number} */ x, /** @type {number} */ n) => (x >>> n) | (x << (32 - n));
  const at = (/** @type {number[]} */ a, /** @type {number} */ i) => a[i] ?? 0;
  let h = init;
  for (let j = 0; j < words.length; j += 16) {
    const w = words.slice(j, j + 16);
    for (let t = 16; t < 64; t++) {
      const a = at(w, t - 15);
      const b = at(w, t - 2);
      w[t] = (at(w, t - 16) + (rotr(a, 7) ^ rotr(a, 18) ^ (a >>> 3)) + at(w, t - 7) + (rotr(b, 17) ^ rotr(b, 19) ^ (b >>> 10))) | 0;
    }
    let [a, b, c, d, e, f, g, hh] = h.map((x) => x | 0);
    for (let t = 0; t < 64; t++) {
      const t1 = ((hh ?? 0) + (rotr(e ?? 0, 6) ^ rotr(e ?? 0, 11) ^ rotr(e ?? 0, 25)) + (((e ?? 0) & (f ?? 0)) ^ (~(e ?? 0) & (g ?? 0))) + at(K, t) + at(w, t)) | 0;
      const t2 = ((rotr(a ?? 0, 2) ^ rotr(a ?? 0, 13) ^ rotr(a ?? 0, 22)) + (((a ?? 0) & (b ?? 0)) ^ ((a ?? 0) & (c ?? 0)) ^ ((b ?? 0) & (c ?? 0)))) | 0;
      hh = g; g = f; f = e; e = ((d ?? 0) + t1) | 0; d = c; c = b; b = a; a = (t1 + t2) | 0;
    }
    const sum = [a, b, c, d, e, f, g, hh];
    h = h.map((x, i) => (x + (sum[i] ?? 0)) | 0);
  }
  return h.map((x) => (x >>> 0).toString(16).padStart(8, "0")).join("");
}

/**
 * v1 kept a page's unsaved ink as an array under `inkpad:<sheetId>:<pageId>`. Turn each into add
 * ops with the server's deterministic stroke ids (so strokes it already has are ignored); the old
 * key goes once every one of its ops is settled.
 */
function migrateV1() {
  for (const key of storageKeys().filter((k) => /^inkpad:[0-9a-f]{12}:[0-9a-f]{12}$/.test(k))) {
    const [, sheetId = "", pageId = ""] = key.split(":");
    const q = queueOf(sheetId); // loads ops converted by an earlier load
    if ([...v1Of.values()].includes(key)) continue;
    let strokes;
    try {
      strokes = JSON.parse(localStorage.getItem(key) ?? "");
    } catch {
      continue;
    }
    if (!Array.isArray(strokes)) continue;
    /** @type {Map<string, number>} */
    const seen = new Map();
    for (const st of strokes) {
      const body = JSON.stringify([st?.color, st?.width, st?.points]);
      const n = seen.get(body) ?? 0;
      seen.set(body, n + 1);
      const stroke = { id: sha256(body + "#" + n).slice(0, 12), color: st?.color, width: st?.width, points: st?.points };
      const msg = /** @type {OpMsg} */ ({ type: "add", op: newId(), page: pageId, stroke });
      q.set(/** @type {string} */ (msg.op), msg);
      persistOp(sheetId, msg, key);
    }
    if (!strokes.length) localStorage.removeItem(key);
  }
}

/**
 * The sheet's two-way socket, open while the sheet is shown and the tab visible: Claude's marks
 * and other devices' ops come in, this device's ops go out. Every open catches up: once the first
 * message arrives (the server has registered this socket), the ink of shown pages is read again
 * and the unacked ops are resent.
 * @param {Session} s @returns {() => void} stops it for good
 */
function liveSocket(s) {
  /** @type {WebSocket | null} */
  let ws = null;
  let timer = 0;
  let retryMs = 1000;
  let stopped = false;
  const live = () => !stopped && current === s && document.visibilityState === "visible";
  const setLive = (/** @type {boolean} */ on) => {
    s.live = on;
    hereEl.dataset.live = on ? "yes" : "no"; // offline keeps the last known count
    document.body.dataset.live = on ? "yes" : "no";
    refreshStatus();
  };
  s.send = (msg) => {
    if (!s.live || !ws) return;
    if ("op" in msg && blocked(queueOf(s.id), msg)) return;
    ws.send(wireOp(msg));
  };
  const retry = () => {
    if (!live() || timer) return;
    timer = window.setTimeout(open, retryMs);
    retryMs = Math.min(retryMs * 2, 30000);
  };
  const ready = () => {
    setLive(true);
    for (const p of s.pages) {
      if (p.dropped) continue;
      if (p.canvas) fetchInk(s, p);
      else p.loaded = false; // read again when it is next shown
    }
    void s.placed.catchUp();
    const waiting = queueOf(s.id).size;
    if (waiting) dlog(`socket ready: sending ${waiting} waiting ops again`);
    for (const msg of queueOf(s.id).values()) s.send(msg);
  };
  /** @param {{ type?: string, op?: string, error?: string, retry?: boolean, marks?: Record<string, Mark[]>, count?: number, pages?: PageReply[], state?: string, reply?: unknown, id?: string }} msg */
  const onMessage = (msg) => {
    if (msg.type === "marks") {
      s.marks = msg.marks ?? {};
      for (const p of s.pages) redraw(s, p); // redraw skips pages without a live canvas
    } else if (msg.type === "gone") {
      stop(); // the sheet was deleted: nothing to listen for
    } else if (msg.type === "ack" && msg.op) {
      dlog(`op ack ${msg.op}`);
      const acked = queueOf(s.id).get(msg.op);
      const held = heldBy(queueOf(s.id), msg.op);
      settle(s.id, msg.op);
      for (const m of held) if (m.op && queueOf(s.id).has(m.op)) s.send(m); // an edit's erase, and what queued behind it, go out now its add is saved
      // The page's GET may have read the ink before this op landed: replay it on top of the reply.
      if (acked) s.pages.find((q) => q.id === acked.page)?.buffer?.push(acked);
      s.refused = null;
      refreshStatus();
    } else if (msg.type === "error") {
      // A refusal drops the op; a server failure (retry) keeps it for the next socket open.
      dlog(`op error ${msg.op ?? "-"} retry=${Boolean(msg.retry)}: ${msg.error ?? "?"}`);
      if (msg.op && queueOf(s.id).has(msg.op)) {
        const refused = queueOf(s.id).get(msg.op);
        if (!msg.retry) {
          const waiting = dependents(queueOf(s.id), msg.op);
          const held = heldBy(queueOf(s.id), msg.op);
          settle(s.id, msg.op);
          if (waiting.length && refused?.type === "add") {
            // A refused edit: the old answer stays. Its erase is dropped, the edit's Undo step goes, and the page is read again.
            for (const d of waiting) settle(s.id, /** @type {string} */ (d.op));
            for (const m of held) if (m.op && queueOf(s.id).has(m.op)) s.send(m); // what queued behind it is no longer held
            dropSteps(s, refused.stroke.id);
            const p = s.pages.find((q) => q.id === refused.page);
            if (p && p.canvas && !p.dropped) fetchInk(s, p);
            else if (p) p.loaded = false;
          }
        }
        s.refused = msg.error ?? "refused by the server";
      }
      refreshStatus();
    } else if (msg.type === "count") {
      showCount(Number(msg.count));
    } else if (msg.type === "pages" && Array.isArray(msg.pages)) {
      applyPages(s, msg.pages);
    } else if (msg.type === "agent" && typeof msg.state === "string") {
      setAgent(msg.state);
      showReply(s.id, msg.reply);
    } else if (msg.type === "draw") {
      onDraw(s, /** @type {DrawMsg} */ (/** @type {unknown} */ (msg)));
    } else if (msg.type === "add" || msg.type === "erase" || msg.type === "restore") {
      onRemoteOp(s, /** @type {OpMsg} */ (msg));
    } else s.placed.news(msg);
  };
  const open = async () => {
    timer = 0;
    if (!live() || ws) return;
    // https is always a proxy (Tailscale serve): the ws port speaks plain ws, so stay same-origin.
    const url = await socketUrl(s.id);
    if (!url) return retry();
    if (!live() || ws) return;
    const sock = new WebSocket(url);
    ws = sock;
    sock.onopen = () => {
      dlog("socket open");
      void checkVersion();
    };
    sock.onmessage = (e) => {
      if (ws !== sock || current !== s) return;
      retryMs = 1000; // reset on a message, not on open: a server may accept and close at once
      let msg;
      try {
        msg = JSON.parse(String(e.data));
      } catch {
        return;
      }
      if (!s.live) ready();
      onMessage(msg);
    };
    sock.onclose = (e) => {
      if (ws !== sock) return;
      dlog(`socket close code=${e.code}`);
      ws = null;
      setLive(false);
      if (e.code === 4401) location.reload(); // logged out or the key was replaced: the login page
      else if (e.code === 1008) stop(); // the server says this URL is wrong: retrying cannot help
      else retry();
    };
  };
  const close = () => {
    clearTimeout(timer);
    timer = 0;
    const sock = ws;
    ws = null;
    setLive(false);
    sock?.close();
  };
  const onVisibility = () => {
    if (document.visibilityState === "visible") void open();
    else close();
  };
  const stop = () => {
    stopped = true;
    close();
    document.removeEventListener("visibilitychange", onVisibility);
  };
  document.addEventListener("visibilitychange", onVisibility);
  void open();
  return stop;
}

/** @param {string} id @param {number} token */
async function showSheet(id, token) {
  // Who is logged in comes before the toolbar is drawn, so Debug never appears late and shifts it; unknown means no Debug.
  const [sheetReply, folderReply] = await Promise.all([api("GET", "/api/sheets/" + id), api("GET", "/api/folders").catch(() => ({ folders: [] })), whoAmI().catch(() => null)]);
  const data = /** @type {SheetReply} */ (sheetReply);
  if (token !== route) return;
  /** @type {Session} */
  const s = {
    id, pages: data.pages.map((raw) => newPage(raw, id)), marks: data.marks ?? {}, speed: 1, heard: null, tool: "black", color: "black", marksOn: true,
    undo: [], redo: [], visible: new Set(), observer: null, list: h("div", { class: "pages" }), live: false, refused: null, send: () => {}, refreshTools: () => {}, stopLive: () => {}, leave: () => {},
    readOnly: data.readOnly === true,
    placed: placedItems(
      data,
      () => api("GET", "/api/sheets/" + id).then((reply) => (current === s ? /** @type {SheetReply} */ (reply) : null), () => null),
      () => {
        for (const p of s.pages) {
          renderLayer(s, p);
          addPanels(s, p);
        }
      },
    ),
  };
  current = s;
  askButtons.clear();
  if (s.readOnly) {
    showPublicSheet(s, data.name);
    return;
  }
  showCount(1); // this device, until the socket says more
  hereEl.dataset.live = "no";
  refreshStatus();
  s.stopLive = liveSocket(s);

  const { list } = s;
  const toolButtons = /** @type {[string, HTMLButtonElement][]} */ ([]);
  /** @param {string} label @param {string} tool @param {(Node | string)[]} kids @param {string} [cls] */
  const toolButton = (label, tool, kids, cls = "") => {
    const b = h("button", { type: "button", class: cls, "aria-label": label }, ...kids);
    b.addEventListener("click", () => {
      if (tool === "eraser" || tool === "text") s.tool = s.tool === tool ? s.color : tool; // a second click leaves it
      else {
        s.color = /** @type {PenColor} */ (tool); // a pen colour also colours the text
        if (s.tool !== "text") s.tool = s.color;
      }
      s.refreshTools();
    });
    toolButtons.push([tool, b]);
    return b;
  };
  const pens = /** @type {PenColor[]} */ (["black", "blue", "red"]).map((c) =>
    toolButton(PEN_NAMES[c], c, [h("span", { class: "swatch", style: "background:" + COLORS[c] })], "pen"),
  );
  const sizes = /** @type {[PenSize, HTMLButtonElement][]} */ (Object.entries(PEN_SIZES).map(([size, px]) => {
    const label = size[0]?.toUpperCase() + size.slice(1);
    const b = h("button", { type: "button", class: "size", "aria-label": label }, h("span", { class: "dot", style: `width:${px + 2}px;height:${px + 2}px` }));
    b.addEventListener("click", () => {
      penSize = /** @type {PenSize} */ (size);
      try {
        localStorage.setItem(PEN_SIZE_KEY, size);
      } catch {
        /* session only */
      }
      s.refreshTools();
    });
    return [size, b];
  }));
  const eraser = toolButton("Eraser", "eraser", [icon("eraser")], "icon");
  eraser.title = "Eraser";
  const text = toolButton("Text", "text", ["Text"]);
  const scratch = h("button", { type: "button", "aria-label": "Scratch out to erase" }, "Scratch");
  scratch.addEventListener("click", () => {
    scratchOut = !scratchOut;
    try {
      if (scratchOut) localStorage.removeItem(SCRATCH_KEY);
      else localStorage.setItem(SCRATCH_KEY, "0");
    } catch {
      /* session only */
    }
    s.refreshTools();
  });
  const lock = h("button", { type: "button", class: "icon", "aria-label": "Lock page buttons", title: "Lock page buttons", "aria-pressed": String(footerLocked) }, icon("lock"));
  lock.addEventListener("click", () => {
    footerLocked = !footerLocked;
    lock.setAttribute("aria-pressed", String(footerLocked));
    document.body.classList.toggle("footer-locked", footerLocked);
    try {
      if (footerLocked) localStorage.setItem(FOOTER_LOCK_KEY, "1");
      else localStorage.removeItem(FOOTER_LOCK_KEY);
    } catch {
      /* session only */
    }
  });
  const undo = h("button", { type: "button", "aria-label": "Undo", class: "glyph" }, "↶");
  const redo = h("button", { type: "button", "aria-label": "Redo", class: "glyph" }, "↷");
  const marks = h("button", { type: "button", "aria-pressed": "true" }, "Marks");
  s.refreshTools = () => {
    for (const [tool, b] of toolButtons) {
      const mode = tool === "eraser" || tool === "text";
      b.setAttribute("aria-pressed", String(mode ? tool === s.tool : tool === s.color && s.tool !== "eraser"));
    }
    document.body.classList.toggle("text-mode", s.tool === "text");
    for (const [size, b] of sizes) b.setAttribute("aria-pressed", String(size === penSize));
    scratch.setAttribute("aria-pressed", String(scratchOut));
    undo.disabled = s.undo.length === 0;
    redo.disabled = s.redo.length === 0;
  };
  undo.addEventListener("click", () => step(s, s.undo, s.redo, true));
  redo.addEventListener("click", () => step(s, s.redo, s.undo, false));
  marks.addEventListener("click", () => {
    s.marksOn = !s.marksOn;
    marks.setAttribute("aria-pressed", String(s.marksOn));
    for (const p of s.pages) redraw(s, p);
  });

  // Back goes to the sheet's folder when it has one that still exists, else to the main list.
  const folder = /** @type {{ folders: FolderRow[] }} */ (folderReply).folders.find((f) => f.id === data.folder);
  const back = h("a", { class: "btn glyph back", href: folder ? "#/folder/" + folder.id : "#/", "aria-label": folder ? "Back to " + folder.name : "Sheets" }, "‹");
  const group = (/** @type {HTMLElement[]} */ ...kids) => h("div", { class: "group" }, ...kids);
  const askSheet = h("button", { type: "button", class: "glyph", "aria-label": "Ask AI about this sheet", title: "Ask AI about this sheet" }, "✦");
  wireAsk(id, () => null, askSheet);
  // Two fixed rows: the sheet (back, name, marks, Ask Claude, count, status) and the writing tools.
  bar.className = "two-rows";
  bar.replaceChildren(
    h("div", { class: "row" }, back, h("h1", { title: data.name }, data.name), versionEl, marks, askSheet, hereEl, statusEl),
    h("div", { class: "row tools" }, group(...pens), group(...sizes.map(([, b]) => b)), h("div", { class: "group modes" }, eraser, text, scratch, lock, penModeButton, ...(debugAllowed ? [debugButton] : [])), group(undo, redo)),
  );
  view.replaceChildren(list);
  s.refreshTools();

  s.observer = watchPages(s);
  for (const p of s.pages) addPageEl(s, p, list);
  renumber(s);
  restorePosition(s, data.position);
  s.leave = trackPosition(s);
}

/** Keep live canvases on the pages near the viewport only. @param {Session} s */
function watchPages(s) {
  return new IntersectionObserver(
    (entries) => {
      for (const entry of entries) {
        const p = s.pages.find((q) => q.el === entry.target);
        if (!p) continue;
        if (entry.isIntersecting) s.visible.add(p);
        else s.visible.delete(p);
      }
      reconcile(s);
    },
    { rootMargin: "100% 0px" },
  );
}

/**
 * A public sheet of the admin's, read-only: its backgrounds and audio, no socket, no tools, no position saved,
 * and a control that copies it into this member's space (agent ADR 0034).
 * @param {Session} s @param {string} name
 */
function showPublicSheet(s, name) {
  const back = h("a", { class: "btn glyph back", href: "#/", "aria-label": "Sheets" }, "‹");
  const copy = h("button", { type: "button", class: "primary" }, "Copy to my sheets");
  copy.addEventListener("click", guarded(async () => {
    const made = /** @type {SheetSummary} */ (await api("POST", "/api/sheets/" + s.id + "/copy", { notebook: shownNotebook || undefined }));
    location.hash = "#/sheet/" + made.id;
  }));
  bar.className = "aligned";
  bar.replaceChildren(back, h("h1", { title: name }, name), versionEl, copy);
  view.replaceChildren(s.list);
  s.observer = watchPages(s);
  for (const p of s.pages) addPageEl(s, p, s.list);
  // No socket tells this device when the admin switches the sheet off: ask again whenever it comes back into view.
  const recheck = () => {
    if (document.visibilityState !== "visible" || current !== s) return;
    api("GET", "/api/sheets/" + s.id).catch((err) => {
      if (err instanceof ApiError && err.status === 404 && current === s) location.hash = "#/";
    });
  };
  document.addEventListener("visibilitychange", recheck);
  window.addEventListener("focus", recheck);
  s.leave = () => {
    document.removeEventListener("visibilitychange", recheck);
    window.removeEventListener("focus", recheck);
  };
}

/**
 * Where the viewport top is in the sheet: the page whose box crosses it (the first page below it in a gap)
 * and the fraction of that page's height above it, so any width lands on the same spot (agent ADR 0029).
 * @param {Session} s @returns {Position | null}
 */
function readPosition(s) {
  for (const p of s.pages) {
    const r = p.el?.getBoundingClientRect();
    if (r && r.bottom > 0) return { page: p.id, y: Math.round(Math.min(1, Math.max(0, -r.top / r.height)) * 1e4) / 1e4 };
  }
  const last = s.pages[s.pages.length - 1];
  return last ? { page: last.id, y: 1 } : null;
}

/** Plain scroll, nothing to do with drawing, the palm guard or Script scroll. @param {Session} s @param {Position | null | undefined} pos */
function restorePosition(s, pos) {
  const r = pos && s.pages.find((p) => p.id === pos.page)?.el?.getBoundingClientRect();
  if (!pos || !r) return;
  window.scrollTo({ top: window.scrollY + r.top + pos.y * r.height, behavior: "instant" });
  dlog(`position restored page=${pos.page} y=${pos.y}`);
}

/**
 * Save the position 1 s after scrolling stops, and at once when the sheet is left or hidden.
 * Starts from the position the sheet opened at, so nothing is sent before the restore or without a change.
 * @param {Session} s @returns {() => void} leave
 */
function trackPosition(s) {
  let last = JSON.stringify(readPosition(s));
  let timer = 0;
  /** @param {boolean} keepalive */
  const send = (keepalive) => {
    clearTimeout(timer);
    const body = JSON.stringify(readPosition(s));
    if (body === "null" || body === last) return;
    last = body;
    fetch("/api/sheets/" + s.id + "/position", { method: "PUT", headers: { "Content-Type": "application/json" }, body, keepalive })
      .then((reply) => {
        if (!reply.ok) throw new Error(String(reply.status));
      })
      .catch((err) => {
        last = ""; // the next change sends again
        dlog("position not saved: " + String(err instanceof Error ? err.message : err));
      });
  };
  const onScroll = () => {
    clearTimeout(timer);
    timer = window.setTimeout(() => send(false), 1000);
  };
  const onHide = () => {
    if (document.visibilityState === "hidden") send(true);
  };
  const onPageHide = () => send(true);
  window.addEventListener("scroll", onScroll, { passive: true });
  document.addEventListener("visibilitychange", onHide);
  window.addEventListener("pagehide", onPageHide);
  return () => {
    send(true);
    window.removeEventListener("scroll", onScroll);
    document.removeEventListener("visibilitychange", onHide);
    window.removeEventListener("pagehide", onPageHide);
  };
}

/**
 * Undo of an add erases the stroke, its Redo restores it; Undo of an erase restores, its Redo erases.
 * @param {Session} s @param {Step[]} from @param {Step[]} to @param {boolean} undoing
 */
function step(s, from, to, undoing) {
  const st = from.pop();
  const p = st && s.pages.find((q) => q.id === st.pageId);
  if (!st || !p) return;
  /** @param {Item} it @returns {OpMsg} */
  const erase = (it) => ({ type: "erase", page: p.id, id: it.id });
  /** @param {Item} it @returns {OpMsg} */
  const restore = (it) => ({ type: "restore", page: p.id, stroke: it });
  const first = /** @type {Item} */ (st.strokes[0]);
  // An edit puts the item that is coming back first, so a refused op never loses the answer.
  const msgs = st.type === "edit" && st.old
    ? (undoing ? [restore(st.old), erase(first)] : [restore(first), erase(st.old)])
    : st.strokes.map((it) => ((st.type === "add") === undoing ? erase(it) : restore(it)));
  for (const msg of msgs) {
    if (msg.type === "restore") p.erased.add(msg.stroke.id); // restore applies only to an erased id
    applyOp(p, msg);
    sendOp(s, msg);
  }
  to.push(st);
  redraw(s, p);
  s.refreshTools();
}

// ------------------------------------------------------------------ list view

const localDate = () => {
  const d = new Date();
  const pad = (/** @type {number} */ n) => String(n).padStart(2, "0");
  return d.getFullYear() + "-" + pad(d.getMonth() + 1) + "-" + pad(d.getDate());
};

/**
 * The folder tree as the Move dialog lists it: each folder, in the order its list shows, before its subfolders.
 * The moved folder and everything below it are disabled.
 * @param {Lists} lists @param {string} moving the moved folder's id, "" for a sheet
 * @returns {{ id: string, name: string, depth: number, disabled: boolean }[]}
 */
function folderTree(lists, moving, parent = "", depth = 0, below = false) {
  return contents(parent, lists).flatMap(({ folder }) => {
    if (!folder) return [];
    const disabled = below || folder.id === moving;
    return [{ id: folder.id, name: folder.name, depth, disabled }, ...folderTree(lists, moving, folder.id, depth + 1, disabled)];
  });
}

/**
 * Ask where a sheet or folder goes: a notebook select when the space has more than one, then one radio for that
 * notebook's main list and one per folder, indented as a tree. Picking another notebook lists its folders, with its
 * main list chosen. Resolves with the folder id ("" for the main list) and the notebook ("" when there is no select),
 * or null when cancelled.
 * @param {string} name the sheet's or folder's
 * @param {Lists} lists
 * @param {string | null} now the folder it is in at the moment
 * @param {string} [moving] the id of the folder being moved
 * @returns {Promise<{ folder: string, notebook: string } | null>}
 */
function pickFolder(name, lists, now, moving = "") {
  return new Promise((resolve) => {
    const fieldset = h("fieldset", {}, h("legend", {}, name));
    /** @type {HTMLLabelElement[]} */
    let radios = [];
    const listFolders = (/** @type {Lists} */ shown, /** @type {string} */ checked) => {
      radios = [{ id: "", name: "Main list", depth: 0, disabled: false }, ...folderTree(shown, moving)].map((f) => {
        const input = h("input", { type: "radio", name: "folder", value: f.id });
        input.checked = f.id === checked;
        input.disabled = f.disabled;
        const label = h("label", { class: "choice" }, input, h("span", {}, f.name));
        label.style.paddingInlineStart = f.depth * 1.5 + "rem";
        return label;
      });
      fieldset.replaceChildren(h("legend", {}, name), ...radios);
    };
    listFolders(lists, now ?? "");
    const select = h("select", { name: "notebook" }, ...lists.notebooks.map((n) => h("option", { value: n.id }, n.name)));
    select.value = lists.notebook;
    // While another notebook loads, nothing in the dialog can be picked or sent, so no stale tree or choice is used.
    const busy = (/** @type {boolean} */ on) => { fieldset.disabled = select.disabled = move.disabled = on; };
    select.addEventListener("change", () => {
      const id = select.value;
      busy(true);
      (id === lists.notebook ? Promise.resolve(lists) : loadLists(id, false))
        .then((shown) => listFolders(shown, id === lists.notebook ? now ?? "" : ""))
        .catch((err) => { alert(errorText(err)); select.value = lists.notebook; listFolders(lists, now ?? ""); })
        .finally(() => busy(false));
    });
    const pick = lists.notebooks.length > 1 ? [h("label", { class: "notebook-pick" }, h("span", {}, "Notebook"), select)] : [];
    const cancel = h("button", { type: "button" }, "Cancel");
    const move = h("button", { type: "submit", class: "primary" }, "Move");
    const form = h("form", {}, h("h2", {}, "Move to folder"), ...pick, fieldset, h("div", { class: "actions" }, cancel, move));
    const dialog = h("dialog", { class: "dialog", "aria-label": "Move to folder" }, form);
    /** @type {{ folder: string, notebook: string } | null} */
    let choice = null;
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      const folder = radios.map((r) => r.querySelector("input")).find((i) => i?.checked)?.value ?? "";
      choice = { folder, notebook: pick.length ? select.value : "" };
      dialog.close();
    });
    cancel.addEventListener("click", () => dialog.close());
    dialog.addEventListener("close", () => {
      dialog.remove();
      resolve(choice);
    });
    document.body.append(dialog);
    dialog.showModal();
    move.focus();
  });
}

/**
 * One sheet in a list: open it, rename it, move it to a folder, delete it.
 * @param {SheetSummary} sheet
 * @param {Lists} lists
 * @param {number} token
 */
function sheetRow(sheet, lists, token, admin = false) {
  const { folders } = lists;
  const when = new Date(sheet.updated).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
  const count = sheet.pageCount + (sheet.pageCount === 1 ? " page" : " pages");
  // No state: the server was not restarted since the update, so the row says nothing about it.
  const says = !sheet.state ? count : sheet.state === "progress" ? "Worked on " + sheet.answeredPages + " of " + count : (sheet.state === "done" ? "Done, " : "Not started, ") + count;
  const open = h("a", { class: "open", href: "#/sheet/" + sheet.id }, h("span", { class: "name" }, sheet.name), h("span", { class: "meta" }, says + ", changed " + when));
  const rename = h("button", { type: "button", "aria-label": "Rename " + sheet.name }, "Rename");
  const move = h("button", { type: "button", "aria-label": "Move " + sheet.name + " to a folder" }, "Move");
  const del = h("button", { type: "button", class: "danger", "aria-label": "Delete " + sheet.name }, "Delete");
  const reload = () => void refreshList(token);
  rename.addEventListener("click", guarded(async () => {
    const name = prompt("Rename sheet", sheet.name)?.trim();
    if (!name) return;
    await api("PATCH", "/api/sheets/" + sheet.id, { name });
    reload();
  }));
  move.addEventListener("click", guarded(async () => {
    const choice = await pickFolder(sheet.name, lists, sheet.folder);
    if (choice === null) return;
    await api("PUT", "/api/sheets/" + sheet.id + "/folder", { folder: choice.folder || null, notebook: choice.notebook || undefined });
    reload();
  }));
  del.addEventListener("click", guarded(async () => {
    if (!confirm('Delete "' + sheet.name + '"? It moves to the trash folder.')) return;
    await api("DELETE", "/api/sheets/" + sheet.id);
    reload();
  }));
  const actions = h("div", { class: "actions" }, rename, move, del);
  const viaFolder = publicAbove(sheet.folder, folders);
  // A sheet in a public folder is public through the folder, so its own switch is not shown (agent ADRs 0034, 0056).
  if (admin && !viaFolder) actions.prepend(publicSwitch(sheet.name, "Public " + sheet.name, sheet.public === true, "/api/sheets/" + sheet.id, token));
  const pub = sheet.public === true || viaFolder;
  return h("li", { class: "sheet" + (pub ? " is-public" : ""), "data-id": sheet.id }, gripButton(sheet.name), ...(sheet.state ? [stateButton(sheet, token)] : []), open, actions);
}

/**
 * The circle of a sheet row (agent ADR 0082): empty, half full or filled with a check. A tap marks the sheet done or takes that away.
 * @param {SheetSummary} sheet @param {number} token
 */
function stateButton(sheet, token) {
  const done = sheet.state === "done";
  const [shape, label] = done ? ["done", "done, mark as not done"] : sheet.state === "progress" ? ["progress", "in progress, mark as done"] : ["fresh", "not started, mark as done"];
  const button = h("button", { type: "button", class: "state " + shape, "aria-label": sheet.name + ": " + label }, icon(shape));
  button.addEventListener("click", guarded(async () => {
    const focused = document.activeElement === button;
    await api("PUT", "/api/sheets/" + sheet.id + "/done", { done: !done });
    await refreshList(token);
    // The list was drawn anew: a keyboard stays on the same circle.
    if (focused) /** @type {HTMLElement | null} */ (view.querySelector('li[data-id="' + sheet.id + '"] .state'))?.focus();
  }));
  return button;
}

/**
 * What a folder row says it holds: its direct folders and sheets, zero parts left out.
 * @param {string} id @param {FolderRow[]} folders @param {SheetSummary[]} sheets
 */
function holds(id, folders, sheets) {
  return counted(folders.filter((f) => f.parent === id).length, sheets.filter((s) => s.folder === id).length).join(", ");
}

/**
 * How the sheets in a folder and in every folder below it stand: "2 done, 3 in progress, 4 fresh", zero parts left out.
 * @param {string} id @param {FolderRow[]} folders @param {SheetSummary[]} sheets
 */
function standing(id, folders, sheets) {
  const parent = new Map(folders.map((f) => [f.id, f.parent]));
  const inside = (/** @type {string | null | undefined} */ at) => {
    while (at && at !== id) at = parent.get(at);
    return at === id;
  };
  const states = sheets.filter((s) => inside(s.folder)).map((s) => s.state);
  const parts = /** @type {[string, string][]} */ ([["done", "done"], ["progress", "in progress"], ["fresh", "fresh"]]);
  return parts.map(([state, word]) => ({ n: states.filter((s) => s === state).length, word })).filter(({ n }) => n).map(({ n, word }) => n + " " + word).join(", ");
}

/** ["2 folders", "1 sheet"], zero parts left out. @param {number} folders @param {number} sheets */
function counted(folders, sheets) {
  const parts = /** @type {[number, string][]} */ ([[folders, "folder"], [sheets, "sheet"]]);
  return parts.filter(([n]) => n).map(([n, word]) => n + " " + word + (n === 1 ? "" : "s"));
}

/**
 * Whether a folder or one above it is public, so everything in it is (agent ADR 0056).
 * @param {string | null | undefined} id @param {FolderRow[]} folders
 */
function publicAbove(id, folders) {
  for (let at = folders.find((f) => f.id === id); at; at = folders.find((f) => f.id === at?.parent)) {
    if (at.public === true) return true;
  }
  return false;
}

/**
 * One folder in a list: open it, rename it, move it, delete it with everything in it.
 * @param {FolderRow} folder
 * @param {Lists} lists
 * @param {number} token
 */
function folderRow(folder, lists, token, admin = false) {
  const count = holds(folder.id, lists.folders, lists.sheets);
  const viaParent = publicAbove(folder.parent, lists.folders); // public through a folder above it
  const open = h("a", { class: "open", href: "#/folder/" + folder.id }, h("span", { class: "name" }, folder.name), h("span", { class: "meta" }, count));
  const stand = standing(folder.id, lists.folders, lists.sheets);
  if (stand) open.append(h("span", { class: "standing" }, stand));
  const rename = h("button", { type: "button", "aria-label": "Rename folder " + folder.name }, "Rename");
  const move = h("button", { type: "button", "aria-label": "Move " + folder.name + " to a folder" }, "Move");
  move.addEventListener("click", guarded(async () => {
    const choice = await pickFolder(folder.name, lists, folder.parent ?? null, folder.id);
    if (choice === null) return;
    await api("PUT", "/api/folders/" + folder.id + "/parent", { parent: choice.folder || null, notebook: choice.notebook || undefined });
    void refreshList(token);
  }));
  const del = h("button", { type: "button", class: "danger", "aria-label": "Delete folder " + folder.name }, "Delete");
  rename.addEventListener("click", guarded(async () => {
    const name = prompt("Rename folder", folder.name)?.trim();
    if (!name) return;
    await api("PATCH", "/api/folders/" + folder.id, { name });
    void refreshList(token);
  }));
  del.addEventListener("click", guarded(async () => {
    const below = /** @type {{ folders: number, sheets: number }} */ (await api("GET", "/api/folders/" + folder.id));
    const parts = counted(below.folders, below.sheets);
    const what = parts.length ? "Its " + parts.join(" and ") + (below.folders + below.sheets === 1 ? " goes" : " go") : "It goes";
    if (!confirm("Delete " + folder.name + "? " + what + " to the trash.")) return;
    await api("DELETE", "/api/folders/" + folder.id);
    void refreshList(token);
  }));
  const actions = h("div", { class: "actions" }, rename, move, del);
  // A folder below a public one is public through it: no switch, its own flag is kept (agent ADR 0056).
  if (admin && !viaParent) actions.prepend(publicSwitch(folder.name, "Public folder " + folder.name, folder.public === true, "/api/folders/" + folder.id, token));
  return h("li", { class: "sheet folder" + (folder.public === true || viaParent ? " is-public" : ""), "data-id": folder.id }, gripButton(folder.name), open, actions);
}

/**
 * The admin's switch that shows a sheet or folder to every member, read-only (agent ADR 0034).
 * @param {string} name @param {string} label @param {boolean} on @param {string} path the sheet or folder @param {number} token
 */
function publicSwitch(name, label, on, path, token) {
  const b = h("button", { type: "button", class: "public-switch", "aria-pressed": String(on), "aria-label": label }, "Public");
  b.addEventListener("click", guarded(async () => {
    await api("PUT", path + "/public", { public: !on });
    notify(name + (on ? " is private again" : " is now public"));
    void refreshList(token);
  }));
  return b;
}

/**
 * One row of the Public section: open it read-only, or copy it into this member's space.
 * @param {PublicSheet | PublicFolder} item
 */
function publicRow(item) {
  const folder = "sheets" in item;
  const meta = folder ? counted(item.folders.length, item.sheets.length).join(", ") : item.pageCount + (item.pageCount === 1 ? " page" : " pages");
  const open = h("a", { class: "open", href: (folder ? "#/public/" : "#/sheet/") + item.id }, h("span", { class: "name" }, item.name), h("span", { class: "meta" }, meta));
  const copy = h("button", { type: "button", "aria-label": "Copy " + item.name + " to my sheets" }, "Copy");
  copy.addEventListener("click", guarded(() => copyPublic(folder ? "folders" : "sheets", item.id)));
  return h("li", { class: "sheet" + (folder ? " folder" : "") }, open, h("div", { class: "actions" }, copy));
}

/**
 * Copy a public sheet or folder into this member's space and open the copy.
 * @param {"sheets" | "folders"} kind @param {string} id
 */
async function copyPublic(kind, id) {
  const made = /** @type {{ id: string, folder?: FolderRow }} */ (await api("POST", "/api/" + kind + "/" + id + "/copy", { notebook: shownNotebook || undefined }));
  location.hash = made.folder && kind === "folders" ? "#/folder/" + made.folder.id : "#/sheet/" + made.id;
}

/**
 * The drag handle of a row (agent ADR 0028). A drag starts only here, so a finger drag anywhere else still scrolls.
 * @param {string} name
 */
// tabindex -1: a keyboard moves a sheet with the Move button, the handle only takes a drag
const gripButton = (name) => h("button", { type: "button", class: "grip", tabindex: "-1", "aria-label": "Move " + name });

/**
 * Rows with no saved place come first, newest first; then the rows in their saved order (agent ADR 0028).
 * @template {{ id: string }} T
 * @param {T[]} items
 * @param {string[]} saved
 * @param {(item: T) => string} stamp created for a folder, updated for a sheet
 * @returns {T[]}
 */
function arrange(items, saved, stamp) {
  const place = new Map(saved.map((id, i) => [id, i]));
  const fresh = items.filter((i) => !place.has(i.id)).sort((a, b) => (stamp(a) < stamp(b) ? 1 : stamp(a) > stamp(b) ? -1 : a.id < b.id ? -1 : 1));
  const kept = items.filter((i) => place.has(i.id)).sort((a, b) => (place.get(a.id) ?? 0) - (place.get(b.id) ?? 0));
  return [...fresh, ...kept];
}

/** @typedef {{ li: HTMLElement, zone: "before" | "after" | "into" }} DropTarget */

/** @typedef {Awaited<ReturnType<typeof loadLists>>} Lists */

/**
 * The subfolders and sheets directly in a folder ("" for the main list), in the order shown.
 * @param {string} id @param {Lists} lists @returns {ListItem[]}
 */
function contents(id, { sheets, folders, order }) {
  /** @type {ListItem[]} */
  const items = [
    ...folders.filter((f) => (f.parent ?? "") === id).map((f) => ({ id: f.id, stamp: f.created, folder: f })),
    ...sheets.filter((s) => (s.folder ?? "") === id).map((s) => ({ id: s.id, stamp: s.updated, sheet: s })),
  ];
  return arrange(items, (id ? order.folders[id] : order.main) ?? [], (i) => i.stamp);
}

/**
 * The draggable list of a folder's contents ("" for the main list).
 * @param {string} id @param {Lists} lists @param {number} token @param {boolean} admin
 */
function listOf(id, lists, token, admin) {
  const ul = h("ul", { class: "sheets mine" });
  for (const { folder, sheet } of contents(id, lists)) {
    if (folder) ul.append(folderRow(folder, lists, token, admin));
    else if (sheet) ul.append(sheetRow(sheet, lists, token, admin));
  }
  makeSortable(ul, id || "main", token, (folderId) => contents(folderId, lists).map((i) => i.id));
  return ul;
}

/** @param {string} parent "" for the main list */
function newFolderButton(parent) {
  const button = h("button", { type: "button" }, "New folder");
  button.addEventListener("click", guarded(async () => {
    const name = prompt("Folder name")?.trim();
    if (!name) return;
    await api("POST", "/api/folders", { name, parent: parent || null, notebook: shownNotebook || undefined });
    void refreshList(route);
  }));
  return button;
}

/**
 * Let the handles in a list move its rows (agent ADR 0028): a row follows the pointer, the spot under it picks
 * a drop target (a folder's middle half files a sheet or folder, any other spot is an insertion line), the order is saved.
 * @param {HTMLElement} ul
 * @param {string} listId "main" or the folder id the list shows
 * @param {number} token
 * @param {(folderId: string) => string[]} folderIds the ids a folder shows (subfolders and sheets), in order
 */
function makeSortable(ul, listId, token, folderIds) {
  ul.addEventListener("pointerdown", (e) => {
    const handle = e.target instanceof Element ? e.target.closest(".grip") : null;
    const source = handle?.closest("li");
    if (!handle || !source || !(e.isPrimary || e.pointerType === "mouse") || (e.pointerType === "mouse" && e.button !== 0)) return;
    e.preventDefault(); // no text selection, no native drag
    beginDrag(ul, source, handle, e, listId, token, folderIds);
  });
}

/**
 * @param {HTMLElement} ul
 * @param {HTMLElement} source the row being moved
 * @param {Element} handle
 * @param {PointerEvent} down
 * @param {string} listId
 * @param {number} token
 * @param {(folderId: string) => string[]} folderIds
 */
function beginDrag(ul, source, handle, down, listId, token, folderIds) {
  const sourceId = source.dataset.id ?? "";
  const sourceIsFolder = source.classList.contains("folder");
  const box = source.getBoundingClientRect();
  const grabX = down.clientX - box.left;
  const grabY = down.clientY - box.top;
  const ghost = h("div", { class: "sheet drag-ghost", "aria-hidden": "true" });
  ghost.append(...Array.from(source.cloneNode(true).childNodes));
  ghost.inert = true;
  ghost.style.width = box.width + "px";
  document.body.append(ghost);
  source.classList.add("dragging");
  document.body.classList.add("sorting");
  try {
    handle.setPointerCapture(down.pointerId);
  } catch {
    // the pointer is already gone: the pointerup that follows ends the drag anyway
  }
  let x = down.clientX;
  let y = down.clientY;
  /** @type {DropTarget | null} */
  let target = null;
  let done = false;
  let frame = 0;

  /** @returns {DropTarget | null} */
  const locate = () => {
    const list = ul.getBoundingClientRect();
    if (x < list.left || x > list.right || y < list.top - 40 || y > list.bottom + 40) return null; // anywhere else changes nothing
    /** @type {HTMLElement | null} */
    let best = null;
    let bestGap = Infinity;
    for (const li of /** @type {HTMLElement[]} */ (Array.from(ul.children))) {
      const r = li.getBoundingClientRect();
      const gap = y < r.top ? r.top - y : y > r.bottom ? y - r.bottom : 0;
      if (gap < bestGap) {
        best = li;
        bestGap = gap;
      }
    }
    if (!best || best === source) return null;
    const r = best.getBoundingClientRect();
    const f = Math.min(1, Math.max(0, (y - r.top) / r.height));
    // A list shows one folder's direct contents, so no row in it is below the dragged one: only itself is barred.
    const into = best.classList.contains("folder") && f >= 0.25 && f <= 0.75;
    return { li: best, zone: into ? "into" : f < 0.5 ? "before" : "after" };
  };
  const mark = () => {
    for (const el of ul.querySelectorAll(".drop-before, .drop-after, .drop-into")) el.classList.remove("drop-before", "drop-after", "drop-into");
    ghost.style.left = x - grabX + "px";
    ghost.style.top = y - grabY + "px";
    target = locate();
    target?.li.classList.add("drop-" + target.zone);
  };
  const tick = () => {
    const edge = 70;
    if (y < edge) window.scrollBy(0, -Math.ceil((edge - y) / 4));
    else if (y > window.innerHeight - edge) window.scrollBy(0, Math.ceil((y - (window.innerHeight - edge)) / 4));
    mark();
    frame = requestAnimationFrame(tick);
  };
  /** @param {PointerEvent} e */
  const move = (e) => {
    if (e.pointerId !== down.pointerId) return;
    x = e.clientX;
    y = e.clientY;
    mark();
  };
  /** @param {PointerEvent} e */
  const up = (e) => {
    if (e.pointerId === down.pointerId) finish(true);
  };
  /** @param {PointerEvent} e */
  const lost = (e) => {
    if (e.pointerId === down.pointerId) finish(false);
  };
  /** @param {KeyboardEvent} e */
  const key = (e) => {
    if (e.key !== "Escape") return;
    e.preventDefault();
    finish(false);
  };
  /** @param {boolean} drop */
  const finish = (drop) => {
    if (done) return;
    done = true;
    const hit = drop ? target : null;
    cancelAnimationFrame(frame);
    document.removeEventListener("pointermove", move);
    document.removeEventListener("pointerup", up);
    document.removeEventListener("pointercancel", lost);
    document.removeEventListener("lostpointercapture", lost);
    document.removeEventListener("keydown", key);
    try {
      handle.releasePointerCapture(down.pointerId);
    } catch {
      // not captured any more
    }
    for (const el of ul.querySelectorAll(".drop-before, .drop-after, .drop-into")) el.classList.remove("drop-before", "drop-after", "drop-into");
    source.classList.remove("dragging");
    document.body.classList.remove("sorting");
    ghost.remove();
    if (hit) void guarded(() => drop_(hit))();
  };
  /** @param {DropTarget} hit */
  const drop_ = async (hit) => {
    const targetId = hit.li.dataset.id ?? "";
    if (hit.zone === "into") {
      if (sourceIsFolder) await api("PUT", "/api/folders/" + sourceId + "/parent", { parent: targetId });
      else await api("PUT", "/api/sheets/" + sourceId + "/folder", { folder: targetId });
      await api("PUT", "/api/order", { list: targetId, ids: [sourceId, ...folderIds(targetId)], notebook: shownNotebook || undefined }); // lands at the top
    } else {
      const shown = Array.from(ul.children).map((li) => /** @type {HTMLElement} */ (li).dataset.id ?? "");
      const ids = shown.filter((id) => id !== sourceId);
      ids.splice(ids.indexOf(targetId) + (hit.zone === "after" ? 1 : 0), 0, sourceId);
      if (ids.join() === shown.join()) return;
      await api("PUT", "/api/order", { list: listId, ids, notebook: shownNotebook || undefined });
    }
    void refreshList(token);
  };
  document.addEventListener("pointermove", move);
  document.addEventListener("pointerup", up);
  document.addEventListener("pointercancel", lost);
  document.addEventListener("lostpointercapture", lost);
  document.addEventListener("keydown", key);
  frame = requestAnimationFrame(tick);
  mark();
}

/** The folder id the list screen is showing, or "" for the main list. */
let inFolder = "";

/** Draw the list screen again, in the folder it is showing or in the main list. */
/** @param {number} token */
const refreshList = (token) => (inFolder ? showFolder(inFolder, token) : showList(token));

/** The route token of the list screen once it is drawn, 0 on any other screen. @type {Promise<number>} */
let listed = Promise.resolve(0);

/**
 * Ink written just before leaving a sheet may reach the server after the list was read: read the list again and change what
 * the rows on screen say. The rows themselves stay, and so do a drag, the keyboard focus and the scroll.
 */
async function relist() {
  const token = await listed;
  if (!token || token !== route) return;
  const rows = /** @type {HTMLElement[]} */ ([...view.querySelectorAll(".mine > li")]); // a list drawn anew meanwhile is newer than this reply
  const lists = await loadLists(shownNotebook, false).catch(() => null);
  if (!lists || token !== route) return;
  for (const li of rows) {
    const sheet = lists.sheets.find((s) => s.id === li.dataset.id);
    const folder = lists.folders.find((f) => f.id === li.dataset.id);
    const now = sheet ? sheetRow(sheet, lists, token) : folder ? folderRow(folder, lists, token) : null;
    if (!now) continue;
    li.querySelector(".open")?.replaceChildren(...(now.querySelector(".open")?.childNodes ?? []));
    const circle = li.querySelector(".state");
    const next = /** @type {HTMLElement | null} */ (now.querySelector(".state"));
    if (!circle || !next || circle.className === next.className) continue;
    const focused = document.activeElement === circle;
    circle.replaceWith(next);
    if (focused) next.focus();
  }
}

/** Who is logged in on this device, fetched once per page load. @type {Promise<{ name: string, admin: boolean }> | null} */
let me = null;
const whoAmI = () =>
  (me ??= /** @type {Promise<{ name: string, admin: boolean }>} */ (api("GET", "/api/me")).then((member) => {
    if (member.admin) allowDebug();
    return member;
  }).catch((err) => {
    me = null; // an offline blip must not stick: the next list or sheet asks again
    throw err;
  }));

/** This device's type, one of DEVICES in inkpad/members.py. An iPad's Safari calls itself a Mac, so touch points decide; a Mac with a touch screen may show as iPad. */
function deviceType() {
  const ua = navigator.userAgent;
  if (/iPhone|iPod/.test(ua)) return "iPhone";
  if (/iPad/.test(ua) || (/Macintosh/.test(ua) && navigator.maxTouchPoints > 1)) return "iPad";
  return ["Android", "Windows", "Macintosh", "Linux"].find((t) => ua.includes(t))?.replace("Macintosh", "Mac") ?? "Other";
}

/** Tells the server the type once per page load, for the Members page; a failure waits for the next load. */
const deviceReported = api("POST", "/api/device", { device: deviceType() }).catch(() => {});

/** Where each folder this device has listed last sat ("" for the main list), kept after it is gone. @type {Map<string, string>} */
const lastParent = new Map();

/**
 * The nearest folder above a gone one that still exists, "" for the main list.
 * @param {string} id @param {FolderRow[]} folders
 */
function survivor(id, folders) {
  const seen = new Set([id]); // answers from different moments may disagree and loop
  let at = lastParent.get(id) ?? "";
  while (at && !seen.has(at) && !folders.some((f) => f.id === at)) {
    seen.add(at);
    at = lastParent.get(at) ?? "";
  }
  return folders.some((f) => f.id === at) ? at : "";
}

/** The notebook whose lists this device shows ("" when notebooks.json is damaged): new sheets, folders, copies and main-list order saves name it (the server's open one when ""). */
let shownNotebook = "";

/**
 * A notebook's lists (the open one without an id) and every notebook. A damaged notebooks.json leaves one list of everything.
 * The device shows them unless `show` is false (the Move dialog looking into another notebook); either way the folders'
 * parents are remembered for finding the nearest folder left (folder ids are unique across notebooks).
 * @param {string} [notebook] @param {boolean} [show]
 * @returns {Promise<{ sheets: SheetSummary[], folders: FolderRow[], order: OrderReply, shared: PublicReply, notebook: string, notebooks: Notebook[], open: string }>}
 */
async function loadLists(notebook = "", show = true) {
  const asked = notebook ? "?notebook=" + encodeURIComponent(notebook) : "";
  const noNotebooks = { notebooks: [], open: "" };
  const [s, f, n] = await Promise.all([api("GET", "/api/sheets" + asked), api("GET", "/api/folders" + asked), api("GET", "/api/notebooks").catch(() => noNotebooks)]);
  const list = /** @type {{ sheets: SheetSummary[], order?: OrderReply, public?: PublicReply, notebook?: string | null }} */ (s);
  const { folders } = /** @type {{ folders: FolderRow[] }} */ (f);
  for (const folder of folders) lastParent.set(folder.id, folder.parent ?? "");
  if (show) shownNotebook = list.notebook ?? "";
  return {
    sheets: list.sheets,
    folders,
    order: list.order ?? { main: [], folders: {} },
    shared: list.public ?? { folders: [], sheets: [] },
    notebook: list.notebook ?? "",
    notebooks: /** @type {{ notebooks: Notebook[] }} */ (n).notebooks,
    open: /** @type {{ open: string }} */ (n).open,
  };
}

/** The shown notebook's name, "Ink Pad" when notebooks.json is damaged. @param {Lists} lists */
const notebookName = (lists) => lists.notebooks.find((n) => n.id === lists.notebook)?.name ?? "Ink Pad";

/**
 * The list bar's title: the shown notebook's name as a button that opens the notebook menu.
 * @param {Lists} lists @param {number} token
 */
function notebookTitle(lists, token) {
  const name = notebookName(lists);
  const button = h("button", { type: "button", class: "notebook", "aria-haspopup": "dialog", title: name }, h("span", {}, name));
  button.addEventListener("click", () => notebookMenu(lists, token, button));
  return h("h1", {}, button);
}

const GUIDE_MAX = 100 * 1024; // bytes of UTF-8, the server's cap (agent ADR 0068)

/**
 * The shown notebook's Ask AI guide: a text box filled from the server, and Save. Every Ask AI run on a sheet in the
 * notebook reads it on top of the sheet's instructions.
 * @param {Notebook} notebook
 */
function notebookGuide(notebook) {
  const path = "/api/notebooks/" + notebook.id + "/guide";
  // Box and Save stay disabled until the guide has loaded, so an early Save never overwrites it with "".
  const box = h("textarea", { rows: "6", disabled: "" });
  const saved = h("span", { class: "hint", role: "status" });
  const save = h("button", { type: "button", disabled: "" }, "Save guide");
  api("GET", path).then((reply) => {
    box.value = /** @type {{ guide: string }} */ (reply).guide;
    box.disabled = save.disabled = false;
  }, () => { saved.textContent = "Could not load the guide: try again."; });
  box.addEventListener("input", () => { saved.textContent = ""; });
  save.addEventListener("click", guarded(async () => {
    if (new Blob([box.value]).size > GUIDE_MAX) {
      saved.textContent = "A guide is at most 100 KiB.";
      return;
    }
    await api("PUT", path, { guide: box.value });
    saved.textContent = "Saved.";
  }));
  return h("div", {}, h("label", {}, "Ask AI guide", box), h("div", { class: "actions" }, saved, save));
}

/**
 * The shown notebook's settings in the notebook menu: Rename, and Delete when it is not the last.
 * @param {Notebook} notebook @param {boolean} deletable @param {HTMLDialogElement} dialog @param {number} token
 */
function notebookSettings(notebook, deletable, dialog, token) {
  const rename = h("button", { type: "button" }, "Rename notebook");
  rename.addEventListener("click", guarded(async () => {
    const name = prompt("Notebook name", notebook.name)?.trim();
    if (!name || name === notebook.name) return;
    await api("PATCH", "/api/notebooks/" + notebook.id, { name });
    dialog.close();
    void refreshList(token);
  }));
  const group = h("div", { class: "actions", role: "group", "aria-label": notebook.name + " settings" }, rename);
  if (deletable) {
    const del = h("button", { type: "button" }, "Delete notebook");
    del.addEventListener("click", guarded(async () => {
      if (!confirm('Delete "' + notebook.name + '"? It goes to the trash.')) return;
      await api("DELETE", "/api/notebooks/" + notebook.id);
      dialog.close();
      void refreshList(token);
    }));
    group.append(del);
  }
  return group;
}

/**
 * The notebook menu: every notebook (a tap switches to it), New notebook, which makes one and switches to it, and the
 * shown notebook's settings: Rename, Delete unless it is the last (the server refuses one that holds sheets) and its
 * Ask AI guide.
 * Only this menu writes the open notebook; other devices see it on their next list load.
 * @param {Lists} lists @param {number} token @param {HTMLElement} opener
 */
function notebookMenu(lists, token, opener) {
  const close = h("button", { type: "button" }, "Close");
  const add = h("button", { type: "button" }, "New notebook");
  const dialog = h("dialog", { class: "dialog", "aria-label": "Notebooks" });
  /** @param {string} id */
  const switchTo = async (id) => {
    await api("PUT", "/api/notebooks/open", { notebook: id });
    dialog.close();
    void refreshList(token);
  };
  const rows = lists.notebooks.map((n) => {
    const choice = h("button", { type: "button", class: "choice" }, n.name);
    if (n.id === lists.notebook) choice.setAttribute("aria-current", "true");
    choice.addEventListener("click", guarded(async () => {
      if (n.id === lists.notebook) dialog.close();
      else await switchTo(n.id);
    }));
    return h("li", {}, choice);
  });
  add.addEventListener("click", guarded(async () => {
    const name = prompt("Notebook name")?.trim();
    if (!name) return;
    const made = /** @type {Notebook} */ (await api("POST", "/api/notebooks", { name }));
    await switchTo(made.id);
  }));
  close.addEventListener("click", () => dialog.close());
  dialog.append(h("h2", {}, "Notebooks"), h("ul", { class: "notebooks" }, ...rows));
  const shown = lists.notebooks.find((n) => n.id === lists.notebook);
  if (shown) dialog.append(notebookSettings(shown, lists.notebooks.length > 1, dialog, token), notebookGuide(shown));
  dialog.append(h("div", { class: "actions" }, add, close));
  dialog.addEventListener("close", () => {
    dialog.remove();
    if (opener.isConnected) opener.focus();
  });
  document.body.append(dialog);
  dialog.showModal();
  const current = dialog.querySelector("[aria-current]");
  (current instanceof HTMLElement ? current : close).focus();
}

/**
 * Leave this device: warn while ink is still waiting to reach the server, then end the session
 * and clear what the device keeps (queued ops, settings, seen replies), and show the login page.
 */
async function logout() {
  const waiting = storageKeys().some((k) => k.startsWith(OP_KEY) || /^inkpad:[0-9a-f]{12}:[0-9a-f]{12}$/.test(k));
  if (waiting && !confirm("Some ink has not reached the server yet and will be lost. Log out anyway?")) return;
  await api("POST", "/api/logout");
  try {
    localStorage.clear();
    sessionStorage.clear();
  } catch {
    /* private mode: nothing kept */
  }
  location.replace("/");
}

/** @param {number} token */
async function showList(token) {
  inFolder = "";
  const [lists, member] = await Promise.all([loadLists(), whoAmI()]);
  if (token !== route) return;
  const { sheets, folders, shared } = lists;
  const create = h("button", { type: "button", class: "primary" }, "New sheet");
  create.addEventListener("click", guarded(async () => {
    const sheet = /** @type {SheetSummary} */ (await api("POST", "/api/sheets", { name: localDate(), notebook: shownNotebook || undefined }));
    location.hash = "#/sheet/" + sheet.id;
  }));
  const logoutButton = h("button", { type: "button" }, "Log out");
  logoutButton.addEventListener("click", guarded(logout));
  bar.className = "aligned";
  // The admin reaches the Members page through their own name: no extra control, so the bar never shifts.
  const who = member.admin
    ? h("a", { class: "who", href: "#/members", "aria-label": "Members, logged in as " + member.name, title: "Members" }, member.name)
    : h("span", { class: "who", title: "Logged in as " + member.name }, member.name);
  bar.replaceChildren(notebookTitle(lists, token), versionEl, statusEl, who, logoutButton, newFolderButton(""), create);

  // The admin's public sheets and folders, at the top of every other member's list (agent ADR 0034).
  const publicItems = [...shared.folders, ...shared.sheets];
  const publicSection = publicItems.length
    ? [h("section", { class: "public", "aria-label": "Public" }, h("h2", {}, "Public"), h("ul", { class: "sheets shared" }, ...publicItems.map(publicRow)))]
    : [];
  if (!sheets.length && !folders.length) {
    view.replaceChildren(...publicSection, h("p", { class: "empty" }, "No sheets yet. Start a new sheet, or drop a PDF or image into the inbox folder."));
    return;
  }
  view.replaceChildren(...publicSection, listOf("", lists, token, member.admin));
}

/**
 * @param {string} id
 * @param {number} token
 */
async function showFolder(id, token) {
  inFolder = id;
  // The folder's own notebook, which may not be the open one (a link or a bookmark); opening it switches nothing.
  const found = /** @type {{ notebook?: string | null } | null} */ (await api("GET", "/api/folders/" + id).catch(() => null));
  const [lists, member] = await Promise.all([loadLists(found?.notebook ?? ""), whoAmI()]);
  if (token !== route) return;
  const { folders } = lists;
  const folder = folders.find((f) => f.id === id);
  if (!folder) {
    const up = survivor(id, folders); // deleted on another device
    location.hash = up ? "#/folder/" + up : "#/";
    return;
  }
  /** The folders above this one, the top one first. @type {FolderRow[]} */
  const above = [];
  for (let at = folder; at.parent; ) {
    const up = folders.find((f) => f.id === at.parent);
    if (!up) break;
    above.unshift((at = up));
  }
  // Its notebook leads the path; a link only when it is the open one, which is the list "#/" shows.
  const { back, path } = folderPath(above, folder.name, "#/folder/", notebookName(lists), lists.notebook === lists.open ? "#/" : "");
  const create = h("button", { type: "button", class: "primary" }, "New sheet");
  create.addEventListener("click", guarded(async () => {
    const sheet = /** @type {SheetSummary} */ (await api("POST", "/api/sheets", { name: localDate(), notebook: shownNotebook || undefined }));
    await api("PUT", "/api/sheets/" + sheet.id + "/folder", { folder: id });
    location.hash = "#/sheet/" + sheet.id;
  }));
  bar.className = "aligned";
  bar.replaceChildren(back, path, versionEl, statusEl, newFolderButton(id), create);
  path.scrollLeft = path.scrollWidth; // a long path shows its near end, this folder
  view.replaceChildren(contents(id, lists).length ? listOf(id, lists, token, member.admin) : h("p", { class: "empty" }, "Nothing in this folder yet."));
}

/**
 * A folder view's Back link (to the folder above, else the main list) and its tappable path (agent ADR 0053).
 * @param {{ id: string, name: string }[]} above the folders above it, the top one first
 * @param {string} name this folder's @param {"#/folder/" | "#/public/"} prefix
 * @param {string} [top] the first step's name: the folder's notebook @param {string} [topHref] its link, "" for plain text
 */
function folderPath(above, name, prefix, top = "Main", topHref = "#/") {
  const parent = above.at(-1);
  const back = h("a", { class: "btn glyph back", href: parent ? prefix + parent.id : "#/", "aria-label": parent ? "Back to " + parent.name : "Back to all sheets" }, "‹");
  const steps = [{ href: topHref, name: top }, ...above.map((f) => ({ href: prefix + f.id, name: f.name }))];
  const path = h("nav", { class: "path", "aria-label": "Path" }, ...steps.flatMap((s) => [s.href ? h("a", { href: s.href }, s.name) : h("span", {}, s.name), h("span", { "aria-hidden": "true" }, "›")]), h("h1", {}, name));
  return { back, path };
}

/**
 * The public folders from a top one down to the folder with this id, or null when it is not in the tree.
 * @param {PublicFolder[]} level @param {string} id @returns {PublicFolder[] | null}
 */
function publicTrail(level, id) {
  for (const f of level) {
    const below = f.id === id ? [] : publicTrail(f.folders, id);
    if (below) return [f, ...below];
  }
  return null;
}

/**
 * The ids above each public folder this device has shown, so a folder that left the tree goes to its nearest
 * ancestor still in it (spec #151, Gone folders). Kept in memory only: after a page reload a gone folder goes to the
 * main list (sessionStorage would keep it across reloads, if that ever matters).
 * @type {Map<string, string[]>}
 */
const shownAbove = new Map();

/**
 * A public folder of the admin's at any depth of the Public section: its subfolders and sheets, read-only, in the
 * admin's saved order, a path from the top public folder, and a control that copies the whole tree (agent ADRs 0034, 0056).
 * @param {string} id @param {number} token
 */
async function showPublicFolder(id, token) {
  inFolder = "";
  const { shared } = await loadLists();
  if (token !== route) return;
  const trail = publicTrail(shared.folders, id);
  const folder = trail?.pop();
  if (!trail || !folder) {
    const up = [...(shownAbove.get(id) ?? [])].reverse().find((above) => publicTrail(shared.folders, above));
    location.hash = up ? "#/public/" + up : "#/"; // no longer public
    return;
  }
  shownAbove.set(id, trail.map((f) => f.id));
  const { back, path } = folderPath(trail, folder.name, "#/public/");
  const copy = h("button", { type: "button", class: "primary" }, "Copy folder to my sheets");
  copy.addEventListener("click", guarded(() => copyPublic("folders", id)));
  bar.className = "aligned";
  bar.replaceChildren(back, path, versionEl, copy);
  path.scrollLeft = path.scrollWidth;
  const items = arrange(
    [...folder.folders.map((f) => ({ id: f.id, stamp: f.created, item: /** @type {PublicFolder | PublicSheet} */ (f) })), ...folder.sheets.map((s) => ({ id: s.id, stamp: s.updated, item: /** @type {PublicFolder | PublicSheet} */ (s) }))],
    folder.order,
    (i) => i.stamp,
  );
  view.replaceChildren(items.length ? h("ul", { class: "sheets shared" }, ...items.map((i) => publicRow(i.item))) : h("p", { class: "empty" }, "Nothing in this folder yet."));
}

/**
 * Show a member key once, in a dialog, until Done. @param {string} title @param {string} key
 * @returns {Promise<void>}
 */
function showKey(title, key) {
  return new Promise((resolve) => {
    const done = h("button", { type: "button", class: "primary" }, "Done");
    const dialog = h("dialog", { class: "dialog", "aria-label": title }, h("h2", {}, title), h("div", { class: "hint" }, "Shown only now: hand it over in person."), h("output", { class: "key" }, key), h("div", { class: "actions" }, done));
    done.addEventListener("click", () => dialog.close());
    dialog.addEventListener("close", () => {
      dialog.remove();
      resolve();
    });
    document.body.append(dialog);
    dialog.showModal();
    done.focus();
  });
}

/** @typedef {{ id: string, name: string, admin: boolean, lastVisit: string | null, lastAsk: string | null, today: number, week: number, lifetime: number, devices: number, deviceTypes: Record<string, number>, space: number, spaceLimit: number | null }} MemberRow */

const MB = 1024 * 1024;
/** "3 (Android, iPad ×2)", or "0". @param {MemberRow} m */
const devicesText = (m) =>
  m.devices + (m.devices ? " (" + Object.entries(m.deviceTypes).map(([type, n]) => type + (n > 1 ? " ×" + n : "")).join(", ") + ")" : "");

/** A space's size, against its cap when it has one (agent ADR 0039). @param {MemberRow} m */
const spaceText = (m) => (m.space / MB).toFixed(1) + " MB" + (m.spaceLimit === null ? "" : " of " + Math.round(m.spaceLimit / MB) + " MB");

/** @param {string | null} stamp */
const shortWhen = (stamp) => (stamp ? new Date(stamp).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }) : "never");

/**
 * The admin page: every member with the trace stats, add, rename, replace key and remove (agent ADR 0035).
 * @param {number} token
 */
async function showMembers(token) {
  inFolder = "";
  const member = await whoAmI();
  if (token !== route) return;
  if (!member.admin) {
    location.hash = "#/"; // the server refuses the page's endpoints for everyone else
    return;
  }
  await deviceReported; // so this device's own type is in the reply
  const { members } = /** @type {{ members: MemberRow[] }} */ (await api("GET", "/api/members"));
  if (token !== route) return;
  const back = h("a", { class: "btn glyph back", href: "#/", "aria-label": "Back to all sheets" }, "‹");
  const add = h("button", { type: "button", class: "primary" }, "Add member");
  add.addEventListener("click", guarded(async () => {
    const name = prompt("Name of the new member")?.trim();
    if (!name) return;
    const made = /** @type {{ name: string, key: string }} */ (await api("POST", "/api/members", { name }));
    await showKey(made.name + "'s key", made.key);
    void showMembers(route);
  }));
  bar.className = "aligned";
  bar.replaceChildren(back, h("h1", {}, "Members"), versionEl, statusEl, add);
  const head = h("tr", {}, ...["Name", "Last visit", "Devices", "Last Ask Claude", "Today", "7 days", "Lifetime", "Space", "Actions"].map((t) => h("th", { scope: "col" }, t)));
  const rows = members.map((m) => {
    const rename = h("button", { type: "button", "aria-label": "Rename " + m.name }, "Rename");
    rename.addEventListener("click", guarded(async () => {
      const name = prompt("New name of " + m.name, m.name)?.trim();
      if (!name || name === m.name) return;
      await api("PATCH", "/api/members/" + m.id, { name });
      if (m.admin) me = null; // this device's bar shows the new name, not the one loaded at start
      void showMembers(route);
    }));
    const replace = h("button", { type: "button", "aria-label": "Replace key of " + m.name }, "Replace key");
    replace.addEventListener("click", guarded(async () => {
      const whose = m.admin ? "your devices, this one too," : m.name + "'s devices";
      if (!confirm("Replace " + (m.admin ? "your" : m.name + "'s") + " key? Every one of " + whose + " is logged out.")) return;
      const { key } = /** @type {{ key: string }} */ (await api("POST", "/api/members/" + m.id + "/key"));
      await showKey(m.admin ? "Your new key" : m.name + "'s new key", key);
      if (m.admin) location.replace("/"); // this session ended with the old key: the login page
      else void showMembers(route);
    }));
    const actions = h("div", { class: "row-actions" }, rename, replace);
    if (!m.admin) {
      const remove = h("button", { type: "button", class: "danger", "aria-label": "Remove " + m.name }, "Remove");
      remove.addEventListener("click", guarded(async () => {
        if (!confirm("Remove " + m.name + "? Their devices are logged out and their sheets move to the trash.")) return;
        await api("DELETE", "/api/members/" + m.id);
        void showMembers(route);
      }));
      actions.append(remove);
    }
    const name = h("th", { scope: "row" }, m.name + (m.admin ? " (admin)" : ""));
    return h("tr", {}, name, ...[shortWhen(m.lastVisit), devicesText(m), shortWhen(m.lastAsk), String(m.today), String(m.week), String(m.lifetime), spaceText(m)].map((t) => h("td", {}, t)), h("td", {}, actions));
  });
  view.replaceChildren(h("div", { class: "members-wrap" }, h("table", { class: "members" }, h("thead", {}, head), h("tbody", {}, ...rows))));
}

// ---------------------------------------------------------------------- router

function navigate() {
  const unsent = current && location.hash !== "#/sheet/" + current.id ? leaveText(current.id) : "";
  if (current && unsent && !confirm(unsent)) {
    history.replaceState(null, "", "#/sheet/" + current.id); // stay: no hashchange, nothing reloads
    return;
  }
  const token = ++route;
  refusalUp = false; // a refusal belongs to the sheet it was asked on
  setAgent("idle"); // the next sheet's socket tells its own state
  hideReply();
  closeText(true); // the answer being typed goes to its own sheet first
  if (current) {
    current.leave(); // before the pages go, so the position is still readable
    current.stopLive();
    current.observer?.disconnect();
    for (const p of current.pages) {
      freeCanvas(p);
      dropAudio(p);
    }
    current = null;
  }
  const match = /^#\/sheet\/([0-9a-f]{12})$/.exec(location.hash);
  flushers.get(match?.[1] ?? "")?.();
  flushQueued(match?.[1]);
  const folder = /^#\/folder\/([0-9a-f]{12})$/.exec(location.hash);
  const shared = /^#\/public\/([0-9a-f]{12})$/.exec(location.hash);
  const task = location.hash === "#/members"
    ? showMembers(token)
    : match
    ? showSheet(/** @type {string} */ (match[1]), token)
    : folder
      ? showFolder(/** @type {string} */ (folder[1]), token)
      : shared
        ? showPublicFolder(/** @type {string} */ (shared[1]), token)
        : showList(token);
  const onList = location.hash !== "#/members" && !match && !shared;
  listed = task.then(() => (onList ? token : 0), () => 0);
  task.catch((err) => {
    view.replaceChildren(h("p", { class: "empty" }, "Could not load: " + String(err instanceof Error ? err.message : err)));
  });
}

// A folder view learns that its folder is gone when the device comes back to it.
document.addEventListener("visibilitychange", () => {
  const id = inFolder;
  if (document.visibilityState !== "visible" || location.hash !== "#/folder/" + id) return;
  api("GET", "/api/folders/" + id).catch((err) => {
    if (err instanceof ApiError && err.status === 404 && location.hash === "#/folder/" + id) void refreshList(route);
  });
});

migrateV1();
refreshStatus();
window.addEventListener("hashchange", navigate);
window.addEventListener("beforeunload", (e) => {
  if (leaveText()) e.preventDefault(); // the browser asks before a reload or close loses a recording or a photo
});
navigate();
