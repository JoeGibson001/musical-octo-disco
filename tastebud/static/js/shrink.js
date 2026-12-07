// Experimental: shrinking videos (CLAUDE.md section 19).
//
// While a video plays, it slowly gets smaller (black bars appear around it) at the
// user's rate, in percent of full size per minute of watching, down to MIN_SCALE.
// After IDLE_MS without watching, it grows back to full size over the user's restore
// time. Progress is kept per user on this device.

const MIN_SCALE = 0.3;
const IDLE_MS = 5 * 60_000;
const SAVE_EVERY_MS = 5000;

let config = null; // { userId, rate, restoreMinutes }
let progress = { amount: 0, at: 0 }; // amount: 0 (full size) to 1 - MIN_SCALE; at: last watched
let lastTick = 0;
let lastSave = 0;

const storageKey = () => `tastebud.shrink.${config?.userId ?? "guest"}`;

function load() {
  try {
    const saved = JSON.parse(localStorage.getItem(storageKey()) || "null");
    if (saved && Number.isFinite(saved.amount) && Number.isFinite(saved.at)) return saved;
  } catch {
    // start fresh
  }
  return { amount: 0, at: 0 };
}

function save(now) {
  lastSave = now;
  localStorage.setItem(storageKey(), JSON.stringify(progress));
}

/** How much smaller videos are now: grows back linearly once idle for IDLE_MS. */
function amountAt(now) {
  const idle = now - progress.at;
  if (idle <= IDLE_MS || !config) return progress.amount;
  const restoreMs = Math.max(1, config.restoreMinutes) * 60_000;
  return progress.amount * Math.max(0, 1 - (idle - IDLE_MS) / restoreMs);
}

function apply(scale) {
  document.documentElement.style.setProperty("--video-scale", scale.toFixed(4));
}

/** Turn shrinking on ({ userId, rate, restoreMinutes }) or off (null). */
export function configureShrink(next) {
  const sameUser = config && next && config.userId === next.userId;
  config = next;
  lastTick = 0;
  if (!config) {
    apply(1);
    return;
  }
  if (!sameUser) progress = load();
  apply(1 - amountAt(Date.now()));
}

/** Called every second. watching: a video is playing on screen right now. */
export function shrinkScale(watching) {
  if (!config) return;
  const now = Date.now();
  const dt = lastTick ? Math.min(now - lastTick, 5000) : 0;
  lastTick = now;
  if (watching) {
    const current = amountAt(now);
    const step = ((config.rate / 100) * dt) / 60_000;
    progress = { amount: Math.min(1 - MIN_SCALE, current + step), at: now };
    if (now - lastSave >= SAVE_EVERY_MS) save(now);
  } else if (lastSave < progress.at) {
    save(now);
  }
  apply(1 - amountAt(now));
}
