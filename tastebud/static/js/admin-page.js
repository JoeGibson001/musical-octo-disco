// The advanced admin page (/admin): videos, tags, creators, users with the sources each
// one can see, sources (URL suffixes, proxy) and the importer (schedule, rate limits,
// plugins). Imports and watches are in the app's request panel (menu > Requests).
// Like and dislike counts here are from Tastebud's users, not the source sites.
// Super admins see everything. Admins see only the sources they can see themselves, and
// no video tools (videos, tags, creators) if videos are off for their account.

import { api, ApiError } from "./api.js";
import { el, formatCount, formatDate, formatDateTime, formatDuration, foundByText } from "./format.js";
import { toast } from "./sheets.js";

const ALL_TABS = [
  ["videos", "Videos"],
  ["tags", "Tags"],
  ["creators", "Creators"],
  ["recipes", "Recipes"],
  ["users", "Users and access"],
  ["sources", "Sources"],
  ["dates", "Date ideas"],
  ["importer", "Importer"],
  ["storage", "Storage"],
  ["rest", "Time's up"],
];
const VIDEO_TABS = new Set(["videos", "tags", "creators"]);
const SUPER_TABS = new Set(["storage", "rest"]); // super admins only
let TABS = ALL_TABS;

const ALL_ROLE_OPTIONS = [
  ["user", "Standard"],
  ["requester", "Requester"],
  ["admin", "Admin"],
  ["superadmin", "Super admin"],
];
let ROLE_OPTIONS = ALL_ROLE_OPTIONS;
const ROLE_NOTE =
  "Standard: browse, swipe and collections. Requester: also imports, fetches more of a creator or tag, and manages watches. Admin: also this page, for the sources they can see. Super admin: everything.";

const MODE_LABELS = {
  all: "All sources, including new ones",
  all_except: "All sources except the ticked ones",
  only: "Only the ticked sources",
};

const PAGE = 50;
const panel = document.getElementById("panel");
const tabBar = document.querySelector(".ap-tabs");
let sources = [];
let me = null;
let isSuper = false; // super admin: everything
let myVideos = true; // false: videos are off for me (no video tools)

// Filters carried from one tab to another ("videos with this tag").
const videoState = {
  q: "",
  source_id: "",
  status: "",
  sort: "imported",
  order: "desc",
  creator: null, // { id, name }
  tag: null, // { id, name }
};

// --- helpers ---------------------------------------------------------------------------------

function message(err, fallback) {
  return err instanceof ApiError ? err.message : fallback;
}

function query(params) {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== "" && value !== null && value !== undefined) search.set(key, String(value));
  }
  const text = search.toString();
  return text ? `?${text}` : "";
}

function debounce(fn, ms = 300) {
  let timer = null;
  return (...args) => {
    clearTimeout(timer);
    timer = setTimeout(() => fn(...args), ms);
  };
}

/** A button that needs a second press within 4 seconds. */
function confirmButton(label, confirmLabel, action, className = "button small danger") {
  const button = el("button", { type: "button", className }, label);
  button.addEventListener("click", async () => {
    if (button.dataset.armed !== "1") {
      button.dataset.armed = "1";
      button.textContent = confirmLabel;
      setTimeout(() => {
        button.dataset.armed = "";
        button.textContent = label;
      }, 4000);
      return;
    }
    button.disabled = true;
    try {
      await action();
    } finally {
      button.disabled = false;
    }
  });
  return button;
}

function select(options, value, onChange, label) {
  const node = el(
    "select",
    { "aria-label": label },
    ...options.map(([v, text]) => el("option", { value: v, selected: String(v) === String(value) }, text)),
  );
  node.addEventListener("change", () => onChange(node.value));
  return node;
}

function orderButton(state, onChange) {
  const button = el("button", { type: "button", className: "button small" });
  const sync = () => {
    button.textContent = state.order === "desc" ? "Descending" : "Ascending";
  };
  sync();
  button.addEventListener("click", () => {
    state.order = state.order === "desc" ? "asc" : "desc";
    sync();
    onChange();
  });
  return button;
}

function searchBox(state, placeholder, onChange) {
  const input = el("input", { type: "search", placeholder, value: state.q, "aria-label": placeholder });
  input.addEventListener(
    "input",
    debounce(() => {
      state.q = input.value.trim();
      onChange();
    }),
  );
  return input;
}

function switchInput(checked, label, onChange) {
  const input = el("input", { type: "checkbox", role: "switch", checked, "aria-label": label });
  input.addEventListener("change", async () => {
    input.disabled = true;
    try {
      await onChange(input.checked);
    } catch (err) {
      input.checked = !input.checked;
      toast(message(err, "Could not save."));
    } finally {
      input.disabled = false;
    }
  });
  return el("label", { className: "toggle mini", title: label }, input);
}

/** replaceChildren, skipping null children (optional buttons). */
function setChildren(node, ...children) {
  node.replaceChildren(...children.filter((c) => c !== null && c !== undefined));
}

function plural(n, word) {
  return `${n} ${word}${n === 1 ? "" : "s"}`;
}

function stat(label, value) {
  return el("span", {}, `${label} `, el("b", {}, value));
}

function sourceOptions(first) {
  return [["", first], ...sources.map((s) => [String(s.id), s.name])];
}

// --- tabs -------------------------------------------------------------------------------------

