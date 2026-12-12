// The full-screen vertical player.
//
// A scroll container with CSS scroll snapping holds one slide per video. The
// scroll position decides which slide is active (the one filling most of the
// screen), so it always matches what you see; only the active video
// plays. The next two and previous one are preloaded, and videos far away have
// their source removed so the browser frees the memory.
//
// touch-action: pan-y on the feed leaves vertical drags to the browser (native,
// smooth scrolling) and hands horizontal drags to us as pointer events, which is
// where the like / nope swipe lives (Phase 4).

import { api, ApiError } from "./api.js";
import { el, formatDuration } from "./format.js";
import { icons } from "./icons.js";

const PRELOAD_AHEAD = 2;
const PRELOAD_BEHIND = 1;
const KEEP_LOADED = 3; // slides further than this from the active one are unloaded
const LOAD_MORE_WITHIN = 4; // fetch the next page when this close to the end
const CAPTION_MS = 4000;
const CONTROLS_MS = 3500;
const TAP_SLOP_PX = 10;
const TAP_MAX_MS = 400;
const AXIS_LOCK_PX = 8; // decide swipe vs scroll after this much movement
const SWIPE_COMMIT = 0.28; // share of the width that commits a verdict
const SWIPE_VELOCITY = 0.6; // px per ms: a quick flick also commits
const FLY_OUT_MS = 260;
const KEEP_MAIN_MS = 60 * 60 * 1000; // the main feed kept aside comes back for an hour
const GLIDE_RESUME_MS = 1200; // glide starts moving again this long after a hold
// Press and hold this long (without moving): the left half of the screen plays at half
// speed, the right half at double speed, until you let go.
const HOLD_MS = 450;
const SLOW_RATE = 0.5;
const FAST_RATE = 2;

