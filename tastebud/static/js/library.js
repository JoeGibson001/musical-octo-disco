// The library: Collections, Moods, Taste and "add to collection".
//
// Every screen is a bottom sheet. Opening a collection or mood starts a filtered
// feed through the openFeed callback ("collection:4", "mood:2", "history"...).

import { api, ApiError } from "./api.js";
import { el, formatCount, formatDate } from "./format.js";
import { openOverlay, toast } from "./sheets.js";

const errorText = (err, fallback) => (err instanceof ApiError ? err.message : fallback);

// False when videos are off for this viewer (recipes only): no text about videos.
let videosOn = true;

function plural(n, one, many = `${one}s`) {
  return `${formatCount(n)} ${n === 1 ? one : many}`;
}

function loading() {
  return el("div", { className: "list-loading" }, el("span", { className: "spinner" }));
}

/** A one-field form: name input plus a button. Calls onSubmit(value). */
function nameForm({ placeholder, button, value = "", maxLength = 100, onSubmit }) {
  const input = el("input", { placeholder, value, maxLength, required: true, autocomplete: "off" });
  const error = el("p", { className: "error", role: "alert" });
  const form = el(
    "form",
    { className: "inline-form" },
    input,
    el("button", { type: "submit", className: "button primary small" }, button),
  );
  const wrap = el("div", {}, form, error);
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    error.textContent = "";
    const name = input.value.trim();
    if (!name) return;
    const submit = form.querySelector("button");
    submit.disabled = true;
    try {
      await onSubmit(name);
      input.value = "";
    } catch (err) {
      error.textContent = errorText(err, "Could not save that.");
    } finally {
      submit.disabled = false;
    }
  });
  wrap.input = input;
  return wrap;
}

// --- collections ------------------------------------------------------------------------

function cover(url, fallback) {
  if (!url) return el("div", { className: "tile-cover empty" }, fallback);
  const img = el("img", { className: "tile-cover", src: url, alt: "", loading: "lazy" });
  img.addEventListener("error", () => img.replaceWith(el("div", { className: "tile-cover empty" }, fallback)));
  return img;
}

// --- how a collection or mood feed is shown ----------------------------------------------

const SORT_LABELS = {
  added: "Recently added",
  popular: "Most popular",
  newest: "Newest first",
  oldest: "Oldest first",
  shuffle: "Shuffle",
};
const DEFAULT_SORTS = { collection: "shuffle", mood: "popular" };
// Moods show only new ones unless you say otherwise; collections show everything.
const DEFAULT_NEW_ONLY = { collection: false, mood: true };

/** A sort select and an only-new switch. onChange({feed_sort} or {new_only}) fires as
 * they change; node.value() gives both. */
function feedSettings({ kind, sort, newOnly, showNewOnly = true, onChange }) {
  const sorts = Object.keys(SORT_LABELS).filter((s) => kind === "collection" || s !== "added");
  const select = el(
    "select",
    { "aria-label": "Sort" },
    ...sorts.map((s) => el("option", { value: s, selected: s === sort }, SORT_LABELS[s])),
  );
  const check = el("input", { type: "checkbox", role: "switch", checked: Boolean(newOnly) });
  select.addEventListener("change", () => onChange?.({ feed_sort: select.value }));
  check.addEventListener("change", () => onChange?.({ new_only: check.checked }));
  const node = el(
    "div",
    { className: "feed-settings" },
    el("label", {}, "Sort", select),
    showNewOnly
      ? el(
          "label",
          { className: "toggle" },
          el(
            "span",
            {},
            el("span", { className: "toggle-label" }, "Only new"),
            el(
              "span",
              { className: "muted small" },
              videosOn
                ? "Hide videos you've watched and recipes you've liked or disliked"
                : "Hide recipes you've liked or disliked",
            ),
          ),
          check,
        )
      : null,
  );
  node.value = () => ({ feed_sort: select.value, new_only: showNewOnly ? check.checked : false });
  return node;
}

/** "Newest first · only new", or "" for the defaults. */
function viewSummary(kind, sort, newOnly) {
  const seen = Boolean(newOnly) === DEFAULT_NEW_ONLY[kind] ? null : newOnly ? "only new" : "seen ones too";
  return [sort && sort !== DEFAULT_SORTS[kind] ? SORT_LABELS[sort] : null, seen]
    .filter(Boolean)
    .join(" · ");
}