function currentTab() {
  const name = location.hash.replace(/^#/, "");
  return TABS.some(([key]) => key === name) ? name : TABS[0][0];
}

function renderTabs() {
  const active = currentTab();
  tabBar.replaceChildren(
    ...TABS.map(([key, label]) =>
      el(
        "button",
        {
          type: "button",
          className: "ap-tab",
          role: "tab",
          "aria-selected": key === active ? "true" : "false",
          onClick: () => {
            location.hash = key;
          },
        },
        label,
      ),
    ),
  );
}

function show() {
  renderTabs();
  const tab = currentTab();
  if (tab === "videos") renderVideos();
  else if (tab === "tags") renderTags();
  else if (tab === "creators") renderCreators();
  else if (tab === "recipes") renderRecipes();
  else if (tab === "sources") renderSources();
  else if (tab === "importer") renderImporter();
  else if (tab === "storage") renderStorage();
  else if (tab === "rest") renderRestMessages();
  else if (tab === "dates") renderDates();
  else renderUsers();
  window.scrollTo(0, 0);
}

function openVideosWith(filter) {
  Object.assign(videoState, { q: "", source_id: "", status: "", creator: null, tag: null }, filter);
  if (location.hash === "#videos") show();
  else location.hash = "videos";
}

// --- videos -----------------------------------------------------------------------------------

function renderVideos() {
  const state = videoState;
  const list = el("div", { className: "ap-list" });
  const count = el("p", { className: "ap-count" });
  const more = el("div", { className: "ap-more" });
  let offset = 0;
  let total = 0;
  const showCount = () => {
    count.textContent = plural(total, "video");
  };
  const dropOne = () => {
    total -= 1;
    offset -= 1;
    showCount();
  };

  async function load(reset = true) {
    if (reset) {
      offset = 0;
      list.replaceChildren(el("p", { className: "muted" }, "Loading..."));
    }
    try {
      const page = await api(
        "GET",
        `/admin/videos${query({
          q: state.q,
          source_id: state.source_id,
          status: state.status,
          creator_id: state.creator?.id,
          tag_id: state.tag?.id,
          sort: state.sort,
          order: state.order,
          offset,
          limit: PAGE,
        })}`,
      );
      if (reset) list.replaceChildren();
      list.append(...page.items.map(videoRow));
      offset += page.items.length;
      total = page.total;
      showCount();
      more.replaceChildren(
        offset < page.total
          ? el("button", { type: "button", className: "button", onClick: () => load(false) }, "Load more")
          : "",
      );
      if (!page.total) list.replaceChildren(el("p", { className: "muted" }, "No videos match."));
    } catch (err) {
      list.replaceChildren(el("p", { className: "error" }, message(err, "Could not load videos.")));
    }
  }

  const filters = el("div", { className: "ap-chips" });
  function syncFilters() {
    const chips = [];
    for (const key of ["creator", "tag"]) {
      if (!state[key]) continue;
      chips.push(
        el(
          "button",
          {
            type: "button",
            className: "ap-chip active",
            onClick: () => {
              state[key] = null;
              syncFilters();
              load();
            },
            "aria-label": `Remove the ${key} filter`,
          },
          `${key === "creator" ? "Creator" : "Tag"}: ${state[key].name}`,
          el("span", { "aria-hidden": "true" }, " x"),
        ),
      );
    }
    filters.replaceChildren(...chips);
  }
  syncFilters();

  function filterBy(key, value) {
    state[key] = value;
    syncFilters();
    load();
  }

  function videoRow(v) {
    const row = el("div", { className: `ap-row${v.status === "hidden" ? " is-hidden" : ""}` });
    const body = el("div", { className: "ap-body" });

    function fill(video) {
      row.className = `ap-row${video.status === "hidden" ? " is-hidden" : ""}`;
      const meta = [
        video.creator_id
          ? el(
              "button",
              { type: "button", className: "ap-link", onClick: () => filterBy("creator", { id: video.creator_id, name: video.creator_name }) },
              video.creator_name,
            )
          : el("span", {}, "No creator"),
        el("span", {}, video.source_name),
        video.published_at ? el("span", {}, `Published ${formatDate(video.published_at)}`) : null,
        el("span", {}, `Imported ${formatDate(video.imported_at)}`),
        video.duration_s ? el("span", {}, formatDuration(video.duration_s)) : null,
        video.found_by ? el("span", { className: "ap-found" }, `Found by ${foundByText(video.found_by)}`) : null,
        video.status !== "ready" ? el("span", { className: "badge" }, video.status) : null,
      ];
      const tags = video.tags.length
        ? video.tags.map((t) =>
            el("button", { type: "button", className: "ap-chip", onClick: () => filterBy("tag", t) }, `#${t.name}`),
          )
        : [el("span", { className: "muted small" }, "No tags")];
      body.replaceChildren(
        el("div", { className: "ap-name" }, video.title || "(no title)"),
        el("div", { className: "ap-meta" }, ...meta),
        el("div", { className: "ap-chips" }, ...tags),
        el(
          "div",
          { className: "ap-stats" },
          stat("User likes", video.user_likes),
          stat("User dislikes", video.user_dislikes),
          stat("Views", formatCount(video.view_count) || "-"),
          stat("Site likes", formatCount(video.like_count) || "-"),
          stat("Popularity", video.popularity === null ? "-" : video.popularity.toFixed(2)),
        ),
      );
      actions.replaceChildren(
        el("button", { type: "button", className: "button small", onClick: () => edit(video) }, "Edit"),
        el(
          "button",
          {
            type: "button",
            className: "button small",
            onClick: async () => {
              try {
                const next = video.status === "hidden" ? "ready" : "hidden";
                const saved = await api("PATCH", `/admin/videos/${video.id}`, { status: next });
                toast(next === "hidden" ? "Hidden from every feed." : "Back in the feeds.");
                fill(saved);
              } catch (err) {
                toast(message(err, "Could not change it."));
              }
            },
          },
          video.status === "hidden" ? "Unhide" : "Hide",
        ),
        confirmButton("Delete", "Delete for good?", async () => {
          try {
            await api("DELETE", `/admin/videos/${video.id}`);
            toast("Deleted, with its files. Watches won't fetch it again.");
            row.remove();
            dropOne();
          } catch (err) {
            toast(message(err, "Could not delete it."));
          }
        }),
      );
    }

    function edit(video) {
      const title = el("input", { type: "text", value: video.title, maxLength: 1024 });
      const tags = el("input", {
        type: "text",
        value: video.tags.map((t) => t.name).join(", "),
        placeholder: "pasta, quick dinner, vegetarian",
      });
      const error = el("p", { className: "error", role: "alert" });
      const form = el(
        "form",
        { className: "ap-edit form" },
        el("label", {}, "Title", title),
        el("label", {}, "Tags (comma separated)", tags),
        error,
        el(
          "div",
          { className: "row-links" },
          el("button", { type: "submit", className: "button small primary" }, "Save"),
          el("button", { type: "button", className: "button small", onClick: () => fill(video) }, "Cancel"),
        ),
      );
      form.addEventListener("submit", async (event) => {
        event.preventDefault();
        error.textContent = "";
        try {
          const saved = await api("PATCH", `/admin/videos/${video.id}`, {
            title: title.value,
            tags: tags.value.split(",").map((t) => t.trim()).filter(Boolean),
          });
          toast("Saved.");
          fill(saved);
        } catch (err) {
          error.textContent = message(err, "Could not save.");
        }
      });
      body.append(form);
      title.focus();
    }

    const actions = el("div", { className: "ap-actions" });
    const thumb = v.thumb_url
      ? el("img", { className: "ap-thumb", src: v.thumb_url, alt: "", loading: "lazy" })
      : el("div", { className: "ap-thumb" });
    row.append(thumb, body, actions);
    fill(v);
    return row;
  }

  const bar = el(
    "div",
    { className: "ap-bar" },
    searchBox(state, "Search titles", () => load()),
    select(sourceOptions("All sources"), state.source_id, (v) => {
      state.source_id = v;
      load();
    }, "Source"),
    select(
      [
        ["", "Any status"],
        ["ready", "Ready"],
        ["hidden", "Hidden"],
        ["missing", "Missing file"],
      ],
      state.status,
      (v) => {
        state.status = v;
        load();
      },
      "Status",
    ),
    select(
      [
        ["imported", "Sort: imported"],
        ["published", "Sort: published"],
        ["popularity", "Sort: popularity"],
        ["views", "Sort: site views"],
        ["likes", "Sort: user likes"],
        ["dislikes", "Sort: user dislikes"],
        ["title", "Sort: title"],
      ],
      state.sort,
      (v) => {
        state.sort = v;
        load();
      },
      "Sort",
    ),
    orderButton(state, () => load()),
  );
  panel.replaceChildren(bar, filters, count, list, more);
  load();
}

// --- recipes (CLAUDE.md section 17) ------------------------------------------------------------

const recipeState = { q: "", source_id: "", status: "", sort: "imported", order: "desc" };

function renderRecipes() {
  const state = recipeState;
  const list = el("div", { className: "ap-list" });
  const count = el("p", { className: "ap-count" });
  const more = el("div", { className: "ap-more" });
  let offset = 0;
  let total = 0;
  const showCount = () => {
    count.textContent = plural(total, "recipe");
  };

  async function load(reset = true) {
    if (reset) {
      offset = 0;
      list.replaceChildren(el("p", { className: "muted" }, "Loading..."));
    }
    try {
      const page = await api(
        "GET",
        `/admin/recipes${query({
          q: state.q,
          source_id: state.source_id,
          status: state.status,
          sort: state.sort,
          order: state.order,
          offset,
          limit: PAGE,
        })}`,
      );
      if (reset) list.replaceChildren();
      list.append(...page.items.map(recipeRow));
      offset += page.items.length;
      total = page.total;
      showCount();
      more.replaceChildren(
        offset < page.total
          ? el("button", { type: "button", className: "button", onClick: () => load(false) }, "Load more")
          : "",
      );
      if (!page.total) {
        list.replaceChildren(
          el(
            "p",
            { className: "muted" },
            "No recipes match. Add a recipe website in Sources (Imports: Recipes), then watch its sitemap from the app's Requests panel.",
          ),
        );
      }
    } catch (err) {
      list.replaceChildren(el("p", { className: "error" }, message(err, "Could not load recipes.")));
    }
  }

  function recipeRow(r) {
    const row = el("div", { className: "ap-row" });
    const body = el("div", { className: "ap-body" });
    const actions = el("div", { className: "ap-actions" });

    function fill(recipe) {
      row.className = `ap-row${recipe.status === "hidden" ? " is-hidden" : ""}`;
      const rating = recipe.rating_value
        ? `★ ${recipe.rating_value.toFixed(1)} (${formatCount(recipe.rating_count || 0)})`
        : "-";
      body.replaceChildren(
        el("div", { className: "ap-name" }, recipe.title || "(no title)"),
        el(
          "div",
          { className: "ap-meta" },
          el("span", {}, recipe.creator_name || "No author"),
          el("span", {}, recipe.source_name),
          recipe.published_at ? el("span", {}, `Published ${formatDate(recipe.published_at)}`) : null,
          el("span", {}, `Imported ${formatDate(recipe.imported_at)}`),
          recipe.status !== "ready" ? el("span", { className: "badge" }, recipe.status) : null,
        ),
        el(
          "div",
          { className: "ap-chips" },
          ...(recipe.tags.length
            ? recipe.tags.map((t) => el("span", { className: "ap-chip", title: t.kind }, `#${t.name}`))
            : [el("span", { className: "muted small" }, "No tags")]),
        ),
        el(
          "div",
          { className: "ap-stats" },
          stat("User likes", recipe.user_likes),
          stat("User dislikes", recipe.user_dislikes),
          stat("Rating", rating),
          stat("Comments", formatCount(recipe.comment_count) || "-"),
          stat("Popularity", recipe.popularity === null ? "-" : recipe.popularity.toFixed(2)),
        ),
      );
      actions.replaceChildren(
        el(
          "button",
          {
            type: "button",
            className: "button small",
            onClick: async () => {
              try {
                const next = recipe.status === "hidden" ? "ready" : "hidden";
                const saved = await api("PATCH", `/admin/recipes/${recipe.id}`, { status: next });
                toast(next === "hidden" ? "Hidden from every feed." : "Back in the feeds.");
                fill(saved);
              } catch (err) {
                toast(message(err, "Could not change it."));
              }
            },
          },
          recipe.status === "hidden" ? "Unhide" : "Hide",
        ),
        confirmButton("Delete", "Delete for good?", async () => {
          try {
            await api("DELETE", `/admin/recipes/${recipe.id}`);
            toast("Deleted, with its photo. Watches won't fetch it again.");
            row.remove();
            total -= 1;
            offset -= 1;
            showCount();
          } catch (err) {
            toast(message(err, "Could not delete it."));
          }
        }),
      );
    }

    const thumb = r.thumb_url
      ? el("img", { className: "ap-thumb ap-thumb-wide", src: r.thumb_url, alt: "", loading: "lazy" })
      : el("div", { className: "ap-thumb ap-thumb-wide" });
    row.append(thumb, body, actions);
    fill(r);
    return row;
  }

  const recipeSources = sources.filter((s) => s.kind === "recipe");
  const bar = el(
    "div",
    { className: "ap-bar" },
    searchBox(state, "Search titles", () => load()),
    select(
      [["", "All recipe sites"], ...recipeSources.map((s) => [String(s.id), s.name])],
      state.source_id,
      (v) => {
        state.source_id = v;
        load();
      },
      "Source",
    ),
    select(
      [
        ["", "Any status"],
        ["ready", "Ready"],
        ["hidden", "Hidden"],
      ],
      state.status,
      (v) => {
        state.status = v;
        load();
      },
      "Status",
    ),
    select(
      [
        ["imported", "Sort: imported"],
        ["popularity", "Sort: popularity"],
        ["rating", "Sort: site rating"],
        ["likes", "Sort: user likes"],
        ["dislikes", "Sort: user dislikes"],
        ["title", "Sort: title"],
      ],
      state.sort,
      (v) => {
        state.sort = v;
        load();
      },
      "Sort",
    ),
    orderButton(state, () => load()),
  );
  panel.replaceChildren(bar, count, list, more);
  load();
}

// --- tags and creators share a list with selection and merging ---------------------------------

function entityTab({ kind, path, sorts, searchLabel, extraFilters = () => [], rowBody, mergeNote, top }) {
  const state = { q: "", sort: "likes", order: "desc", hidden: "", source_id: "" };
  const list = el("div", { className: "ap-list" });
  const count = el("p", { className: "ap-count" });
  const more = el("div", { className: "ap-more" });
  const mergeBar = el("div", { className: "ap-merge", hidden: true });
  const selected = new Map(); // id -> item
  let offset = 0;
  let total = 0;
  const showCount = () => {
    count.textContent = `${plural(total, kind)}. Likes and dislikes are from Tastebud users.`;
  };
  const dropOne = () => {
    total -= 1;
    offset -= 1;
    showCount();
  };

  async function load(reset = true) {
    if (reset) {
      offset = 0;
      selected.clear();
      syncMerge();
      list.replaceChildren(el("p", { className: "muted" }, "Loading..."));
    }
    try {
      const page = await api(
        "GET",
        `${path}${query({
          q: state.q,
          sort: state.sort,
          order: state.order,
          hidden: state.hidden,
          source_id: state.source_id,
          offset,
          limit: PAGE,
        })}`,
      );
      if (reset) list.replaceChildren();
      list.append(...page.items.map(row));
      offset += page.items.length;
      total = page.total;
      showCount();
      more.replaceChildren(
        offset < page.total
          ? el("button", { type: "button", className: "button", onClick: () => load(false) }, "Load more")
          : "",
      );
      if (!page.total) list.replaceChildren(el("p", { className: "muted" }, `No ${kind}s match.`));
    } catch (err) {
      list.replaceChildren(el("p", { className: "error" }, message(err, `Could not load ${kind}s.`)));
    }
  }

  function syncMerge() {
    mergeBar.hidden = selected.size < 2;
    if (mergeBar.hidden) return;
    const items = [...selected.values()];
    const keep = select(
      items.map((i) => [String(i.id), `Keep ${i.name}`]),
      items[0].id,
      () => {},
      `The ${kind} to keep`,
    );
    setChildren(mergeBar, 
      el("span", {}, `Merge ${items.length} ${kind}s:`),
      keep,
      confirmButton("Merge", "Merge them?", async () => {
        const target = Number(keep.value);
        try {
          await api("POST", `${path}/merge`, {
            target_id: target,
            source_ids: items.map((i) => i.id).filter((id) => id !== target),
          });
          toast(`Merged into ${items.find((i) => i.id === target).name}.`);
          load();
          top?.refresh?.();
        } catch (err) {
          toast(message(err, "Could not merge."));
        }
      }, "button small primary"),
      el("button", { type: "button", className: "button small", onClick: () => {
        selected.clear();
        list.querySelectorAll(".ap-check").forEach((c) => {
          c.checked = false;
          c.closest(".ap-row")?.classList.remove("selected");
        });
        syncMerge();
      } }, "Clear"),
      mergeNote ? el("span", { className: "muted small" }, mergeNote) : null,
    );
  }

  function row(item) {
    const node = el("div", { className: `ap-row${item.is_hidden ? " is-hidden" : ""}` });
    const check = el("input", { type: "checkbox", className: "ap-check", "aria-label": `Select ${item.name}` });
    check.addEventListener("change", () => {
      if (check.checked) selected.set(item.id, item);
      else selected.delete(item.id);
      node.classList.toggle("selected", check.checked);
      syncMerge();
    });
    const body = el("div", { className: "ap-body" });
    const actions = el("div", { className: "ap-actions" });

    function fill(current) {
      Object.assign(item, current);
      node.className = `ap-row${item.is_hidden ? " is-hidden" : ""}${check.checked ? " selected" : ""}`;
      body.replaceChildren(...rowBody(item, fill));
      setChildren(actions, 
        switchInput(!item.is_hidden, item.is_hidden ? `Hidden from every feed` : `Shown in feeds`, async (shown) => {
          const saved = await api("PATCH", `${path}/${item.id}`, { is_hidden: !shown });
          toast(shown ? `${item.name} is back in the feeds.` : `${item.name} is hidden from every feed.`);
          fill(saved);
        }),
        el("button", { type: "button", className: "button small", onClick: () => rename() }, "Rename"),
        el("button", { type: "button", className: "button small", onClick: () => openVideosWith({ [kind]: { id: item.id, name: item.name } }) }, "Videos"),
        kind === "tag"
          ? confirmButton("Delete", "Delete tag?", async () => {
              try {
                await api("DELETE", `${path}/${item.id}`);
                toast(`Deleted #${item.name}. Its videos stay.`);
                node.remove();
                dropOne();
                top?.refresh?.();
              } catch (err) {
                toast(message(err, "Could not delete it."));
              }
            })
          : null,
      );
    }

    function rename() {
      const input = el("input", { type: "text", value: item.name, maxLength: 200 });
      const error = el("p", { className: "error", role: "alert" });
      const form = el(
        "form",
        { className: "ap-edit form" },
        el("label", {}, "New name", input),
        error,
        el(
          "div",
          { className: "row-links" },
          el("button", { type: "submit", className: "button small primary" }, "Save"),
          el("button", { type: "button", className: "button small", onClick: () => fill(item) }, "Cancel"),
        ),
      );
      form.addEventListener("submit", async (event) => {
        event.preventDefault();
        try {
          fill(await api("PATCH", `${path}/${item.id}`, { name: input.value }));
          toast("Renamed.");
          top?.refresh?.();
        } catch (err) {
          error.textContent = message(err, "Could not rename it.");
        }
      });
      body.append(form);
      input.focus();
    }

    node.append(check, body, actions);
    fill(item);
    return node;
  }

  const bar = el(
    "div",
    { className: "ap-bar" },
    searchBox(state, searchLabel, () => load()),
    ...extraFilters(state, load),
    select(
      [
        ["", "Shown and hidden"],
        ["false", "Shown only"],
        ["true", "Hidden only"],
      ],
      state.hidden,
      (v) => {
        state.hidden = v;
        load();
      },
      "Hidden",
    ),
    select(sorts, state.sort, (v) => {
      state.sort = v;
      load();
    }, "Sort"),
    orderButton(state, () => load()),
  );
  panel.replaceChildren(...(top ? [top.node] : []), bar, count, list, more, mergeBar);
  load();
  return { load };
}

function renderTags() {
  const similarBox = el("details", { className: "ap-panel" }, el("summary", {}, "Similar names"));
  const top = {
    node: similarBox,
    async refresh() {
      try {
        const groups = await api("GET", "/admin/tags/similar");
        similarBox.replaceChildren(
          el("summary", {}, `Similar names (${groups.length})`),
          groups.length
            ? el("p", { className: "muted small" }, "Tags that only differ in spacing, punctuation, accents, case or a plural 's'. Merging moves their videos, users' likes, moods and hides onto the one you keep.")
            : el("p", { className: "muted small" }, "No similar tag names right now."),
          ...groups.map(similarGroup),
        );
        if (groups.length && !similarBox.dataset.opened) {
          similarBox.open = true;
          similarBox.dataset.opened = "1";
        }
      } catch (err) {
        similarBox.replaceChildren(el("summary", {}, "Similar names"), el("p", { className: "error small" }, message(err, "Could not load.")));
      }
    },
  };

  function similarGroup(group) {
    const keep = select(
      group.map((t) => [String(t.id), `Keep ${t.name} (${plural(t.videos, "video")}, ${plural(t.user_likes, "like")})`]),
      group[0].id,
      () => {},
      "The tag to keep",
    );
    return el(
      "div",
      { className: "ap-group" },
      el("span", {}, group.map((t) => `#${t.name}`).join(", ")),
      keep,
      el(
        "button",
        {
          type: "button",
          className: "button small primary",
          onClick: async () => {
            const target = Number(keep.value);
            try {
              await api("POST", "/admin/tags/merge", {
                target_id: target,
                source_ids: group.map((t) => t.id).filter((id) => id !== target),
              });
              toast(`Merged into #${group.find((t) => t.id === target).name}.`);
              top.refresh();
              tab.load();
            } catch (err) {
              toast(message(err, "Could not merge."));
            }
          },
        },
        "Merge",
      ),
    );
  }

  const tab = entityTab({
    kind: "tag",
    path: "/admin/tags",
    searchLabel: "Search tags",
    sorts: [
      ["likes", "Sort: user likes"],
      ["dislikes", "Sort: user dislikes"],
      ["videos", "Sort: videos"],
      ["name", "Sort: name"],
    ],
    rowBody: (t, refill) => [
      el("div", { className: "ap-name" }, `#${t.name}`),
      el("div", { className: "ap-stats" }, stat("Videos", t.videos), stat("User likes", t.user_likes), stat("User dislikes", t.user_dislikes)),
      t.aliases?.length ? aliasChips(t, refill) : null,
    ],
    mergeNote: "Their videos get the kept tag, and so do later imports with their names.",
    top,
  });
  top.refresh();
}

// Merge rules: names merged into (or renamed to) this tag. Imports with them get this tag.
function aliasChips(tag, refill) {
  return el(
    "div",
    { className: "ap-aliases" },
    el("span", { className: "muted small" }, "Imports also merge:"),
    ...tag.aliases.map((name) =>
      el(
        "span",
        { className: "ap-alias" },
        `#${name}`,
        el(
          "button",
          {
            type: "button",
            className: "ap-alias-x",
            title: `Stop merging #${name}`,
            "aria-label": `Stop merging #${name} into #${tag.name}`,
            onClick: async () => {
              try {
                refill(await api("DELETE", `/admin/tags/${tag.id}/aliases/${encodeURIComponent(name)}`));
                toast(`Imports with #${name} get a tag of their own again.`);
              } catch (err) {
                toast(message(err, "Could not remove the rule."));
              }
            },
          },
          "\u00d7",
        ),
      ),
    ),
  );
}

function renderCreators() {
  entityTab({
    kind: "creator",
    path: "/admin/creators",
    searchLabel: "Search creators",
    sorts: [
      ["likes", "Sort: user likes"],
      ["dislikes", "Sort: user dislikes"],
      ["videos", "Sort: videos"],
      ["obsessions", "Sort: obsessions"],
      ["follows", "Sort: followed by"],
      ["followers", "Sort: site followers"],
      ["name", "Sort: name"],
    ],
    extraFilters: (state, load) => [
      select(sourceOptions("All sources"), state.source_id, (v) => {
        state.source_id = v;
        load();
      }, "Source"),
    ],
    rowBody: (c) => [
      el(
        "div",
        { className: "ap-name" },
        c.avatar_url
          ? el("img", {
              className: "avatar",
              src: c.avatar_url,
              alt: "",
              loading: "lazy",
              onError: (e) => e.target.remove(),
            })
          : null,
        c.name,
      ),
      el("div", { className: "ap-meta" }, c.handle ? el("span", {}, `@${c.handle}`) : null, el("span", {}, c.source_name)),
      el(
        "div",
        { className: "ap-stats" },
        stat("Videos", c.videos),
        stat("User likes", c.user_likes),
        stat("User dislikes", c.user_dislikes),
        stat("Obsessions", c.obsessions),
        stat("Followed by", c.follows),
        stat("Site followers", formatCount(c.follower_count) || "-"),
      ),
    ],
    mergeNote: "Same source only. Their videos move to the kept creator.",
  });
}

// --- sources ----------------------------------------------------------------------------------
//
// Each website videos come from. The creator and tag URL suffixes build the links for
// watches and for "Fetch more": base URL + suffix, with {name} = the handle or tag.

function previewUrl(base, suffix, example) {
  if (!suffix.trim()) return "none, so creators or tags here can't be watched or fetched.";
  if (!suffix.includes("{name}")) return "the suffix needs {name}.";
  return `${base.trim().replace(/\/$/, "")}${suffix.trim().replace("{name}", encodeURIComponent(example))}`;
}

function sourceFields(s) {
  const field = (label, value, attrs = {}) => {
    const input = el("input", { type: "text", value: value ?? "", autocomplete: "off", spellcheck: false, ...attrs });
    return [el("label", {}, label, input), input];
  };
  const [nameLabel, name] = field("Name", s.name, { required: true, maxLength: 64 });
  const [baseLabel, base] = field("Base URL", s.base_url, {
    type: "url",
    required: true,
    placeholder: "https://www.youtube.com",
    // Where the importer connects: super admins only (a new source has no URL yet).
    readOnly: !isSuper && Boolean(s.base_url),
    title: !isSuper && s.base_url ? "Only a super admin can change this." : "",
  });
  const [creatorLabel, creator] = field("Creator profile suffix", s.creator_url_suffix, {
    placeholder: "/@{name}/shorts",
  });
  const [tagLabel, tag] = field("Tag suffix", s.tag_url_suffix, { placeholder: "/hashtag/{name}/shorts" });
  const kind = el(
    "select",
    {},
    el("option", { value: "video" }, "Videos"),
    el("option", { value: "recipe" }, "Recipes (a recipe website)"),
  );
  kind.value = s.kind || "video";
  // Admins without videos only see recipe sources, so the choice is not theirs to make.
  const kindLabel = el("label", { hidden: !myVideos }, "Imports", kind);
  const creatorPreview = el("p", { className: "muted small" });
  const tagPreview = el("p", { className: "muted small" });
  const sync = () => {
    creatorPreview.textContent = `Creator link: ${previewUrl(base.value, creator.value, "andy_cooks")}`;
    tagPreview.textContent = `Tag link: ${previewUrl(base.value, tag.value, "pasta")}`;
  };
  for (const input of [base, creator, tag]) input.addEventListener("input", sync);
  sync();
  return {
    nodes: [
      el("div", { className: "ap-columns" }, nameLabel, baseLabel),
      el("div", { className: "ap-columns" }, kindLabel, el("span")),
      el("div", { className: "ap-columns" }, creatorLabel, tagLabel),
      creatorPreview,
      tagPreview,
    ],
    values: () => ({
      name: name.value.trim(),
      base_url: base.value.trim(),
      creator_url_suffix: creator.value.trim(),
      tag_url_suffix: tag.value.trim(),
      kind: kind.value,
    }),
  };
}

async function renderSources() {
  panel.replaceChildren(el("p", { className: "muted" }, "Loading..."));
  let list;
  let status = null;
  try {
    [list, status] = await Promise.all([
      api("GET", "/admin/sources"),
      isSuper ? api("GET", "/admin/importer/status").catch(() => null) : null,
    ]);
  } catch (err) {
    panel.replaceChildren(el("p", { className: "error" }, message(err, "Could not load sources.")));
    return;
  }
  sources = list;
  const proxyNote = !status
    ? "Couldn't reach the importer to check its proxy."
    : status.proxy
      ? `Proxy: ${status.proxy}. Sources set to use it are fetched through it; the rest connect directly. DNS is always encrypted.`
      : "No proxy is set on this server (PROXY_URL), so every source connects directly. DNS is always encrypted.";
  setChildren(
    panel,
    el(
      "p",
      { className: "muted" },
      "Watches and Fetch more build their links from these: base URL + suffix, with {name} replaced by the creator's handle or the tag. Leave a suffix empty if the site has no such page.",
    ),
    isSuper ? el("p", { className: "muted small" }, proxyNote) : null,
    el("div", { className: "ap-list" }, ...list.map(sourceCard)),
    isSuper ? el("h2", {}, "Add a source") : null,
    isSuper ? newSourceForm() : null,
  );
}

// Movies and TV (Jellyfin, set in .env) and Date ideas sources: on/off switches and
// Sync now; plain admins manage these fully (CLAUDE.md section 22).
function pickSourceCard(s) {
  const toggle = (on, label, field, onText, offText) =>
    el(
      "span",
      { className: "ap-meta" },
      switchInput(on, `${s.name}: ${label}`, async (value) => {
        Object.assign(s, await api("PATCH", `/admin/sources/${s.id}`, { [field]: value }));
        toast(value ? onText : offText);
      }),
      el("span", {}, label),
    );
  const sync = el("button", { type: "button", className: "button small primary" }, "Sync now");
  sync.addEventListener("click", async () => {
    sync.disabled = true;
    try {
      await api("POST", `/admin/sources/${s.id}/sync`);
      toast("Syncing. New movies and shows appear as it goes; it also runs once a day.");
    } catch (err) {
      toast(message(err, "Could not start a sync."));
    } finally {
      sync.disabled = false;
    }
  });
  const watch = s.kind === "watch";
  return el(
    "div",
    { className: "ap-row ap-source" },
    el(
      "div",
      { className: "ap-user-head" },
      el("span", { className: "ap-name" }, s.name),
      el("span", { className: "badge" }, watch ? "movies and TV" : "date ideas"),
      toggle(s.is_enabled, "Enabled", "is_enabled", `${s.name} is on.`, `${s.name} is off.`),
      toggle(s.use_proxy, "Use the proxy", "use_proxy", `${s.name} goes through the proxy.`, `${s.name} connects directly.`),
      toggle(s.show_links !== false, "Links", "show_links", "Cards link out again.", "Cards don't link out now."),
    ),
    watch
      ? el(
          "p",
          { className: "muted small" },
          `Jellyfin at ${s.base_url}${s.link_url ? `, opened from phones at ${s.link_url}` : ""}. The server and API key are set in .env (JELLYFIN_URL, JELLYFIN_API_KEY, JELLYFIN_LINK_URL). Jellyfin is usually on your network, so leave the proxy off.`,
        )
      : el("p", { className: "muted small" }, "Researched with the Claude API and web search. Settings are on the Date ideas tab."),
    watch ? el("div", {}, sync) : null,
  );
}

function sourceCard(s) {
  if (s.kind === "watch" || s.kind === "date") return pickSourceCard(s);
  const fields = sourceFields(s);
  const error = el("p", { className: "error", role: "alert" });
  const form = el(
    "form",
    { className: "form ap-row ap-source" },
    el(
      "div",
      { className: "ap-user-head" },
      el("span", { className: "ap-name" }, s.name),
      el("span", { className: "badge" }, s.platform),
      s.kind === "recipe" ? el("span", { className: "badge" }, "recipes") : null,
      el(
        "span",
        { className: "ap-meta" },
        switchInput(s.is_enabled, `${s.name} enabled`, async (on) => {
          Object.assign(s, await api("PATCH", `/admin/sources/${s.id}`, { is_enabled: on }));
          toast(on ? `${s.name} is on.` : `${s.name} is off: no imports or watches from it.`);
        }),
        el("span", {}, "Enabled"),
      ),
      // Proxy or direct: super admins only.
      isSuper
        ? el(
            "span",
            { className: "ap-meta" },
            switchInput(s.use_proxy, `${s.name} uses the proxy`, async (on) => {
              Object.assign(s, await api("PATCH", `/admin/sources/${s.id}`, { use_proxy: on }));
              toast(on ? `${s.name} goes through the proxy.` : `${s.name} connects directly.`);
            }),
            el("span", {}, "Use the proxy"),
          )
        : null,
      el(
        "span",
        { className: "ap-meta" },
        switchInput(s.show_links !== false, `${s.name} links back to the site`, async (on) => {
          Object.assign(s, await api("PATCH", `/admin/sources/${s.id}`, { show_links: on }));
          toast(on ? `Tastebud links back to ${s.name} again.` : `Nothing links back to ${s.name} now.`);
        }),
        el("span", {}, "Link to the site"),
      ),
    ),
    ...fields.nodes,
    error,
    el("div", {}, el("button", { type: "submit", className: "button small primary" }, "Save")),
  );
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    error.textContent = "";
    try {
      Object.assign(s, await api("PATCH", `/admin/sources/${s.id}`, fields.values()));
      toast(`Saved ${s.name}.`);
      renderSources();
    } catch (err) {
      error.textContent = message(err, "Could not save.");
    }
  });
  return form;
}