export class Player {
  /**
   * root: the scroll container (.feed)
   * options.prefs: { autoplay(): bool }
   * options.autoScroll(): bool, the next video comes on when one ends (else they loop)
   * options.fastSeconds(): number, fast scroll: play this long from a random place in each video
   * options.fastGlide(): bool, fast scroll glides: the feed keeps moving, one screen per
   *   clip length, and every video on screen plays (two at once while one slides in)
   * options.canMoveOn(): bool, false holds auto-scroll and fast scroll (a sheet is open)
   * options.controls: [{ icon, label, onClick(item, player) }] for the tap row
   * options.favourite: { visible(): bool, toggle(item): Promise<bool> } for the caption heart
   * options.onPage(data): called with each feed page (title, filter...)
   * options.emptyMessage(): Node shown when the feed has nothing
   */
  constructor(root, options) {
    this.root = root;
    this.options = options;
    this.items = [];
    this.slides = [];
    this.active = -1;
    this.atEnd = false;
    this.nextCursor = null;
    this.filter = null;
    this.kept = null; // the main feed, put aside while a filtered feed shows
    this.loading = null;
    this.generation = 0;
    this.muted = true;
    this.userPaused = false;
    this.listeners = new Set();
    this.resetProgress();

    this.lastScrollAt = 0;
    this.scrollFrame = 0;
    root.addEventListener(
      "scroll",
      () => {
        this.lastScrollAt = performance.now();
        if (this.scrollFrame) return;
        this.scrollFrame = requestAnimationFrame(() => {
          this.scrollFrame = 0;
          this.syncActive();
        });
      },
      { passive: true },
    );
    // Slides keep a fixed height (--slide-h) while you scroll. When the screen height
    // changes (rotating, or a phone browser's address bar showing or hiding part-way
    // through a swipe), resizing every slide at once would move everything above you
    // by that much times the number of slides, and the feed would lurch. Instead the
    // slides take the new height once scrolling has stopped, in the same moment as the
    // scroll position moves to keep the same slide in view.
    this.touching = false;
    this.resizeTimer = 0;
    root.addEventListener("touchstart", () => (this.touching = true), { passive: true });
    for (const type of ["touchend", "touchcancel"]) {
      root.addEventListener(type, () => (this.touching = false), { passive: true });
    }
    this.fitSlides();
    new ResizeObserver(() => this.settleAfterResize()).observe(root);

    this.statusSlide = el("section", { className: "slide status-slide" });
    this.controls = this.buildControls();
    this.pauseBadge = el("div", { className: "pause-badge", "aria-hidden": "true" });
    this.pauseBadge.innerHTML = icons.play;
    document.body.append(this.controls, this.pauseBadge);

    // Glide (fast scroll): a mouse wheel holds it for a moment, like a finger does.
    this.gliding = false;
    this.glideFrame = 0;
    this.glidePos = null;
    this.glideLast = null;
    this.glideHeldAt = 0;
    this.lastWheelAt = 0;
    this.pointerDown = false;
    root.addEventListener("wheel", () => (this.lastWheelAt = performance.now()), { passive: true });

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

  /** Stop and empty the feed (the recipe feed is showing instead). keep: put the main
   * feed aside to come back to; off when the account changes (nothing of theirs stays). */
  stop(keep = true) {
    if (keep) this.keepMain();
    else this.forgetMain();
    this.filter = null;
    this.generation += 1;
    for (const slide of this.slides) this.unload(slide);
    this.root.replaceChildren();
    this.items = [];
    this.slides = [];
    this.active = -1;
    this.atEnd = false;
    this.nextCursor = null;
    this.loading = null;
    this.hideControls();
    // The play badge lives outside the feed, so it would stay on the next screen.
    this.pauseBadge.classList.remove("show");
    this.userPaused = false;
  }

  /** (Re)start the feed, optionally filtered ("creator:12", "tag:3", "source:1"). */
  async start(filter = null) {
    if (filter) this.keepMain();
    this.generation += 1;
    for (const slide of this.slides) this.unload(slide);
    this.root.replaceChildren();
    this.items = [];
    this.slides = [];
    this.active = -1;
    this.atEnd = false;
    this.nextCursor = null;
    this.filter = filter;
    this.sort = null;
    this.loading = null;
    this.hideControls();
    this.pauseBadge.classList.remove("show");
    // Back from a creator, tag or other feed: the main feed as you left it.
    if (!filter && this.restoreMain()) return;
    // A fresh shuffle order each visit, kept while paging.
    this.seed = Math.floor(Math.random() * 1_000_000_000) + 1;
    this.root.scrollTop = 0;
    this.setStatus("loading");
    await this.loadMore(true);
  }

  /** Start a filtered feed with videos already loaded, on one of them (a creator's
   * page: tapping a video plays theirs from there, in the page's order). sort: the order
   * the next pages come in, nextCursor: where they start. */
  startWith(filter, { items, index = 0, nextCursor = null, sort = null }) {
    this.keepMain();
    this.generation += 1;
    for (const slide of this.slides) this.unload(slide);
    this.root.replaceChildren();
    this.items = [];
    this.slides = [];
    this.active = -1;
    this.atEnd = false;
    this.nextCursor = nextCursor;
    this.filter = filter;
    this.sort = sort;
    this.loading = null;
    this.hideControls();
    this.pauseBadge.classList.remove("show");
    this.seed = Math.floor(Math.random() * 1_000_000_000) + 1;
    for (const item of items) {
      const at = this.items.length;
      this.items.push(item);
      this.slides.push(this.buildSlide(item, at));
    }
    this.root.replaceChildren(...this.slides);
    this.setStatus(this.nextCursor ? "more" : this.items.length ? "end" : "empty");
    const start = Math.max(0, Math.min(index, this.slides.length - 1));
    if (!this.slides[start]) return;
    this.setActive(start);
    this.holdPosition(this.slides[start]);
  }

  /** Leaving the main feed (for a filtered feed or the recipes): put its videos aside,
   * so coming back shows the same ones, on the one you left, rather than a new feed
   * without the videos already played. Nothing is kept while it's in a filtered feed. */
  keepMain() {
    if (this.filter || !this.items.length || this.active < 0) return;
    if (!["more", "end"].includes(this.statusSlide.dataset.state)) return;
    for (const slide of this.slides) this.unload(slide);
    this.kept = {
      items: this.items,
      slides: this.slides,
      active: this.active,
      nextCursor: this.nextCursor,
      seed: this.seed,
      at: Date.now(),
    };
  }

  /** Drop the main feed kept aside, so the next visit loads a new one (a setting or
   * mode that changes the main feed, a different account). */
  forgetMain() {
    this.kept = null;
  }

  restoreMain() {
    const kept = this.kept;
    this.kept = null;
    if (!kept || Date.now() - kept.at > KEEP_MAIN_MS) return false;
    this.items = kept.items;
    this.slides = kept.slides;
    this.nextCursor = kept.nextCursor;
    this.seed = kept.seed;
    this.root.replaceChildren(...this.slides);
    this.setStatus(this.nextCursor ? "more" : "end");
    this.setActive(kept.active);
    this.holdPosition(this.slides[kept.active]);
    return true;
  }

  /** Put a slide in view after the feed's slides were swapped, and keep it there for a
   * few frames. With scroll snapping on, phone browsers re-snap after the swap (often
   * to the first slide) before a new scroll position takes, so snapping is off until
   * it has settled. Stops as soon as a finger or the wheel moves the feed. */
  holdPosition(target) {
    const generation = this.generation;
    const since = performance.now();
    const moved = () =>
      generation !== this.generation || this.touching || this.pointerDown || this.lastWheelAt > since;
    const place = () => {
      if (!moved() && target.isConnected && Math.abs(this.root.scrollTop - target.offsetTop) >= 1) {
        this.root.scrollTop = target.offsetTop;
      }
    };
    this.root.classList.add("no-snap");
    place();
    let frames = 4;
    const step = () => {
      place();
      if (--frames > 0 && !moved()) {
        requestAnimationFrame(step);
        return;
      }
      this.root.classList.remove("no-snap");
      // And once more after the browser has snapped again (or if frames don't run).
      setTimeout(() => {
        place();
        if (!moved() && target.isConnected) this.syncActive();
      }, 250);
    };
    requestAnimationFrame(step);
  }

  async loadMore(first = false) {
    if (this.loading) return this.loading;
    if (!first && !this.nextCursor) return null;
    const generation = this.generation;
    const params = new URLSearchParams();
    if (this.filter) {
      params.set("filter", this.filter);
      params.set("seed", this.seed);
      if (this.sort) params.set("sort", this.sort);
      // "more": an only-new collection, mood or search, paged by exclusion like the main
      // feed. A guest's search also leaves out what they've watched on this device.
      const extra = this.filter.startsWith("search:") ? this.options.extraExclude?.() || [] : [];
      if (this.nextCursor === "more" || (first && extra.length)) {
        const exclude = [...this.items.map((i) => i.id), ...extra];
        params.set("exclude", exclude.slice(-450).join(","));
      } else if (this.nextCursor) params.set("cursor", this.nextCursor);
    } else {
      // Main feed pages by exclusion: the ids we already have (plus, for
      // guests, what they've watched recently on this device).
      const exclude = [...this.items.map((i) => i.id), ...(this.options.extraExclude?.() || [])];
      if (exclude.length) params.set("exclude", exclude.slice(-450).join(","));
    }
    const query = params.toString();
    this.loading = api("GET", `/feed${query ? `?${query}` : ""}`)
      .then((data) => {
        if (generation !== this.generation) return null;
        this.nextCursor = data.next_cursor;
        // A filtered feed can shift while it's open (a creator's new videos came in and
        // were added already): leave out any it already has.
        const have = this.filter ? new Set(this.items.map((i) => i.id)) : null;
        this.append(have ? data.items.filter((i) => !have.has(i.id)) : data.items);
        if (first) this.root.scrollTop = 0;
        this.options.onPage?.(data);
        this.setStatus(this.nextCursor ? "more" : this.items.length ? "end" : "empty");
        // Obsession mode with nothing to show yet: more of the creator is on its way.
        if (data.obsession && !data.items.length) {
          setTimeout(() => {
            if (generation === this.generation) this.loadMore();
          }, 5000);
        }
        return data;
      })
      .catch((err) => {
        if (generation !== this.generation) return null;
        // Experimental daily allowance: used up, so the feed ends here for today.
        if (err instanceof ApiError && err.code === "allowance") {
          this.nextCursor = null;
          this.setStatus("allowance", err);
          return null;
        }
        this.setStatus("error", err instanceof ApiError ? err.message : "Could not load videos.");
        return null;
      })
      .finally(() => {
        if (generation === this.generation) this.loading = null;
      });
    return this.loading;
  }

  append(items) {
    // On the status slide ("You're all caught up", or the spinner): the first new video
    // takes its place on screen. Browsers keep a snapped feed on the slide it was
    // snapped to, which would leave the message in view with the new video above it.
    const height = this.slideHeight();
    const onStatus =
      this.active >= 0 &&
      height > 0 &&
      this.statusSlide.isConnected &&
      Math.round(this.root.scrollTop / height) >= this.slides.length;
    const first = this.slides.length;
    for (const item of items) {
      const index = this.items.length;
      this.items.push(item);
      const slide = this.buildSlide(item, index);
      this.slides.push(slide);
      this.root.insertBefore(slide, this.statusSlide.isConnected ? this.statusSlide : null);
    }
    if (onStatus && this.slides[first]) {
      this.holdPosition(this.slides[first]);
      this.setActive(first);
    } else if (this.active >= 0) this.updateWindow();
    else this.syncActive();
  }

  /** Videos that came in while this feed is open (a creator's fetch): added after the
   * ones loaded so far. Returns how many were new to it. */
  addNew(items, filter) {
    if (filter !== this.filter) return 0;
    const have = new Set(this.items.map((i) => i.id));
    const fresh = items.filter((i) => !have.has(i.id));
    if (!fresh.length) return 0;
    this.append(fresh);
    if (["empty", "end"].includes(this.statusSlide.dataset.state)) this.setStatus(this.nextCursor ? "more" : "end");
    return fresh.length;
  }

  setStatus(state, message = "") {
    const box = el("div", { className: "status-box" });
    if (state === "loading" || state === "more") {
      box.append(el("div", { className: "spinner", "aria-label": "Loading" }));
    } else if (state === "end") {
      box.append(el("p", {}, "You're all caught up."), el("p", { className: "muted" }, "New videos appear here as they're imported."));
    } else if (state === "empty") {
      box.append(this.options.emptyMessage());
    } else if (state === "allowance") {
      box.append(this.options.allowanceMessage(message));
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
    const scrub = this.buildScrub(video);
    video.addEventListener("timeupdate", () => {
      this.trackProgress(index, video);
      this.syncScrub(scrub, video);
      // Fast scroll: the clip has played. Gliding, it plays on while it's
      // on screen; held by a tap or a sheet, the clip plays again.
      if (this.clipSeconds() && index === this.active) {
        const start = this.clipStart(video, item);
        if (video.currentTime >= start + this.clipSpan()) {
          if (!this.glideOn()) this.moveOn(index);
          else if (!this.gliding) video.currentTime = start;
        }
      }
    });
    // Auto-scroll (or a video shorter than the fast scroll clip): it has played to the end.
    video.addEventListener("ended", () => this.moveOn(index));
    // Fast scroll: start where the clip starts, also for the videos loading ahead.
    video.addEventListener("loadedmetadata", () => {
      if (!this.clipSeconds() || (index === this.active && this.progress.seconds > 0.5)) return;
      // Loading again ahead of coming round again: buffer its new clip.
      if (index !== this.active) this.forgetClip(slide);
      const start = this.clipStart(video, item);
      if (Math.abs(video.currentTime - start) > 0.5) video.currentTime = start;
    });

    // Just who made it: profile picture and username (the title is in the info sheet).
    const creator = item.creator ? `@${item.creator.handle || item.creator.name}` : item.source.name;
    const avatar = item.creator?.avatar_url;
    // Tapping who made it opens the info sheet.
    const who = el(
      "button",
      {
        type: "button",
        className: "caption-who",
        "aria-label": `About this video by ${creator}`,
        onClick: (event) => {
          event.stopPropagation();
          this.options.onCaption?.(item);
        },
      },
      avatar
        ? el("img", {
            className: "caption-avatar",
            src: avatar,
            alt: "",
            decoding: "async",
            onError: (e) => e.target.remove(),
          })
        : null,
      el("span", { className: "caption-text" }, el("span", { className: "caption-user" }, creator)),
    );
    const caption = el("div", { className: "caption" }, who, this.heartButton(item));
    const failed = el("div", { className: "slide-message" }, "This video can't be played.");
    const slide = el(
      "section",
      { className: item.deeper ? "slide deeper" : "slide", dataset: { index: String(index), id: String(item.id) } },
      video,
      el("div", { className: "slide-spinner spinner", "aria-hidden": "true" }),
      failed,
      caption,
      scrub,
      el("div", { className: "stamp stamp-like", "aria-hidden": "true" }, "LIKE"),
      el("div", { className: "stamp stamp-nope", "aria-hidden": "true" }, "NOPE"),
    );
    return slide;
  }

  // --- scrub bar ----------------------------------------------------------------
  //
  // A thin line along the bottom of each video showing how far through it is. Drag
  // along it (it has a taller touch area than it looks) to move to another part; the
  // time shows while you do. Hidden with fast scroll, whose clips are a second or two.

  buildScrub(video) {
    const fill = el("div", { className: "scrub-fill" });
    const time = el("div", { className: "scrub-time", "aria-hidden": "true" });
    const scrub = el(
      "div",
      {
        className: "scrub",
        role: "slider",
        "aria-label": "Position in the video",
        "aria-valuemin": "0",
        "aria-valuemax": "100",
        "aria-valuenow": "0",
      },
      el("div", { className: "scrub-track" }, fill),
      time,
    );
    let drag = null;
    const seek = (event, done) => {
      const duration = video.duration;
      if (!Number.isFinite(duration) || duration <= 0) return;
      const box = scrub.getBoundingClientRect();
      const share = Math.min(1, Math.max(0, (event.clientX - box.left) / (box.width || 1)));
      const at = Math.min(share * duration, Math.max(duration - 0.05, 0));
      if (!done && typeof video.fastSeek === "function") video.fastSeek(at);
      else video.currentTime = at;
      fill.style.transform = `scaleX(${share})`;
      time.textContent = `${formatDuration(at)} / ${formatDuration(duration)}`;
    };
    scrub.addEventListener("pointerdown", (event) => {
      if (!event.isPrimary || drag !== null) return;
      if (event.pointerType === "mouse" && event.button !== 0) return;
      // Not a tap or swipe on the video, and not a scroll.
      event.stopPropagation();
      event.preventDefault();
      drag = event.pointerId;
      try {
        scrub.setPointerCapture(event.pointerId);
      } catch {
        // Not a live pointer (some browsers): dragging still works while over the bar.
      }
      scrub.classList.add("dragging");
      this.pointerDown = true; // holds auto-scroll, fast scroll and glide
      this.hideControls();
      seek(event, false);
    });
    scrub.addEventListener("pointermove", (event) => {
      if (event.pointerId === drag) seek(event, false);
    });
    const end = (event, cancelled) => {
      if (event.pointerId !== drag) return;
      drag = null;
      this.pointerDown = false;
      scrub.classList.remove("dragging");
      if (!cancelled) seek(event, true);
      if (video === this.currentVideo && video.paused && !this.userPaused) this.play();
    };
    scrub.addEventListener("pointerup", (event) => end(event, false));
    scrub.addEventListener("pointercancel", (event) => end(event, true));
    return scrub;
  }

  syncScrub(scrub, video) {
    scrub.hidden = Boolean(this.clipSeconds());
    if (scrub.hidden || scrub.classList.contains("dragging")) return;
    const duration = video.duration;
    const share = Number.isFinite(duration) && duration > 0 ? video.currentTime / duration : 0;
    scrub.firstChild.firstChild.style.transform = `scaleX(${Math.min(1, share)})`;
    scrub.setAttribute("aria-valuenow", String(Math.round(share * 100)));
  }

  /** The heart beside the caption: adds the video to Favourites (or takes it out). */
  heartButton(item) {
    const fav = this.options.favourite;
    if (!fav || !fav.visible()) return null;
    const button = el("button", { type: "button", className: "caption-heart" });
    button.innerHTML = icons.heart;
    const sync = () => {
      button.classList.toggle("on", Boolean(item.favourite));
      button.setAttribute("aria-pressed", item.favourite ? "true" : "false");
      const label = item.favourite ? "Remove from Favourites" : "Add to Favourites";
      button.setAttribute("aria-label", label);
      button.title = label;
    };
    sync();
    button.addEventListener("click", async (event) => {
      event.stopPropagation();
      if (button.disabled) return;
      button.disabled = true;
      this.showCaption();
      try {
        item.favourite = await fav.toggle(item);
      } finally {
        button.disabled = false;
        sync();
      }
    });
    item.syncHeart = sync;
    return button;
  }

  // --- watch time ------------------------------------------------------------

  /** Adds up real play time for the active video (loops and seeks included). */
  trackProgress(index, video) {
    if (index !== this.active) return;
    const now = video.currentTime;
    const p = this.progress;
    if (p.last !== null) {
      const delta = now - p.last;
      if (delta > 0 && delta < 1.5) p.seconds += delta;
      else if (delta < 0 && p.last > (video.duration || 0) - 1.5) p.completed = true;
    }
    p.last = now;
    if (!p.reported && p.seconds >= this.options.watchedSeconds) {
      p.reported = true;
      this.emit("watched", { item: this.items[index], seconds: p.seconds });
    }
  }

  resetProgress() {
    this.progress = { seconds: 0, last: null, completed: false, reported: false };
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

  /** A slide's exact height. clientHeight is rounded to whole pixels, and on phones the
   * screen height often isn't, so dividing by it drifts further the longer the feed. */
  slideHeight() {
    return (this.slides[0] || this.root).getBoundingClientRect().height;
  }

  settleAfterResize() {
    clearTimeout(this.resizeTimer);
    this.resizeTimer = setTimeout(() => {
      // Still swiping or scrolling (or the browser is still snapping): wait until it stops.
      if (this.touching || performance.now() - this.lastScrollAt < 250) return this.settleAfterResize();
      this.fitSlides();
      this.syncActive();
    }, 120);
  }

  /** Make every slide exactly the feed's height, keeping the slide in view in view. */
  fitSlides() {
    const height = this.root.getBoundingClientRect().height;
    if (!height) return; // hidden (the recipe feed is showing): done when it's back
    const old = this.slideHeight();
    const index = old ? Math.round(this.root.scrollTop / old) : 0;
    this.root.style.setProperty("--slide-h", `${height}px`);
    const target = [...this.slides, this.statusSlide][index];
    if (target?.isConnected && Math.abs(this.root.scrollTop - target.offsetTop) >= 1) {
      this.root.scrollTop = target.offsetTop;
    }
  }

  /** Make the slide that fills most of the screen the active one. */
  syncActive() {
    const height = this.slideHeight();
    if (!height) return;
    const position = this.root.scrollTop / height;
    const index = Math.round(position);
    if (Math.abs(position - index) > 0.4) return; // between two slides
    if (index >= this.slides.length && this.slides.length && this.statusSlide.isConnected) {
      this.restAtEnd();
      return;
    }
    if (this.atEnd && index === this.active) {
      // Back from the end message onto the last video: it plays again.
      this.atEnd = false;
      this.slides[index]?.classList.add("active");
      if (this.options.prefs.autoplay()) this.play();
      else this.showPaused();
      this.showCaption();
      return;
    }
    if (this.slides[index]) this.setActive(index);
  }

  /** On the end message ("You're all caught up", or loading more): the last video
   * stops (it would otherwise play on, with sound, off screen) and counts as passed. */
  restAtEnd() {
    if (this.atEnd || this.active < 0) return;
    this.atEnd = true;
    const slide = this.slides[this.active];
    slide?.querySelector("video")?.pause();
    slide?.classList.remove("active");
    this.emit("left", { item: this.items[this.active], ...this.progress });
    this.resetProgress();
    this.hideControls();
  }

  setActive(index) {
    if (index === this.active || !this.slides[index]) return;
    // Coming off the end message: the last video was already paused and left.
    const previous = this.atEnd ? null : this.slides[this.active];
    this.slides[this.active]?.classList.remove("active");
    this.atEnd = false;
    const glide = this.glideOn();
    if (previous) {
      const old = previous.querySelector("video");
      // Gliding, it plays on (without sound) while it's still sliding out.
      if (glide) old.muted = true;
      else old.pause();
      previous.classList.remove("active");
      // Shown: if it comes round again, fast scroll plays a different part of it.
      previous.dataset.again = "1";
      this.emit("left", { item: this.items[this.active], ...this.progress });
    }
    this.resetProgress();
    this.active = index;
    this.userPaused = false;
    this.pauseBadge.classList.remove("show");
    const slide = this.slides[index];
    slide.classList.add("active");
    this.updateWindow();
    const video = slide.querySelector("video");
    try {
      video.loop = glide || !this.autoNext();
      // Gliding, a video that came on screen is already playing its clip: it carries on.
      if (!glide || video.paused) {
        this.forgetClip(slide);
        video.currentTime = this.clipSeconds() ? this.clipStart(video, this.items[index]) : 0;
      }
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
    if (!video || this.atEnd) return; // the end message is on screen
    video.muted = this.muted;
    this.userPaused = false;
    this.pauseBadge.classList.remove("show");
    this.startGlide();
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

  // --- moving on by itself (auto-scroll, fast scroll) --------------------------------

  /** Fast scroll's clip length in seconds, or 0 when it's off. */
  clipSeconds() {
    return this.options.fastSeconds?.() || 0;
  }

  /** Whether videos move on by themselves (otherwise they loop). */
  autoNext() {
    return Boolean(this.clipSeconds() || this.options.autoScroll?.());
  }

  /** How long fast scroll plays of each video: the clip, or gliding, the two clip lengths
   * it's on screen for (sliding in, then out). */
  clipSpan() {
    return this.clipSeconds() * (this.glideOn() ? 2 : 1);
  }

  /** Where fast scroll's clip starts: a random place in the video, picked once each time
   * it's shown (the videos loading ahead buffer from there), so a video that comes round
   * again shows a different part of it. */
  clipStart(video, item) {
    const duration = Number.isFinite(video.duration) && video.duration ? video.duration : item?.duration_s || 0;
    const span = this.clipSpan();
    if (duration <= span) return 0;
    if (!video.dataset.clipAt) video.dataset.clipAt = String(Math.random());
    return Number(video.dataset.clipAt) * (duration - span);
  }

  /** A video shown before: pick a new place for its clip. True if it did. */
  forgetClip(slide) {
    if (!slide.dataset.again) return false;
    delete slide.dataset.again;
    delete slide.querySelector("video").dataset.clipAt;
    return true;
  }

  /** The active video is done (its clip, or the whole video): on to the next one. While
   * something is in the way (the controls or a sheet are open, a finger is down, there's
   * no next video yet) it plays again instead. */
  moveOn(index) {
    if (index !== this.active || !this.autoNext() || this.glideOn()) return;
    const video = this.currentVideo;
    if (!video) return;
    const held =
      this.touching ||
      this.judging ||
      this.controlsShown() ||
      !this.slides[index + 1] ||
      this.options.canMoveOn?.() === false;
    if (held) {
      video.currentTime = this.clipSeconds() ? this.clipStart(video, this.current) : 0;
      if (!this.userPaused) video.play().catch(() => {});
      return;
    }
    if (!this.clipSeconds()) this.progress.completed = true;
    video.pause();
    this.next();
  }

  next() {
    this.holdGlide();
    this.scrollToSlide(this.slides[this.active + 1] || (this.statusSlide.isConnected ? this.statusSlide : null));
  }

  previous() {
    this.holdGlide();
    this.scrollToSlide(this.slides[this.active - 1]);
  }

  /** Smooth scroll, with a jump if the browser didn't animate (e.g. a background tab). */
  scrollToSlide(target) {
    if (!target) return;
    const startedAt = performance.now();
    target.scrollIntoView({ behavior: "smooth", block: "start" });
    setTimeout(() => {
      // Only when nothing scrolled at all (no animation, e.g. a background tab). If you
      // scrolled yourself in the meantime, it stays where you put it.
      if (this.lastScrollAt < startedAt && Math.abs(target.offsetTop - this.root.scrollTop) >= 2) {
        this.root.scrollTop = target.offsetTop;
      }
    }, 700);
  }

  // --- glide (fast scroll that keeps moving) ------------------------------------------
  //
  // The feed moves on steadily, one screen per clip length, with scroll snapping off.
  // Every video on screen plays: while one slides out and the next slides in, both do
  // (only the one filling most of the screen has sound). A finger, a tap (the buttons),
  // a sheet, a swipe or a pause holds it on the video filling most of the screen, and
  // it moves on again a moment after.

  glideOn() {
    return Boolean(this.clipSeconds() && this.options.fastGlide?.());
  }

  startGlide() {
    if (this.glideFrame || !this.glideOn()) return;
    this.glideHeldAt = performance.now(); // the first video shows for a moment first
    this.glideLast = null;
    this.glideFrame = requestAnimationFrame((t) => this.glideTick(t));
  }

  glideHeld(now) {
    return (
      this.touching ||
      this.pointerDown ||
      this.judging ||
      this.userPaused ||
      this.controlsShown() ||
      document.hidden ||
      now - this.lastWheelAt < GLIDE_RESUME_MS ||
      this.options.canMoveOn?.() === false ||
      !this.options.prefs.autoplay()
    );
  }

  /** Hold it for a moment (the next or previous video by key or after a verdict). */
  holdGlide() {
    this.glideHeldAt = performance.now();
    this.stopGliding(false);
  }

  stopGliding(snap) {
    if (!this.gliding) return;
    this.gliding = false;
    this.glidePos = null;
    this.root.classList.remove("gliding");
    if (!snap) return;
    // Settle on the video filling most of the screen. If that's the one sliding in, it
    // becomes the active one first, keeping the buttons up if a tap brought them.
    const height = this.slideHeight();
    const nearest = height ? Math.round(this.root.scrollTop / height) : this.active;
    if (nearest !== this.active && this.slides[nearest]) {
      const shown = this.controlsShown();
      this.setActive(nearest);
      if (shown) this.showControls();
    }
    this.scrollToSlide(this.slides[this.active]);
  }

  glideTick(now) {
    this.glideFrame = 0;
    if (!this.glideOn() || !this.slides.length) {
      this.stopGliding(false);
      this.playVisible();
      return;
    }
    const elapsed = this.glideLast === null ? 0 : Math.min(now - this.glideLast, 100);
    this.glideLast = now;
    if (this.glideHeld(now)) {
      this.glideHeldAt = now;
      this.stopGliding(!this.touching && !this.pointerDown);
    } else if (!this.gliding && now - this.glideHeldAt >= GLIDE_RESUME_MS && now - this.lastScrollAt > 300) {
      this.gliding = true;
      this.glidePos = this.root.scrollTop;
      this.root.classList.add("gliding");
    }
    if (this.gliding) {
      // Something else moved it (a resize): carry on from there.
      if (Math.abs(this.root.scrollTop - this.glidePos) > 2) this.glidePos = this.root.scrollTop;
      const end = this.slides[this.slides.length - 1].offsetTop; // waits there for more
      const step = (this.slideHeight() * elapsed) / (this.clipSeconds() * 1000);
      this.glidePos = Math.min(end, this.glidePos + step);
      this.root.scrollTop = this.glidePos;
    }
    this.playVisible();
    this.glideFrame = requestAnimationFrame((t) => this.glideTick(t));
  }

  /** Gliding, every video on screen plays, without sound apart from the active one; the
   * rest are paused. */
  playVisible() {
    const top = this.root.scrollTop;
    const height = this.slideHeight();
    this.slides.forEach((slide, j) => {
      if (j === this.active) return;
      const video = slide.querySelector("video");
      if (!video.getAttribute("src")) return;
      const onScreen = slide.offsetTop < top + height - 1 && slide.offsetTop + height > top + 1;
      if (this.gliding && onScreen) {
        video.muted = true;
        video.loop = true;
        if (video.paused) {
          // Sliding in again after it was shown: a different part of it this time.
          if (this.clipSeconds() && this.forgetClip(slide)) {
            try {
              video.currentTime = this.clipStart(video, this.items[j]);
            } catch {
              // not loaded yet
            }
          }
          video.play().catch(() => {});
        }
      } else if (!video.paused) {
        video.pause();
      }
    });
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
      if (control.active) control.button.classList.toggle("on", Boolean(control.active()));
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

  // --- gestures: tap, and the like / nope swipe ---------------------------------
  //
  // Vertical drags are left to the browser (touch-action: pan-y), which cancels
  // our pointer when it starts scrolling. The axis is decided in the first few
  // pixels, so a swipe never fights a scroll.

  bindTaps() {
    let g = null;
    const width = () => this.root.clientWidth || window.innerWidth;

    this.root.addEventListener("pointerdown", (event) => {
      if (!event.isPrimary || this.judging) return;
      if (event.pointerType === "mouse" && event.button !== 0) return;
      if (event.target.closest("button, a, input, select, textarea")) return;
      g = { id: event.pointerId, x: event.clientX, y: event.clientY, t: performance.now(), axis: null, dx: 0 };
      this.pointerDown = true;
      const held = g;
      held.holdTimer = setTimeout(() => {
        const video = this.currentVideo;
        if (g !== held || held.axis !== null || !video || video.paused) return;
        const box = this.root.getBoundingClientRect();
        const fast = held.x - box.left > box.width / 2;
        held.slowed = video;
        video.playbackRate = fast ? FAST_RATE : SLOW_RATE;
        const slide = this.slides[this.active];
        if (slide) {
          slide.dataset.rate = fast ? `${FAST_RATE}x` : `${SLOW_RATE}x`;
          slide.classList.add("slowed");
        }
        this.hideControls();
      }, HOLD_MS);
    });
    // A long press would open the browser's menu for the video (save, copy...).
    this.root.addEventListener("contextmenu", (event) => {
      if (!event.target.closest("a, input, textarea")) event.preventDefault();
    });

    this.root.addEventListener("pointermove", (event) => {
      if (!g || event.pointerId !== g.id) return;
      const dx = event.clientX - g.x;
      const dy = event.clientY - g.y;
      if (g.axis === null && Math.hypot(dx, dy) > AXIS_LOCK_PX) {
        const horizontal = Math.abs(dx) > Math.abs(dy) * 1.2;
        g.axis = horizontal && this.options.canSwipe?.() && this.current ? "x" : "y";
        if (!g.slowed) clearTimeout(g.holdTimer);
        if (g.axis === "x") {
          this.root.setPointerCapture(event.pointerId);
          this.slides[this.active]?.classList.add("swiping");
          this.hideControls();
        }
      }
      if (g.axis === "x") {
        g.dx = dx;
        this.dragSlide(dx, width());
      }
    });

    const finish = (event, cancelled) => {
      if (!g || event.pointerId !== g.id) return;
      const gesture = g;
      g = null;
      this.pointerDown = false;
      clearTimeout(gesture.holdTimer);
      if (gesture.slowed) {
        // Back to normal speed; letting go after a hold isn't a tap.
        gesture.slowed.playbackRate = 1;
        for (const slide of this.slides) slide.classList.remove("slowed");
        if (gesture.axis !== "x") return;
      }
      if (gesture.axis === "x") {
        const elapsed = Math.max(performance.now() - gesture.t, 1);
        const fast = Math.abs(gesture.dx) / elapsed > SWIPE_VELOCITY && Math.abs(gesture.dx) > 40;
        const far = Math.abs(gesture.dx) > width() * SWIPE_COMMIT;
        if (!cancelled && (far || fast)) this.judge(gesture.dx > 0 ? "like" : "dislike");
        else this.snapBack();
        return;
      }
      if (cancelled || gesture.axis === "y") return;
      const moved = Math.hypot(event.clientX - gesture.x, event.clientY - gesture.y);
      if (moved <= TAP_SLOP_PX && performance.now() - gesture.t < TAP_MAX_MS) this.onTap();
    };
    this.root.addEventListener("pointerup", (event) => finish(event, false));
    this.root.addEventListener("pointercancel", (event) => finish(event, true));
  }

  dragSlide(dx, width) {
    const slide = this.slides[this.active];
    if (!slide) return;
    const progress = Math.max(-1, Math.min(1, dx / (width * SWIPE_COMMIT)));
    slide.style.transform = `translateX(${dx}px) rotate(${(dx / width) * 12}deg)`;
    slide.querySelector(".stamp-like").style.opacity = String(Math.max(0, progress));
    slide.querySelector(".stamp-nope").style.opacity = String(Math.max(0, -progress));
  }

  snapBack() {
    const slide = this.slides[this.active];
    if (!slide) return;
    slide.classList.remove("swiping");
    slide.style.transform = "";
    for (const stamp of slide.querySelectorAll(".stamp")) stamp.style.opacity = "";
  }

  /**
   * Commit a verdict on the current video: it flies off to the side, the
   * verdict is sent (options.onVerdict), and the feed moves to the next video.
   */
  judge(value) {
    const slide = this.slides[this.active];
    const item = this.current;
    if (!slide || !item || this.judging) return;
    this.judging = true;
    const width = this.root.clientWidth || window.innerWidth;
    const direction = value === "like" ? 1 : -1;
    slide.classList.remove("swiping");
    slide.classList.add("judged");
    slide.querySelector(`.stamp-${value === "like" ? "like" : "nope"}`).style.opacity = "1";
    slide.style.transform = `translateX(${direction * width * 1.3}px) rotate(${direction * 18}deg)`;
    this.options.onVerdict?.(item, value, Number(slide.dataset.index));
    setTimeout(() => {
      this.judging = false;
      this.next();
      // Put it back once it's out of view, so scrolling back up shows it normally.
      setTimeout(() => {
        slide.classList.remove("judged");
        slide.style.transform = "";
        for (const stamp of slide.querySelectorAll(".stamp")) stamp.style.opacity = "";
      }, 700);
    }, FLY_OUT_MS);
  }

  /** Scroll to an item's slide (used by undo). False if it isn't in this feed. */
  goToItem(item) {
    const index = this.items.findIndex((i) => i === item || i.id === item.id);
    if (index < 0) return false;
    this.scrollToSlide(this.slides[index]);
    return true;
  }
  // Sound only changes with the mute button: a tap never turns it on.
  onTap() {
    if (!this.current) return;
    if (this.controlsShown()) {
      this.togglePlay();
    } else if (this.currentVideo?.paused) {
      this.play();
    }
    this.showCaption();
    this.showControls();
  }
}