export function openCollections({ openFeed, openRecipes, videos = true }) {
  videosOn = videos !== false;
  const grid = el("div", { className: "tiles" }, loading());
  const history = el(
    "div",
    { className: "row-links" },
    videosOn ? el("button", { type: "button", className: "button small", onClick: () => go("history") }, "History") : null,
    videosOn ? el("button", { type: "button", className: "button small", onClick: () => go("disliked") }, "Disliked") : null,
    el("button", { type: "button", className: "button small", onClick: () => goRecipes("history") }, "Recipes judged"),
    el("button", { type: "button", className: "button small", onClick: () => goRecipes("disliked") }, "Disliked recipes"),
  );
  const create = nameForm({
    placeholder: "New collection",
    button: "Create",
    onSubmit: async (name) => {
      await api("POST", "/collections", { name });
      toast(`Created ${name}.`);
      await load();
    },
  });
  const body = el("div", { className: "library" }, grid, create, el("h3", {}, "History"), history);
  const overlay = openOverlay({ title: "Collections", body });

  function go(filter) {
    overlay.close();
    openFeed(filter);
  }

  function goRecipes(filter) {
    overlay.close();
    openRecipes(filter);
  }

  async function load() {
    try {
      const list = await api("GET", "/collections");
      grid.replaceChildren(...list.map(tile));
    } catch (err) {
      grid.replaceChildren(el("p", { className: "error" }, errorText(err, "Could not load your collections.")));
    }
  }

  function tile(c) {
    // Collections hold videos and recipes: the tile opens the videos (or the recipes
    // if there are only recipes), and a second button opens the recipes.
    const videoCount = videosOn ? c.count : 0;
    const recipesOnly = !videosOn || (!videoCount && c.recipe_count);
    const filter = `collection:${c.id}`;
    const counts = [
      videosOn && (videoCount || !c.recipe_count) ? plural(videoCount, "video") : null,
      !videosOn && !c.recipe_count ? plural(0, "recipe") : null,
      c.recipe_count ? plural(c.recipe_count, "recipe") : null,
    ].filter(Boolean);
    const view = viewSummary("collection", c.feed_sort, c.new_only);
    const open = el(
      "button",
      { type: "button", className: "tile-open", onClick: () => (recipesOnly ? goRecipes(filter) : go(filter)) },
      cover(c.cover_url, c.kind === "liked" ? "♥" : c.kind === "favourites" ? "★" : "□"),
      el("span", { className: "tile-name" }, c.name),
      el("span", { className: "muted small" }, counts.join(" · ")),
      view ? el("span", { className: "muted small tile-view" }, view) : null,
    );
    const node = el("div", { className: "tile" }, open);
    if (videoCount && c.recipe_count) {
      node.append(
        el(
          "button",
          { type: "button", className: "button small tile-recipes", onClick: () => goRecipes(filter) },
          `${plural(c.recipe_count, "recipe")}`,
        ),
      );
    }
    node.append(
      el(
        "button",
        { type: "button", className: "tile-edit", "aria-label": `Edit ${c.name}`, onClick: () => edit(c, node) },
        "⋯",
      ),
    );
    return node;
  }

  function edit(c, node) {
    node.classList.add("editing");
    // Every collection: how its feed is shown. Custom ones: rename and delete too.
    const settings = feedSettings({
      kind: "collection",
      sort: c.feed_sort,
      newOnly: c.new_only,
      showNewOnly: c.kind !== "liked",
      onChange: async (change) => {
        try {
          Object.assign(c, await api("PATCH", `/collections/${c.id}`, change));
          toast("Saved.");
        } catch (err) {
          toast(errorText(err, "Could not save it."));
        }
      },
    });
    const done = el("button", { type: "button", className: "button small", onClick: () => load() }, "Done");
    if (!c.editable) {
      node.replaceChildren(el("div", { className: "tile-editor" }, el("strong", {}, c.name), settings, done));
      return;
    }
    const rename = nameForm({
      placeholder: "Name",
      button: "Rename",
      value: c.name,
      onSubmit: async (name) => {
        await api("PATCH", `/collections/${c.id}`, { name });
        await load();
      },
    });
    const remove = el(
      "button",
      {
        type: "button",
        className: "button small danger",
        onClick: async () => {
          if (!confirmTwice(remove, `Delete ${c.name}?`)) return;
          try {
            await api("DELETE", `/collections/${c.id}`);
            toast(`Deleted ${c.name}.`);
            await load();
          } catch (err) {
            toast(errorText(err, "Could not delete it."));
          }
        },
      },
      "Delete",
    );
    node.replaceChildren(el("div", { className: "tile-editor" }, rename, settings, el("div", { className: "row-links" }, done, remove)));
    rename.input.focus();
  }

  load();
  return overlay;
}

