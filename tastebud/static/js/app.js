// Tastebud front end: wires the player, burger menu and sheets together.
//
// Routes live in the URL hash so the back button works:
//   #/                 the landing page: pick Videos, Recipes, Movies & TV or Date ideas
//   #/videos           the main video feed
//   #/feed/tag:3       a feed filtered by creator, tag, source, collection or mood
//   #/feed/history     your watched videos (also: disliked, following = new from people
//                      you follow, like:12 = more like video 12)
//   #/recipes          the recipe card feed (and #/recipes/tag:3 etc. like the videos)
//   #/recipes/category:3   the recipe feed narrowed to one category (unjudged only)
//   #/recipes/match:5      recipes you and linked account 5 both like (partner:5: theirs to try)
//   #/picks/watch          Movies and TV cards; #/picks/date Date ideas (CLAUDE.md section 22)
//   #/picks/date/trip:4    a trip's date ideas (also liked, disliked, match:5, partner:5)

import { api, ApiError } from "./api.js";
import { el, formatCount, formatDate, formatDuration, foundByText, richText } from "./format.js";
import { icons } from "./icons.js";
import { openAddToCollection, openCollections, openMoods, openSearch, openTaste } from "./library.js";
import { openStats } from "./stats.js";
import {
  canObsess,
  experimentsSettings,
  fastGlide,
  fastSeconds,
  frictionDelay,
  initExperiments,
  loadExperiments,
  noteObsession,
  noteVerdict,
  openObsessionLength,
  showVeil,
  veilShown,
  untilText,
} from "./experiments.js";
import { captureInstallPrompt, openInstallHelp } from "./install.js";
import { checkNewMatches, openLinked, showMatch } from "./links.js";
import { openMenu } from "./menu.js";
import { PICK_KINDS, PickDeck, openDateSetup, openPickMenu } from "./picks.js";
import { Player } from "./player.js";
import { RecipeDeck, capitalise, openCategoryPicker } from "./recipes.js";
import { fetchMore, openRequests } from "./requests.js";
import { closeOverlay, openOverlay, overlayOpen, toast } from "./sheets.js";

const $ = (id) => document.getElementById(id);

// --- preferences (per device) ----------------------------------------------------

const prefs = {
  autoplay: () => localStorage.getItem("tastebud.autoplay") !== "off",
  // Off unless turned on: when a video ends, the next one comes on.
  autoScroll: () => localStorage.getItem("tastebud.autoscroll") === "on",
  set(key, on) {
    localStorage.setItem(`tastebud.${key}`, on ? "on" : "off");
  },
};

// --- state -----------------------------------------------------------------------

const state = {
  user: null,
  version: "",
  mode: "videos",
  filter: null,
  category: null,
  filterTitle: null,
  lastVerdict: null,
  videos: true, // false: recipes only
};

// Guests' watched videos live on this device only.
const GUEST_WATCHED_KEY = "tastebud.watched";
const guestWatched = {
  list() {
    try {
      const list = JSON.parse(localStorage.getItem(GUEST_WATCHED_KEY) || "[]");
      return Array.isArray(list) ? list : [];
    } catch {
      return [];
    }
  },
  add(id) {
    const list = this.list().filter((x) => x !== id);
    list.push(id);
    localStorage.setItem(GUEST_WATCHED_KEY, JSON.stringify(list.slice(-2000)));
  },
};

// Super admins see everything; admins see the admin page for their own sources only.
const isAdmin = () => ["superadmin", "admin"].includes(state.user?.role);
const ROLE_NAMES = { superadmin: "Super admin", admin: "Admin", requester: "Requester", user: "Standard" };
// Requesters and admins can import videos, fetch more of a creator or tag, and manage watches.
const canRequest = () => isAdmin() || state.user?.role === "requester";

// --- player ------------------------------------------------------------------------

const player = new Player($("feed"), {
  prefs,
  watchedSeconds: 3,
  autoScroll: () => prefs.autoScroll(),
  // Experimental fast scroll: a short clip from a random place in each video.
  fastSeconds: () => (state.user ? fastSeconds() : 0),
  fastGlide: () => Boolean(state.user && fastGlide()),
  // Not while a sheet (info, collections, Settings...) or the slowing-down veil is over it.
  canMoveOn: () => state.mode === "videos" && !overlayOpen() && !veilShown(),
  canSwipe: () => Boolean(state.user),
  extraExclude: () => (state.user ? [] : guestWatched.list().slice(-200)),
  onVerdict: (item, value, index) => sendVerdict(item, value, index),
  favourite: {
    visible: () => Boolean(state.user),
    toggle: (item) => toggleFavourite(item),
  },
  controls: [
    {
      icon: "nope",
      label: "Dislike",
      visible: () => Boolean(state.user),
      active: () => player.current?.verdict === "dislike",
      onClick: () => player.judge("dislike"),
    },
    {
      icon: "bookmark",
      label: "Save to collection",
      visible: () => Boolean(state.user),
      onClick: (item) => openSave(item),
    },
    { icon: "info", label: "Info", onClick: (item) => openInfo(item) },
    {
      icon: "undo",
      label: "Undo last verdict",
      visible: () => Boolean(state.user && state.lastVerdict),
      onClick: () => undoVerdict(),
    },
    {
      icon: "like",
      label: "Like",
      visible: () => Boolean(state.user),
      active: () => player.current?.verdict === "like",
      onClick: () => player.judge("like"),
    },
  ],
  onPage: (data) => {
    state.newOnly = Boolean(data.new_only);
    if (state.user) noteObsession(data.obsession);
    if (data.filter) setFilterChip(data.title || "Filtered");
  },
  allowanceMessage: (err) => allowanceMessage(err),
  emptyMessage: () => {
    if (state.filter) return filteredEmpty();
    if (!state.user) {
      return el(
        "div",
        {},
        el("p", {}, "Nothing to watch yet."),
        el("button", { type: "button", className: "button primary", onClick: openLogin }, "Log in"),
      );
    }
    return el(
      "div",
      {},
      el("p", {}, "No videos yet."),
      canRequest()
        ? el("button", { type: "button", className: "button primary", onClick: () => openRequestsSheet() }, "Import some")
        : el("p", { className: "muted" }, "Ask your admin to import some."),
    );
  },
});

