// Experimental features (CLAUDE.md section 19), for accounts an admin turned them on for.
//
// Timed mode: set a timer before browsing. The time left shows at the top left. When it
// runs out, a cooldown starts and nothing loads until it ends (the server enforces this:
// content requests get 423). The settings are locked while a timer or cooldown runs.
//
// Shrinking videos: see shrink.js. The settings live on the server with the others.

import { api, ApiError } from "./api.js";
import { el } from "./format.js";
import { configureShrink, shrinkScale } from "./shrink.js";
import { closeOverlay, overlayOpen, toast } from "./sheets.js";

const LAST_TIMER_KEY = "tastebud.timer.last";
const TIME_FORMAT = new Intl.DateTimeFormat("en-AU", {
  hour: "numeric",
  minute: "2-digit",
  timeZone: "Australia/Sydney",
});

let data = null; // the last /experiments answer (null: not available)
let offset = 0; // server clock minus this device's clock, in ms
let hooks = {};
let lock = null; // the lock screen while it's showing
let refreshing = null;
let ticker = 0;

const serverNow = () => Date.now() + offset;
const untilMs = () => (data?.until ? Date.parse(data.until) : 0);
const blocking = () => data && (data.state === "needs_timer" || data.state === "cooldown");

/**
 * hooks:
 *   onLocked(): content must stop (pause the video)
 *   onUnlocked(): a timer started, so load the feed again
 *   logout(): log out (offered on the lock screen)
 *   userId(): the logged-in user's id (keys the shrink progress)
 *   isWatching(): a video is playing on screen (for shrinking)
 */
export function initExperiments(options) {
  hooks = options;
  // Any content request refused because of timed mode shows the lock screen.
  window.addEventListener("tastebud:locked", () => {
    refresh().then(() => showLock(true));
  });
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible" && data) refresh();
  });
}

/** Load (or clear) the experiments for whoever is logged in now. */
export async function loadExperiments(user) {
  if (!user?.experimental) {
    set(null);
    return;
  }
  try {
    set(await api("GET", "/experiments"));
  } catch {
    set(null);
  }
}

function set(next) {
  data = next;
  if (data) offset = Date.parse(data.now) - Date.now();
  configureShrink(
    data?.shrink_enabled
      ? { userId: hooks.userId?.(), rate: data.shrink_rate, restoreMinutes: data.shrink_restore_minutes }
      : null,
  );
  if (!blocking()) hideLock();
  else if (lock) renderLock();
  clearInterval(ticker);
  ticker = data ? setInterval(tick, 1000) : 0;
  tick();
}

async function refresh() {
  if (!refreshing) {
    refreshing = api("GET", "/experiments")
      .then(set)
      .catch(() => {})
      .finally(() => {
        refreshing = null;
      });
  }
  return refreshing;
}

function tick() {
  renderPill();
  shrinkScale(Boolean(data?.shrink_enabled && !lock && hooks.isWatching?.()));
  if (!data) return;
  if (data.until && serverNow() >= untilMs()) {
    // The timer (or the cooldown) just ended.
    data = { ...data, until: null };
    refresh();
    return;
  }
  if (lock) {
    renderCountdown();
  } else if (data.state === "cooldown") {
    showLock(true);
  } else if (data.state === "needs_timer" && !overlayOpen()) {
    // Wait for Settings (or another sheet) to close before asking for a timer.
    showLock(false);
  }
}

// --- the time left, top left --------------------------------------------------------

function clock(ms) {
  const total = Math.max(0, Math.ceil(ms / 1000));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  const pad = (n) => String(n).padStart(2, "0");
  return h ? `${h}:${pad(m)}:${pad(s)}` : `${m}:${pad(s)}`;
}

function renderPill() {
  const pill = document.getElementById("timer-pill");
  if (!pill) return;
  const running = data?.state === "running" && data.until && !lock;
  pill.hidden = !running;
  if (!running) return;
  const left = untilMs() - serverNow();
  pill.textContent = clock(left);
  pill.classList.toggle("ending", left < 60_000);
  pill.setAttribute("aria-label", `Time left: ${clock(left)}`);
}