/** First click arms the button (shows the question), the second within 4s confirms. */
function confirmTwice(button, question) {
  if (button.dataset.armed === "1") return true;
  const label = button.textContent;
  button.dataset.armed = "1";
  button.textContent = question;
  setTimeout(() => {
    button.dataset.armed = "";
    button.textContent = label;
  }, 4000);
  return false;
}

/** kind: "video" or "recipe" (collections hold both). */
export function openAddToCollection(item, kind = "video") {
  const itemPath = (collectionId) =>
    kind === "recipe" ? `/recipes/${item.id}/collections/${collectionId}` : `/collections/${collectionId}/items/${item.id}`;
  const list = el("div", { className: "checks" }, loading());
  const create = nameForm({
    placeholder: "New collection",
    button: "Create",
    onSubmit: async (name) => {
      const made = await api("POST", "/collections", { name });
      await api("PUT", itemPath(made.id));
      toast(`Saved to ${made.name}.`);
      await load();
    },
  });
  const body = el(
    "div",
    { className: "library" },
    el("p", { className: "muted small" }, item.title || "Untitled"),
    list,
    create,
  );
  openOverlay({ title: "Save to collection", body });

  async function load() {
    try {
      const collections = await api("GET", `/collections?${kind}_id=${item.id}`);
      list.replaceChildren(...collections.map(row));
    } catch (err) {
      list.replaceChildren(el("p", { className: "error" }, errorText(err, "Could not load your collections.")));
    }
  }

  function row(c) {
    const box = el("input", { type: "checkbox", checked: Boolean(c.contains), disabled: !c.can_add });
    box.addEventListener("change", async () => {
      const on = box.checked;
      box.disabled = true;
      try {
        await api(on ? "PUT" : "DELETE", itemPath(c.id));
        if (c.kind === "favourites") {
          item.favourite = on;
          item.syncHeart?.();
        }
        toast(on ? `Saved to ${c.name}.` : `Removed from ${c.name}.`);
      } catch (err) {
        box.checked = !on;
        toast(errorText(err, "Could not change that."));
      } finally {
        box.disabled = false;
      }
    });
    return el(
      "label",
      { className: "check" },
      box,
      el("span", {}, c.name),
      el(
        "span",
        { className: "muted small" },
        c.can_add
          ? kind === "recipe"
            ? plural(c.recipe_count, "recipe")
            : plural(c.count, "video")
          : `Like a ${kind} to add it`,
      ),
    );
  }

  load();
}

// --- moods ------------------------------------------------------------------------------


function ruleLabel(rule) {
  return rule.entity_type === "tag" ? `#${rule.name}` : rule.name;
}