player.on((type, detail) => {
  if (type === "muted") renderMute(detail);
  if (type === "active" && state.user) slowDown(() => player.currentVideo?.pause(), () => resumeVideo());
  if (type === "watched") {
    if (state.user) postView(detail.item, detail.seconds, false);
    else guestWatched.add(detail.item.id);
  }
  // Scrolled on past it: it's been seen, so it doesn't come back when the feed reloads.
  if (type === "left") {
    if (state.user) postView(detail.item, detail.seconds, detail.completed, true);
    else guestWatched.add(detail.item.id);
  }
});

function postView(item, seconds, completed, passed = false) {
  api("POST", `/videos/${item.id}/view`, {
    watched_s: Math.round(seconds * 10) / 10,
    completed: Boolean(completed),
    passed,
  }).catch(() => {});
}

// --- verdicts --------------------------------------------------------------------

async function sendVerdict(item, value, index) {
  const before = item.verdict ?? null;
  item.verdict = value;
  try {
    const result = await api("PUT", `/videos/${item.id}/verdict`, { value });
    state.lastVerdict = { item, previous: result.previous };
    noteVerdict("video", item, value);
  } catch (err) {
    item.verdict = before;
    toast(err instanceof ApiError ? err.message : "Could not save that.");
  }
}

async function undoVerdict() {
  const last = state.lastVerdict;
  if (!last) return;
  state.lastVerdict = null;
  try {
    if (last.previous) {
      await api("PUT", `/videos/${last.item.id}/verdict`, { value: last.previous });
    } else {
      await api("DELETE", `/videos/${last.item.id}/verdict`);
    }
    last.item.verdict = last.previous;
    // Back to it if it's in the feed that's open now (the feed may have changed since).
    player.goToItem(last.item);
    noteVerdict("video", last.item, last.previous);
    toast("Undone.");
  } catch (err) {
    state.lastVerdict = last;
    toast(err instanceof ApiError ? err.message : "Could not undo.");
  }
}

async function toggleFavourite(item) {
  const on = !item.favourite;
  try {
    await api(on ? "PUT" : "DELETE", `/videos/${item.id}/favourite`);
    toast(on ? "Added to Favourites." : "Removed from Favourites.");
    return on;
  } catch (err) {
    toast(err instanceof ApiError ? err.message : "Could not change Favourites.");
    return Boolean(item.favourite);
  }
}

function renderMute(muted) {
  const button = $("mute");
  button.innerHTML = muted ? icons.soundOff : icons.soundOn;
  button.setAttribute("aria-label", muted ? "Sound on" : "Mute");
  button.title = muted ? "Sound on" : "Mute";
}

$("mute").addEventListener("click", () => {
  const muted = !player.muted;
  player.setMuted(muted);
  if (!muted && player.currentVideo?.paused && !player.userPaused) player.play();
});

$("menu-button").addEventListener("click", () => {
  player.hideControls();
  openMenu({
    user: state.user,
    version: state.version,
    items: [
      { label: "Home", current: state.mode === "home", onSelect: goHome },
      state.videos ? { label: "Videos", current: state.mode === "videos" && !state.filter, onSelect: () => go(null) } : null,
      { label: "Recipes", current: state.mode === "recipes", onSelect: () => goRecipes(null) },
      state.user
        ? { label: "Movies & TV", current: state.mode === "picks" && state.pickKind === "watch", onSelect: () => goPicks("watch") }
        : null,
      state.user
        ? { label: "Date ideas", current: state.mode === "picks" && state.pickKind === "date", onSelect: () => goPicks("date") }
        : null,
      { label: "Search", hint: state.videos ? "Creators and tags" : "Authors and tags", onSelect: openSearchSheet },
      state.user ? { label: "Moods", current: state.filter?.startsWith("mood:"), onSelect: () => openMoods(library) } : null,
      state.user
        ? {
            label: "Collections",
            current: /^(collection:|history|disliked)/.test(state.filter || ""),
            onSelect: () => openCollections(library),
          }
        : null,
      state.user ? { label: "Taste", onSelect: () => openTaste(library) } : null,
      state.user ? { label: "Stats", hint: "Your week, month and year", onSelect: () => openStats(library) } : null,
      state.user
        ? {
            label: "Matches",
            hint: "What you both like",
            current: /^(match|partner):/.test(state.filter || ""),
            onSelect: () => openLinked({ openRecipes: openRecipesFiltered, openPicks: goPicks, videos: state.videos }),
          }
        : null,
      { label: "Settings", onSelect: () => openSettings() },
      canRequest() ? { label: "Requests", hint: "Import and watch", onSelect: () => openRequestsSheet() } : null,
      isAdmin() ? { label: "Admin", onSelect: () => location.assign("/admin") } : null,
      state.user ? { label: "Log out", onSelect: logout } : { label: "Log in", onSelect: openLogin },
    ],
  });
});

// --- routing -------------------------------------------------------------------------

// search:c12,t3,t5 = a creator and tags from Search, all of them on it (',all': seen ones too).
const FILTER = "((?:creator|tag|source|collection|mood|like):\\d+|search:[a-z0-9,]+|history|disliked|following)";
// The recipe feed also takes the linked-account feeds.
const RECIPE_FILTER = "((?:creator|tag|source|collection|mood|match|partner):\\d+|search:[a-z0-9,]+|history|disliked)";