function newSourceForm() {
  const fields = sourceFields({ name: "", base_url: "", creator_url_suffix: "", tag_url_suffix: "" });
  const platform = el("input", {
    type: "text",
    required: true,
    autocomplete: "off",
    spellcheck: false,
    pattern: "[a-z0-9_]+",
    placeholder: "vimeo",
  });
  const error = el("p", { className: "error", role: "alert" });
  const form = el(
    "form",
    { className: "form ap-panel" },
    el("label", {}, "Platform (yt-dlp's extractor name, lower case; any short name for a recipe site)", platform),
    ...fields.nodes,
    error,
    el("div", {}, el("button", { type: "submit", className: "button primary" }, "Add source")),
  );
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    error.textContent = "";
    try {
      const made = await api("POST", "/admin/sources", { ...fields.values(), platform: platform.value.trim() });
      toast(`Added ${made.name}.`);
      renderSources();
    } catch (err) {
      error.textContent = message(err, "Could not add it.");
    }
  });
  return form;
}

// --- importer: today's schedule, rate limits and yt-dlp plugins --------------------------------

let importerTimer = null;

function renderImporter() {
  clearTimeout(importerTimer);
  const scheduleBox = el("div", { className: "jobs" }, el("p", { className: "muted" }, "Loading..."));
  const pluginBox = el("div", {}, el("p", { className: "muted" }, "Loading..."));

  async function loadSchedule() {
    try {
      scheduleBox.replaceChildren(...scheduleRows(await api("GET", "/admin/schedule"), loadSchedule));
    } catch (err) {
      scheduleBox.replaceChildren(el("p", { className: "error" }, message(err, "Could not load the schedule.")));
    }
  }

  async function loadPlugins() {
    clearTimeout(importerTimer);
    try {
      const info = await api("GET", "/admin/plugins");
      pluginBox.replaceChildren(...pluginRows(info, loadPlugins));
      if (info.restart_pending && pluginBox.isConnected) importerTimer = setTimeout(loadPlugins, 5000);
    } catch (err) {
      pluginBox.replaceChildren(
        el("p", { className: "error small" }, message(err, "Could not load plugins.")),
        el("p", { className: "muted small" }, "If the importer is restarting, this clears in a few seconds."),
      );
      if (pluginBox.isConnected) importerTimer = setTimeout(loadPlugins, 5000);
    }
  }

  setChildren(
    panel,
    el("p", { className: "muted" }, "Imports and watches are in the app: menu > Requests."),
    el(
      "div",
      { className: "section-head" },
      el("h2", {}, "Today's schedule"),
      el("button", { type: "button", className: "button small", onClick: () => loadSchedule() }, "Refresh"),
    ),
    scheduleBox,
    isSuper ? el("h2", {}, "yt-dlp plugins") : null,
    isSuper ? pluginBox : null,
    isSuper ? pluginForm(loadPlugins) : null,
  );
  loadSchedule();
  if (isSuper) loadPlugins();
}