export function openMoods({ openFeed, openRecipes, videos = true }) {
  videosOn = videos !== false;
  // Laid out like Collections: a tile per mood with the thumbnail of its most popular
  // video (or recipe), its counts, and a button to edit it.
  const grid = el("div", { className: "tiles" }, loading());
  const body = el(
    "div",
    { className: "library" },
    grid,
    el("button", { type: "button", className: "button primary", onClick: () => openMoodEditor(null, reopen) }, "New mood"),
    el(
      "p",
      { className: "muted small" },
      videosOn
        ? "A mood gathers videos and recipes by creator and tag, or everything except them."
        : "A mood gathers recipes by creator and tag, or everything except them.",
    ),
  );
  const overlay = openOverlay({ title: "Moods", body });

  function reopen() {
    openMoods({ openFeed, openRecipes, videos: videosOn });
  }

  function go(filter) {
    overlay.close();
    openFeed(filter);
  }

  function goRecipes(filter) {
    overlay.close();
    (openRecipes || openFeed)(filter);
  }

  function tile(mood) {
    const videoCount = videosOn ? mood.count : 0;
    const recipesOnly = !videosOn || (!videoCount && mood.recipe_count);
    const filter = `mood:${mood.id}`;
    const counts = [
      videosOn && (videoCount || !mood.recipe_count) ? plural(videoCount, "video") : null,
      !videosOn && !mood.recipe_count ? plural(0, "recipe") : null,
      mood.recipe_count ? plural(mood.recipe_count, "recipe") : null,
    ].filter(Boolean);
    const view = viewSummary("mood", mood.feed_sort, mood.new_only);
    const fallback = mood.icon || (mood.kind === "following" ? "@" : "□");
    const open = el(
      "button",
      { type: "button", className: "tile-open", onClick: () => (recipesOnly ? goRecipes(filter) : go(filter)) },
      cover(mood.cover_url, fallback),
      el("span", { className: "tile-name" }, mood.name),
      el("span", { className: "muted small" }, counts.join(" · ")),
      el("span", { className: "muted small tile-rules" }, moodSummary(mood)),
      view ? el("span", { className: "muted small tile-view" }, view) : null,
    );
    const node = el("div", { className: "tile" }, open);
    if (videoCount && mood.recipe_count) {
      node.append(
        el(
          "button",
          { type: "button", className: "button small tile-recipes", onClick: () => goRecipes(filter) },
          plural(mood.recipe_count, "recipe"),
        ),
      );
    }
    node.append(
      el(
        "button",
        {
          type: "button",
          className: "tile-edit",
          "aria-label": `Edit ${mood.name}`,
          onClick: () => {
            overlay.close();
            openMoodEditor(mood, reopen);
          },
        },
        "⋯",
      ),
    );
    return node;
  }

  (async () => {
    try {
      const moods = await api("GET", "/moods");
      if (!moods.length) {
        grid.replaceChildren(el("p", { className: "muted" }, "No moods yet. Make one, e.g. Comfort food with #curry and #pie."));
        return;
      }
      grid.replaceChildren(...moods.map(tile));
    } catch (err) {
      grid.replaceChildren(el("p", { className: "error" }, errorText(err, "Could not load your moods.")));
    }
  })();
  return overlay;
}

/** Choose one of your moods, from tiles like the Moods and Collections screens.
 * onPick(mood) runs with the chosen one; currentId is marked as chosen. */
export function openMoodPicker({ title = "Choose a mood", intro = null, currentId = null, videos = true, onPick, onClose }) {
  videosOn = videos !== false;
  const grid = el("div", { className: "tiles" }, loading());
  const body = el("div", { className: "library" }, intro ? el("p", { className: "muted small" }, intro) : null, grid);
  const overlay = openOverlay({ title, body, onClose });
  (async () => {
    try {
      const moods = await api("GET", "/moods");
      if (!moods.length) {
        grid.replaceChildren(el("p", { className: "muted" }, "No moods yet. Make one in Moods first."));
        return;
      }
      grid.replaceChildren(
        ...moods.map((mood) => {
          const counts = [
            videosOn ? plural(mood.count, "video") : null,
            mood.recipe_count ? plural(mood.recipe_count, "recipe") : null,
          ].filter(Boolean);
          return el(
            "div",
            { className: mood.id === currentId ? "tile picked" : "tile" },
            el(
              "button",
              {
                type: "button",
                className: "tile-open",
                onClick: async () => {
                  await onPick(mood); // saved before closing, so whatever opens next sees it
                  overlay.close();
                },
              },
              cover(mood.cover_url, mood.icon || (mood.kind === "following" ? "@" : "□")),
              el("span", { className: "tile-name" }, mood.name),
              el("span", { className: "muted small" }, counts.join(" · ")),
              el("span", { className: "muted small tile-rules" }, moodSummary(mood)),
            ),
          );
        }),
      );
    } catch (err) {
      grid.replaceChildren(el("p", { className: "error" }, errorText(err, "Could not load your moods.")));
    }
  })();
  return overlay;
}

/** "#curry, Andy Cooks", "Everything except #curry", or a hint when it has no rules. */
function moodSummary(mood) {
  const names = mood.rules.map(ruleLabel).join(", ");
  if (mood.mode === "exclude") return names ? `Everything except ${names}` : "Everything";
  if (names) return names;
  return mood.kind === "following" ? "Creators you follow show up here" : "No creators or tags yet";
}

