// The Stats screen (burger > Stats): your week, month, year or all time. Totals compared
// with the period before, a trend chart, habits, and your top creators, tags, moods,
// obsessions and likes. Tap any of them to open its feed.

import { api, ApiError } from "./api.js";
import { el, formatCount } from "./format.js";
import { iconButton } from "./icons.js";
import { openOverlay } from "./sheets.js";

const PERIODS = [
  ["week", "Week"],
  ["month", "Month"],
  ["year", "Year"],
  ["all", "All time"],
];

const errorText = (err, fallback) => (err instanceof ApiError ? err.message : fallback);

function plural(n, one, many = `${one}s`) {
  return `${formatCount(n)} ${n === 1 ? one : many}`;
}

/** 45 s, 12 min, 3 h 20 min. */
function watchTime(seconds) {
  if (seconds < 60) return `${seconds} s`;
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `${minutes} min`;
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  return rest ? `${hours} h ${rest} min` : `${hours} h`;
}

/** "+3 on last week", "Same as last week", or "" with nothing to compare. */
function change(now, before, label, format = formatCount) {
  if (before === null || before === undefined || !label) return "";
  const diff = now - before;
  if (!diff) return `Same as ${label}`;
  return `${diff > 0 ? "+" : "-"}${format(Math.abs(diff))} on ${label}`;
}

function avatar(url) {
  const img = el("img", { className: "avatar stats-avatar", src: url, alt: "", loading: "lazy" });
  img.addEventListener("error", () => img.replaceWith(el("span", { className: "avatar stats-avatar empty" })));
  return img;
}

