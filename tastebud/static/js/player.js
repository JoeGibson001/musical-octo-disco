// The full-screen vertical player.
//
// A scroll container with CSS scroll snapping holds one slide per video. An
// IntersectionObserver decides which slide is active; only the active video
// plays. The next two and previous one are preloaded, and videos far away have
// their source removed so the browser frees the memory.
//
// touch-action: pan-y on the feed leaves vertical drags to the browser (native,
// smooth scrolling) and hands horizontal drags to us as pointer events, which is
// where the like / nope swipe lives (Phase 4).

import { api, ApiError } from "./api.js";
import { el } from "./format.js";
import { icons } from "./icons.js";

const PRELOAD_AHEAD = 2;
const PRELOAD_BEHIND = 1;
const KEEP_LOADED = 3; // slides further than this from the active one are unloaded
const LOAD_MORE_WITHIN = 4; // fetch the next page when this close to the end
const CAPTION_MS = 4000;
const CONTROLS_MS = 3500;
const TAP_SLOP_PX = 10;
const TAP_MAX_MS = 400;

export class Player {
  /**
   * root: the scroll container (.feed)
   * options.prefs: { autoplay(): bool, soundOnTap(): bool }
   * options.controls: [{ icon, label, onClick(item, player) }] for the tap row
   * options.onPage(data): called with each feed page (title, filter...)
   * options.emptyMessage(): Node shown when the feed has nothing
   */
  constructor(root, options) {
    this.root = root;
    this.options = options;
    this.items = [];
    this.slides = [];
    this.active = -1;
    this.nextCursor = null;
    this.filter = null;
    this.loading = null;
    this.generation = 0;
    this.muted = true;
    this.unlocked = false; // becomes true on the first tap
    this.userPaused = false;
    this.listeners = new Set();

    this.observer = new IntersectionObserver((entries) => this.onIntersect(entries), {
      root,
      threshold: 0.6,
    });

    this.statusSlide = el("section", { className: "slide status-slide" });
    this.controls = this.buildControls();
    this.pauseBadge = el("div", { className: "pause-badge", "aria-hidden": "true" });
    this.pauseBadge.innerHTML = icons.play;
    document.body.append(this.controls, this.pauseBadge);

    this.bindTaps();
  }

  get current() {
    return this.items[this.active] || null;
  }

  get currentVideo() {
    return this.slides[this.active]?.querySelector("video") || null;
  }

  /** Subscribe to player events: "active" (item), "muted" (bool). */
  on(listener) {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }

  emit(type, detail) {
    for (const listener of this.listeners) listener(type, detail);
  }

  // --- loading -------------------------------------------------------------

  /** (Re)start the feed, optionally filtered ("creator:12", "tag:3", "source:1"). */
  async start(filter = null) {
    this.generation += 1;
    this.observer.disconnect();
    for (const slide of this.slides) this.unload(slide);
    this.root.replaceChildren();
    this.items = [];
    this.slides = [];
    this.active = -1;
    this.nextCursor = null;
    this.filter = filter;
    this.loading = null;
    this.hideControls();
    this.root.scrollTop = 0;
    this.setStatus("loading");
    await this.loadMore(true);
  }

  async loadMore(first = false) {
    if (this.loading) return this.loading;
    if (!first && !this.nextCursor) return null;
    const generation = this.generation;
    const params = new URLSearchParams();
    if (this.filter) params.set("filter", this.filter);
    if (this.nextCursor) params.set("cursor", this.nextCursor);
    const query = params.toString();
    this.loading = api("GET", `/feed${query ? `?${query}` : ""}`)
      .then((data) => {
        if (generation !== this.generation) return null;
        this.nextCursor = data.next_cursor;
        this.append(data.items);
        if (first) this.root.scrollTop = 0;
        this.options.onPage?.(data);
        this.setStatus(this.nextCursor ? "more" : this.items.length ? "end" : "empty");
        return data;
      })
      .catch((err) => {
        if (generation !== this.generation) return null;
        this.setStatus("error", err instanceof ApiError ? err.message : "Could not load videos.");
        return null;
      })
      .finally(() => {
        if (generation === this.generation) this.loading = null;
      });
    return this.loading;
  }