function openMoodEditor(mood, done) {
  const rules = new Map((mood?.rules || []).map((r) => [`${r.entity_type}:${r.entity_id}`, r]));
  const name = el("input", { value: mood?.name || "", maxLength: 60, required: true, placeholder: "Comfort food" });
  const icon = el("input", { value: mood?.icon || "", maxLength: 16, placeholder: "Optional", className: "icon-input" });
  const chosen = el("div", { className: "chips" });
  const search = el("input", { type: "search", placeholder: "Find a tag or creator", autocomplete: "off" });
  const results = el("div", { className: "chips results" });
  const error = el("p", { className: "error", role: "alert" });
  const settings = feedSettings({ kind: "mood", sort: mood?.feed_sort || "popular", newOnly: mood ? mood.new_only : DEFAULT_NEW_ONLY.mood });
  const mode = el(
    "select",
    { "aria-label": "Which videos and recipes" },
    el("option", { value: "include", selected: mood?.mode !== "exclude" }, "Only these creators and tags"),
    el("option", { value: "exclude", selected: mood?.mode === "exclude" }, "Everything except these"),
  );

  function renderChosen() {
    if (!rules.size) {
      chosen.replaceChildren(el("span", { className: "muted small" }, "Add tags and creators below."));
      return;
    }
    chosen.replaceChildren(
      ...[...rules.values()].map((rule) =>
        el(
          "button",
          {
            type: "button",
            className: `chip chip-${rule.entity_type} chip-remove`,
            "aria-label": `Remove ${ruleLabel(rule)}`,
            onClick: () => {
              rules.delete(`${rule.entity_type}:${rule.entity_id}`);
              renderChosen();
              find();
            },
          },
          `${ruleLabel(rule)} ×`,
        ),
      ),
    );
  }

  let timer = null;
  let seq = 0;
  async function find() {
    const q = search.value.trim();
    const mine = ++seq;
    try {
      const [tags, creators] = await Promise.all([
        api("GET", `/tags?limit=15&q=${encodeURIComponent(q)}`),
        api("GET", `/creators?limit=8&q=${encodeURIComponent(q)}`),
      ]);
      if (mine !== seq) return;
      const found = [...creators, ...tags].filter((e) => !rules.has(`${e.entity_type}:${e.id}`));
      results.replaceChildren(
        ...(found.length ? found : []).map((e) =>
          el(
            "button",
            {
              type: "button",
              className: `chip chip-${e.entity_type}`,
              onClick: () => {
                rules.set(`${e.entity_type}:${e.id}`, { entity_type: e.entity_type, entity_id: e.id, name: e.name });
                renderChosen();
                find();
              },
            },
            `${e.entity_type === "tag" ? "#" : "@"}${e.entity_type === "tag" ? e.name : e.handle || e.name}`,
            el("span", { className: "chip-count" }, formatCount((videosOn ? e.video_count : 0) + (e.recipe_count || 0))),
          ),
        ),
      );
      if (!found.length) results.append(el("span", { className: "muted small" }, q ? "Nothing matches." : "Nothing to add."));
    } catch {
      results.replaceChildren(el("span", { className: "error" }, "Search failed."));
    }
  }
  search.addEventListener("input", () => {
    clearTimeout(timer);
    timer = setTimeout(find, 200);
  });

  // Following is built in: it holds the creators you follow, so only its icon and how
  // it's shown can change, and it can't be deleted.
  const following = mood?.kind === "following";
  const save = el("button", { type: "submit", className: "button primary" }, mood ? "Save" : "Create mood");
  const form = following
    ? el(
        "form",
        { className: "form mood-editor" },
        el("label", {}, "Icon", icon),
        el("h3", {}, "In this mood"),
        el("p", { className: "muted small" }, mood.rules.length ? moodSummary(mood) : "Nobody yet."),
        el("p", { className: "muted small" }, "Follow or unfollow a creator from the info sheet: tap their name."),
        el("h3", {}, "Showing"),
        settings,
        save,
        error,
      )
    : el(
        "form",
        { className: "form mood-editor" },
        el("div", { className: "form-row" }, el("label", { className: "grow" }, "Name", name), el("label", {}, "Icon", icon)),
        el("label", {}, "In this mood", mode),
        chosen,
        el("label", {}, "Add", search),
        results,
        el("h3", {}, "Showing"),
        settings,
        save,
        error,
      );
  if (mood && !following) {
    const remove = el(
      "button",
      {
        type: "button",
        className: "button danger",
        onClick: async () => {
          if (!confirmTwice(remove, `Delete ${mood.name}?`)) return;
          try {
            await api("DELETE", `/moods/${mood.id}`);
            toast(`Deleted ${mood.name}.`);
            done();
          } catch (err) {
            error.textContent = errorText(err, "Could not delete it.");
          }
        },
      },
      "Delete mood",
    );
    form.append(remove);
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    error.textContent = "";
    const body = following
      ? { icon: icon.value.trim(), ...settings.value() }
      : {
          name: name.value.trim(),
          icon: icon.value.trim(),
          mode: mode.value,
          rules: [...rules.values()].map((r) => ({ entity_type: r.entity_type, entity_id: r.entity_id })),
          ...settings.value(),
        };
    save.disabled = true;
    try {
      if (mood) await api("PATCH", `/moods/${mood.id}`, body);
      else await api("POST", "/moods", body);
      toast(mood ? "Saved." : `Created ${body.name}.`);
      done();
    } catch (err) {
      error.textContent = errorText(err, "Could not save the mood.");
    } finally {
      save.disabled = false;
    }
  });

  openOverlay({ title: mood ? `Edit ${mood.name}` : "New mood", body: form });
  if (following) return;
  renderChosen();
  find();
}