// --- storage ------------------------------------------------------------------------------

function formatBytes(n) {
  const units = ["bytes", "KB", "MB", "GB", "TB"];
  let value = n;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return unit ? `${value.toFixed(value < 10 ? 2 : value < 100 ? 1 : 0)} ${units[unit]}` : `${n} bytes`;
}

function usageRows(rows) {
  return rows.map((u) =>
    el(
      "div",
      { className: "ap-storage-row" },
      el("span", {}, u.label),
      el("span", { className: "muted" }, u.files === 1 ? "1 file" : `${formatCount(u.files)} files`),
      el("b", {}, formatBytes(u.bytes)),
    ),
  );
}

function diskBar(disk, tastebudBytes) {
  // Tastebud's part of the used space, the rest of the used space, and what's free.
  const pct = (n) => `${Math.max(0, Math.min(100, (n / disk.total) * 100)).toFixed(2)}%`;
  const ours = Math.min(tastebudBytes, disk.used);
  const bar = el(
    "div",
    { className: "ap-disk-bar", role: "img", "aria-label": `${formatBytes(disk.free)} free of ${formatBytes(disk.total)}` },
    el("span", { className: "ap-disk-ours" }),
    el("span", { className: "ap-disk-other" }),
  );
  bar.children[0].style.width = pct(ours);
  bar.children[1].style.width = pct(disk.used - ours);
  return el(
    "div",
    { className: "ap-disk" },
    el("h3", {}, disk.label),
    bar,
    el(
      "div",
      { className: "ap-disk-legend" },
      el("span", {}, el("i", { className: "swatch ours" }), `Tastebud ${formatBytes(ours)}`),
      el("span", {}, el("i", { className: "swatch other" }), `Everything else ${formatBytes(disk.used - ours)}`),
      el("span", {}, el("i", { className: "swatch free" }), `Free ${formatBytes(disk.free)}`),
      el("span", { className: "muted" }, `of ${formatBytes(disk.total)}`),
    ),
  );
}