const PICK_FILTER = "(liked|disliked|(?:match|partner|trip):\\d+)";

function routeFromHash() {
  if (["", "#", "#/"].includes(location.hash)) return { mode: "home", filter: null, category: null };
  const picks = location.hash.match(new RegExp(`^#/picks/(watch|date)(?:/${PICK_FILTER})?$`));
  if (picks) return { mode: "picks", pickKind: picks[1], filter: picks[2] || null, category: null };
  const recipes = location.hash.match(new RegExp(`^#/recipes(?:/(?:${RECIPE_FILTER}|category:(\\d+)))?$`));
  if (recipes) return { mode: "recipes", filter: recipes[1] || null, category: recipes[2] ? Number(recipes[2]) : null };
  const match = location.hash.match(new RegExp(`^#/feed/${FILTER}$`));
  return { mode: "videos", filter: match ? match[1] : null, category: null };
}

function setHash(hash, isHome) {
  if (location.hash === hash || (isHome && !location.hash && hash === "#/")) route();
  else location.hash = hash;
}

function go(filter) {
  setHash(filter ? `#/feed/${filter}` : "#/videos", false);
}

function goHome() {
  setHash("#/", true);
}

function goRecipes(filter) {
  setHash(filter ? `#/recipes/${filter}` : "#/recipes", false);
}

function goPicks(kind, filter = null) {
  setHash(filter ? `#/picks/${kind}/${filter}` : `#/picks/${kind}`, false);
}

// Movies and TV, and Date ideas: the top left button says what the cards are and
// opens a menu (new ones, liked, disliked, trips). Linked-account feeds get the
// filter chip (with a way back) instead.
function setPickChip(title = "") {
  const chip = $("category-chip");
  const linked = /^(match|partner):/.test(state.filter || "");
  chip.hidden = linked;
  chip.classList.toggle("active", Boolean(state.filter));
  const names = { liked: "Liked", disliked: "Disliked" };
  $("category-title").textContent = state.filter ? names[state.filter] || title || "Trip" : PICK_KINDS[state.pickKind].label;
  if (linked) {
    $("filter-chip").hidden = false;
    $("filter-title").textContent = title;
  }
}

function openDateAreas() {
  openDateSetup({ onChange: () => pickDeck.start(state.pickKind, state.filter) });
}

function pickMenu() {
  openPickMenu({
    kind: state.pickKind,
    filter: state.filter,
    trips: pickDeck.data?.trips || [],
    onPick: (filter) => goPicks(state.pickKind, filter),
    onSetup: openDateAreas,
  });
}

function setFilterChip(title) {
  const chip = $("filter-chip");
  chip.hidden = !state.filter;
  $("filter-title").textContent = title;
}

// The recipe feed's category button (top left, when no other filter is on).
function setCategoryChip(title) {
  const chip = $("category-chip");
  chip.hidden = state.mode !== "recipes" || Boolean(state.filter);
  chip.classList.toggle("active", Boolean(state.category));
  $("category-title").textContent = state.category ? capitalise(title) || "Category" : "All recipes";
}

function pickCategory() {
  openCategoryPicker({
    current: state.category,
    loggedIn: Boolean(state.user),
    onPick: (id) => goRecipes(id ? `category:${id}` : null),
  });
}

$("category-chip").addEventListener("click", () => (state.mode === "picks" ? pickMenu() : pickCategory()));

function route() {
  closeOverlay();
  const { mode, filter, category, pickKind } = routeFromHash();
  if (mode === "picks" && !state.user) {
    location.replace("#/recipes");
    return;
  }
  // Recipes only (an admin turned videos off for this viewer): every video route
  // goes to the recipe feed.
  if (mode === "videos" && !state.videos) {
    location.replace(filter ? `#/recipes/${filter}` : "#/recipes");
    return;
  }
  state.mode = mode;
  state.filter = filter;
  state.category = category;
  hideFetchPill();
  setFilterChip("");
  setCategoryChip("");
  const recipes = mode === "recipes";
  const picks = mode === "picks";
  const home = mode === "home";
  document.body.classList.toggle("recipe-mode", recipes || picks || home);
  document.body.classList.toggle("home-mode", home);
  $("feed").hidden = recipes || picks || home;
  $("recipes").hidden = !recipes;
  $("picks").hidden = !picks;
  $("home").hidden = !home;
  if (!picks) pickDeck.stop();
  if (home) {
    player.stop();
    renderHome();
  } else if (picks) {
    player.stop();
    state.pickKind = pickKind;
    setPickChip();
    pickDeck.start(pickKind, filter);
  } else if (recipes) {
    player.stop();
    deck.start(filter, category);
    lookForMatches();
  } else {
    player.start(filter);
    const creator = filter?.match(/^(?:creator:|search:c)(\d+)(?:,all)?$/);
    if (creator) fetchCreator(filter, Number(creator[1]));
  }
}

// Opening a creator's videos (or a search for just them) asks the importer for more of them (signed in only; the
// server skips it if one ran a few minutes ago), and new ones join the feed as they
// arrive, until the fetch is over or you leave the feed.
const FETCH_POLL_MS = 4000;
const FETCH_WATCH_MS = 20 * 60_000;
let creatorFetch = 0;

let fetchPillTimer = 0;

/** The small pill under the top bar saying how a creator's fetch is going. */
function showFetchPill(text, { busy = false, ms = 0 } = {}) {
  clearTimeout(fetchPillTimer);
  const pill = $("fetch-pill");
  pill.replaceChildren(...(busy ? [el("span", { className: "fetch-dot" })] : []), text);
  pill.hidden = false;
  if (ms) fetchPillTimer = setTimeout(hideFetchPill, ms);
}

function hideFetchPill() {
  clearTimeout(fetchPillTimer);
  $("fetch-pill").hidden = true;
}

