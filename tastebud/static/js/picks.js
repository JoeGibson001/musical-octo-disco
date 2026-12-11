// Picks (CLAUDE.md section 22): Movies and TV, and Date ideas. A card stack like the
// recipes: drag right to like, left to dislike, or use the buttons. Linked accounts
// see what they both like. Date ideas come from your area (and your linked accounts'
// areas) and from trips (travel mode).

import { api, ApiError } from "./api.js";
import { el, formatDate } from "./format.js";
import { icons } from "./icons.js";
import { openOverlay, toast } from "./sheets.js";

const COMMIT = 0.28;
const TILT = 12;
const POLL_MS = 20_000;
const POLL_FOR_MS = 15 * 60_000;

export const PICK_KINDS = {
  watch: { label: "Movies & TV", noun: "movies and shows", placeholder: "\u{1F3AC}" },
  date: { label: "Date ideas", noun: "date ideas", placeholder: "\u{1F496}" },
};

const DATE_ICONS = {
  food: "\u{1F35D}",
  drinks: "\u{1F377}",
  outdoors: "\u{1F333}",
  culture: "\u{1F3A8}",
  entertainment: "\u{1F3AD}",
  active: "\u{1F6B2}",
  relaxing: "\u{1F9D6}",
  event: "\u{1F389}",
  "at home": "\u{1F3E0}",
};

const errorText = (err, fallback) => (err instanceof ApiError ? err.message : fallback);

function minutesText(minutes) {
  if (!minutes) return "";
  const h = Math.floor(minutes / 60);
  const m = minutes % 60;
  if (!h) return `${m} min`;
  return m ? `${h} h ${m} min` : `${h} h`;
}

function capitalise(text) {
  return text ? text[0].toUpperCase() + text.slice(1) : "";
}

/** "5 Jan" or "5 to 7 Jan 2027" for an event's dates. */
function datesText(start, end) {
  if (!start) return "";
  const a = formatDate(`${start}T12:00:00`);
  if (!end || end === start) return a;
  return `${a} to ${formatDate(`${end}T12:00:00`)}`;
}

function watchMeta(item) {
  const info = item.info || {};
  const parts = [];
  if (info.type === "series") {
    const years = info.year ? `${info.year}${info.end_year && info.end_year !== info.year ? `-${info.end_year}` : info.series_status === "Continuing" ? "-" : ""}` : "";
    parts.push(years ? `Series, ${years}` : "Series");
  } else {
    parts.push(info.year ? `Movie, ${info.year}` : "Movie");
    if (info.runtime_min) parts.push(minutesText(info.runtime_min));
  }
  if (info.official_rating) parts.push(info.official_rating);
  if (info.community_rating) parts.push(`★ ${Number(info.community_rating).toFixed(1)}`);
  return parts;
}

function dateMeta(item) {
  const info = item.info || {};
  return [
    info.price ? (info.price === "free" ? "Free" : info.price) : null,
    info.when || null,
    item.starts_on ? datesText(item.starts_on, item.ends_on) : null,
  ].filter(Boolean);
}

export class PickDeck {
  /**
   * options:
   *   onPage(data): every page (title, home, trips...)
   *   onMatch(item, users): you liked something a linked account likes too
   *   emptyMessage(kind, filter, data): a Node for when there's nothing to show
   *   onAdvance(): the next card came up
   */
  constructor(root, options) {
    this.root = root;
    this.options = options;
    this.items = [];
    this.index = 0;
    this.kind = "watch";
    this.filter = null;
    this.more = false;
    this.loading = null;
    this.generation = 0;
    this.lastVerdict = null;
    this.busy = false;
    this.data = null;
    this.pollTimer = 0;
    this.stack = el("div", { className: "deck", "aria-live": "polite" });
    this.buttons = el("div", { className: "deck-buttons" });
    this.root.replaceChildren(this.stack, this.buttons);
  }

  get current() {
    return this.items[this.index] || null;
  }

  stop() {
    this.generation += 1;
    clearTimeout(this.pollTimer);
  }

  async start(kind, filter = null) {
    this.stop();
    this.kind = kind;
    this.filter = filter;
    this.items = [];
    this.index = 0;
    this.more = false;
    this.loading = null;
    this.lastVerdict = null;
    this.data = null;
    this.pollStarted = Date.now();
    this.stack.replaceChildren(el("div", { className: "deck-status" }, el("span", { className: "spinner" })));
    this.renderButtons();
    await this.loadMore(true);
    this.render();
  }