// --- taste ------------------------------------------------------------------------------

export function openTaste({ openFeed, videos = true }) {
  videosOn = videos !== false;
  const creators = el("div", { className: "taste-list" }, loading());
  const tags = el("div", { className: "taste-list" }, loading());
  const hidden = el("div", { className: "taste-list" });
  const hiddenHead = el("h3", {}, "Hidden");
  // Obsession mode history: creators by how many times they've been picked.
  const obsessions = el("div", { className: "taste-list" });
  const obsessionsHead = el("h3", { hidden: true }, "Obsessions");
  const body = el(
    "div",
    { className: "library" },
    el("p", { className: "muted small" }, "Likes raise a creator and every tag; dislikes only count against the creator. Hide one to keep it out of your feed and moods."),
    el("h3", {}, "Creators"),
    creators,
    el("h3", {}, "Tags"),
    tags,
    hiddenHead,
    hidden,
    obsessionsHead,
    obsessions,
  );
  const overlay = openOverlay({ title: "Taste", body });

  function go(filter) {
    overlay.close();
    openFeed(filter);
  }

  async function setHidden(type, id, hide) {
    try {
      await api(hide ? "PUT" : "DELETE", `/hidden/${type}/${id}`);
      toast(hide ? "Hidden from your feed." : "Showing again.");
      load();
    } catch (err) {
      toast(errorText(err, "Could not change that."));
    }
  }

  function row(type, s) {
    const label = type === "tag" ? `#${s.name}` : s.name;
    const counts = type === "tag" ? plural(s.likes, "like") : `${plural(s.likes, "like")}, ${plural(s.dislikes, "dislike")}`;
    const bar = el("span", { className: "score-bar" }, el("span", { className: "score-fill" }));
    bar.firstChild.style.width = `${Math.round(s.score * 100)}%`;
    return el(
      "div",
      { className: `taste-row${s.hidden ? " is-hidden" : ""}` },
      el(
        "button",
        { type: "button", className: "taste-open", onClick: () => go(`${type}:${s.entity_id}`) },
        el("span", { className: "taste-name" }, label),
        el("span", { className: "muted small" }, counts),
        bar,
      ),
      el(
        "button",
        { type: "button", className: "button small", onClick: () => setHidden(type, s.entity_id, !s.hidden) },
        s.hidden ? "Show" : "Hide",
      ),
    );
  }

  function obsessionRow(o) {
    return el(
      "div",
      { className: "taste-row" },
      el(
        "button",
        { type: "button", className: "taste-open", onClick: () => go(`creator:${o.creator_id}`) },
        el("span", { className: "taste-name" }, o.name),
        el("span", { className: "taste-times", title: plural(o.times, "time") }, `${o.times}x`),
        el("span", { className: "taste-when muted small" }, `Picked ${plural(o.times, "time")}, last on ${formatDate(o.last_at)}`),
      ),
    );
  }

  async function load() {
    try {
      const [c, t, h, o] = await Promise.all([
        api("GET", "/scores?type=creator&limit=50"),
        api("GET", "/scores?type=tag&limit=50"),
        api("GET", "/hidden"),
        api("GET", "/experiments/obsessions").catch(() => []),
      ]);
      creators.replaceChildren(...(c.length ? c.map((s) => row("creator", s)) : [el("p", { className: "muted" }, videosOn ? "Like or dislike some videos or recipes to see your creators." : "Like or dislike some recipes to see your creators.")]));
      tags.replaceChildren(...(t.length ? t.map((s) => row("tag", s)) : [el("p", { className: "muted" }, videosOn ? "Like some videos or recipes to see your tags." : "Like some recipes to see your tags.")]));
      hiddenHead.hidden = !h.length;
      hidden.replaceChildren(
        ...h.map((x) =>
          el(
            "div",
            { className: "taste-row is-hidden" },
            el("span", { className: "taste-name" }, x.entity_type === "tag" ? `#${x.name}` : x.name),
            el("button", { type: "button", className: "button small", onClick: () => setHidden(x.entity_type, x.entity_id, false) }, "Show"),
          ),
        ),
      );
      obsessionsHead.hidden = !o.length;
      obsessions.replaceChildren(...o.map(obsessionRow));
    } catch (err) {
      creators.replaceChildren(el("p", { className: "error" }, errorText(err, "Could not load your taste.")));
      tags.replaceChildren();
    }
  }

  load();
}