export function openStats({ openFeed, openRecipes, videos = true }) {
  let period = "week";
  let offset = 0;
  let metric = videos ? "seen" : "likes";
  let data = null;
  let seq = 0;

  const tabs = el(
    "div",
    { className: "stats-tabs", role: "tablist" },
    ...PERIODS.map(([key, label]) =>
      el(
        "button",
        {
          type: "button",
          role: "tab",
          className: "stats-tab",
          dataset: { period: key },
          onClick: () => {
            period = key;
            offset = 0;
            load();
          },
        },
        label,
      ),
    ),
  );
  const earlier = iconButton("back", "Earlier", "icon-button stats-step");
  const later = iconButton("next", "Later", "icon-button stats-step");
  earlier.addEventListener("click", () => step(1));
  later.addEventListener("click", () => step(-1));
  const title = el("h3", { className: "stats-period" }, "");
  const range = el("p", { className: "muted small stats-range" }, "");
  const nav = el("div", { className: "stats-nav" }, earlier, el("div", {}, title, range), later);
  const content = el("div", { className: "stats-content" }, el("div", { className: "spinner" }));
  const body = el("div", { className: "library stats" }, tabs, nav, content);
  const overlay = openOverlay({ title: "Stats", body });

  function step(by) {
    offset = Math.max(0, offset + by);
    load();
  }

  // Open a feed (and close Stats). Video feeds unless videos are off, or it's a recipe.
  function go(filter, recipes = false) {
    overlay.close();
    if (recipes || !videos) openRecipes(filter);
    else openFeed(filter);
  }

  async function load() {
    const mine = ++seq;
    for (const tab of tabs.children) {
      const on = tab.dataset.period === period;
      tab.classList.toggle("active", on);
      tab.setAttribute("aria-selected", String(on));
    }
    content.classList.add("loading");
    try {
      const result = await api("GET", `/stats?period=${period}&offset=${offset}`);
      if (mine !== seq) return;
      data = result;
      render();
    } catch (err) {
      if (mine !== seq) return;
      content.replaceChildren(el("p", { className: "error" }, errorText(err, "Could not load your stats.")));
    } finally {
      if (mine === seq) content.classList.remove("loading");
    }
  }

  function render() {
    title.textContent = data.label;
    range.textContent = data.period === "all" ? "" : rangeText(data.start, data.end);
    range.hidden = !range.textContent;
    earlier.disabled = !data.has_earlier;
    later.disabled = !data.has_later;
    // Kept in the layout (so the title stays centred), just not shown, for all time.
    earlier.style.visibility = later.style.visibility = data.period === "all" ? "hidden" : "";
    const t = data.totals;
    const anything = t.seen || t.likes || t.dislikes || t.favourites || t.saved || t.obsessions || t.follows;
    if (!anything) {
      content.replaceChildren(
        el("p", { className: "muted stats-empty" }, data.period === "all" ? "Nothing yet. Your stats fill in as you watch and judge." : "Nothing in this one."),
      );
      return;
    }
    // replaceChildren would show a null (an empty section) as the text "null".
    content.replaceChildren(
      ...[
        tiles(),
        chart(),
        habits(),
        section("Top creators", creatorRows()),
        section("Top tags", tagChips()),
        section("Your moods", moodRows(), "How many of your likes fall in each mood."),
        videos ? section("Obsessions", obsessionRows()) : null,
        section(videos ? "What you liked" : "Recipes you liked", likedStrip(), "The most popular. Tap one for more from them."),
      ].filter(Boolean),
    );
  }

  function rangeText(start, end) {
    const f = (iso) => {
      const [y, m, d] = iso.split("-").map(Number);
      return new Date(y, m - 1, d).toLocaleDateString("en-AU", { day: "numeric", month: "short", year: "numeric" });
    };
    return `${f(start)} to ${f(end)}`;
  }

  // --- totals -------------------------------------------------------------------------

  function tiles() {
    const t = data.totals;
    const p = data.previous;
    const label = data.previous_label;
    const rate = (r) => (r === null || r === undefined ? "-" : `${Math.round(r * 100)}%`);
    const list = [
      videos && { name: "Videos seen", value: formatCount(t.seen), key: "seen", open: () => go("history") },
      videos && { name: "Watch time", value: watchTime(t.watch_seconds), key: "watch_seconds", format: watchTime },
      {
        name: "Likes",
        value: formatCount(t.likes),
        key: "likes",
        note: videos && t.recipe_likes ? `${formatCount(t.video_likes)} videos, ${formatCount(t.recipe_likes)} recipes` : "",
        open: data.liked_collection_id ? () => go(`collection:${data.liked_collection_id}`) : null,
      },
      { name: "Dislikes", value: formatCount(t.dislikes), key: "dislikes", open: () => go("disliked") },
      { name: "Like rate", value: rate(t.like_rate), note: p && p.like_rate !== null && label ? `${rate(p.like_rate)} ${label}` : "" },
      videos && t.recipes_judged ? { name: "Recipes judged", value: formatCount(t.recipes_judged), key: "recipes_judged", open: () => go("history", true) } : null,
      {
        name: "Favourites",
        value: formatCount(t.favourites),
        key: "favourites",
        open: data.favourites_collection_id ? () => go(`collection:${data.favourites_collection_id}`) : null,
      },
      t.saved || p?.saved ? { name: "Saved to collections", value: formatCount(t.saved), key: "saved" } : null,
      t.follows || p?.follows ? { name: "Follows", value: formatCount(t.follows), key: "follows" } : null,
      videos && (t.obsessions || p?.obsessions) ? { name: "Obsessions", value: formatCount(t.obsessions), key: "obsessions" } : null,
      t.matches || p?.matches ? { name: "Recipe matches", value: formatCount(t.matches), key: "matches" } : null,
      { name: "Active days", value: formatCount(t.active_days), key: "active_days" },
    ].filter(Boolean);
    return el(
      "div",
      { className: "stats-tiles" },
      ...list.map((tile) => {
        const note = tile.note ?? (tile.key && p ? change(t[tile.key], p[tile.key], label, tile.format) : "");
        return el(
          tile.open ? "button" : "div",
          { type: tile.open ? "button" : undefined, className: `stats-tile${tile.open ? " openable" : ""}`, onClick: tile.open || undefined },
          el("span", { className: "stats-value" }, tile.value),
          el("span", { className: "stats-name" }, tile.name),
          note ? el("span", { className: "muted small" }, note) : null,
        );
      }),
    );
  }

  // --- trend --------------------------------------------------------------------------

  function chart() {
    const metrics = [
      videos && ["seen", "Seen"],
      ["likes", "Likes"],
      ["dislikes", "Dislikes"],
      ["recipes", "Recipes"],
    ].filter(Boolean);
    if (!metrics.some(([key]) => key === metric)) metric = metrics[0][0];
    const unit = { seen: ["video seen", "videos seen"], likes: ["like", "likes"], dislikes: ["dislike", "dislikes"], recipes: ["recipe judged", "recipes judged"] };
    const each = data.period === "week" || data.period === "month" ? "each day" : data.period === "year" ? "each month" : data.trend.length && /^\d{4}$/.test(data.trend[0].label) ? "each year" : "each month";
    const heading = el("p", { className: "stats-chart-title" }, `${capitalise(unit[metric][1])} ${each}`);
    const switcher = el(
      "div",
      { className: "stats-metrics", role: "tablist" },
      ...metrics.map(([key, label]) =>
        el(
          "button",
          {
            type: "button",
            role: "tab",
            className: `stats-metric${key === metric ? " active" : ""}`,
            "aria-selected": String(key === metric),
            onClick: () => {
              metric = key;
              node.replaceWith(chart());
            },
          },
          label,
        ),
      ),
    );
    const values = data.trend.map((bar) => bar[metric]);
    // A day of the month by itself ("9") reads better as "9 Dec".
    const month = data.period === "month" ? ` ${data.label.slice(0, 3)}` : "";
    const name = (bar) => `${bar.label}${month}`;
    const top = Math.max(1, ...values);
    const tip = el("div", { className: "stats-tip", hidden: true });
    const every = data.trend.length > 14 ? 7 : 1; // month: label every 7th day
    const bars = el(
      "div",
      { className: "stats-bars" },
      ...data.trend.map((bar, i) => {
        const value = bar[metric];
        const text = `${name(bar)}: ${plural(value, unit[metric][0], unit[metric][1])}`;
        const fill = el("span", { className: "stats-fill" });
        fill.style.height = value ? `${Math.max(3, (value / top) * 100)}%` : "0";
        const column = el(
          "div",
          { className: `stats-bar${bar.future ? " future" : ""}`, role: "img", "aria-label": text, tabindex: "0" },
          el("span", { className: "stats-area" }, fill),
          el("span", { className: "stats-label", "aria-hidden": "true" }, i % every === 0 ? bar.label : ""),
        );
        const show = () => {
          tip.textContent = text;
          tip.hidden = false;
          const left = (i + 0.5) / data.trend.length;
          tip.style.left = `${left * 100}%`;
          tip.classList.toggle("right", left > 0.7);
          tip.classList.toggle("left", left < 0.3);
          for (const other of bars.children) other.classList.toggle("hot", other === column);
        };
        column.addEventListener("pointerenter", show);
        column.addEventListener("click", show);
        column.addEventListener("focus", show);
        return column;
      }),
    );
    bars.addEventListener("pointerleave", () => {
      tip.hidden = true;
      for (const other of bars.children) other.classList.remove("hot");
    });
    const total = values.reduce((a, b) => a + b, 0);
    const peak = values.indexOf(Math.max(...values));
    const caption = total
      ? `${plural(total, unit[metric][0], unit[metric][1])} in all. Busiest: ${name(data.trend[peak])} (${formatCount(values[peak])}).`
      : "None in this one.";
    const node = el(
      "section",
      { className: "stats-section" },
      switcher,
      heading,
      el("div", { className: "stats-chart" }, tip, bars),
      el("p", { className: "muted small" }, caption),
    );
    return node;
  }

  // --- habits -------------------------------------------------------------------------

  function habits() {
    const h = data.habits;
    const lines = [];
    if (h.busiest_day) lines.push(`You're most active on ${h.busiest_day}, around ${h.busiest_hour}.`);
    if (h.streak) lines.push(`You're on a ${plural(h.streak, "day")} streak (your best is ${plural(h.longest_streak, "day")}).`);
    else if (h.longest_streak) lines.push(`Your longest streak is ${plural(h.longest_streak, "day")} in a row.`);
    if (!lines.length) return null;
    return el("section", { className: "stats-section stats-habits" }, ...lines.map((line) => el("p", {}, line)));
  }

  // --- lists --------------------------------------------------------------------------

  function section(name, node, hint) {
    if (!node) return null;
    return el(
      "section",
      { className: "stats-section" },
      el("h3", {}, name),
      hint ? el("p", { className: "muted small" }, hint) : null,
      node,
    );
  }

  function meter(value, top) {
    const bar = el("span", { className: "score-bar" }, el("span", { className: "score-fill" }));
    bar.firstChild.style.width = `${Math.round((value / Math.max(1, top)) * 100)}%`;
    return bar;
  }

  function likesText(x) {
    const parts = [];
    if (x.likes) parts.push(plural(x.likes, "like"));
    if (videos && x.seen) parts.push(`${formatCount(x.seen)} seen`);
    return parts.join(", ") || "-";
  }

  function creatorRows() {
    if (!data.creators.length) return null;
    const top = Math.max(...data.creators.map((c) => c.likes || c.seen));
    return el(
      "div",
      { className: "taste-list" },
      ...data.creators.map((c, i) =>
        el(
          "button",
          {
            type: "button",
            className: "taste-open stats-row ranked",
            onClick: () => go(`creator:${c.id}`, !(c.video_likes || c.seen)),
          },
          el("span", { className: "stats-rank muted" }, String(i + 1)),
          avatar(c.avatar_url),
          el("span", { className: "taste-name" }, c.name),
          el("span", { className: "muted small" }, likesText(c)),
          meter(c.likes || c.seen, top),
        ),
      ),
    );
  }

  function tagChips() {
    if (!data.tags.length) return null;
    return el(
      "div",
      { className: "chips" },
      ...data.tags.map((t) =>
        el(
          "button",
          { type: "button", className: "chip chip-tag pick-chip", onClick: () => go(`tag:${t.id}`, !t.video_likes) },
          `#${t.name}`,
          el("span", { className: "pick-count" }, formatCount(t.likes)),
        ),
      ),
    );
  }

  function moodRows() {
    if (!data.moods.length) return null;
    const top = Math.max(...data.moods.map((m) => m.likes));
    return el(
      "div",
      { className: "taste-list" },
      ...data.moods.map((m) =>
        el(
          "button",
          { type: "button", className: "taste-open stats-row", onClick: () => go(`mood:${m.id}`, !m.video_likes) },
          el("span", { className: "stats-icon" }, m.icon || ""),
          el("span", { className: "taste-name" }, m.name),
          el("span", { className: "muted small" }, plural(m.likes, "like")),
          meter(m.likes, top),
        ),
      ),
    );
  }

  function obsessionRows() {
    if (!data.obsessions.length) return null;
    return el(
      "div",
      { className: "taste-list" },
      ...data.obsessions.map((o) =>
        el(
          "button",
          { type: "button", className: "taste-open stats-row", onClick: () => go(`creator:${o.id}`) },
          avatar(o.avatar_url),
          el("span", { className: "taste-name" }, o.name),
          el("span", { className: "muted small" }, o.times === 1 ? "once" : `${formatCount(o.times)} times`),
        ),
      ),
    );
  }

  function likedStrip() {
    const items = data.liked.filter((item) => videos || item.kind === "recipe");
    if (!items.length) return null;
    return el(
      "div",
      { className: "stats-strip" },
      ...items.map((item) => {
        const recipe = item.kind === "recipe";
        const open = item.creator_id ? () => go(`creator:${item.creator_id}`, recipe) : null;
        const img = item.thumb_url ? el("img", { src: item.thumb_url, alt: "", loading: "lazy" }) : el("span", { className: "stats-thumb-empty" });
        img.addEventListener?.("error", () => img.replaceWith(el("span", { className: "stats-thumb-empty" })));
        return el(
          "button",
          { type: "button", className: `stats-thumb${recipe ? " recipe" : ""}`, title: item.title, "aria-label": item.title, disabled: !open, onClick: open || undefined },
          img,
          el("span", { className: "stats-thumb-title" }, item.title),
        );
      }),
    );
  }

  load();
}

function capitalise(text) {
  return text ? text[0].toUpperCase() + text.slice(1) : text;
}