async function fetchCreator(filter, id) {
  const token = ++creatorFetch;
  if (!state.user) return;
  const here = () => token === creatorFetch && state.mode === "videos" && state.filter === filter;
  const running = (status) => status === "queued" || status === "running";
  const who = () => $("filter-title").textContent.trim() || "this creator";
  const allOf = () => `That's all of ${who()}'s videos`;
  let result;
  try {
    result = await api("POST", `/creators/${id}/fetch`);
  } catch {
    return;
  }
  if (!here()) return;
  if (!running(result.status)) {
    // One ran a moment ago and found there are no more.
    if (result.exhausted) showFetchPill(allOf(), { ms: 5000 });
    return;
  }
  showFetchPill("Looking for more videos...", { busy: true });
  let after = result.after;
  let added = 0;
  const started = Date.now();
  while (Date.now() - started < FETCH_WATCH_MS) {
    await new Promise((resolve) => setTimeout(resolve, FETCH_POLL_MS));
    if (!here()) return;
    try {
      result = await api("GET", `/creators/${id}/fetch?after=${after}`);
    } catch {
      continue;
    }
    if (!here()) return;
    after = result.after;
    const fresh = player.addNew(result.items, filter);
    added += fresh;
    if (fresh) showFetchPill(added === 1 ? "1 new video so far..." : `${added} new videos so far...`, { busy: true });
    if (!running(result.status)) break;
  }
  if (!here()) return;
  if (added) showFetchPill(added === 1 ? "1 new video added" : `${added} new videos added`, { ms: 4000 });
  else if (result.exhausted) showFetchPill(allOf(), { ms: 6000 });
  else if (result.status === "done") showFetchPill(`No new videos from ${who()} just now`, { ms: 5000 });
  else if (result.status === "failed") showFetchPill("Couldn't look for more just now", { ms: 5000 });
  else hideFetchPill();
}

window.addEventListener("hashchange", route);

$("filter-chip").addEventListener("click", () => {
  if (history.length > 1 && state.cameFromMain) history.back();
  else if (state.mode === "recipes") goRecipes(null);
  else if (state.mode === "picks") goPicks(state.pickKind);
  else go(null);
});

function openFiltered(filter) {
  state.cameFromMain = !state.filter;
  go(filter);
}

function openRecipesFiltered(filter) {
  state.cameFromMain = state.mode === "recipes" && !state.filter;
  goRecipes(filter);
}

// Moods hold videos and recipes: open the one that matches the feed you're on.
const library = {
  openFeed: (filter) =>
    !state.videos || (state.mode === "recipes" && filter.startsWith("mood:"))
      ? openRecipesFiltered(filter)
      : openFiltered(filter),
  openRecipes: openRecipesFiltered,
  // Off: recipes only, so the screens leave out anything about videos.
  get videos() {
    return state.videos;
  },
};

function openSave(item) {
  player.hideControls();
  openAddToCollection(item);
}

// An empty collection, mood or search feed: say so when it only shows new ones.
function filteredEmpty() {
  if (!state.newOnly) return el("p", {}, "Nothing here yet.");
  if (state.filter?.startsWith("search:")) {
    return el(
      "div",
      {},
      el("p", {}, "Nothing new here."),
      el("p", { className: "muted small" }, "To see the ones you've already seen too, search again with 'Only new' off."),
      el("button", { type: "button", className: "button primary", onClick: openSearchSheet }, "Search again"),
    );
  }
  return el(
    "div",
    {},
    el("p", {}, "Nothing new here."),
    el("p", { className: "muted small" }, "It's set to show only new ones. Change that with 'Only new' in its settings ('⋯' in Collections, Edit in Moods)."),
  );
}

// --- experimental: daily allowance and slowing down ------------------------------------

// The main feed ran out of today's allowance (experimental): say so, and point to
// what's still open.
function allowanceMessage(err) {
  const what = state.videos ? "new videos and recipes" : "new recipes";
  return el(
    "div",
    {},
    el("p", {}, err?.message || "That's all for today."),
    el("p", { className: "muted" }, `You've had your ${what} for today. The feed starts again at midnight.`),
    el("button", { type: "button", className: "button primary", onClick: () => openCollections(library) }, "Your collections"),
  );
}

// Experimental slowing down: hold the next item behind a fading veil for a while.
function slowDown(onStart, onDone) {
  const ms = frictionDelay();
  if (!ms) return;
  onStart?.();
  showVeil(ms, onDone);
}

function resumeVideo() {
  if (state.mode === "videos" && prefs.autoplay() && !overlayOpen()) player.play();
}

// When the user last touched or scrolled, for fading colour on the recipe cards.
let lastInteraction = 0;
for (const type of ["pointerdown", "keydown", "wheel", "touchmove"]) {
  document.addEventListener(type, () => {
    lastInteraction = Date.now();
  }, { passive: true, capture: true });
}

// --- recipes -----------------------------------------------------------------------------