// --- search -------------------------------------------------------------------------------

/** The filter string for a search: 'search:c12,t3,t5' (',all' with watched ones too). */
export function searchFilter(picked, newOnly) {
  const creator = picked.find((e) => e.entity_type === "creator");
  const parts = [
    ...(creator ? [`c${creator.id}`] : []),
    ...picked.filter((e) => e.entity_type === "tag").map((e) => `t${e.id}`),
  ];
  if (!newOnly) parts.push("all");
  return `search:${parts.join(",")}`;
}

/** Search creators and tags by name (only ones on videos or recipes the viewer can see).
 * Tap to pick one creator and any number of tags, then Show opens a feed of what has all
 * of them: only new ones (unwatched videos, unjudged recipes) unless Only new is off.
 * Before you type, the ones with the most come first. */
export function openSearch({ openFeed, openRecipes, videos = true, inRecipes = false }) {
  const input = el("input", {
    type: "search",
    placeholder: videos ? "A creator or a tag" : "An author or a tag",
    autocomplete: "off",
    spellcheck: false,
    enterKeyHint: "search",
    "aria-label": "Search creators and tags",
  });
  const picks = el("div", { className: "chips search-picks" });
  const creators = el("div", { className: "taste-list" });
  const tags = el("div", { className: "taste-list" });
  const creatorHead = el("h3", {}, videos ? "Creators" : "Authors");
  const tagHead = el("h3", {}, "Tags");
  const status = el("p", { className: "muted small" }, "Searching...");
  const newOnly = el("input", { type: "checkbox", role: "switch", checked: true });
  const show = el("button", { type: "button", className: "button primary", disabled: true, onClick: () => open() }, "Show");
  const footer = el(
    "div",
    { className: "search-footer" },
    el(
      "label",
      { className: "toggle" },
      el(
        "span",
        {},
        el("span", { className: "toggle-label" }, "Only new"),
        el("span", { className: "muted small" }, videos ? "Leave out videos you've watched and recipes you've judged" : "Leave out recipes you've judged"),
      ),
      newOnly,
    ),
    show,
  );
  const hint = el("p", { className: "muted small" }, `Pick ${videos ? "a creator" : "an author"} and any number of tags: you'll see what has all of them.`);
  const body = el(
    "div",
    { className: "library search-sheet" },
    input,
    picks,
    hint,
    status,
    creatorHead,
    creators,
    tagHead,
    tags,
    footer,
  );
  const overlay = openOverlay({ title: "Search", body });

  // What's picked, in the order picked (at most one creator).
  let picked = [];
  const key = (e) => `${e.entity_type}:${e.id}`;
  const isPicked = (e) => picked.some((p) => key(p) === key(e));

  function counts(e) {
    const parts = [];
    if (videos && e.video_count) parts.push(plural(e.video_count, "video"));
    if (e.recipe_count) parts.push(plural(e.recipe_count, "recipe"));
    return parts.join(", ");
  }

  const label = (e) => (e.entity_type === "tag" ? `#${e.name}` : e.name);

  function toggle(e) {
    if (isPicked(e)) picked = picked.filter((p) => key(p) !== key(e));
    else if (e.entity_type === "tag" && picked.filter((p) => p.entity_type === "tag").length >= 10) {
      toast("That's as many tags as one search takes.");
    } else {
      // One creator at a time: a new one takes the place of the last.
      if (e.entity_type === "creator") picked = picked.filter((p) => p.entity_type !== "creator");
      picked.push(e);
    }
    renderPicks();
  }

  function renderPicks() {
    picks.replaceChildren(
      ...picked.map((e) =>
        el(
          "button",
          { type: "button", className: "chip chip-remove pick-chip", "aria-label": `Remove ${label(e)}`, onClick: () => toggle(e) },
          label(e),
          el("span", { className: "muted", "aria-hidden": "true" }, "x"),
        ),
      ),
    );
    picks.hidden = !picked.length;
    hint.hidden = Boolean(picked.length);
    show.disabled = !picked.length;
    for (const button of body.querySelectorAll(".taste-open")) {
      const on = picked.some((p) => key(p) === button.dataset.key);
      button.classList.toggle("selected", on);
      button.setAttribute("aria-pressed", String(on));
    }
  }

  function open() {
    if (!picked.length) return;
    const filter = searchFilter(picked, newOnly.checked);
    overlay.close();
    // Videos unless you're on the recipes, they're off, or what's picked has no videos.
    const hasVideos = videos && picked.every((e) => e.video_count > 0);
    const hasRecipes = picked.every((e) => e.recipe_count > 0);
    if (!hasVideos || (inRecipes && hasRecipes)) openRecipes(filter);
    else openFeed(filter);
  }

  function row(e) {
    const handle = e.entity_type === "creator" && e.handle && e.handle !== e.name ? ` @${e.handle}` : "";
    return el(
      "button",
      { type: "button", className: "taste-open search-row", "data-key": key(e), "aria-pressed": "false", onClick: () => toggle(e) },
      el("span", { className: "taste-name" }, label(e), el("span", { className: "muted" }, handle)),
      el("span", { className: "muted small" }, counts(e)),
    );
  }

  let timer = null;
  let seq = 0;
  let first = null;
  async function find() {
    const q = input.value.trim().replace(/^[@#]/, "");
    const mine = ++seq;
    try {
      const [foundCreators, foundTags] = await Promise.all([
        api("GET", `/creators?limit=10&q=${encodeURIComponent(q)}`),
        api("GET", `/tags?limit=15&q=${encodeURIComponent(q)}`),
      ]);
      if (mine !== seq) return;
      creators.replaceChildren(...foundCreators.map(row));
      tags.replaceChildren(...foundTags.map(row));
      first = foundCreators[0] || foundTags[0] || null;
      creatorHead.hidden = !foundCreators.length;
      tagHead.hidden = !foundTags.length;
      status.hidden = Boolean(foundCreators.length || foundTags.length);
      status.textContent = q ? "Nothing matches." : "Nothing to search yet.";
      renderPicks();
    } catch (err) {
      if (mine !== seq) return;
      status.hidden = false;
      status.textContent = errorText(err, "Search failed.");
    }
  }
  input.addEventListener("input", () => {
    clearTimeout(timer);
    timer = setTimeout(find, 200);
  });
  // Enter picks the first result (and clears the box for the next); on an empty box it
  // shows what's picked.
  input.addEventListener("keydown", (event) => {
    if (event.key !== "Enter") return;
    event.preventDefault();
    if (input.value.trim() && first) {
      if (!isPicked(first)) toggle(first);
      input.value = "";
      clearTimeout(timer);
      find();
    } else {
      open();
    }
  });
  renderPicks();
  find();
  setTimeout(() => input.focus(), 60);
}