function renderStorage() {
  const box = el("div", { className: "ap-storage" }, el("p", { className: "muted" }, "Adding it up..."));
  async function load() {
    try {
      const s = await api("GET", "/admin/storage");
      const sum = (rows) => rows.reduce((total, u) => total + u.bytes, 0);
      const media = sum(s.media);
      const data = sum(s.data);
      const onDisk = (key) => (key === "media" ? media + (s.disks.length === 1 ? data : 0) : data);
      box.replaceChildren(
        ...s.disks.map((disk) => diskBar(disk, onDisk(disk.key))),
        el("h3", {}, `Media: ${formatBytes(media)}`),
        el("div", { className: "ap-storage-list" }, ...usageRows(s.media)),
        el("h3", {}, `App data: ${formatBytes(data)}`),
        el("div", { className: "ap-storage-list" }, ...usageRows(s.data)),
        el("p", { className: "muted small" }, "The importer's own database and plugins aren't counted here."),
      );
    } catch (err) {
      box.replaceChildren(el("p", { className: "error" }, message(err, "Could not add up the storage.")));
    }
  }
  setChildren(
    panel,
    el(
      "div",
      { className: "section-head" },
      el("h2", {}, "Storage"),
      el("button", { type: "button", className: "button small", onClick: () => load() }, "Refresh"),
    ),
    box,
  );
  load();
}