// --- the lock screen ------------------------------------------------------------------

function showLock(now) {
  if (!blocking()) return;
  if (lock) {
    renderLock();
    return;
  }
  if (overlayOpen()) {
    if (!now && data.state !== "cooldown") return;
    closeOverlay();
  }
  lock = el("div", { className: "timed-lock", role: "dialog", "aria-modal": "true", "aria-label": "Timed mode" });
  document.body.append(lock);
  hooks.onLocked?.();
  renderLock();
}

function hideLock() {
  if (!lock) return;
  lock.remove();
  lock = null;
}

function renderLock() {
  if (!lock || !data) return;
  if (data.state === "cooldown") renderCooldown();
  else renderPicker();
}

function renderCooldown() {
  const until = untilMs();
  lock.replaceChildren(
    el(
      "div",
      { className: "timed-box" },
      el("h2", {}, "Time's up"),
      el("p", { className: "muted" }, "Tastebud is resting. Go and cook something!"),
      el("div", { className: "timed-big", "data-countdown": "" }, clock(until - serverNow())),
      el("p", { className: "muted small" }, `Back at ${TIME_FORMAT.format(new Date(until - offset))}.`),
      el("button", { type: "button", className: "button small", onClick: () => hooks.logout?.() }, "Log out"),
    ),
  );
}

function renderCountdown() {
  const node = lock?.querySelector("[data-countdown]");
  if (node) node.textContent = clock(untilMs() - serverNow());
}

function renderPicker() {
  const max = data.timer_max_minutes;
  const last = Number(localStorage.getItem(LAST_TIMER_KEY)) || 15;
  const range = el("input", { type: "range", min: 1, max, step: 1, value: Math.min(last, max), "aria-label": "Minutes" });
  const value = el("div", { className: "timed-big" });
  const show = () => {
    value.textContent = `${range.value} min`;
  };
  range.addEventListener("input", show);
  show();
  const start = el("button", { type: "submit", className: "button primary" }, "Start");
  const error = el("p", { className: "error", role: "alert" });
  const form = el(
    "form",
    { className: "timed-box" },
    el("h2", {}, "How long for?"),
    el(
      "p",
      { className: "muted" },
      data.cooldown_minutes
        ? `Timed mode is on. When the time is up, Tastebud rests for ${plural(data.cooldown_minutes)}.`
        : "Timed mode is on. Set a timer to start browsing.",
    ),
    value,
    range,
    start,
    error,
    el(
      "div",
      { className: "row-links" },
      el("button", { type: "button", className: "button small", onClick: turnOff }, "Turn off timed mode"),
      el("button", { type: "button", className: "button small", onClick: () => hooks.logout?.() }, "Log out"),
    ),
  );
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    start.disabled = true;
    error.textContent = "";
    try {
      localStorage.setItem(LAST_TIMER_KEY, range.value);
      set(await api("POST", "/experiments/timer", { minutes: Number(range.value) }));
      hideLock();
      hooks.onUnlocked?.();
    } catch (err) {
      error.textContent = err instanceof ApiError ? err.message : "Could not start the timer.";
      start.disabled = false;
    }
  });
  lock.replaceChildren(form);
}

async function turnOff() {
  try {
    set(await api("PUT", "/experiments", { timed_enabled: false }));
    hideLock();
    toast("Timed mode is off.");
    hooks.onUnlocked?.();
  } catch (err) {
    toast(err instanceof ApiError ? err.message : "Could not turn it off.");
  }
}

function plural(minutes) {
  if (minutes % 60 === 0 && minutes >= 60) {
    const hours = minutes / 60;
    return `${hours} hour${hours === 1 ? "" : "s"}`;
  }
  return `${minutes} minute${minutes === 1 ? "" : "s"}`;
}

// --- Settings > Experimental features -------------------------------------------------