const deck = new RecipeDeck($("recipes"), {
  user: () => state.user,
  onTitle: (title) => setFilterChip(title),
  onCategory: (title) => setCategoryChip(title),
  onPage: (data) => {
    state.newOnly = Boolean(data.new_only);
    if (state.user) noteObsession(data.obsession);
  },
  onMatch: (item, users) => {
    if (!state.user) return;
    showMatch({ recipe: item, users, me: state.user.username, onOpen: () => deck.openSheet(item) });
  },
  openFeed: (filter) => openRecipesFiltered(filter),
  openEntity: (kind, entity) => openRecipesFiltered(`${kind}:${entity.id}`),
  openSave: (item) => openAddToCollection(item, "recipe"),
  allowanceMessage: (err) => allowanceMessage(err),
  onJudged: (item, value) => noteVerdict("recipe", item, value),
  onAdvance: () => {
    if (state.user) slowDown();
  },
  emptyMessage: (filter, category) => {
    if (filter) return filteredEmpty();
    if (category) {
      return el(
        "div",
        {},
        el("p", {}, "Nothing new in this category."),
        el("button", { type: "button", className: "button primary", onClick: pickCategory }, "Choose another"),
      );
    }
    if (!state.user) {
      return el(
        "div",
        {},
        el("p", {}, "No recipes to show yet."),
        el("button", { type: "button", className: "button primary", onClick: openLogin }, "Log in"),
      );
    }
    return el(
      "div",
      {},
      el("p", {}, "No new recipes right now."),
      el("p", { className: "muted small" }, "Recipes you've judged are in Collections."),
      canRequest()
        ? el(
            "button",
            { type: "button", className: "button primary", onClick: () => openRequestsSheet() },
            "Import some",
          )
        : null,
    );
  },
});

// --- the landing page ------------------------------------------------------------------
//
// Opens first: a tile for each section this viewer has (CLAUDE.md section 7).

function renderHome() {
  // New videos from creators you follow: a button under Videos when there are any.
  const followingNew = el("button", {
    type: "button",
    className: "home-following",
    hidden: true,
    onClick: () => openFiltered("following"),
  });
  if (state.user && state.videos) {
    api("GET", "/following/new")
      .then(({ count }) => {
        if (!count || !followingNew.isConnected) return;
        const shown = count > 98 ? "99+" : String(count);
        followingNew.replaceChildren(
          el("span", { className: "home-following-count" }, shown),
          el("span", {}, `new from people you follow`),
          el("span", { className: "home-following-go", "aria-hidden": "true" }, "\u203A"),
        );
        followingNew.setAttribute("aria-label", `${shown} new videos from people you follow`);
        followingNew.hidden = false;
      })
      .catch(() => {});
  }
  const tile = (icon, title, text, onClick, cls) =>
    el(
      "button",
      { type: "button", className: `home-tile ${cls}`, onClick },
      el("span", { className: "home-icon", "aria-hidden": "true" }, icon),
      el("span", { className: "home-text" }, el("strong", {}, title), el("span", {}, text)),
    );
  // Spark (Joe, 11 Dec 2026): the cards you swipe with someone; a both-like is a match.
  const spark = [
    state.user ? tile("\u{1F496}", "Date ideas", "Things to do near you, and away", () => goPicks("date"), "home-date") : null,
    state.user ? tile("\u{1F37F}", "Movies & TV", "What to watch together", () => goPicks("watch"), "home-watch") : null,
    tile("\u{1F35D}", "Recipes", "Swipe recipes to cook", () => goRecipes(null), "home-recipes"),
  ].filter(Boolean);
  $("home").replaceChildren(
    el(
      "div",
      { className: "home" },
      el("h1", { className: "home-title" }, "Tastebud"),
      el("p", { className: "home-sub" }, state.user ? `Hi ${state.user.username}. What are we picking?` : "What are we picking?"),
      el(
        "section",
        { className: "home-spark", "aria-labelledby": "spark-title" },
        el("h2", { className: "home-spark-title", id: "spark-title" }, "\u2728 Spark"),
        el(
          "p",
          { className: "home-spark-sub" },
          state.user
            ? "Swipe on your own or with someone you've linked. When you both like one, it's a match."
            : "Swipe with someone and see what you both like.",
        ),
        el("div", { className: "home-tiles" }, ...spark),
      ),
      // Videos stay separate, below Spark (Joe, 11 Dec 2026).
      state.videos
        ? el(
            "div",
            { className: "home-tiles home-more" },
            tile("\u{1F3AC}", "Videos", "Short videos, mostly recipes", () => go(null), "home-videos"),
            followingNew,
          )
        : null,
      state.user
        ? null
        : el(
            "p",
            { className: "home-note" },
            "Log in to swipe, and to pick movies, TV and date ideas with someone. ",
            el("button", { type: "button", className: "button small primary", onClick: openLogin }, "Log in"),
          ),
    ),
  );
}

// --- Movies and TV, Date ideas ------------------------------------------------------------

const pickDeck = new PickDeck($("picks"), {
  onPage: (data) => {
    if (state.mode === "picks") setPickChip(data.title || "");
  },
  onMatch: (item, users) =>
    showMatch({
      recipe: item,
      users,
      me: state.user.username,
      openLabel: "Details",
      placeholder: PICK_KINDS[item.kind].placeholder,
      onOpen: () => pickDeck.openSheet(item),
    }),
  onAdvance: () => slowDown(),
  emptyMessage: (kind, filter, data) => {
    if (filter) return filteredEmpty();
    if (kind === "watch") {
      return el(
        "div",
        {},
        el("p", {}, "No new movies or shows right now."),
        el("p", { className: "muted small" }, "Ones you've liked are under Liked (top left)."),
      );
    }
    if (!data?.home && !data?.partner_homes?.length) {
      return el(
        "div",
        {},
        el("p", {}, "Where are you?"),
        el("p", { className: "muted small" }, "Tell Tastebud your area and it'll find date ideas near you."),
        el("button", { type: "button", className: "button primary", onClick: openDateAreas }, "Set your area"),
      );
    }
    if (data?.researching) {
      return el(
        "div",
        {},
        el("span", { className: "spinner" }),
        el("p", {}, "Finding date ideas..."),
        el("p", { className: "muted small" }, "This takes a few minutes. They'll show up here."),
      );
    }
    return el(
      "div",
      {},
      el("p", {}, "That's all the date ideas for now."),
      el("p", { className: "muted small" }, "More are found every week, or when you run out."),
      el("button", { type: "button", className: "button", onClick: openDateAreas }, "Your area and trips"),
    );
  },
});