// Timed mode's "Time's up" screen picks one of these at random each time it opens.
const REST_TITLE_MAX = 60;
const REST_BODY_MAX = 200;

function restFields(m = { title: "", body: "" }) {
  const title = el("input", {
    type: "text",
    value: m.title,
    maxLength: REST_TITLE_MAX,
    required: true,
    placeholder: "Heading",
    "aria-label": "Heading",
  });
  const body = el("input", {
    type: "text",
    value: m.body,
    maxLength: REST_BODY_MAX,
    required: true,
    placeholder: "Message",
    "aria-label": "Message",
  });
  return { title, body };
}

function restRow(m, reload) {
  const { title, body } = restFields(m);
  const save = el("button", { type: "submit", className: "button small primary", disabled: true }, "Save");
  const changed = () => {
    save.disabled = title.value.trim() === m.title && body.value.trim() === m.body;
  };
  title.addEventListener("input", changed);
  body.addEventListener("input", changed);
  const form = el(
    "form",
    { className: "ap-rest-row" },
    title,
    body,
    el(
      "div",
      { className: "ap-rest-actions" },
      save,
      confirmButton("Remove", "Sure?", async () => {
        try {
          await api("DELETE", `/admin/rest-messages/${m.id}`);
          toast("Message removed.");
        } catch (err) {
          toast(message(err, "Could not remove it."));
        }
        reload();
      }),
    ),
  );
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    try {
      Object.assign(m, await api("PATCH", `/admin/rest-messages/${m.id}`, { title: title.value, body: body.value }));
      title.value = m.title;
      body.value = m.body;
      changed();
      toast("Message saved.");
    } catch (err) {
      toast(message(err, "Could not save it."));
    }
  });
  return form;
}

// --- date ideas (CLAUDE.md section 22; plain admins too) ---------------------------------

async function renderDates() {
  panel.replaceChildren(el("p", { className: "muted" }, "Loading..."));
  let data;
  try {
    data = await api("GET", "/admin/dates");
  } catch (err) {
    panel.replaceChildren(el("p", { className: "error" }, message(err, "Could not load date ideas.")));
    return;
  }
  const s = data.settings;
  const number = (value, min, max) => el("input", { type: "number", min, max, step: 1, value, required: true });
  const perRun = number(s.ideas_per_run, 5, 40);
  const cap = number(s.monthly_cap, 0, 500);
  const refresh = number(s.refresh_days, 1, 60);
  const daily = number(s.user_daily, 0, 20);
  let enabled = s.enabled;
  let weekly = s.weekly_refresh;
  let more = s.more_when_out;
  const toggle = (on, label, set) =>
    el(
      "div",
      { className: "ap-user-head" },
      switchInput(on, label, (value) => {
        set(value);
      }),
      el("span", {}, label),
    );
  const error = el("p", { className: "error", role: "alert" });
  const form = el(
    "form",
    { className: "form ap-panel" },
    toggle(enabled, "Research new date ideas", (v) => {
      enabled = v;
    }),
    el("label", {}, "Most to spend on Claude a month, US$ (0 to 500; 0 stops all research)", cap),
    el("label", {}, "Ideas per research run (5 to 40)", perRun),
    el(
      "p",
      { className: "muted small" },
      "Each place is researched once when someone first sets it as their area (people sharing a place share its ideas), and each trip once. The two switches below add more runs.",
    ),
    toggle(weekly, "Research each area again regularly", (v) => {
      weekly = v;
    }),
    el("label", {}, "... every (days)", refresh),
    toggle(more, "Find more when someone runs out", (v) => {
      more = v;
    }),
    el("label", {}, "... at most this many runs per account per day (0 to 20)", daily),
    error,
    el("div", {}, el("button", { type: "submit", className: "button primary" }, "Save")),
  );
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    error.textContent = "";
    try {
      await api("PUT", "/admin/dates/settings", {
        enabled,
        weekly_refresh: weekly,
        more_when_out: more,
        monthly_cap: Number(cap.value),
        ideas_per_run: Number(perRun.value),
        refresh_days: Number(refresh.value),
        user_daily: Number(daily.value),
      });
      toast("Saved.");
      renderDates();
    } catch (err) {
      error.textContent = message(err, "Could not save.");
    }
  });
  const ready =
    data.claude_ready === null
      ? "Couldn't reach the importer to check the Claude API key."
      : data.claude_ready
        ? "The importer has a Claude API key."
        : "No Claude API key yet: set ANTHROPIC_API_KEY in .env and restart. Until then research runs fail.";
  const spend = data.spend
    ? `This month: US$${data.spend.spent.toFixed(2)} of US$${s.monthly_cap} spent. A run costs about US$${data.spend.typical_run.toFixed(2)}; one that could pass the limit doesn't start.`
    : null;
  const areas = data.areas.map((a) => {
    const run = el("button", { type: "button", className: "button small" }, "Research now");
    run.addEventListener("click", async () => {
      run.disabled = true;
      try {
        await api("POST", `/admin/dates/areas/${a.id}/research`);
        toast(`Researching ${a.place}. It takes a few minutes.`);
        renderDates();
      } catch (err) {
        run.disabled = false;
        toast(message(err, "Could not start it."));
      }
    });
    const uses = [a.homes ? `${a.homes} home${a.homes === 1 ? "" : "s"}` : null, a.trips ? `${a.trips} trip${a.trips === 1 ? "" : "s"}` : null].filter(Boolean);
    return el(
      "div",
      { className: "ap-row" },
      el(
        "div",
        { className: "ap-user-head" },
        el("span", { className: "ap-name" }, a.place),
        el("span", { className: "ap-meta" }, `${formatCount(a.ideas)} ideas, ${uses.join(", ")}`),
        el("span", { className: "ap-meta" }, a.last_requested_at ? `last researched ${formatDateTime(a.last_requested_at)}` : "not researched yet"),
        run,
      ),
    );
  });
  const reasons = { weekly: "regular", more: "ran out", area: "new area", trip: "trip", admin: "by an admin" };
  const runs = data.runs.map((r) =>
    el(
      "div",
      { className: "ap-row" },
      el(
        "div",
        { className: "ap-user-head" },
        el("span", {}, formatDateTime(r.requested_at)),
        el("span", { className: "ap-name" }, r.place || "?"),
        el("span", { className: "badge" }, reasons[r.reason] || r.reason),
        r.job_id ? el("span", { className: "ap-meta" }, `job ${r.job_id}`) : null,
        r.error ? el("span", { className: "error" }, r.error) : null,
      ),
    ),
  );
  setChildren(
    panel,
    el(
      "p",
      { className: "muted" },
      "Date ideas are researched with Claude (claude-opus-5-5) and web search for each account's area and trips: once for each place someone sets as their area, and once for each trip. Each run finds about 20 ideas and costs about US$1 to $1.50.",
    ),
    el("p", { className: "muted small" }, ready),
    spend ? el("p", {}, spend) : null,
    form,
    el("h2", {}, "Areas"),
    areas.length ? el("div", { className: "ap-list" }, ...areas) : el("p", { className: "muted" }, "Nobody has set an area or added a trip yet."),
    el("h2", {}, "Recent research runs"),
    runs.length ? el("div", { className: "ap-list" }, ...runs) : el("p", { className: "muted" }, "None yet."),
  );
}