  append(items) {
    for (const item of items) {
      const index = this.items.length;
      this.items.push(item);
      const slide = this.buildSlide(item, index);
      this.slides.push(slide);
      this.root.insertBefore(slide, this.statusSlide.isConnected ? this.statusSlide : null);
      this.observer.observe(slide);
    }
    if (this.active >= 0) this.updateWindow();
  }

  setStatus(state, message = "") {
    const box = el("div", { className: "status-box" });
    if (state === "loading" || state === "more") {
      box.append(el("div", { className: "spinner", "aria-label": "Loading" }));
    } else if (state === "end") {
      box.append(el("p", {}, "You're all caught up."), el("p", { className: "muted" }, "New videos appear here as they're imported."));
    } else if (state === "empty") {
      box.append(this.options.emptyMessage());
    } else if (state === "error") {
      box.append(
        el("p", {}, message),
        el("button", { type: "button", className: "button", onClick: () => this.retry() }, "Try again"),
      );
    }
    this.statusSlide.replaceChildren(box);
    if (!this.statusSlide.isConnected) this.root.append(this.statusSlide);
    this.statusSlide.dataset.state = state;
  }

  retry() {
    if (this.items.length) {
      this.setStatus("more");
      this.loadMore();
    } else {
      this.start(this.filter);
    }
  }

  // --- slides ----------------------------------------------------------------

  buildSlide(item, index) {
    const video = el("video", {
      className: (item.height || 16) >= (item.width || 9) ? "portrait" : "landscape",
      playsInline: true,
      loop: true,
      muted: true,
      preload: "none",
      disablePictureInPicture: true,
    });
    video.setAttribute("playsinline", "");
    video.setAttribute("webkit-playsinline", "");
    video.addEventListener("error", () => {
      if (video.getAttribute("src")) slide.classList.add("failed");
    });
    video.addEventListener("playing", () => slide.classList.remove("failed", "waiting"));
    video.addEventListener("waiting", () => slide.classList.add("waiting"));

    const creator = item.creator ? `@${item.creator.handle || item.creator.name}` : "";
    const caption = el(
      "div",
      { className: "caption" },
      el("div", { className: "caption-title" }, item.title || "Untitled"),
      el("div", { className: "caption-meta" }, [creator, item.source.name].filter(Boolean).join(" · ")),
    );
    const failed = el("div", { className: "slide-message" }, "This video can't be played.");
    const slide = el(
      "section",
      { className: "slide", dataset: { index: String(index), id: String(item.id) } },
      video,
      el("div", { className: "slide-spinner spinner", "aria-hidden": "true" }),
      failed,
      caption,
    );
    return slide;
  }

  load(slide, preload) {
    const item = this.items[Number(slide.dataset.index)];
    const video = slide.querySelector("video");
    if (item.thumb_url && !video.poster) video.poster = item.thumb_url;
    video.preload = preload;
    if (!video.getAttribute("src")) {
      video.src = item.video_url;
      video.muted = this.muted;
    }
  }

  unload(slide) {
    const video = slide.querySelector("video");
    if (!video || !video.getAttribute("src")) return;
    video.pause();
    video.removeAttribute("src");
    video.removeAttribute("poster");
    video.load(); // releases the buffered data
  }

  updateWindow() {
    const i = this.active;
    this.slides.forEach((slide, j) => {
      const distance = j - i;
      if (distance === 0) this.load(slide, "auto");
      else if (distance > 0 && distance <= PRELOAD_AHEAD) this.load(slide, "auto");
      else if (distance < 0 && -distance <= PRELOAD_BEHIND) this.load(slide, "metadata");
      else if (Math.abs(distance) > KEEP_LOADED) this.unload(slide);
    });
  }

  onIntersect(entries) {
    for (const entry of entries) {
      if (entry.isIntersecting && entry.target.dataset.index !== undefined) {
        this.setActive(Number(entry.target.dataset.index));
      }
    }
  }

  setActive(index) {
    if (index === this.active || !this.slides[index]) return;
    const previous = this.slides[this.active];
    if (previous) {
      const old = previous.querySelector("video");
      old.pause();
      previous.classList.remove("active");
    }
    this.active = index;
    this.userPaused = false;
    this.pauseBadge.classList.remove("show");
    const slide = this.slides[index];
    slide.classList.add("active");
    this.updateWindow();
    const video = slide.querySelector("video");
    try {
      video.currentTime = 0;
    } catch {
      // not loaded yet
    }
    if (this.options.prefs.autoplay()) this.play();
    else this.showPaused();
    this.showCaption();
    this.hideControls();
    this.emit("active", this.current);
    if (this.items.length - index <= LOAD_MORE_WITHIN) this.loadMore();
  }

