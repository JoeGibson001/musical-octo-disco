// Experimental features (CLAUDE.md section 19), for accounts an admin turned them on for.
//
// Timed mode: set a timer before browsing. The time left shows at the top left. When it
// runs out, a cooldown starts and nothing loads until it ends (the server enforces this:
// content requests get 423). The settings are locked while a timer or cooldown runs.
//
// Shrinking videos and fading colour: see wear.js. Cook one: after every few likes, pick
// one to cook from a grid of them. Growing friction: after a while, each next item
// waits a little longer behind a dark veil. Daily allowance: the server stops the main
// feeds; the app shows why (allowanceMessage in app.js). Settings live on the server.

import { api, ApiError } from "./api.js";
import { el } from "./format.js";
import { IDLE_MS, Wear } from "./wear.js";
import { openMoodPicker } from "./library.js";
import { closeOverlay, openOverlay, overlayOpen, toast } from "./sheets.js";

const root = document.documentElement;
// Shrinks down to 1% of full size (the most it can wear is 0.99).
const shrink = new Wear("shrink", 0.99, (a) => root.style.setProperty("--video-scale", (1 - a).toFixed(4)));
const fade = new Wear("fade", 1, (a) => root.style.setProperty("--feed-grey", a.toFixed(4)));
const MAX_FRICTION_S = 10;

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

/** "until midnight" or "until 3:45 pm" (Sydney time) for an obsession's end. */
export function untilText(until) {
  const text = TIME_FORMAT.format(new Date(until)).trim();
  return /^(12|0):00\s*am$/i.test(text) ? "until midnight" : `until ${text}`;
}

const HOURS_CHOICES = [
  [1, "1 hour"],
  [2, "2 hours"],
  [3, "3 hours"],
  [4, "4 hours"],
  [6, "6 hours"],
  [0, "The rest of the day (until midnight)"],
];