function toggle(label, hint, checked, onChange) {
  const input = el("input", { type: "checkbox", checked, role: "switch" });
  input.addEventListener("change", () => onChange(input.checked, input));
  return el(
    "label",
    { className: "toggle" },
    el("span", {}, el("span", { className: "toggle-label" }, label), el("span", { className: "muted small" }, hint)),
    input,
  );
}

function numberField(label, value, { min, max, step = 1 }, onSave) {
  const input = el("input", { type: "number", inputMode: step < 1 ? "decimal" : "numeric", min, max, step, value });
  input.addEventListener("change", () => {
    const next = Number(input.value);
    if (!Number.isFinite(next) || next < min || next > max) {
      toast(`Pick ${min} to ${max}.`);
      input.value = value;
      return;
    }
    onSave(next);
  });
  return el("label", {}, label, input);
}

/** The Settings section. videos: false hides the shrinking videos feature. */
export function experimentsSettings({ videos }) {
  const box = el("div", { className: "experiments" }, el("p", { className: "muted small" }, "Loading..."));

  async function save(changes, done) {
    try {
      set(await api("PUT", "/experiments", changes));
      if (done) toast(done);
    } catch (err) {
      toast(err instanceof ApiError ? err.message : "Could not save.");
    }
    render();
  }

  function render() {
    if (!data) {
      box.replaceChildren(el("p", { className: "muted small" }, "Experimental features aren't available right now."));
      return;
    }
    const limits = data.limits;
    const locked = data.locked;
    const timedFields = el(
      "div",
      { className: "form experiment-fields", hidden: !data.timed_enabled },
      numberField("Longest timer (minutes)", data.timer_max_minutes, { min: 1, max: limits.timer_max_minutes }, (v) =>
        save({ timer_max_minutes: v }, "Saved."),
      ),
      numberField("Cooldown after the timer (minutes)", data.cooldown_minutes, { min: 0, max: limits.cooldown_minutes }, (v) =>
        save({ cooldown_minutes: v }, "Saved."),
      ),
    );
    const timed = toggle(
      "Timed mode",
      "Set a timer before you browse. When it runs out, nothing loads until the cooldown is over.",
      data.timed_enabled,
      (on) => save({ timed_enabled: on }, on ? "Timed mode is on. Close Settings to set a timer." : "Timed mode is off."),
    );
    if (locked) {
      for (const input of [timed, timedFields].flatMap((n) => [...n.querySelectorAll("input")])) input.disabled = true;
    }
    const parts = [
      el("p", { className: "muted small" }, "Ways to browse a bit less. They're still being tried out, so they may change."),
      timed,
      locked
        ? el(
            "p",
            { className: "muted small" },
            data.state === "running"
              ? `Locked while your timer runs (until ${TIME_FORMAT.format(new Date(untilMs() - offset))}) and during the cooldown after it.`
              : `Locked until the cooldown ends at ${TIME_FORMAT.format(new Date(untilMs() - offset))}.`,
          )
        : null,
      timedFields,
    ];
    if (videos) {
      parts.push(
        toggle(
          "Shrinking videos",
          "Videos slowly get smaller as you watch, with black bars around them. After 5 minutes without videos they grow back.",
          data.shrink_enabled,
          (on) => save({ shrink_enabled: on }, on ? "Videos will slowly shrink as you watch." : "Shrinking videos is off."),
        ),
        el(
          "div",
          { className: "form experiment-fields", hidden: !data.shrink_enabled },
          numberField(
            "Shrink rate (% of the screen per minute of watching)",
            data.shrink_rate,
            { min: limits.shrink_rate_min, max: limits.shrink_rate_max, step: 0.1 },
            (v) => save({ shrink_rate: v }, "Saved."),
          ),
          numberField(
            "Time to grow back to full size (minutes)",
            data.shrink_restore_minutes,
            { min: 1, max: limits.shrink_restore_minutes },
            (v) => save({ shrink_restore_minutes: v }, "Saved."),
          ),
        ),
      );
    }
    box.replaceChildren(...parts.filter(Boolean));
  }

  refresh().then(render);
  return box;
}