// Matches a linked account made while you were away ("It's a match!" on opening
// Recipes, or coming back to the app on it). At most once a minute.
let lastMatchCheck = 0;

function lookForMatches() {
  if (!state.user || state.mode !== "recipes" || Date.now() - lastMatchCheck < 60_000) return;
  lastMatchCheck = Date.now();
  checkNewMatches({
    me: state.user.username,
    canShow: () => state.mode === "recipes" && !overlayOpen(),
    onOpen: (recipe) => deck.openSheet(recipe),
    onSeeAll: (items) => {
      const partners = [...new Set(items.map((m) => m.user.id))];
      if (partners.length === 1) openRecipesFiltered(`match:${partners[0]}`);
      else openLinked({ openRecipes: openRecipesFiltered, videos: state.videos });
    },
  });
}

document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible") lookForMatches();
});

// --- creators and tags -----------------------------------------------------------------
//
// Tapping a creator or tag opens a feed of it. Requesters and admins get a choice:
// that feed, follow the creator (or fetch more of a tag now, or watch it). With
// experimental features on, a creator can also be made the obsession for a while.

function openEntity(kind, entity, item) {
  const filter = `${kind}:${entity.id}`;
  const obsess = kind === "creator" && state.videos && canObsess();
  if (!canRequest() && !obsess) {
    openFiltered(filter);
    return;
  }
  const name = kind === "creator" ? `@${entity.handle || entity.name}` : `#${entity.name}`;
  const source = item.source;
  let overlay = null;
  const action = (label, hint, run) =>
    el(
      "button",
      {
        type: "button",
        className: "menu-item",
        onClick: () => {
          overlay.close();
          run();
        },
      },
      el("span", {}, label),
      el("span", { className: "menu-hint" }, hint),
    );
  const count = entity.video_count;
  const everything =
    count === undefined || count === null
      ? `Everything in Tastebud from ${name}`
      : count === 1
        ? `The 1 video from ${name} in Tastebud`
        : `All ${formatCount(count)} videos from ${name} in Tastebud`;
  const show = action("Show videos", everything, () => openFiltered(filter));
  // Creators are followed (an instant fetch plus a watch, and the Following mood);
  // tags keep Fetch more and Watch.
  const body =
    kind === "creator"
      ? el(
          "div",
          { className: "menu-list entity-actions" },
          show,
          canRequest() ? followAction(entity, name, source, () => overlay) : null,
          obsess
            ? action("Obsess", `Only ${name} in your feed for a while`, () => openObsessionLength(entity, name))
            : null,
        )
      : el(
          "div",
          { className: "menu-list entity-actions" },
          show,
          action("Fetch more", `Import the latest from ${source.name} now`, () =>
            fetchMore({ kind, id: entity.id, source_id: source.id }),
          ),
          action("Watch", `Check ${source.name} for new ones every day`, () =>
            watchEntity({ kind, source_id: source.id, name: entity.name }),
          ),
        );
  overlay = openOverlay({ title: name, body });
}

/** Follow or Unfollow, once we know which (the button waits for the list). */
function followAction(creator, name, source, getOverlay) {
  const label = el("span", {}, "Follow");
  const hint = el("span", { className: "menu-hint" }, "Checking...");
  const button = el("button", { type: "button", className: "menu-item", disabled: true }, label, hint);
  let following = false;
  api("GET", "/requests/follows")
    .then((list) => {
      following = list.some((c) => c.id === creator.id);
      label.textContent = following ? "Unfollow" : "Follow";
      hint.textContent = following
        ? "Stop fetching their new videos and take them out of Following"
        : `Fetch their latest from ${source.name} now, keep checking for new ones and add them to Following`;
      button.disabled = false;
    })
    .catch(() => {
      hint.textContent = "Could not check who you follow.";
    });
  button.addEventListener("click", async () => {
    getOverlay()?.close();
    try {
      if (following) {
        await api("DELETE", `/requests/follows/${creator.id}`);
        toast(`Unfollowed ${name}.`);
      } else {
        const result = await api("PUT", `/requests/follows/${creator.id}`);
        toast(result.note || `Following ${name}. Fetching their latest now.`);
      }
    } catch (err) {
      toast(err instanceof ApiError ? err.message : "Could not change who you follow.");
    }
  });
  return button;
}

async function watchEntity(body) {
  try {
    const made = await api("POST", "/requests/watches", body);
    toast(`Watching ${made.label || body.name}.`);
  } catch (err) {
    toast(err instanceof ApiError ? err.message : "Could not add the watch.");
  }
}

// --- info sheet --------------------------------------------------------------------

