// The creator page (#/creator/<id>): who they are, and every video of theirs the viewer
// can see, two thumbnails wide and newest first, loading more as you scroll. Tapping
// one plays their videos from there (the player gets the ones loaded, in this order).
// Signed in, Fetch more asks the importer for more of them and new ones join the grid
// as they arrive; requesters and admins can follow them, and with experimental
// features on they can be made the obsession.
//
// The server only answers for creators the viewer may see (else 404, the same as a
// creator that doesn't exist), and the grid comes from the viewer's own feed, so a page
// never shows a video, picture or name they couldn't otherwise reach.

import { api, ApiError } from "./api.js";
import { el, formatCount, formatDuration } from "./format.js";
import { toast } from "./sheets.js";

const PAGE = 30;
const FETCH_POLL_MS = 4000;
const FETCH_WATCH_MS = 20 * 60_000;
const KEEP_MS = 30 * 60_000; // back from playing their videos: the page as you left it

const running = (status) => status === "queued" || status === "running";

/** Newest first, like the server: published (or none, last), then id. */
function newer(a, b) {
  const pa = a.published_at || "";
  const pb = b.published_at || "";
  if (pa !== pb) {
    if (!pa) return false;
    if (!pb) return true;
    return pa > pb;
  }
  return a.id > b.id;
}

export class CreatorPage {
  /**
   * root: the page's <main>.
   * hooks.play(filter, { items, index, nextCursor, title }): play their videos from one.
   * hooks.canObsess(): bool. hooks.obsess(creator, name): pick how long.
   * hooks.title(text): the name in the top bar.
   */
  constructor(root, hooks) {
    this.root = root;
    this.hooks = hooks;
    this.token = 0;
    this.page = null;
    this.kept = null;
    this.observer = null;
  }

  async open(id) {
    const token = ++this.token;
    this.stopWatching();
    const kept = this.kept;
    this.kept = null;
    if (kept && kept.id === id && Date.now() - kept.at < KEEP_MS) {
      this.page = kept;
      this.render();
      this.root.scrollTop = kept.scrollTop;
      return;
    }
    this.page = null;
    this.root.replaceChildren(el("div", { className: "creator" }, el("div", { className: "spinner creator-spinner" })));
    this.root.scrollTop = 0;
    let creator;
    try {
      creator = await api("GET", `/creators/${id}`);
    } catch (err) {
      if (token !== this.token) return;
      const gone = err instanceof ApiError && err.status === 404;
      this.hooks.title("");
      this.root.replaceChildren(
        el(
          "div",
          { className: "creator creator-missing" },
          el("p", {}, gone ? "There's no creator here." : err instanceof ApiError ? err.message : "Could not load this creator."),
        ),
      );
      return;
    }
    if (token !== this.token) return;
    this.page = { id, creator, items: [], cursor: null, done: false, fetching: false, status: "", scrollTop: 0, at: 0 };
    this.render();
    this.loadMore();
  }

  /** Leaving the page. keep: coming back (from playing their videos) shows it as it was. */
  close(keep = false) {
    this.token += 1;
    this.stopWatching();
    if (keep && this.page) this.kept = { ...this.page, scrollTop: this.root.scrollTop, at: Date.now() };
    this.page = null;
  }

  stopWatching() {
    this.observer?.disconnect();
    this.observer = null;
  }

  get name() {
    const c = this.page.creator;
    return c.handle ? `@${c.handle}` : c.name;
  }

