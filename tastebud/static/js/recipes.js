// The recipe card feed (CLAUDE.md section 17): a stack of cards. Drag the top card
// right to like, left to dislike; or use the buttons underneath. Tap a card for the
// full recipe sheet. Guests get a Next button instead (their seen list stays on
// this device).

import { api, ApiError } from "./api.js";
import { el, formatCount, formatDate, richText } from "./format.js";
import { icons } from "./icons.js";
import { openOverlay, toast } from "./sheets.js";

const SEEN_KEY = "tastebud.recipes.seen";
const COMMIT = 0.28; // share of the card width a drag must pass to count
const TILT = 12; // degrees at full width

const errorText = (err, fallback) => (err instanceof ApiError ? err.message : fallback);

const guestSeen = {
  list() {
    try {
      const list = JSON.parse(localStorage.getItem(SEEN_KEY) || "[]");
      return Array.isArray(list) ? list : [];
    } catch {
      return [];
    }
  },
  add(id) {
    const list = this.list().filter((x) => x !== id);
    list.push(id);
    localStorage.setItem(SEEN_KEY, JSON.stringify(list.slice(-3000)));
  },
};

/** 95 -> "1 h 35 min", 40 -> "40 min". */
export function formatMinutes(minutes) {
  if (!minutes && minutes !== 0) return "";
  const h = Math.floor(minutes / 60);
  const m = minutes % 60;
  if (!h) return `${m} min`;
  return m ? `${h} h ${m} min` : `${h} h`;
}

function stars(value) {
  return value ? `★ ${value.toFixed(1)}` : "";
}

export class RecipeDeck {
  /**
   * options:
   *   user(): the logged-in user or null
   *   onTitle(title): a filtered feed's label (for the filter chip)
   *   onCategory(title): the picked category's name, once the feed knows it
   *   onPage(data): every page of the feed (new_only and so on)
   *   onMatch(item, users): you liked a recipe that linked accounts like too
   *   openEntity(kind, entity, item): a creator or tag was tapped in the sheet
   *   openFeed(filter): open another recipe feed ("source:3")
   *   openSave(item): the "save to collection" sheet
   *   emptyMessage(filter): a Node for when there's nothing to show
   *   allowanceMessage(err): a Node for when today's allowance is used up (experimental)
   *   onJudged(item, value): a verdict was saved or undone (value null: none)
   *   onAdvance(): the next card came up
   */
  constructor(root, options) {
    this.root = root;
    this.options = options;
    this.items = [];
    this.index = 0;
    this.filter = null;
    this.category = null;
    this.nextCursor = null;
    this.loading = null;
    this.generation = 0;
    this.lastVerdict = null;
    this.busy = false;

    this.stack = el("div", { className: "deck", "aria-live": "polite" });
    this.buttons = el("div", { className: "deck-buttons" });
    this.root.replaceChildren(this.stack, this.buttons);
  }

  get user() {
    return this.options.user();
  }

  get current() {
    return this.items[this.index] || null;
  }

  // --- loading -------------------------------------------------------------

  /** filter: "tag:3" etc. (every recipe, judged too). category: a tag id that narrows
   * the main feed (unjudged recipes only). */
  async start(filter = null, category = null) {
    this.generation += 1;
    this.items = [];
    this.index = 0;
    this.filter = filter;
    this.category = filter ? null : category;
    this.seed = Math.floor(Math.random() * 1_000_000_000) + 1; // shuffle order for this visit
    this.nextCursor = null;
    this.loading = null;
    this.allowance = null;
    this.lastVerdict = null;
    this.stack.replaceChildren(el("div", { className: "deck-status" }, el("span", { className: "spinner" })));
    this.renderButtons();
    await this.loadMore(true);
    this.render();
  }