  async loadMore(first = false) {
    if (this.loading) return this.loading;
    if (!first && !this.more) return null;
    const generation = this.generation;
    const params = new URLSearchParams();
    if (this.filter) params.set("filter", this.filter);
    const have = this.items.map((p) => p.id);
    if (have.length) params.set("exclude", have.slice(-500).join(","));
    const query = params.toString();
    this.loading = api("GET", `/picks/${this.kind}/feed${query ? `?${query}` : ""}`)
      .then((data) => {
        if (generation !== this.generation) return null;
        const known = new Set(have);
        this.items.push(...data.items.filter((p) => !known.has(p.id)));
        this.more = data.more;
        this.data = data;
        this.options.onPage?.(data);
        return data;
      })
      .catch((err) => {
        if (generation !== this.generation) return null;
        if (!this.items.length) {
          this.stack.replaceChildren(
            el(
              "div",
              { className: "deck-status" },
              el("p", {}, errorText(err, `Could not load ${PICK_KINDS[this.kind].noun}.`)),
              el("button", { type: "button", className: "button", onClick: () => this.start(this.kind, this.filter) }, "Try again"),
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

  /** While new date ideas are being researched, look again every so often. */
  pollForNew() {
    clearTimeout(this.pollTimer);
    if (!this.data?.researching || Date.now() - this.pollStarted > POLL_FOR_MS) return;
    const generation = this.generation;
    this.pollTimer = setTimeout(async () => {
      if (generation !== this.generation || this.current) return;
      await this.loadMore(true);
      if (generation === this.generation) this.render();
    }, POLL_MS);
  }

  render() {
    const top = this.items[this.index];
    const under = this.items[this.index + 1];
    if (!top) {
      this.stack.replaceChildren(
        el("div", { className: "deck-status" }, this.options.emptyMessage(this.kind, this.filter, this.data)),
      );
      this.renderButtons();
      if (this.kind === "date") this.pollForNew();
      return;
    }
    const cards = [];
    if (under) cards.push(this.card(under, false));
    cards.push(this.card(top, true));
    this.stack.replaceChildren(...cards);
    this.renderButtons();
    if (this.items.length - this.index <= 3) this.loadMore().then(() => this.prefetch());
    this.prefetch();
  }

  prefetch() {
    for (const item of this.items.slice(this.index + 1, this.index + 4)) {
      if (item.thumb_url && !item._prefetched) {
        item._prefetched = true;
        new Image().src = item.thumb_url;
      }
    }
  }

  placeholder(item) {
    const icon = item.kind === "date" ? DATE_ICONS[item.info?.category] || PICK_KINDS.date.placeholder : PICK_KINDS.watch.placeholder;
    return el("div", { className: `card-photo empty pick-empty pick-${item.kind}` }, icon);
  }

  card(item, isTop) {
    const photo = item.thumb_url
      ? el("img", { className: `card-photo pick-photo pick-${item.kind}`, src: item.thumb_url, alt: "", draggable: false })
      : this.placeholder(item);
    if (item.thumb_url) photo.addEventListener("error", () => photo.replaceWith(this.placeholder(item)));
    const meta = item.kind === "watch" ? watchMeta(item) : dateMeta(item);
    const genres = item.kind === "watch" ? item.info?.genres || [] : item.tags.filter((t) => t !== item.info?.category);
    const kicker = item.kind === "date" ? capitalise(item.info?.category || "") : "";
    const node = el(
      "article",
      { className: `card pick-card${isTop ? " top" : " under"}`, "aria-label": item.title },
      photo,
      el(
        "div",
        { className: "card-body" },
        kicker ? el("div", { className: "card-kicker" }, kicker) : null,
        el("h2", { className: "card-title" }, item.title),
        meta.length ? el("div", { className: "card-meta" }, meta.join("   ")) : null,
        item.kind === "date" && item.subtitle ? el("div", { className: "card-author muted small" }, item.subtitle) : null,
        genres.length ? el("div", { className: "card-chips" }, ...genres.slice(0, 4).map((g) => el("span", { className: "card-chip" }, g))) : null,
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
    this.buttons.replaceChildren(
      button("nope", "Dislike", "deck-nope", () => this.judge("dislike"), !item),
      button("undo", "Undo last verdict", "deck-undo", () => this.undo(), !this.lastVerdict),
      button("info", "Details", "deck-info", () => item && this.openSheet(item), !item),
      button("like", "Like", "deck-like", () => this.judge("like"), !item),
    );
  }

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
      if (Math.abs(dx) > width * COMMIT) {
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

  flyOff(direction) {
    const node = this.stack.querySelector(".card.top");
    if (!node) return Promise.resolve();
    const width = node.offsetWidth || window.innerWidth;
    node.classList.add("flying");
    node.style.transform = `translate(${direction * width * 1.4}px, 40px) rotate(${direction * 24}deg)`;
    const stamp = node.querySelector(direction > 0 ? ".stamp-like" : ".stamp-nope");
    if (stamp) stamp.style.opacity = 1;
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

  async judge(value) {
    const item = this.current;
    if (!item || this.busy) return;
    const before = item.verdict ?? null;
    const index = this.index;
    item.verdict = value;
    this.advance(value === "like" ? 1 : -1);
    try {
      const result = await api("PUT", `/picks/item/${item.id}/verdict`, { value });
      this.lastVerdict = { item, index, previous: before };
      this.renderButtons();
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
      if (last.previous) await api("PUT", `/picks/item/${last.item.id}/verdict`, { value: last.previous });
      else await api("DELETE", `/picks/item/${last.item.id}/verdict`);
      last.item.verdict = last.previous;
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

  openSheet(item) {
    const info = item.info || {};
    const rows = [];
    const row = (label, value) => value && rows.push(el("div", { className: "pick-row" }, el("span", { className: "muted" }, label), el("span", {}, value)));
    if (item.kind === "watch") {
      row("What", watchMeta(item).join(", "));
      row("Genres", (info.genres || []).join(", "));
      row("Studio", (info.studios || []).join(", "));
    } else {
      row("Where", info.where || item.subtitle);
      row("Address", info.address);
      row("When", info.when);
      row("Dates", datesText(item.starts_on, item.ends_on));
      row("Cost", info.price === "free" ? "Free" : info.price);
    }
    const link = item.url
      ? el(
          "a",
          { className: "button primary", href: item.url, target: "_blank", rel: "noopener noreferrer" },
          item.kind === "watch" ? `Open in ${item.source}` : "Website",
        )
      : null;
    const verdict = (value, label) =>
      el(
        "button",
        {
          type: "button",
          className: `button${item.verdict === value ? " primary" : ""}`,
          onClick: async () => {
            try {
              const result = await api("PUT", `/picks/item/${item.id}/verdict`, { value });
              item.verdict = value;
              overlay.close();
              if (this.current === item) this.advance(value === "like" ? 1 : -1);
              if (result.matches?.length) this.options.onMatch?.(item, result.matches);
            } catch (err) {
              toast(errorText(err, "Could not save that."));
            }
          },
        },
        label,
      );
    const body = el(
      "div",
      { className: "pick-sheet" },
      item.thumb_url ? el("img", { className: `pick-sheet-photo pick-${item.kind}`, src: item.thumb_url, alt: "" }) : null,
      item.description ? el("p", { className: "pick-description" }, item.description) : null,
      rows.length ? el("div", { className: "pick-rows" }, ...rows) : null,
      el("div", { className: "button-row" }, verdict("dislike", "Dislike"), verdict("like", "Like"), link),
    );
    const overlay = openOverlay({ title: item.title, body });
  }
}

// --- the view menu (top left) -----------------------------------------------------------

/** Pick what the feed shows: new ones, liked, disliked, or (date ideas) a trip. */
export function openPickMenu({ kind, filter, trips = [], onPick, onSetup }) {
  let overlay = null;
  const option = (label, value, hint = "") =>
    el(
      "button",
      {
        type: "button",
        className: `menu-item${(filter || null) === value ? " current" : ""}`,
        onClick: () => {
          overlay.close();
          onPick(value);
        },
      },
      el("span", {}, label),
      hint ? el("span", { className: "muted small" }, hint) : null,
    );
  const body = el(
    "div",
    { className: "pick-menu" },
    option(kind === "date" ? "Ideas near home" : "New to judge", null),
    ...trips.map((t) => option(`Trip: ${t.place}`, `trip:${t.id}`, `${datesText(t.starts_on, t.ends_on)}${t.by ? `, ${t.by}'s trip` : ""}`)),
    option("Liked", "liked"),
    option("Disliked", "disliked"),
    kind === "date"
      ? el(
          "button",
          {
            type: "button",
            className: "button",
            onClick: () => {
              overlay.close();
              onSetup();
            },
          },
          "Your area and trips",
        )
      : null,
  );
  overlay = openOverlay({ title: PICK_KINDS[kind].label, body });
}

// --- date ideas: your area and trips ---------------------------------------------------------

export function openDateSetup({ onChange }) {
  const body = el("div", { className: "pick-setup" }, el("div", { className: "list-loading" }, el("span", { className: "spinner" })));
  let changed = false;
  const overlay = openOverlay({ title: "Your area and trips", body, onClose: () => changed && onChange() });

  const today = new Date().toISOString().slice(0, 10);

  function render(setup) {
    const homeInput = el("input", {
      type: "text",
      value: setup.home || "",
      placeholder: "Suburb and city, e.g. Newtown, Sydney",
      maxLength: 200,
      "aria-label": "Your area",
    });
    const homeForm = el(
      "form",
      { className: "pick-form" },
      homeInput,
      el("button", { type: "submit", className: "button primary" }, setup.home ? "Change" : "Save"),
    );
    homeForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      try {
        const next = await api("PUT", "/picks/dates/home", { place: homeInput.value });
        changed = true;
        toast(next.researching ? "Saved. Finding date ideas, give it a few minutes." : "Saved.");
        render(next);
      } catch (err) {
        toast(errorText(err, "Could not save that."));
      }
    });

    const place = el("input", { type: "text", placeholder: "Where, e.g. Hobart", maxLength: 200, "aria-label": "Trip place", required: true });
    const from = el("input", { type: "date", min: today, value: today, "aria-label": "From", required: true });
    const to = el("input", { type: "date", min: today, value: today, "aria-label": "To", required: true });
    from.addEventListener("change", () => {
      to.min = from.value;
      if (to.value < from.value) to.value = from.value;
    });
    const tripForm = el(
      "form",
      { className: "pick-form pick-trip-form" },
      place,
      el("label", { className: "pick-dates" }, el("span", { className: "muted small" }, "From"), from),
      el("label", { className: "pick-dates" }, el("span", { className: "muted small" }, "To"), to),
      el("button", { type: "submit", className: "button primary" }, "Add trip"),
    );
    tripForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      try {
        const next = await api("POST", "/picks/dates/trips", { place: place.value, starts_on: from.value, ends_on: to.value });
        changed = true;
        toast("Trip added. Finding date ideas there, give it a few minutes.");
        render(next);
      } catch (err) {
        toast(errorText(err, "Could not add that trip."));
      }
    });

    const trips = setup.trips.map((trip) =>
      el(
        "div",
        { className: "pick-trip" },
        el(
          "div",
          {},
          el("strong", {}, trip.place),
          el("div", { className: "muted small" }, `${datesText(trip.starts_on, trip.ends_on)}${trip.by ? `, ${trip.by}'s trip` : ""}`),
        ),
        trip.mine
          ? el(
              "button",
              {
                type: "button",
                className: "button small",
                onClick: async () => {
                  try {
                    await api("DELETE", `/picks/dates/trips/${trip.id}`);
                    changed = true;
                    render(await api("GET", "/picks/dates/setup"));
                  } catch (err) {
                    toast(errorText(err, "Could not remove that trip."));
                  }
                },
              },
              "Remove",
            )
          : null,
      ),
    );

    // replaceChildren would show a null as the text "null", so leave them out.
    body.replaceChildren(
      ...[
        el("h3", {}, "Your area"),
        el("p", { className: "muted small" }, "Date ideas are found for where you live, and for your linked accounts' areas too."),
        homeForm,
        setup.partner_homes.length ? el("p", { className: "muted small" }, `Also showing ideas for ${setup.partner_homes.join(", ")}.`) : null,
        el("h3", {}, "Travel mode"),
        el("p", { className: "muted small" }, "Going somewhere? Add a trip and you'll get date ideas there, including events on while you're away."),
        trips.length ? el("div", { className: "pick-trips" }, ...trips) : null,
        tripForm,
      ].filter(Boolean),
    );
  }

  api("GET", "/picks/dates/setup")
    .then(render)
    .catch((err) => body.replaceChildren(el("p", { className: "error" }, errorText(err, "Could not load your area."))));
  return overlay;
}

/** Per category counts for a linked account, for the Matches screen. */
export async function linkPickStats(partnerId) {
  try {
    return await api("GET", `/picks/links/${partnerId}`);
  } catch {
    return [];
  }
}