/** "For an hour", "For 3 hours" or "Until midnight". */
function lengthText(hours) {
  return hours ? (hours === 1 ? "For an hour" : `For ${hours} hours`) : "Until midnight";
}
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
  // Obsession mode: anything else was refused, so back to the obsession feed.
  window.addEventListener("tastebud:obsession", (event) => {
    refresh();
    hooks.onObsessionBlocked?.(event.detail);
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
  // Ended early (an admin ended it): back to the normal feed.
  const ended = Boolean(data?.obsession && !next?.obsession);
  data = next;
  if (ended) hooks.onObsessionEnded?.();
  if (data) offset = Date.parse(data.now) - Date.now();
  const userId = hooks.userId?.();
  shrink.configure(
    data?.shrink_enabled ? { userId, rate: data.shrink_rate, restoreMinutes: data.shrink_restore_minutes } : null,
  );
  fade.configure(data?.fade_enabled ? { userId, rate: data.fade_rate, restoreMinutes: data.fade_restore_minutes } : null);
  if (!data?.cook_enabled) liked.video = liked.recipe = [];
  if (!data?.obsession_enabled || data?.obsession) obsessLiked = [];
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
  const free = !lock && !picker && !veil;
  shrink.tick(Boolean(free && hooks.isWatching?.()));
  fade.tick(Boolean(free && hooks.isBrowsing?.()));
  if (!data) return;
  if (data.obsession && serverNow() >= Date.parse(data.obsession.until)) {
    // Midnight: the obsession is over, so the normal feed comes back.
    data = { ...data, obsession: null };
    renderPill();
    refresh();
    hooks.onObsessionEnded?.();
    return;
  }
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

function renderObsessionPill() {
  const pill = document.getElementById("obsession-pill");
  if (!pill) return;
  const obsession = data?.obsession;
  pill.hidden = !obsession || Boolean(lock);
  const key = obsession ? `${obsession.creator_id} ${obsession.until}` : "";
  if (!obsession || pill.dataset.creator === key) return;
  pill.dataset.creator = key;
  pill.replaceChildren(
    el("img", { src: obsession.avatar_url, alt: "", decoding: "async" }),
    el("span", {}, `Only ${obsession.name} ${untilText(obsession.until)}`),
  );
  pill.setAttribute("aria-label", `Obsession mode: only ${obsession.name} ${untilText(obsession.until)}`);
}

function renderPill() {
  renderObsessionPill();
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
  restMessage = null;
}

// The "Time's up" screen: a heading and a line, one picked at random each time it opens
// (never the same as last time on this device).
const REST_MESSAGES = [
  ["Time's up", "Tastebud is resting. Go and cook something!"],
  ["That's a wrap", "The feed's having a lie-down. Your kitchen isn't."],
  ["Pens down", "Time to stop watching and start chopping."],
  ["Kitchen's open", "You've seen enough recipes for now. Go make one."],
  ["Screens off, stove on", "That last video won't cook itself."],
  ["Out of time", "The best recipe is the one you actually make."],
  ["Break time", "Stretch your legs. Maybe in the direction of the fridge."],
  ["Time's up", "Somewhere a pan is waiting for you."],
  ["Let it rest", "Like a good steak, Tastebud needs a rest too."],
  ["All done for now", "Go and see what's in the pantry."],
  ["Enough scrolling", "Your chopping board misses you."],
  ["Time for real food", "The videos will still be here. Dinner might not."],
  ["Step away from the feed", "Nobody ever regretted making a cuppa."],
  ["Time's up", "Pick one thing you saw and give it a go."],
  ["Resting", "Tastebud is simmering on low. Back soon."],
  ["Off you go", "Go get some fresh air. Or some fresh herbs."],
  ["That's your lot", "Have a glass of water. Chef's orders."],
  ["Last call", "The kitchen's calling, and it's not on mute."],
  ["Time to cook", "Watching someone else cook doesn't count as dinner."],
  ["Phew", "That was a lot of food. Time to digest it."],
  ["Proving", "Like good dough, you need some time to rise. Back soon."],
  ["Time's up", "Write down one recipe you want to try this week."],
  ["Taking five", "Tastebud's on a smoko. Back shortly."],
  ["Bon appetit", "Now go and make something worth watching."],
];
const LAST_REST_KEY = "tastebud.restMessage";
let restMessage = null;

function pickRestMessage() {
  const last = Number(localStorage.getItem(LAST_REST_KEY));
  let index = Math.floor(Math.random() * REST_MESSAGES.length);
  if (index === last) index = (index + 1 + Math.floor(Math.random() * (REST_MESSAGES.length - 1))) % REST_MESSAGES.length;
  try {
    localStorage.setItem(LAST_REST_KEY, String(index));
  } catch {
    // private mode: fine
  }
  return REST_MESSAGES[index];
}

function renderLock() {
  if (!lock || !data) return;
  if (data.state === "cooldown") renderCooldown();
  else renderPicker();
}

function renderCooldown() {
  const until = untilMs();
  // Picked once when the screen opens, so it doesn't change while it's showing.
  restMessage ||= pickRestMessage();
  const [title, line] = restMessage;
  lock.replaceChildren(
    el(
      "div",
      { className: "timed-box" },
      el("h2", {}, title),
      el("p", { className: "muted" }, line),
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
  restMessage = null; // the next "Time's up" gets a new one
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

// --- growing friction ------------------------------------------------------------------

let veil = null;
const frictionKey = () => `tastebud.friction.${hooks.userId?.() ?? "guest"}`;

/** Count one more item (a video or recipe coming on screen) and return how long, in
 * ms, it should wait. The count starts again after IDLE_MS without browsing. */
/** Fast scroll: how many seconds of each video to play (from a random place) before the next
 * one comes on, or 0 when it's off. */
export function fastSeconds() {
  return data?.fast_enabled ? data.fast_seconds : 0;
}

/** Fast scroll glides: the feed keeps moving and every video on screen plays. */
export function fastGlide() {
  return Boolean(data?.fast_enabled && data.fast_glide);
}

/** Whether the slowing-down veil is over the feed. */
export function veilShown() {
  return Boolean(veil);
}

export function frictionDelay() {
  if (!data?.friction_enabled) return 0;
  const now = Date.now();
  let saved = { count: 0, at: 0 };
  try {
    saved = JSON.parse(localStorage.getItem(frictionKey()) || "null") || saved;
  } catch {
    // start fresh
  }
  const count = now - saved.at > IDLE_MS ? 1 : saved.count + 1;
  localStorage.setItem(frictionKey(), JSON.stringify({ count, at: now }));
  const over = count - data.friction_after;
  return over > 0 ? Math.min(MAX_FRICTION_S, over * data.friction_step) * 1000 : 0;
}

/** A dark veil over the feed that fades away over ms, then done(). Blocks the feed. */
export function showVeil(ms, done) {
  veil?.remove();
  const node = el("div", { className: "friction-veil", "aria-hidden": "true" });
  node.style.transitionDuration = `${ms}ms`;
  document.body.append(node);
  veil = node;
  void node.getBoundingClientRect();
  node.classList.add("lifting");
  setTimeout(() => {
    node.remove();
    if (veil === node) veil = null;
    done?.();
  }, ms);
}

// --- cook one ---------------------------------------------------------------------------

const liked = { video: [], recipe: [] };
let picker = null;

/** A like, dislike or undo in a feed (kind: "video" or "recipe"). After every
 * cook_every likes, asks which one you'll cook. */
export function noteVerdict(kind, item, value) {
  if (kind === "video") noteObsessionVerdict(item, value);
  if (!data?.cook_enabled || !item) return;
  liked[kind] = liked[kind].filter((x) => x.id !== item.id);
  if (value !== "like") return;
  liked[kind].push(item);
  if (liked[kind].length >= data.cook_every && !lock) {
    const items = liked[kind];
    liked[kind] = [];
    // Let the card or video finish moving first.
    setTimeout(() => showCookPicker(kind, items), 350);
  }
}

function showCookPicker(kind, items) {
  if (picker || lock) return;
  closeOverlay();
  hooks.pause?.();
  const close = () => {
    picker?.remove();
    picker = null;
    hooks.resume?.();
  };
  const tiles = items.map((item) =>
    el(
      "button",
      {
        type: "button",
        className: "cook-tile",
        onClick: async (event) => {
          const tile = event.currentTarget;
          tile.disabled = true;
          try {
            const saved = await api("POST", "/experiments/cook", { kind, id: item.id });
            toast(`Added to ${saved.name}. Enjoy!`);
            close();
          } catch (err) {
            tile.disabled = false;
            toast(err instanceof ApiError ? err.message : "Could not save that.");
          }
        },
      },
      item.thumb_url
        ? el("img", { src: item.thumb_url, alt: "", loading: "lazy", decoding: "async" })
        : el("span", { className: "cook-tile-empty" }, "🍽"),
      el("span", { className: "cook-tile-title" }, item.title || "Untitled"),
    ),
  );
  picker = el(
    "div",
    { className: "cook-pick", role: "dialog", "aria-modal": "true", "aria-label": "Cook one" },
    el(
      "div",
      { className: "cook-box" },
      el("h2", {}, "Which one will you cook?"),
      el("p", { className: "muted small" }, `You liked these ${items.length}. Pick one for your To cook collection.`),
      el("div", { className: "cook-tiles" }, ...tiles),
      el("button", { type: "button", className: "button small", onClick: close }, "None of these"),
    ),
  );
  document.body.append(picker);
}

// --- obsession mode ----------------------------------------------------------------------

let obsessLiked = [];

/** The obsession the feed says is on (it may have started on another device). */
export function noteObsession(obsession) {
  if (!data || (data.obsession?.creator_id ?? null) === (obsession?.creator_id ?? null)) return;
  const ended = Boolean(data.obsession && !obsession);
  data = { ...data, obsession: obsession || null };
  renderPill();
  if (ended) hooks.onObsessionEnded?.(); // ended early, e.g. by an admin
}

function noteObsessionVerdict(item, value) {
  if (!data?.obsession_enabled || data.obsession || !item) return;
  obsessLiked = obsessLiked.filter((x) => x.id !== item.id);
  if (value !== "like" || !item.creator) return;
  obsessLiked.push(item);
  if (obsessLiked.length >= data.obsession_every && !lock) {
    const items = obsessLiked;
    obsessLiked = [];
    setTimeout(() => showObsessionPicker(items), 350);
  }
}

function timesText(times) {
  return times === 1 ? "Picked once before" : `Picked ${times} times before`;
}

function obsessionTile({ name, thumbUrl, avatarUrl, times, body }) {
  const tile = el(
    "button",
    { type: "button", className: "cook-tile obsession-tile" },
    thumbUrl
      ? el("img", { src: thumbUrl, alt: "", loading: "lazy", decoding: "async" })
      : el("span", { className: "cook-tile-empty" }, "\u{1F37D}"),
    el(
      "span",
      { className: "obsession-who" },
      avatarUrl ? el("img", { className: "avatar", src: avatarUrl, alt: "", decoding: "async" }) : null,
      el("span", {}, name),
    ),
  );
  if (times) setTimes(tile, times);
  tile.addEventListener("click", async () => {
    tile.disabled = true;
    try {
      set(await api("POST", "/experiments/obsession", body));
      picker?.remove();
      picker = null;
      toast(data.obsession ? `Only ${name} ${untilText(data.obsession.until)}.` : `Only ${name}.`);
      hooks.onObsessionStarted?.();
    } catch (err) {
      tile.disabled = false;
      toast(err instanceof ApiError ? err.message : "Could not start that.");
    }
  });
  return tile;
}

/** Whether an obsession can be started from a video's info sheet: experimental features
 * are on for this account (obsession mode's own setting needn't be) and none is running. */
export function canObsess() {
  return Boolean(data && !data.obsession);
}

/** From a video's info sheet: ask how long, then make this creator the obsession. */
export function openObsessionLength(creator, name) {
  if (!canObsess()) return;
  let overlay = null;
  const choice = ([hours, text]) => {
    const button = el(
      "button",
      { type: "button", className: "menu-item" },
      el("span", {}, hours ? text : "Until midnight"),
      hours === data.obsession_hours ? el("span", { className: "menu-hint" }, "Your usual") : null,
    );
    button.addEventListener("click", async () => {
      button.disabled = true;
      try {
        set(await api("POST", "/experiments/obsession", { creator_id: creator.id, hours }));
        overlay.close();
        toast(data.obsession ? `Only ${name} ${untilText(data.obsession.until)}.` : `Only ${name}.`);
        hooks.onObsessionStarted?.();
      } catch (err) {
        button.disabled = false;
        toast(err instanceof ApiError ? err.message : "Could not start that.");
      }
    });
    return button;
  };
  const body = el(
    "div",
    {},
    el("p", { className: "muted small" }, `Your feed will be only ${name}, and nothing else opens until it ends. How long?`),
    el("div", { className: "menu-list entity-actions" }, ...HOURS_CHOICES.map(choice)),
  );
  overlay = openOverlay({ title: `Obsess over ${name}`, body });
}

/** The badge on a tile: how many times they've been the obsession before. */
function setTimes(tile, times) {
  tile.querySelector(".obsession-times")?.remove();
  tile.prepend(el("span", { className: "obsession-times", title: timesText(times), "aria-label": timesText(times) }, `${times}x`));
}

function showObsessionPicker(items) {
  if (picker || lock || data?.obsession) return;
  // One tile per creator, with the most recent like's thumbnail.
  const byCreator = new Map();
  for (const item of [...items].reverse()) if (!byCreator.has(item.creator.id)) byCreator.set(item.creator.id, item);
  closeOverlay();
  hooks.pause?.();
  const close = () => {
    picker?.remove();
    picker = null;
    hooks.resume?.();
  };
  const liked = new Map();
  for (const item of byCreator.values()) {
    const creator = item.creator;
    liked.set(
      creator.id,
      obsessionTile({
        name: `@${creator.handle || creator.name}`,
        thumbUrl: item.thumb_url,
        avatarUrl: creator.avatar_url,
        body: { video_id: item.id },
      }),
    );
  }
  // Past obsessions come in once they load: after the likes, under their own heading.
  const pastHead = el("h3", { className: "obsession-past-head", hidden: true }, "Or revisit an old obsession");
  const pastTiles = el("div", { className: "cook-tiles", hidden: true });
  picker = el(
    "div",
    { className: "cook-pick", role: "dialog", "aria-modal": "true", "aria-label": "Obsession mode" },
    el(
      "div",
      { className: "cook-box" },
      el("h2", {}, "Who's your obsession?"),
      el("p", { className: "muted small" }, `Pick one. ${lengthText(data.obsession_hours)} your feed is only them, and nothing else opens.`),
      el("div", { className: "cook-scroll" }, el("div", { className: "cook-tiles" }, ...liked.values()), pastHead, pastTiles),
      el("button", { type: "button", className: "button small", onClick: close }, "None of these"),
    ),
  );
  document.body.append(picker);
  const shown = picker;
  api("GET", "/experiments/obsessions?limit=24")
    .then((past) => {
      if (picker !== shown) return;
      const others = [];
      for (const p of past) {
        if (liked.has(p.creator_id)) setTimes(liked.get(p.creator_id), p.times);
        else
          others.push(
            obsessionTile({
              name: p.name,
              thumbUrl: p.thumb_url,
              avatarUrl: p.avatar_url,
              times: p.times,
              body: { creator_id: p.creator_id },
            }),
          );
      }
      pastTiles.replaceChildren(...others);
      pastHead.hidden = pastTiles.hidden = !others.length;
    })
    .catch(() => {});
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

/** The Settings section. videos: false leaves out video-only features and wording. */
export function experimentsSettings({ videos, reopen = null, focus = null, onDeeperChange = null }) {
  const box = el("div", { className: "experiments" }, el("p", { className: "muted small" }, "Loading..."));
  const things = videos ? "videos and recipes" : "recipes";
  const item = videos ? "video or recipe" : "recipe";
  const at = (ms) => TIME_FORMAT.format(new Date(ms - offset));

  async function save(changes, done) {
    try {
      set(await api("PUT", "/experiments", changes));
      if (Object.keys(changes).some((k) => k.startsWith("deeper_"))) onDeeperChange?.();
      if (done) toast(done);
    } catch (err) {
      toast(err instanceof ApiError ? err.message : "Could not save.");
    }
    render();
  }

  // One feature: its switch, a note, and its number fields (shown while it's on).
  // fields: [[name, label, step]]
  function feature({ key, label, hint, on, off, fields, extra = [], note = null, locked = false }) {
    const enabled = data[`${key}_enabled`];
    const sw = toggle(label, hint, enabled, (value) => save({ [`${key}_enabled`]: value }, value ? on : off));
    const inputs = fields.map(([name, text, step = 1]) => {
      const [min, max] = data.limits[name];
      return numberField(text, data[name], { min, max, step }, (v) => save({ [name]: v }, "Saved."));
    });
    const group = el("div", { className: "form experiment-fields", hidden: !enabled }, ...inputs, ...extra);
    if (locked) for (const input of [sw, group].flatMap((n) => [...n.querySelectorAll("input")])) input.disabled = true;
    return [sw, note ? el("p", { className: "muted small experiment-note" }, note) : null, group];
  }

  // How long an obsession lasts: a few hours, or the rest of the day.
  function obsessionLength(locked) {
    const select = el(
      "select",
      { disabled: locked },
      ...HOURS_CHOICES.map(([hours, text]) =>
        el("option", { value: String(hours), selected: hours === data.obsession_hours }, text),
      ),
    );
    select.addEventListener("change", () => save({ obsession_hours: Number(select.value) }, "Saved."));
    return el("label", {}, "How long it lasts", select);
  }

  // Fast scroll: how long a clip from a random place in each video plays.
  function fastLength() {
    const select = el(
      "select",
      {},
      ...[1, 2].map((s) =>
        el("option", { value: String(s), selected: s === data.fast_seconds }, s === 1 ? "1 second" : "2 seconds"),
      ),
    );
    select.addEventListener("change", () => save({ fast_seconds: Number(select.value) }, "Saved."));
    return el("label", {}, "Clip length", select);
  }

  // Fast scroll: jump from clip to clip, or glide (the feed keeps moving).
  function fastStyle() {
    const select = el(
      "select",
      {},
      el("option", { value: "jump", selected: !data.fast_glide }, "Jump: one video at a time"),
      el("option", { value: "glide", selected: Boolean(data.fast_glide) }, "Glide: keeps moving, two at once"),
    );
    select.addEventListener("change", () => save({ fast_glide: select.value === "glide" }, "Saved."));
    return el("label", {}, "How it moves", select);
  }

  // Go deeper: a mood held back at first, then let in more and more until it's all
  // of the main feed after the set time. Turning it on asks for the mood.
  function pickDeeperMood(turnOn) {
    openMoodPicker({
      title: "Go deeper into...",
      intro: "Its creators and tags are kept out of your feed at first, then come in more and more the longer you scroll.",
      currentId: data.deeper_mood_id,
      videos,
      onClose: reopen, // back to Settings, at Go deeper
      onPick: (mood) =>
        save(
          { deeper_mood_id: mood.id, ...(turnOn ? { deeper_enabled: true } : {}) },
          turnOn ? `Go deeper into ${mood.name} is on.` : `Going deeper into ${mood.name}.`,
        ),
    });
  }

  function goDeeper() {
    const enabled = data.deeper_enabled;
    const sw = toggle(
      "Go deeper",
      "Pick a mood. At first it's kept out of your feed; the longer you scroll, the more of it comes in, faster and faster, until it's all you see. Its videos have a pink border, and pink instead of black bars around them. It starts again after 5 minutes away.",
      enabled,
      (value, input) => {
        if (value && !data.deeper_mood_id) {
          input.checked = false;
          pickDeeperMood(true);
          return;
        }
        save({ deeper_enabled: value }, value ? "Go deeper is on." : "Go deeper is off.");
      },
    );
    const [min, max] = data.limits.deeper_minutes;
    const minutes = numberField("Time until it's all this mood (minutes)", data.deeper_minutes, { min, max }, (v) =>
      save({ deeper_minutes: v }, "Saved."),
    );
    const mood = el(
      "div",
      { className: "form-row" },
      el("span", { className: "grow" }, data.deeper_mood_name ? `Mood: ${data.deeper_mood_name}` : "No mood chosen"),
      el("button", { type: "button", className: "button small", onClick: () => pickDeeperMood(false) }, "Change"),
    );
    const share = Math.round((data.deeper_share || 0) * 100);
    const note = enabled ? el("p", { className: "muted small experiment-note" }, `Right now it's ${share}% of your feed.`) : null;
    const group = el("div", { className: "form experiment-fields", hidden: !enabled }, mood, minutes);
    if (focus === "deeper") {
      focus = null;
      setTimeout(() => sw.scrollIntoView({ block: "center" }), 0);
    }
    return [sw, note, group];
  }

  function render() {
    if (!data) {
      box.replaceChildren(el("p", { className: "muted small" }, "Experimental features aren't available right now."));
      return;
    }
    const timedNote = !data.locked
      ? null
      : data.state === "running"
        ? `Locked while your timer runs (until ${at(untilMs())}) and during the cooldown after it.`
        : `Locked until the cooldown ends at ${at(untilMs())}.`;
    let allowanceNote = null;
    if (data.allowance_enabled && data.allowance_used !== null) {
      allowanceNote = data.allowance_locked
        ? `Used up for today, so it's locked until midnight.`
        : `${data.allowance_used} of ${data.allowance_daily} used today.`;
    }
    const obsessed = data.obsession;
    const obsessionNote = obsessed ? `Only ${obsessed.name} ${untilText(obsessed.until)}, so it's locked until then.` : null;
    const parts = [
      el("p", { className: "muted small" }, "Ways to browse a bit less. They're still being tried out, so they may change."),
      ...feature({
        key: "timed",
        label: "Timed mode",
        hint: "Set a timer before you browse. When it runs out, nothing loads until the cooldown is over.",
        on: "Timed mode is on. Close Settings to set a timer.",
        off: "Timed mode is off.",
        fields: [
          ["timer_max_minutes", "Longest timer (minutes)"],
          ["cooldown_minutes", "Cooldown after the timer (minutes)"],
        ],
        note: timedNote,
        locked: data.locked,
      }),
      ...feature({
        key: "allowance",
        label: "Daily allowance",
        hint: `At most this many new ${things} a day in the main feed. Your collections stay open, and it starts again at midnight.`,
        on: "Daily allowance is on.",
        off: "Daily allowance is off.",
        fields: [["allowance_daily", `New ${things} a day`]],
        note: allowanceNote,
        locked: data.allowance_locked,
      }),
      ...feature({
        key: "cook",
        label: "Cook one",
        hint: "After every few likes, pick the one you'll actually cook. It goes into a To cook collection.",
        on: "Cook one is on.",
        off: "Cook one is off.",
        fields: [["cook_every", "Ask after this many likes"]],
        locked: Boolean(obsessed),
      }),
      ...feature({
        key: "friction",
        label: "Slowing down",
        hint: `After a while, each next ${item} takes a little longer to appear. It starts again after 5 minutes away.`,
        on: "Slowing down is on.",
        off: "Slowing down is off.",
        fields: [
          ["friction_after", `Start after this many ${things}`],
          ["friction_step", "Extra wait each time (seconds)", 0.1],
        ],
      }),
      ...feature({
        key: "fade",
        label: "Fading colour",
        hint: "The feed slowly loses its colour as you browse. After 5 minutes away the colour comes back.",
        on: "The feed will slowly lose its colour as you browse.",
        off: "Fading colour is off.",
        fields: [
          ["fade_rate", "Fade rate (% of the colour per minute)", 0.1],
          ["fade_restore_minutes", "Time for the colour to come back (minutes)"],
        ],
      }),
    ];
    if (videos) {
      parts.push(
        ...feature({
          key: "obsession",
          label: "Obsession mode",
          hint: "After every few likes, pick one creator. For a while (an hour, or as long as you set) the feed is only them, more of them are fetched as you go, and nothing else opens.",
          on: "Obsession mode is on, so Cook one is off.",
          off: "Obsession mode is off.",
          fields: [["obsession_every", "Ask after this many likes"]],
          extra: [obsessionLength(Boolean(obsessed))],
          note: obsessionNote,
          locked: Boolean(obsessed),
        }),
        ...goDeeper(),
        ...feature({
          key: "fast",
          label: "Fast scroll",
          hint: "Each video plays just a second or two from a random place in it, then the next one comes on by itself. Glide keeps the feed moving instead, and each video plays as soon as it's on screen, so two play at once while one slides out and the next slides in. Tap a video to stay on it while the buttons show.",
          on: "Fast scroll is on.",
          off: "Fast scroll is off.",
          fields: [],
          extra: [fastLength(), fastStyle()],
        }),
        ...feature({
          key: "shrink",
          label: "Shrinking videos",
          hint: "Videos slowly get smaller as you watch, with black bars around them. After 5 minutes without videos they grow back.",
          on: "Videos will slowly shrink as you watch.",
          off: "Shrinking videos is off.",
          fields: [
            ["shrink_rate", "Shrink rate (% of the screen per minute of watching)", 0.1],
            ["shrink_restore_minutes", "Time to grow back to full size (minutes)"],
          ],
        }),
      );
    }
    box.replaceChildren(...parts.filter(Boolean));
  }

  refresh().then(render);
  return box;
}