  async loadMore(first = false) {
    if (this.loading) return this.loading;
    if (!first && !this.nextCursor) return null;
    const generation = this.generation;
    const params = new URLSearchParams();
    if (this.filter) {
      params.set("filter", this.filter);
      params.set("seed", this.seed);
      // "more": an only-new collection, mood or search, paged by exclusion. A guest's
      // search also leaves out what they've seen on this device.
      const seen = this.filter.startsWith("search:") && !this.user ? guestSeen.list().slice(-300) : [];
      if ((!first && this.nextCursor === "more") || (first && seen.length)) {
        const have = first ? [] : this.items.map((r) => r.id);
        params.set("exclude", [...new Set([...have, ...seen])].slice(-450).join(","));
      } else if (!first && this.nextCursor) params.set("cursor", this.nextCursor);
    } else {
      const have = this.items.map((r) => r.id);
      const seen = this.user ? [] : guestSeen.list().slice(-300);
      const exclude = [...new Set([...have, ...seen])].slice(-500);
      if (exclude.length) params.set("exclude", exclude.join(","));
      if (this.category) params.set("category", this.category);
    }
    const query = params.toString();
    this.loading = api("GET", `/recipes/feed${query ? `?${query}` : ""}`)
      .then((data) => {
        if (generation !== this.generation) return null;
        const known = new Set(this.items.map((r) => r.id));
        this.items.push(...data.items.filter((r) => !known.has(r.id)));
        this.nextCursor = data.next_cursor;
        this.options.onPage?.(data);
        if (data.filter) this.options.onTitle?.(data.title || "Filtered");
        if (data.category) this.options.onCategory?.(data.title);
        return data;
      })
      .catch((err) => {
        if (generation !== this.generation) return null;
        // Experimental daily allowance: used up, so the feed ends after these cards.
        if (err?.code === "allowance") {
          this.allowance = err;
          this.nextCursor = null;
          if (!this.current) this.render();
          return null;
        }
        if (!this.items.length) {
          this.stack.replaceChildren(
            el(
              "div",
              { className: "deck-status" },
              el("p", {}, errorText(err, "Could not load recipes.")),
              el("button", { type: "button", className: "button", onClick: () => this.start(this.filter, this.category) }, "Try again"),
            ),
          );
        }
        return null;
      })
      .finally(() => {
        if (generation === this.generation) this.loading = null;
      });
    return this.loading;
  }

  // --- rendering -----------------------------------------------------------

  render() {
    const top = this.items[this.index];
    const under = this.items[this.index + 1];
    if (!top) {
      if (this.allowance) {
        this.stack.replaceChildren(el("div", { className: "deck-status" }, this.options.allowanceMessage(this.allowance)));
        this.renderButtons();
        return;
      }
      this.stack.replaceChildren(el("div", { className: "deck-status" }, this.options.emptyMessage(this.filter, this.category)));
      this.renderButtons();
      return;
    }
    const cards = [];
    if (under) cards.push(this.card(under, false));
    cards.push(this.card(top, true));
    this.stack.replaceChildren(...cards);
    this.renderButtons();
    // Fetch the next page before running out.
    if (this.items.length - this.index <= 3) this.loadMore().then(() => this.prefetch());
    this.prefetch();
  }

  prefetch() {
    for (const item of this.items.slice(this.index + 1, this.index + 4)) {
      if (item.thumb_url && !item._prefetched) {
        item._prefetched = true;
        const img = new Image();
        img.src = item.thumb_url;
      }
    }
  }

  card(item, isTop) {
    item.syncHeart = () => this.renderButtons();
    const photo = item.thumb_url
      ? el("img", { className: "card-photo", src: item.thumb_url, alt: "", draggable: false })
      : el("div", { className: "card-photo empty" }, "🍽");
    if (item.thumb_url) photo.addEventListener("error", () => photo.classList.add("broken"));
    const meta = [
      item.total_min ? `⏱ ${formatMinutes(item.total_min)}` : null,
      item.rating_value ? `${stars(item.rating_value)}${item.rating_count ? ` (${formatCount(item.rating_count)})` : ""}` : null,
    ].filter(Boolean);
    const ingredients = item.tags.filter((t) => t.kind === "ingredient").slice(0, 6);
    const heading = item.tags.filter((t) => t.kind === "course" || t.kind === "cuisine").slice(0, 3);
    const node = el(
      "article",
      { className: `card${isTop ? " top" : " under"}`, "aria-label": item.title },
      photo,
      el(
        "div",
        { className: "card-body" },
        heading.length ? el("div", { className: "card-kicker" }, heading.map((t) => t.name).join(" · ")) : null,
        el("h2", { className: "card-title" }, item.title || "Untitled"),
        meta.length ? el("div", { className: "card-meta" }, meta.join("   ")) : null,
        ingredients.length
          ? el("div", { className: "card-chips" }, ...ingredients.map((t) => el("span", { className: "card-chip" }, t.name)))
          : null,
        item.creator ? el("div", { className: "card-author muted small" }, `by ${item.creator.name} · ${item.source.name}`) : null,
      ),
      el("div", { className: "stamp stamp-like" }, "LIKE"),
      el("div", { className: "stamp stamp-nope" }, "NOPE"),
      item.verdict ? el("div", { className: `card-verdict ${item.verdict}` }, item.verdict === "like" ? "Liked" : "Disliked") : null,
    );
    if (isTop) this.bindDrag(node, item);
    return node;
  }