  render() {
    const { creator, items } = this.page;
    this.hooks.title(this.name);
    const avatar = el("img", {
      className: "creator-avatar",
      src: creator.avatar_url,
      alt: "",
      decoding: "async",
      onError: (e) => e.target.remove(),
    });
    this.countLine = el("p", { className: "creator-count" });
    this.statusLine = el("p", { className: "creator-status muted small", role: "status" }, this.page.status);
    this.grid = el("div", { className: "creator-grid" }, ...items.map((item) => this.tile(item)));
    this.sentinel = el("div", { className: "creator-sentinel", "aria-hidden": "true" });
    this.endLine = el("p", { className: "creator-end muted small" });
    const actions = el(
      "div",
      { className: "creator-actions" },
      creator.can_follow ? this.followButton() : null,
      creator.can_fetch ? this.fetchButton() : null,
      this.hooks.canObsess()
        ? el(
            "button",
            { type: "button", className: "button small", onClick: () => this.hooks.obsess(creator, this.name) },
            "Obsess",
          )
        : null,
    );
    this.root.replaceChildren(
      el(
        "div",
        { className: "creator" },
        el(
          "header",
          { className: "creator-head" },
          avatar,
          el(
            "div",
            { className: "creator-who" },
            el("h1", { className: "creator-name" }, creator.name),
            el(
              "p",
              { className: "creator-meta muted" },
              [creator.handle && creator.handle !== creator.name ? `@${creator.handle}` : null, creator.source.name]
                .filter(Boolean)
                .join(" · "),
            ),
            this.countLine,
          ),
        ),
        actions.childNodes.length ? actions : null,
        this.statusLine,
        this.grid,
        this.sentinel,
        this.endLine,
      ),
    );
    this.updateCount();
    this.updateEnd();
    this.watchSentinel();
  }

  updateCount() {
    const n = this.page.creator.video_count;
    this.countLine.textContent = n === 1 ? "1 video" : `${formatCount(n)} videos`;
  }

  updateEnd() {
    const { done, items } = this.page;
    this.endLine.textContent = done
      ? items.length
        ? ""
        : this.page.creator.can_fetch
          ? "No videos from them yet. Fetch more to look for some."
          : "No videos from them yet."
      : "";
  }

  setStatus(text) {
    if (!this.page) return;
    this.page.status = text;
    this.statusLine.textContent = text;
  }

  tile(item) {
    const index = () => this.page.items.indexOf(item);
    return el(
      "button",
      {
        type: "button",
        className: `creator-tile${item.verdict ? ` ${item.verdict}` : ""}`,
        dataset: { id: String(item.id) },
        "aria-label": item.title || "Video",
        onClick: () => this.play(index()),
      },
      item.thumb_url
        ? el("img", { src: item.thumb_url, alt: "", loading: "lazy", decoding: "async", onError: (e) => e.target.remove() })
        : null,
      item.metrics?.view_count !== null && item.metrics?.view_count !== undefined
        ? el("span", { className: "creator-tile-views" }, `▶ ${formatCount(item.metrics.view_count)}`)
        : null,
      item.duration_s ? el("span", { className: "creator-tile-length" }, formatDuration(item.duration_s)) : null,
    );
  }

  play(index) {
    const page = this.page;
    if (!page || index < 0) return;
    const filter = `creator:${page.id}`;
    const start = { items: [...page.items], index, nextCursor: page.done ? null : page.cursor, title: this.name };
    this.hooks.play(filter, start);
  }

  // --- loading -----------------------------------------------------------------------