function openInfo(item) {
  player.hideControls();
  const chips = el("div", { className: "chips" });
  if (item.creator) {
    chips.append(
      el(
        "button",
        { type: "button", className: "chip chip-creator", onClick: () => openEntity("creator", item.creator, item) },
        item.creator.avatar_url
          ? el("img", { className: "avatar", src: item.creator.avatar_url, alt: "", onError: (e) => e.target.remove() })
          : null,
        `@${item.creator.handle || item.creator.name}`,
      ),
    );
  }
  chips.append(
    el(
      "button",
      { type: "button", className: "chip", onClick: () => openFiltered(`source:${item.source.id}`) },
      item.source.name,
    ),
  );
  const tags = el(
    "div",
    { className: "chips" },
    ...item.tags.map((tag) =>
      el("button", { type: "button", className: "chip chip-tag", onClick: () => openEntity("tag", tag, item) }, `#${tag.name}`),
    ),
  );

  // How many of the creator's videos this viewer can see (the video page counts them).
  const creatorCount = el("dd", {}, "");
  const creatorFact = el("div", { hidden: true }, el("dt", {}, "Creator's videos"), creatorCount);
  if (item.creator) {
    api("GET", `/videos/${item.id}`)
      .then((full) => {
        const count = full.creator?.video_count;
        if (count === undefined || count === null) return;
        item.creator.video_count = count;
        creatorCount.textContent = formatCount(count);
        creatorFact.hidden = false;
      })
      .catch(() => {});
  }

  const m = item.metrics;
  const facts = [
    item.published_at ? ["Published", formatDate(item.published_at)] : null,
    m.view_count !== null ? ["Views", formatCount(m.view_count)] : null,
    m.like_count !== null ? ["Likes", formatCount(m.like_count)] : null,
    m.comment_count !== null ? ["Comments", formatCount(m.comment_count)] : null,
    item.duration_s ? ["Length", formatDuration(item.duration_s)] : null,
    item.found_by ? ["Found by", foundByText(item.found_by)] : null,
  ].filter(Boolean);
  const factList = el(
    "dl",
    { className: "facts" },
    item.creator ? creatorFact : null,
    ...facts.map(([k, v]) => el("div", {}, el("dt", {}, k), el("dd", {}, v))),
  );

  const description = el(
    "div",
    { className: "description" },
    richText(item.description || "", {
      tags: item.tags,
      onTag: (tag) => openEntity("tag", tag, item),
      noLinkHosts: item.source.link_hosts || [],
    }),
  );

  // No way back to the source site when an admin has turned its links off.
  const original =
    item.source.links !== false && item.original_url
      ? el(
          "a",
          { className: "button small", href: item.original_url, target: "_blank", rel: "noopener noreferrer" },
          `Open on ${item.source.name}`,
        )
      : null;

  // More like this: a feed of the videos most like it (shared tags, same creator).
  const similar = el(
    "button",
    { type: "button", className: "button small primary", onClick: () => openFiltered(`like:${item.id}`) },
    "More like this",
  );

  const body = el(
    "div",
    { className: "info" },
    chips,
    el("p", { className: "info-actions" }, similar),
    factList,
    item.tags.length ? tags : null,
    item.description ? description : el("p", { className: "muted" }, "No description."),
    original ? el("p", {}, original) : null,
  );
  openOverlay({ title: item.title || "Untitled", body });
}

// --- login, logout, settings ---------------------------------------------------------

function openLogin() {
  const username = el("input", { name: "username", autocomplete: "username", autocapitalize: "none", required: true });
  const password = el("input", { name: "password", type: "password", autocomplete: "current-password", required: true });
  const error = el("p", { className: "error", role: "alert" });
  const form = el(
    "form",
    { className: "form" },
    el("label", {}, "Username", username),
    el("label", {}, "Password", password),
    el("button", { type: "submit", className: "button primary" }, "Log in"),
    error,
  );
  const overlay = openOverlay({ title: "Log in", body: form });
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    error.textContent = "";
    const button = form.querySelector("button");
    button.disabled = true;
    try {
      const me = await api("POST", "/auth/login", { username: username.value.trim(), password: password.value });
      password.value = "";
      setMe(me);
      overlay.close();
      toast(`Welcome, ${me.user.username}.`);
      route();
      openInstallHelp({ afterLogin: true });
    } catch (err) {
      error.textContent = err instanceof ApiError ? err.message : "Could not reach Tastebud.";
    } finally {
      button.disabled = false;
    }
  });
  setTimeout(() => username.focus(), 300);
}

async function logout() {
  try {
    await api("POST", "/auth/logout");
  } catch {
    // the session is gone either way
  }
  // Ask again what a guest may see (guests may have videos off).
  let me = { user: null, version: state.version, videos: false };
  try {
    me = await api("GET", "/auth/me");
  } catch {
    // offline: assume the least
  }
  setMe(me.user ? { ...me, user: null, videos: false } : me);
  toast("Logged out.");
  goHome();
}

function toggle(label, hint, checked, onChange) {
  const input = el("input", { type: "checkbox", checked, role: "switch" });
  input.addEventListener("change", () => onChange(input.checked));
  return el(
    "label",
    { className: "toggle" },
    el("span", {}, el("span", { className: "toggle-label" }, label), el("span", { className: "muted small" }, hint)),
    input,
  );
}

/** focus: "deeper" scrolls to Go deeper (coming back from its mood picker). */
function openSettings(focus = null) {
  const body = el("div", { className: "settings" });
  // Playback settings are for videos only.
  if (state.videos) {
    body.append(
      el("h3", {}, "Playback"),
      toggle("Autoplay", "Start each video as soon as it's on screen.", prefs.autoplay(), (on) => prefs.set("autoplay", on)),
      toggle("Auto-scroll", "When a video ends, go on to the next one instead of playing it again.", prefs.autoScroll(), (on) => {
        prefs.set("autoscroll", on);
        if (player.currentVideo) player.currentVideo.loop = !player.autoNext();
      }),
    );
  }
  body.append(
    el("h3", {}, "App"),
    el("button", { type: "button", className: "button", onClick: () => openInstallHelp() }, "Install as an app"),
  );
  // Only for accounts an admin turned experimental features on for.
  if (state.user?.experimental) body.append(el("h3", {}, "Experimental features"), experimentsSettings({
        videos: state.videos,
        reopen: () => openSettings("deeper"),
        focus,
        onDeeperChange: () => (state.deeperChanged = true),
      }),
    );
  if (state.user) body.append(el("h3", {}, "Change password"), passwordForm());
  body.append(el("h3", {}, "About"), el("p", { className: "muted" }, `Tastebud v${state.version}`));
  if (state.user) body.append(el("p", { className: "muted small" }, `Logged in as ${state.user.username} (${ROLE_NAMES[state.user.role] || state.user.role})`));
  openOverlay({ title: "Settings", body, onClose: reloadAfterDeeper });
}

/** Go deeper was changed: load the main video feed again, so the videos already in it
 * follow the new setting. Waits while another sheet (its mood picker) is open. */