  renderButtons() {
    const item = this.current;
    const button = (icon, label, cls, onClick, disabled = false) => {
      const b = el("button", { type: "button", className: `deck-button ${cls}`, "aria-label": label, title: label, disabled });
      b.innerHTML = icons[icon];
      b.addEventListener("click", onClick);
      return b;
    };
    if (!this.user) {
      this.buttons.replaceChildren(
        button("info", "Recipe", "deck-info", () => item && this.openSheet(item), !item),
        button("next", "Next", "deck-next", () => this.skip(), !item),
      );
      return;
    }
    const heartLabel = item?.favourite ? "Remove from Favourites" : "Add to Favourites";
    const heart = button("heart", heartLabel, "deck-heart", () => item && this.toggleFavourite(item), !item);
    heart.classList.toggle("on", Boolean(item?.favourite));
    this.buttons.replaceChildren(
      button("nope", "Dislike", "deck-nope", () => this.judge("dislike"), !item),
      button("undo", "Undo last verdict", "deck-undo", () => this.undo(), !this.lastVerdict),
      button("info", "Recipe", "deck-info", () => item && this.openSheet(item), !item),
      heart,
      button("like", "Like", "deck-like", () => this.judge("like"), !item),
    );
  }

  // --- gestures ------------------------------------------------------------

  bindDrag(node, item) {
    let start = null;
    let dx = 0;
    let dy = 0;
    let moved = false;
    const stampLike = node.querySelector(".stamp-like");
    const stampNope = node.querySelector(".stamp-nope");

    node.addEventListener("pointerdown", (event) => {
      if (event.button !== 0 || this.busy) return;
      start = { x: event.clientX, y: event.clientY };
      dx = dy = 0;
      moved = false;
      node.setPointerCapture(event.pointerId);
      node.classList.add("dragging");
    });
    node.addEventListener("pointermove", (event) => {
      if (!start) return;
      dx = event.clientX - start.x;
      dy = event.clientY - start.y;
      if (Math.abs(dx) > 6 || Math.abs(dy) > 6) moved = true;
      if (!this.user) dx = 0; // guests can't judge: the card only wobbles up and down
      const width = node.offsetWidth || 1;
      node.style.transform = `translate(${dx}px, ${dy * 0.3}px) rotate(${(dx / width) * TILT}deg)`;
      const share = Math.min(Math.abs(dx) / (width * COMMIT), 1);
      stampLike.style.opacity = dx > 0 ? share : 0;
      stampNope.style.opacity = dx < 0 ? share : 0;
    });
    const end = () => {
      if (!start) return;
      start = null;
      node.classList.remove("dragging");
      const width = node.offsetWidth || 1;
      if (this.user && Math.abs(dx) > width * COMMIT) {
        this.judge(dx > 0 ? "like" : "dislike");
        return;
      }
      node.style.transform = "";
      stampLike.style.opacity = 0;
      stampNope.style.opacity = 0;
      if (!moved) this.openSheet(item);
    };
    node.addEventListener("pointerup", end);
    node.addEventListener("pointercancel", () => {
      moved = true;
      end();
    });
  }

  /** Throw the top card off to one side, then show the next. */
  flyOff(direction) {
    const node = this.stack.querySelector(".card.top");
    if (!node) return Promise.resolve();
    const width = node.offsetWidth || window.innerWidth;
    node.classList.add("flying");
    node.style.transform = `translate(${direction * width * 1.4}px, 40px) rotate(${direction * 24}deg)`;
    const stamp = node.querySelector(direction > 0 ? ".stamp-like" : ".stamp-nope");
    if (stamp && direction !== 0) stamp.style.opacity = 1;
    return new Promise((resolve) => setTimeout(resolve, 230));
  }

  async advance(direction) {
    this.busy = true;
    await this.flyOff(direction);
    this.index += 1;
    this.busy = false;
    this.render();
    this.options.onAdvance?.();
  }

  // --- verdicts ------------------------------------------------------------