function renderRestMessages() {
  const list = el("div", { className: "ap-list" }, el("p", { className: "muted" }, "Loading..."));
  const count = el("span", { className: "ap-count" });
  async function load() {
    try {
      const messages = await api("GET", "/admin/rest-messages");
      count.textContent = messages.length === 1 ? "1 message" : `${messages.length} messages`;
      list.replaceChildren(
        ...(messages.length
          ? messages.map((m) => restRow(m, load))
          : [el("p", { className: "muted" }, "None yet. The screen shows \"Time's up\" until you add one.")]),
      );
    } catch (err) {
      list.replaceChildren(el("p", { className: "error" }, message(err, "Could not load the messages.")));
    }
  }
  const fresh = restFields();
  const error = el("p", { className: "error", role: "alert" });
  const add = el(
    "form",
    { className: "ap-rest-row ap-rest-new" },
    fresh.title,
    fresh.body,
    el("div", { className: "ap-rest-actions" }, el("button", { type: "submit", className: "button small primary" }, "Add")),
  );
  add.addEventListener("submit", async (event) => {
    event.preventDefault();
    error.textContent = "";
    try {
      await api("POST", "/admin/rest-messages", { title: fresh.title.value, body: fresh.body.value });
      fresh.title.value = "";
      fresh.body.value = "";
      fresh.title.focus();
      toast("Message added.");
      load();
    } catch (err) {
      error.textContent = message(err, "Could not add it.");
    }
  });
  setChildren(
    panel,
    el("div", { className: "section-head" }, el("h2", {}, "Time's up messages"), count),
    el(
      "p",
      { className: "muted small" },
      "When a timed mode timer runs out, the screen shows one of these at random (never the same one twice in a row on a device).",
    ),
    el("h3", {}, "Add a message"),
    add,
    error,
    el("h3", {}, "Messages"),
    list,
  );
  load();
}

function resetButton(key, after) {
  return el(
    "button",
    {
      type: "button",
      className: "button small",
      onClick: async () => {
        try {
          await api("DELETE", `/admin/cooldowns/${encodeURIComponent(key)}`);
          toast(`Rate limiter reset for ${key}. Use Check now in Requests to try again.`);
        } catch (err) {
          toast(message(err, "Could not reset it."));
        }
        after();
      },
    },
    "Reset rate limiter",
  );
}

function scheduleRows(day, reload) {
  const rows = [];
  for (const c of day.cooldowns) {
    rows.push(
      el("p", { className: "error small" }, `${c.source_key} cooling down until ${formatDateTime(c.until)} (strike ${c.strikes}).`),
      el("div", { className: "row-links" }, resetButton(c.source_key, reload)),
    );
  }
  if (!day.slots.length) rows.push(el("p", { className: "muted small" }, "No checks planned today."));
  for (const s of day.slots) {
    rows.push(
      el(
        "div",
        { className: "slot" },
        el("span", { className: "slot-time" }, formatDateTime(s.run_at)),
        el("span", { className: "job-url" }, s.label),
        el("span", { className: `badge badge-${s.status}` }, s.status),
      ),
    );
  }
  return rows;
}

// An override plugin replaces a built-in extractor rather than adding one.
function describeClass(c) {
  if (!c.replaces) return c.name;
  return `${c.name} (replaces ${c.replaces}${c.active ? "" : ", but isn't used: see the error above"})`;
}

function pluginRows(info, reload) {
  const rows = [
    el(
      "p",
      { className: "muted small" },
      `Folder: ${info.folder} (on Unraid: appdata/tastebud/importer/yt-dlp-plugins). Each plugin is a folder or zip holding yt_dlp_plugins/extractor/*.py.`,
    ),
  ];
  if (info.restart_pending) {
    rows.push(el("p", { className: "small" }, "The importer restarts to load the change once it isn't busy."));
  }
  for (const error of info.errors) rows.push(el("p", { className: "error small" }, error));
  if (!info.plugins.length) rows.push(el("p", { className: "muted small" }, "No plugins yet."));
  for (const p of info.plugins) rows.push(pluginRow(p, info.loaded_at, reload));
  if (info.from_pypi.length) {
    rows.push(el("p", { className: "small" }, `From PyPI: ${info.from_pypi.map(describeClass).join(", ")}`));
  }
  if (info.extra_pip_packages || info.pip) {
    const pip = info.pip;
    const state = !pip
      ? "not installed yet (restart the importer)"
      : pip.ok
        ? `installed ${pip.finished_at ? formatDateTime(pip.finished_at) : ""}`
        : "install failed";
    rows.push(
      el(
        "p",
        { className: pip && !pip.ok ? "error small" : "muted small" },
        `EXTRA_PIP_PACKAGES: ${info.extra_pip_packages || "(none)"}: ${state}`,
      ),
    );
    if (pip && pip.output) {
      rows.push(el("details", { className: "job" }, el("summary", {}, "pip output"), el("pre", { className: "log" }, pip.output)));
    }
  }
  return rows;
}

function pluginRow(p, loadedAt, reload) {
  const loaded = p.loaded.map(describeClass).join(", ");
  const state = !p.valid
    ? "No yt_dlp_plugins folder, so yt-dlp ignores it."
    : loaded
      ? `Loaded: ${loaded}`
      : loadedAt && new Date(p.modified_at) < new Date(loadedAt)
        ? "Loaded, but it adds no extractors or post-processors."
        : "Not loaded yet (waiting for the importer to restart).";
  const remove = confirmButton("Remove", "Remove plugin?", async () => {
    try {
      await api("DELETE", `/admin/plugins/${encodeURIComponent(p.name)}`);
      toast(`Removed ${p.name}. The importer restarts to unload it.`);
    } catch (err) {
      toast(message(err, "Could not remove it."));
    }
    reload();
  });
  return el(
    "div",
    { className: "job watch" },
    el("div", { className: "watch-head" }, el("span", { className: "badge" }, p.kind), el("span", { className: "job-url" }, p.name)),
    el("p", { className: p.valid ? "muted small" : "error small" }, state),
    el("div", { className: "row-links" }, remove),
  );
}

function pluginForm(reload) {
  const file = el("input", { type: "file", accept: ".zip,application/zip", required: true });
  const error = el("p", { className: "error", role: "alert" });
  const restart = el(
    "button",
    {
      type: "button",
      className: "button small",
      onClick: async () => {
        try {
          await api("POST", "/admin/plugins/reload");
          toast("The importer restarts once it isn't busy.");
        } catch (err) {
          toast(message(err, "Could not restart it."));
        }
        reload();
      },
    },
    "Restart importer",
  );
  const form = el(
    "form",
    { className: "form ap-panel" },
    el("label", {}, "Upload a plugin zip", file),
    el("div", { className: "row-links" }, el("button", { type: "submit", className: "button primary" }, "Upload"), restart),
    el("p", { className: "muted small" }, "Copied a plugin into the folder yourself? Press Restart importer to load it."),
    error,
  );
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    error.textContent = "";
    const chosen = file.files[0];
    if (!chosen) return;
    const button = form.querySelector("button[type=submit]");
    button.disabled = true;
    try {
      await api("POST", `/admin/plugins?name=${encodeURIComponent(chosen.name)}`, chosen);
      toast(`Uploaded ${chosen.name}. The importer restarts to load it.`);
      form.reset();
      reload();
    } catch (err) {
      error.textContent = message(err, "Could not upload it.");
    } finally {
      button.disabled = false;
    }
  });
  return form;
}

// --- users and access -------------------------------------------------------------------------

async function renderUsers() {
  panel.replaceChildren(el("p", { className: "muted" }, "Loading..."));
  let users;
  let rules;
  try {
    [users, rules] = await Promise.all([api("GET", "/admin/users"), api("GET", "/admin/visibility")]);
  } catch (err) {
    panel.replaceChildren(el("p", { className: "error" }, message(err, "Could not load users.")));
    return;
  }
  const ruleFor = (userId) => rules.find((r) => (userId === null ? r.subject === "guest" : r.user_id === userId));

  panel.replaceChildren(
    el("h2", {}, "Add a user"),
    createForm(),
    el("h2", {}, "Guests (not logged in)"),
    el("div", { className: "ap-row ap-user" }, accessForm("guest", ruleFor(null))),
    el("h2", {}, "New users"),
    el(
      "div",
      { className: "ap-row ap-user" },
      el("p", { className: "muted small" }, "What accounts you create from now on start with. Existing users keep their own settings."),
      accessForm("new", rules.find((r) => r.subject === "new_users")),
    ),
    el("h2", {}, `Users (${users.length})`),
    el("div", { className: "ap-list" }, ...users.map((u) => userCard(u, ruleFor(u.id)))),
  );
}

function createForm() {
  const username = el("input", { type: "text", name: "username", autocomplete: "off", required: true, maxLength: 64 });
  const password = el("input", { type: "password", name: "new-password", autocomplete: "new-password", required: true, minLength: 12 });
  const role = el("select", {}, ...ROLE_OPTIONS.map(([value, label]) => el("option", { value }, label)));
  const error = el("p", { className: "error", role: "alert" });
  const form = el(
    "form",
    { className: "form ap-panel" },
    el(
      "div",
      { className: "ap-columns" },
      el("label", {}, "Username", username),
      el("label", {}, "Password (at least 12 characters)", password),
      el("label", {}, "Role", role),
    ),
    el("p", { className: "muted small" }, ROLE_NOTE),
    error,
    el("div", {}, el("button", { type: "submit", className: "button primary" }, "Create user")),
  );
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    error.textContent = "";
    try {
      const made = await api("POST", "/admin/users", { username: username.value, password: password.value, role: role.value });
      const label = ROLE_OPTIONS.find(([v]) => v === made.role)?.[1] || made.role;
      toast(`Created ${made.username} (${label.toLowerCase()}).`);
      renderUsers();
    } catch (err) {
      error.textContent = message(err, "Could not create the user.");
    }
  });
  return form;
}