  watchSentinel() {
    this.stopWatching();
    if (this.page.done) return;
    this.observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting)) this.loadMore();
      },
      { root: this.root, rootMargin: "600px 0px" },
    );
    this.observer.observe(this.sentinel);
  }

  async loadMore() {
    const page = this.page;
    if (!page || page.done || page.loading) return;
    const token = this.token;
    const params = new URLSearchParams({ filter: `creator:${page.id}`, sort: "newest", limit: String(PAGE) });
    if (page.cursor) params.set("cursor", page.cursor);
    page.loading = true;
    try {
      const data = await api("GET", `/feed?${params}`);
      if (token !== this.token) return;
      page.cursor = data.next_cursor;
      page.done = !data.next_cursor;
      // Videos fetched while it was open may shift the pages: leave out repeats.
      const have = new Set(page.items.map((i) => i.id));
      const fresh = data.items.filter((i) => !have.has(i.id));
      page.items.push(...fresh);
      this.grid.append(...fresh.map((item) => this.tile(item)));
    } catch (err) {
      if (token !== this.token) return;
      page.done = true;
      this.endLine.textContent = err instanceof ApiError ? err.message : "Could not load their videos.";
      this.stopWatching();
      return;
    } finally {
      page.loading = false;
    }
    this.updateEnd();
    if (page.done) this.stopWatching();
    else if (this.sentinel.getBoundingClientRect().top < this.root.clientHeight + 600) this.loadMore();
  }

  /** A video that arrived while the page is open goes where it belongs (newest first).
   * One older than everything loaded so far waits for the next page instead. */
  insert(item) {
    const page = this.page;
    if (page.items.some((i) => i.id === item.id)) return false;
    let at = page.items.findIndex((i) => newer(item, i));
    if (at < 0) {
      if (!page.done) return false;
      at = page.items.length;
    }
    page.items.splice(at, 0, item);
    this.grid.insertBefore(this.tile(item), this.grid.children[at] || null);
    return true;
  }

  // --- follow, fetch -------------------------------------------------------------------

  followButton() {
    const creator = this.page.creator;
    const button = el("button", { type: "button", className: "button small" });
    const sync = () => {
      button.textContent = creator.following ? "Following" : "Follow";
      button.classList.toggle("primary", !creator.following);
      button.setAttribute("aria-pressed", creator.following ? "true" : "false");
      button.title = creator.following
        ? "Tap to unfollow: stop fetching their new videos"
        : `Fetch their latest from ${creator.source.name} now and keep checking for new ones`;
    };
    sync();
    button.addEventListener("click", async () => {
      button.disabled = true;
      try {
        if (creator.following) {
          await api("DELETE", `/requests/follows/${creator.id}`);
          creator.following = false;
          toast(`Unfollowed ${this.name}.`);
        } else {
          const result = await api("PUT", `/requests/follows/${creator.id}`);
          creator.following = true;
          toast(result.note || `Following ${this.name}. Fetching their latest now.`);
          this.watchFetch(false);
        }
      } catch (err) {
        toast(err instanceof ApiError ? err.message : "Could not change who you follow.");
      } finally {
        button.disabled = false;
        sync();
      }
    });
    return button;
  }

  fetchButton() {
    this.fetchBtn = el(
      "button",
      { type: "button", className: "button small", onClick: () => this.watchFetch(true) },
      "Fetch more",
    );
    this.fetchBtn.disabled = Boolean(this.page.fetching);
    return this.fetchBtn;
  }

  /** start: ask for a fetch (else just follow one that's running, e.g. after Follow).
   * New videos join the grid as they're registered, until it's over or you leave. */
  async watchFetch(start) {
    const page = this.page;
    if (!page || page.fetching) return;
    const token = this.token;
    const here = () => token === this.token && this.page === page;
    page.fetching = true;
    if (this.fetchBtn) this.fetchBtn.disabled = true;
    const done = (text) => {
      if (!here()) return;
      page.fetching = false;
      if (this.fetchBtn) this.fetchBtn.disabled = false;
      this.setStatus(text);
    };
    let result;
    try {
      result = await api("POST", `/creators/${page.id}/fetch`);
    } catch (err) {
      done(err instanceof ApiError ? err.message : "Couldn't look for more just now.");
      return;
    }
    if (!here()) return;
    if (!running(result.status)) {
      if (result.exhausted) done(`That's all of ${this.name}'s videos.`);
      else if (result.status === "recent") done("Looked for more a moment ago. Try again in a few minutes.");
      else done(start ? "Couldn't look for more just now." : "");
      return;
    }
    this.setStatus("Looking for more videos...");
    let after = result.after;
    let added = 0;
    const started = Date.now();
    while (Date.now() - started < FETCH_WATCH_MS) {
      await new Promise((resolve) => setTimeout(resolve, FETCH_POLL_MS));
      if (!here()) return;
      try {
        result = await api("GET", `/creators/${page.id}/fetch?after=${after}`);
      } catch {
        continue;
      }
      if (!here()) return;
      after = result.after;
      let fresh = 0;
      for (const item of result.items) {
        if (this.insert(item)) fresh += 1;
      }
      if (result.items.length) {
        page.creator.video_count += result.items.length;
        this.updateCount();
      }
      added += fresh;
      if (fresh) {
        this.updateEnd();
        this.setStatus(added === 1 ? "1 new video so far..." : `${added} new videos so far...`);
      }
      if (!running(result.status)) break;
    }
    if (!here()) return;
    if (added) done(added === 1 ? "1 new video added." : `${added} new videos added.`);
    else if (result.exhausted) done(`That's all of ${this.name}'s videos.`);
    else if (result.status === "done") done(`No new videos from ${this.name} just now.`);
    else if (result.status === "failed") done("Couldn't look for more just now.");
    else done("");
  }
}