  async judge(value) {
    const item = this.current;
    if (!item || !this.user || this.busy) return;
    const before = item.verdict ?? null;
    const index = this.index;
    item.verdict = value;
    this.advance(value === "like" ? 1 : -1);
    try {
      const result = await api("PUT", `/recipes/${item.id}/verdict`, { value });
      this.lastVerdict = { item, index, previous: result.previous };
      this.renderButtons();
      this.options.onJudged?.(item, value);
      if (result.matches?.length) this.options.onMatch?.(item, result.matches);
    } catch (err) {
      item.verdict = before;
      toast(errorText(err, "Could not save that."));
    }
  }

  async undo() {
    const last = this.lastVerdict;
    if (!last || this.busy) return;
    this.lastVerdict = null;
    try {
      if (last.previous) {
        await api("PUT", `/recipes/${last.item.id}/verdict`, { value: last.previous });
      } else {
        await api("DELETE", `/recipes/${last.item.id}/verdict`);
      }
      this.options.onJudged?.(last.item, last.previous);
      last.item.verdict = last.previous;
      // Put it back on top.
      const at = this.items.indexOf(last.item);
      if (at >= 0 && at < this.index) this.items.splice(at, 1);
      this.items.splice(this.index, 0, last.item);
      this.render();
      toast("Undone.");
    } catch (err) {
      this.lastVerdict = last;
      toast(errorText(err, "Could not undo."));
    }
  }

  skip() {
    const item = this.current;
    if (!item || this.busy) return;
    if (!this.user) guestSeen.add(item.id);
    this.advance(-1);
  }

  async toggleFavourite(item) {
    const on = !item.favourite;
    try {
      await api(on ? "PUT" : "DELETE", `/recipes/${item.id}/favourite`);
      item.favourite = on;
      this.renderButtons();
      toast(on ? "Added to Favourites." : "Removed from Favourites.");
    } catch (err) {
      toast(errorText(err, "Could not change Favourites."));
    }
  }

  // --- the recipe sheet ----------------------------------------------------

  openSheet(item) {
    const chips = el("div", { className: "chips" });
    if (item.creator) {
      chips.append(
        el(
          "button",
          {
            type: "button",
            className: "chip chip-creator",
            onClick: () => this.options.openEntity("creator", item.creator, item),
          },
          item.creator.name,
        ),
      );
    }
    chips.append(
      el(
        "button",
        { type: "button", className: "chip", onClick: () => this.options.openFeed(`source:${item.source.id}`) },
        item.source.name,
      ),
    );

    const facts = [
      item.prep_min ? ["Prep", formatMinutes(item.prep_min)] : null,
      item.cook_min ? ["Cook", formatMinutes(item.cook_min)] : null,
      item.total_min ? ["Total", formatMinutes(item.total_min)] : null,
      item.servings ? ["Serves", item.servings] : null,
      item.rating_value ? ["Rating", `${stars(item.rating_value)} (${formatCount(item.rating_count || 0)})`] : null,
      item.comment_count ? ["Comments", formatCount(item.comment_count)] : null,
      item.published_at ? ["Published", formatDate(item.published_at)] : null,
    ].filter(Boolean);
    const factList = el(
      "dl",
      { className: "facts" },
      ...facts.map(([k, v]) => el("div", {}, el("dt", {}, k), el("dd", {}, v))),
    );

    const tagChip = (tag) =>
      el(
        "button",
        { type: "button", className: `chip chip-tag kind-${tag.kind}`, onClick: () => this.options.openEntity("tag", tag, item) },
        `#${tag.name}`,
      );
    const tags = item.tags.length ? el("div", { className: "chips" }, ...item.tags.map(tagChip)) : null;

    const ingredients = item.ingredients.length
      ? el(
          "div",
          { className: "ingredients" },
          el("h3", {}, "Ingredients"),
          el("ul", {}, ...item.ingredients.map((line) => el("li", {}, line))),
        )
      : null;

    const description = item.description
      ? el(
          "div",
          { className: "description" },
          richText(item.description, { noLinkHosts: item.source.link_hosts || [] }),
        )
      : null;

    const actions = el("div", { className: "row-links" });
    if (item.source.links !== false && item.original_url) {
      actions.append(
        el(
          "a",
          { className: "button primary", href: item.original_url, target: "_blank", rel: "noopener noreferrer" },
          "Open recipe",
        ),
      );
    }
    if (this.user) {
      actions.append(
        el("button", { type: "button", className: "button", onClick: () => this.options.openSave(item) }, "Save to collection"),
      );
    }

    const body = el(
      "div",
      { className: "info recipe-info" },
      item.thumb_url ? el("img", { className: "recipe-sheet-photo", src: item.thumb_url, alt: "" }) : null,
      chips,
      factList,
      tags,
      description,
      ingredients,
      el("p", { className: "muted small" }, "The method is on the recipe's own page."),
      actions,
    );
    openOverlay({ title: item.title || "Untitled", body });
  }