function userCard(user, rule) {
  const isMe = me && user.id === me.id;
  const card = el("div", { className: "ap-row ap-user" });

  async function patch(body, done) {
    try {
      const saved = await api("PATCH", `/admin/users/${user.id}`, body);
      Object.assign(user, saved);
      toast(done);
    } catch (err) {
      toast(message(err, "Could not save."));
      renderUsers();
    }
  }

  const roleNames = { superadmin: "a super admin", admin: "an admin", requester: "a requester", user: "a standard user" };
  if (!user.can_manage) return readOnlyCard(user, isMe);
  const role = select(
    ROLE_OPTIONS,
    user.role,
    (v) => patch({ role: v }, `${user.username} is now ${roleNames[v]}.`),
    `Role for ${user.username}`,
  );
  const active = switchInput(user.is_active, `${user.username} can log in`, async (on) => {
    const saved = await api("PATCH", `/admin/users/${user.id}`, { is_active: on });
    Object.assign(user, saved);
    toast(on ? `${user.username} can log in again.` : `${user.username} is disabled and logged out.`);
  });
  // Experimental features (timed mode, shrinking videos): the user sets them up in Settings.
  const experimental = switchInput(user.experimental, `Experimental features for ${user.username}`, async (on) => {
    const saved = await api("PATCH", `/admin/users/${user.id}`, { experimental: on });
    Object.assign(user, saved);
    renderObsession();
    toast(
      on
        ? `${user.username} can now try experimental features in Settings.`
        : `Experimental features are off for ${user.username}.`,
    );
  });

  // Obsession mode (experimental): who they're obsessed with, and a way to end it.
  const obsessionBox = el("div");
  function renderObsession() {
    const o = user.obsession;
    if (!o) {
      obsessionBox.replaceChildren();
      return;
    }
    obsessionBox.replaceChildren(
      el(
        "div",
        { className: "ap-obsession" },
        el("span", {}, `Obsessed with @${o.name} until ${formatDateTime(o.until)}`),
        el(
          "button",
          {
            type: "button",
            className: "button small",
            onClick: async (event) => {
              event.target.disabled = true;
              try {
                const saved = await api("DELETE", `/admin/users/${user.id}/obsession`);
                Object.assign(user, saved);
                toast(`Obsession mode is over for ${user.username}.`);
              } catch (err) {
                toast(message(err, "Could not end it."));
              }
              renderObsession();
            },
          },
          "End obsession",
        ),
      ),
    );
  }
  renderObsession();

  const passwordBox = el("div");
  const resetButton = el("button", {
    type: "button",
    className: "button small",
    onClick: () => {
      const input = el("input", { type: "password", autocomplete: "new-password", minLength: 12, placeholder: "New password (12+ characters)" });
      const form = el(
        "form",
        { className: "ap-edit form" },
        input,
        el(
          "div",
          { className: "row-links" },
          el("button", { type: "submit", className: "button small primary" }, "Set password"),
          el("button", { type: "button", className: "button small", onClick: () => passwordBox.replaceChildren() }, "Cancel"),
        ),
      );
      form.addEventListener("submit", async (event) => {
        event.preventDefault();
        await patch({ password: input.value }, `New password set for ${user.username}. Their sessions were logged out.`);
        passwordBox.replaceChildren();
        if (isMe) location.href = "/";
      });
      passwordBox.replaceChildren(form);
      input.focus();
    },
  }, "Reset password");

  card.append(
    el(
      "div",
      { className: "ap-user-head" },
      el("span", { className: "ap-name" }, user.username, isMe ? el("span", { className: "muted" }, " (you)") : null),
      role,
      el("span", { className: "ap-meta" }, active, el("span", {}, user.is_active ? "Active" : "Disabled")),
      el("span", { className: "ap-meta", title: myVideos ? "Timed mode and shrinking videos, set up in their own Settings" : "Timed mode, set up in their own Settings" }, experimental, el("span", {}, "Experimental")),
      el(
        "span",
        { className: "ap-meta" },
        el("span", {}, `Created ${formatDate(user.created_at)}`),
        el("span", {}, user.last_login_at ? `Last login ${formatDateTime(user.last_login_at)}` : "Never logged in"),
      ),
      resetButton,
    ),
    obsessionBox,
    passwordBox,
    accessForm(user, rule),
  );
  return card;
}

function readOnlyCard(user, isMe) {
  const label = ALL_ROLE_OPTIONS.find(([v]) => v === user.role)?.[1] || user.role;
  return el(
    "div",
    { className: "ap-row ap-user" },
    el(
      "div",
      { className: "ap-user-head" },
      el("span", { className: "ap-name" }, user.username, isMe ? el("span", { className: "muted" }, " (you)") : null),
      el("span", {}, label),
      el("span", { className: "ap-meta" }, el("span", {}, user.is_active ? "Active" : "Disabled")),
      el(
        "span",
        { className: "ap-meta" },
        el("span", {}, `Created ${formatDate(user.created_at)}`),
        el("span", {}, user.last_login_at ? `Last login ${formatDateTime(user.last_login_at)}` : "Never logged in"),
      ),
    ),
    el(
      "p",
      { className: "muted small" },
      isMe ? "Your own account is managed by a super admin." : "Only a super admin can change this account.",
    ),
  );
}

/**
 * What a viewer can see: which sources, and whether they get videos (off: recipes only).
 * target: a user, "guest", or "new" (the settings new accounts start with).
 */
function accessForm(target, rule) {
  const user = typeof target === "object" ? target : null;
  const kind = user ? "user" : target;
  if (rule && rule.can_edit === false) {
    return el("p", { className: "muted small" }, "Only a super admin can change this.");
  }
  const current = rule || { mode: kind === "guest" ? "only" : "all", source_ids: [], videos: true };
  const mode = el(
    "select",
    { "aria-label": "Sources this viewer can see" },
    ...Object.entries(MODE_LABELS).map(([value, label]) => el("option", { value, selected: value === current.mode }, label)),
  );
  const boxes = sources.map((s) =>
    el(
      "label",
      { className: "check" },
      el("input", { type: "checkbox", value: String(s.id), checked: current.source_ids.includes(s.id) }),
      el("span", {}, s.name + (s.is_enabled ? "" : " (disabled)")),
    ),
  );
  const list = el("div", { className: "checks" }, ...boxes);
  const sync = () => {
    list.hidden = mode.value === "all";
  };
  mode.addEventListener("change", sync);
  sync();
  const videos = el("input", { type: "checkbox", role: "switch", checked: current.videos !== false });
  const who = { user: "they", guest: "guests", new: "new users" }[kind];
  const form = el(
    "form",
    { className: "form" },
    // Admins without videos of their own can't change the videos switch.
    el(
      "label",
      { className: "toggle ap-videos", hidden: !myVideos },
      el(
        "span",
        {},
        el("span", { className: "toggle-label" }, "Videos"),
        el("span", { className: "muted small" }, `Off: ${who} get recipes only, and the app opens on Recipes.`),
      ),
      videos,
    ),
    el("label", {}, { user: "Sources they can see", guest: "Sources guests can see", new: "Sources new users can see" }[kind], mode),
    list,
    el("div", {}, el("button", { type: "submit", className: "button small" }, "Save access")),
  );
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const ids = boxes.map((b) => b.querySelector("input")).filter((i) => i.checked).map((i) => Number(i.value));
    const path = { user: user ? `/admin/visibility/users/${user.id}` : "", guest: "/admin/visibility/guest", new: "/admin/visibility/new-users" }[kind];
    try {
      await api("PUT", path, { mode: mode.value, source_ids: ids, videos: videos.checked });
      toast({ user: `Saved what ${user?.username} can see.`, guest: "Saved what guests can see.", new: "Saved the settings for new users." }[kind]);
    } catch (err) {
      toast(message(err, "Could not save."));
    }
  });
  return form;
}

// --- start ------------------------------------------------------------------------------------

async function start() {
  try {
    const session = await api("GET", "/auth/me");
    me = session.user;
    if (!me || !["superadmin", "admin"].includes(me.role)) {
      location.href = "/";
      return;
    }
    isSuper = me.role === "superadmin";
    myVideos = session.videos !== false;
    if (!isSuper) {
      TABS = ALL_TABS.filter(([key]) => !SUPER_TABS.has(key) && (myVideos || !VIDEO_TABS.has(key)));
      ROLE_OPTIONS = ALL_ROLE_OPTIONS.filter(([value]) => value !== "superadmin");
    }
    sources = await api("GET", "/admin/sources");
  } catch (err) {
    panel.replaceChildren(el("p", { className: "error" }, message(err, "Could not load the admin page.")));
    return;
  }
  window.addEventListener("hashchange", show);
  show();
}

start();