  // --- playback ----------------------------------------------------------------

  play() {
    const video = this.currentVideo;
    if (!video) return;
    video.muted = this.muted;
    this.userPaused = false;
    this.pauseBadge.classList.remove("show");
    const attempt = video.play();
    if (attempt) {
      attempt.catch((err) => {
        if (err.name === "NotAllowedError" && !video.muted) {
          // Sound needs a tap first on this browser: play muted instead.
          this.setMuted(true);
          video.play().catch(() => this.showPaused());
        } else if (err.name === "NotAllowedError") {
          this.showPaused();
        }
      });
    }
  }

  pause() {
    const video = this.currentVideo;
    if (!video) return;
    video.pause();
    this.userPaused = true;
    this.showPaused();
  }

  togglePlay() {
    const video = this.currentVideo;
    if (!video) return;
    if (video.paused) this.play();
    else this.pause();
  }

  showPaused() {
    this.pauseBadge.classList.add("show");
  }

  setMuted(muted) {
    this.muted = muted;
    const video = this.currentVideo;
    if (video) video.muted = muted;
    this.emit("muted", muted);
  }

  next() {
    const target = this.slides[this.active + 1] || (this.statusSlide.isConnected ? this.statusSlide : null);
    target?.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  previous() {
    this.slides[this.active - 1]?.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  // --- caption and tap controls -----------------------------------------------

  showCaption() {
    const slide = this.slides[this.active];
    if (!slide) return;
    slide.classList.remove("caption-hidden");
    clearTimeout(this.captionTimer);
    this.captionTimer = setTimeout(() => slide.classList.add("caption-hidden"), CAPTION_MS);
  }

  buildControls() {
    const row = el("div", { className: "controls", role: "toolbar", "aria-label": "Video controls" });
    for (const control of this.options.controls || []) {
      const button = el("button", {
        type: "button",
        className: `control control-${control.icon}`,
        "aria-label": control.label,
        title: control.label,
      });
      button.innerHTML = icons[control.icon];
      button.addEventListener("click", (event) => {
        event.stopPropagation();
        const item = this.current;
        if (item) control.onClick(item, this);
        this.showControls();
      });
      if (control.visible) button.dataset.conditional = "1";
      control.button = button;
      row.append(button);
    }
    return row;
  }

  showControls() {
    for (const control of this.options.controls || []) {
      if (control.visible) control.button.hidden = !control.visible();
    }
    this.controls.classList.add("show");
    clearTimeout(this.controlsTimer);
    this.controlsTimer = setTimeout(() => this.hideControls(), CONTROLS_MS);
  }

  hideControls() {
    this.controls.classList.remove("show");
    clearTimeout(this.controlsTimer);
  }

  controlsShown() {
    return this.controls.classList.contains("show");
  }

  bindTaps() {
    let down = null;
    this.root.addEventListener("pointerdown", (event) => {
      if (!event.isPrimary) return;
      down = { x: event.clientX, y: event.clientY, t: performance.now() };
    });
    this.root.addEventListener("pointercancel", () => {
      down = null;
    });
    this.root.addEventListener("pointerup", (event) => {
      if (!down || !event.isPrimary) return;
      const moved = Math.hypot(event.clientX - down.x, event.clientY - down.y);
      const quick = performance.now() - down.t < TAP_MAX_MS;
      down = null;
      if (moved > TAP_SLOP_PX || !quick) return;
      if (event.target.closest("button, a, input, select, textarea")) return;
      this.onTap();
    });
  }

  onTap() {
    if (!this.current) return;
    if (!this.unlocked) {
      this.unlocked = true;
      if (this.options.prefs.soundOnTap()) this.setMuted(false);
      if (this.currentVideo?.paused && !this.userPaused) this.play();
    } else if (this.controlsShown()) {
      this.togglePlay();
    } else if (this.currentVideo?.paused) {
      this.play();
    }
    this.showCaption();
    this.showControls();
  }
}