  // --- keyboard ------------------------------------------------------------

  key(event) {
    const actions = {
      ArrowRight: () => (this.user ? this.judge("like") : this.skip()),
      ArrowLeft: () => (this.user ? this.judge("dislike") : this.skip()),
      ArrowDown: () => this.skip(),
      i: () => this.current && this.openSheet(this.current),
      Enter: () => this.current && this.openSheet(this.current),
      u: () => this.undo(),
      f: () => this.user && this.current && this.toggleFavourite(this.current),
    };
    const action = actions[event.key];
    if (!action) return false;
    action();
    return true;
  }
}

// --- category picker ---------------------------------------------------------------------

const CATEGORY_SECTIONS = [
  ["course", "Courses"],
  ["cuisine", "Cuisines"],
  ["category", "Categories"],
  ["ingredient", "Ingredients"],
];
const SECTION_PREVIEW = 18; // chips shown per section before "Show all"

export const capitalise = (text) => (text ? text.charAt(0).toUpperCase() + text.slice(1) : "");

/**
 * The recipe feed's category picker: courses, cuisines, the site's categories and
 * ingredients, each with how many recipes you'd get (for a user, the ones not judged
 * yet). current: the picked tag id or null. onPick(tagId or null).
 */
export function openCategoryPicker({ current = null, loggedIn = false, onPick }) {
  const search = el("input", {
    type: "search",
    className: "category-search",
    placeholder: "Search, e.g. chicken, pasta, dessert",
    "aria-label": "Search categories",
    autocomplete: "off",
  });
  const list = el("div", { className: "category-list" }, el("div", { className: "deck-status" }, el("span", { className: "spinner" })));
  const pick = (id) => {
    overlay.close();
    onPick(id);
  };
  const all = el(
    "button",
    { type: "button", className: `chip pick-chip${current ? "" : " selected"}`, onClick: () => pick(null) },
    "All recipes",
  );
  const body = el(
    "div",
    { className: "category-picker" },
    search,
    el("div", { className: "chips" }, all),
    list,
    el(
      "p",
      { className: "muted small" },
      loggedIn ? "Numbers are recipes you haven't judged yet." : "Numbers are recipes in each category.",
    ),
  );
  const overlay = openOverlay({ title: "Choose a category", body });

  let items = [];
  const expanded = new Set();
  const chip = (c) =>
    el(
      "button",
      {
        type: "button",
        className: `chip pick-chip${c.id === current ? " selected" : ""}`,
        onClick: () => pick(c.id),
      },
      capitalise(c.name),
      el("span", { className: "pick-count" }, formatCount(c.count)),
    );
  const draw = () => {
    const term = search.value.trim().toLowerCase();
    const sections = CATEGORY_SECTIONS.map(([kind, heading]) => {
      const matches = items.filter((c) => c.kind === kind && (!term || c.name.includes(term)));
      if (!matches.length) return null;
      const open = term || expanded.has(kind) || matches.length <= SECTION_PREVIEW;
      const shown = open ? matches : matches.slice(0, SECTION_PREVIEW);
      return el(
        "section",
        { className: "category-section" },
        el("h3", {}, heading),
        el(
          "div",
          { className: "chips" },
          ...shown.map(chip),
          open
            ? null
            : el(
                "button",
                {
                  type: "button",
                  className: "chip chip-more",
                  onClick: () => {
                    expanded.add(kind);
                    draw();
                  },
                },
                `Show all ${matches.length}`,
              ),
        ),
      );
    }).filter(Boolean);
    list.replaceChildren(
      ...(sections.length
        ? sections
        : [el("p", { className: "muted" }, term ? "No category matches that." : "No categories yet.")]),
    );
  };
  search.addEventListener("input", draw);

  api("GET", "/recipes/categories")
    .then((data) => {
      items = data.items;
      draw();
    })
    .catch((err) => {
      list.replaceChildren(el("p", {}, errorText(err, "Could not load the categories.")));
    });
  return overlay;
}