function reloadAfterDeeper() {
  setTimeout(() => {
    if (!state.deeperChanged || overlayOpen()) return;
    state.deeperChanged = false;
    player.forgetMain();
    if (state.mode === "videos" && !state.filter) route();
  }, 0);
}

function passwordForm() {
  const current = el("input", { type: "password", autocomplete: "current-password", required: true });
  const next = el("input", { type: "password", autocomplete: "new-password", minLength: 12, required: true });
  const again = el("input", { type: "password", autocomplete: "new-password", minLength: 12, required: true });
  const message = el("p", { className: "error", role: "alert" });
  const form = el(
    "form",
    { className: "form" },
    el("label", {}, "Current password", current),
    el("label", {}, "New password (at least 12 characters)", next),
    el("label", {}, "New password again", again),
    el("button", { type: "submit", className: "button" }, "Change password"),
    message,
  );
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    message.textContent = "";
    if (next.value !== again.value) {
      message.textContent = "The new passwords don't match.";
      return;
    }
    try {
      await api("POST", "/auth/password", { current_password: current.value, new_password: next.value });
      form.reset();
      toast("Password changed. Your other devices are logged out.");
    } catch (err) {
      message.textContent = err instanceof ApiError ? err.message : "Could not change the password.";
    }
  });
  return form;
}

function openSearchSheet() {
  openSearch({ ...library, videos: state.videos, inRecipes: state.mode === "recipes" });
}

function openRequestsSheet() {
  openRequests({
    isAdmin: isAdmin(),
    videos: state.videos,
    onLibraryChanged: () => {
      toast("Import finished.");
      if (state.mode === "recipes") {
        if (!deck.current) deck.start(state.filter, state.category);
      } else if (!player.items.length) player.start(state.filter);
    },
  });
}

// --- keyboard (desktop) ---------------------------------------------------------------

document.addEventListener("keydown", (event) => {
  if (overlayOpen() || event.target.closest?.("input, textarea, select")) return;
  if (event.key === "/") {
    event.preventDefault();
    openSearchSheet();
    return;
  }
  if (state.mode === "home") return;
  if (state.mode === "picks") {
    const keys = { ArrowRight: () => pickDeck.judge("like"), ArrowLeft: () => pickDeck.judge("dislike"), u: () => pickDeck.undo(), i: () => pickDeck.current && pickDeck.openSheet(pickDeck.current) };
    if (keys[event.key]) {
      event.preventDefault();
      keys[event.key]();
    }
    return;
  }
  if (state.mode === "recipes") {
    if (event.key === "c" && !state.filter) {
      pickCategory();
      event.preventDefault();
    } else if (deck.key(event)) event.preventDefault();
    return;
  }
  const actions = {
    ArrowDown: () => player.next(),
    PageDown: () => player.next(),
    j: () => player.next(),
    ArrowUp: () => player.previous(),
    PageUp: () => player.previous(),
    k: () => player.previous(),
    " ": () => player.togglePlay(),
    m: () => $("mute").click(),
    i: () => player.current && openInfo(player.current),
    ArrowRight: () => state.user && player.judge("like"),
    ArrowLeft: () => state.user && player.judge("dislike"),
    u: () => undoVerdict(),
    s: () => state.user && player.current && openSave(player.current),
    f: () => player.slides[player.active]?.querySelector(".caption-heart")?.click(),
  };
  const action = actions[event.key];
  if (action) {
    event.preventDefault();
    action();
  }
});

// --- start -----------------------------------------------------------------------------

function setMe(me) {
  if (state.user?.id !== me.user?.id) {
    // Another account (or logged out): nothing loaded for the last one may stay, not
    // even the main feed kept aside or the videos still buffered in the player.
    state.lastVerdict = null;
    player.stop(false);
    lastMatchCheck = 0;
  }
  state.user = me.user;
  state.version = me.version;
  state.videos = me.videos !== false;
  if (me.watched_seconds) player.options.watchedSeconds = me.watched_seconds;
  document.body.classList.toggle("guest", !me.user);
  loadExperiments(me.user);
}

// Experimental features: timed mode's lock screen and the shrinking videos.
initExperiments({
  onLocked: () => player.pause(),
  // These change what the main feed holds, so a main feed kept aside is dropped.
  onUnlocked: () => {
    player.forgetMain();
    route();
  },
  // Obsession mode: picked, over (after its hours, or at midnight), or something else was refused.
  onObsessionStarted: () => {
    player.forgetMain();
    go(null);
  },
  onObsessionEnded: () => {
    player.forgetMain();
    if (state.mode === "videos" && !state.filter) route();
  },
  onObsessionBlocked: (detail) => {
    player.forgetMain();
    toast(detail.until ? `Only ${detail.name} ${untilText(detail.until)}.` : `Only ${detail.name} for now.`);
    if (state.videos && (state.mode !== "videos" || state.filter)) go(null);
  },
  logout: () => logout(),
  pause: () => player.currentVideo?.pause(),
  resume: () => resumeVideo(),
  userId: () => state.user?.id,
  isWatching: () =>
    state.mode === "videos" &&
    document.visibilityState === "visible" &&
    Boolean(player.currentVideo && !player.currentVideo.paused),
  isBrowsing: () =>
    document.visibilityState === "visible" &&
    (state.mode === "videos"
      ? Boolean(player.currentVideo && !player.currentVideo.paused)
      : Date.now() - lastInteraction < 30_000),
});

async function boot() {
  captureInstallPrompt();
  renderMute(true);
  $("menu-button").innerHTML = icons.burger;
  try {
    setMe(await api("GET", "/auth/me"));
  } catch {
    toast("Could not reach Tastebud.");
  }
  route();
  if ("serviceWorker" in navigator && window.isSecureContext) {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  }
}

boot();
