// Experimental: things that wear off the more you browse (CLAUDE.md section 19).
//
// Shrinking videos and fading colour work the same way: while you browse, an amount
// grows at the user's rate (percent a minute) up to a maximum. After IDLE_MS without
// browsing it goes back to nothing over the user's restore time. Progress is kept per
// user on this device.

export const IDLE_MS = 5 * 60_000;
const SAVE_EVERY_MS = 5000;

export class Wear {
  /** name: storage key part. max: the most it can wear (0 to 1). apply(amount): show it. */
  constructor(name, max, apply) {
    this.name = name;
    this.max = max;
    this.apply = apply;
    this.config = null; // { userId, rate, restoreMinutes }
    this.progress = { amount: 0, at: 0 };
    this.lastTick = 0;
    this.lastSave = 0;
  }

  get key() {
    return `tastebud.${this.name}.${this.config?.userId ?? "guest"}`;
  }

  load() {
    try {
      const saved = JSON.parse(localStorage.getItem(this.key) || "null");
      if (saved && Number.isFinite(saved.amount) && Number.isFinite(saved.at)) return saved;
    } catch {
      // start fresh
    }
    return { amount: 0, at: 0 };
  }

  save(now) {
    this.lastSave = now;
    localStorage.setItem(this.key, JSON.stringify(this.progress));
  }

  /** How worn it is now: back to nothing linearly once idle for IDLE_MS. */
  amountAt(now) {
    const idle = now - this.progress.at;
    if (idle <= IDLE_MS || !this.config) return this.progress.amount;
    const restoreMs = Math.max(1, this.config.restoreMinutes) * 60_000;
    return this.progress.amount * Math.max(0, 1 - (idle - IDLE_MS) / restoreMs);
  }

  /** On ({ userId, rate, restoreMinutes }) or off (null). */
  configure(next) {
    const sameUser = this.config && next && this.config.userId === next.userId;
    this.config = next;
    this.lastTick = 0;
    if (!next) {
      this.apply(0);
      return;
    }
    if (!sameUser) this.progress = this.load();
    this.apply(this.amountAt(Date.now()));
  }

  /** Called every second. active: the user is browsing right now. */
  tick(active) {
    if (!this.config) return;
    const now = Date.now();
    const dt = this.lastTick ? Math.min(now - this.lastTick, 5000) : 0;
    this.lastTick = now;
    if (active) {
      const step = ((this.config.rate / 100) * dt) / 60_000;
      this.progress = { amount: Math.min(this.max, this.amountAt(now) + step), at: now };
      if (now - this.lastSave >= SAVE_EVERY_MS) this.save(now);
    } else if (this.lastSave < this.progress.at) {
      this.save(now);
    }
    this.apply(this.amountAt(now));
  }
}
