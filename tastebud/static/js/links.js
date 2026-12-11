// Linked accounts (burger > Matches): link with someone by code, compare recipe likes,
// open the recipes you both like. And the "It's a match!" screen, shown when you like
// a recipe a linked account already likes, or when you come back to matches they made.

import { api, ApiError } from "./api.js";
import { el, formatCount, formatDate } from "./format.js";
import { linkPickStats } from "./picks.js";
import { openOverlay, toast } from "./sheets.js";

const errorText = (err, fallback) => (err instanceof ApiError ? err.message : fallback);

const recipesText = (n) => `${formatCount(n)} recipe${n === 1 ? "" : "s"}`;

const initial = (name) => (name || "?").trim().charAt(0).toUpperCase() || "?";

function minutesLeft(iso) {
  return Math.max(1, Math.round((new Date(iso) - Date.now()) / 60000));
}

/**
 * The Matches screen. openRecipes(filter): open a recipe feed ("match:3", "partner:3").
 */
export function openLinked({ openRecipes, openPicks, videos = true }) {
  const list = el("div", { className: "link-list" }, el("div", { className: "list-loading" }, el("span", { className: "spinner" })));
  const codeBox = el("div", { className: "link-code-box" });
  const enterInput = el("input", {
    type: "text",
    className: "link-code-input",
    placeholder: "ABCD-EFGH",
    autocomplete: "off",
    autocapitalize: "characters",
    spellcheck: false,
    maxLength: 12,
    "aria-label": "Their code",
  });
  const enterMessage = el("p", { className: "error", role: "alert" });
  const enterForm = el(
    "form",
    { className: "link-enter" },
    enterInput,
    el("button", { type: "submit", className: "button primary" }, "Link"),
  );
  const body = el(
    "div",
    { className: "library links" },
    el(
      "p",
      { className: "muted small" },
      videos
        ? "Link with someone to compare likes on recipes, movies and TV, and date ideas. When you both like one, it's a match. Only those likes are shared: dislikes, videos and collections stay private."
        : "Link with someone to compare likes on recipes, movies and TV, and date ideas. When you both like one, it's a match. Only those likes are shared: dislikes and collections stay private.",
    ),
    list,
    el("h3", {}, "Link an account"),
    el("p", { className: "muted small" }, "One of you shows a code, the other enters it on their phone."),
    codeBox,
    enterForm,
    enterMessage,
  );
  const overlay = openOverlay({ title: "Matches", body });
  let maxLinks = 10;

  function go(filter, kind = null) {
    overlay.close();
    if (kind) openPicks(kind, filter);
    else openRecipes(filter);
  }

  function stat(count, label, filter, strong = false, kind = null) {
    return el(
      "button",
      { type: "button", className: `link-stat${strong ? " strong" : ""}`, disabled: !count, onClick: () => go(filter, kind) },
      el("span", { className: "link-stat-count" }, formatCount(count)),
      el("span", { className: "link-stat-label" }, label),
    );
  }

  function card(link) {
    const unlink = el("button", { type: "button", className: "button small" }, "Unlink");
    unlink.addEventListener("click", async () => {
      if (unlink.dataset.armed !== "1") {
        unlink.dataset.armed = "1";
        unlink.textContent = `Unlink ${link.username}?`;
        setTimeout(() => {
          unlink.dataset.armed = "";
          unlink.textContent = "Unlink";
        }, 4000);
        return;
      }
      try {
        await api("DELETE", `/links/${link.user_id}`);
        toast(`Unlinked from ${link.username}.`);
        load();
      } catch (err) {
        toast(errorText(err, "Could not unlink."));
      }
    });
    return el(
      "div",
      { className: "link-card" },
      el(
        "div",
        { className: "link-head" },
        el("span", { className: "link-avatar", "aria-hidden": "true" }, initial(link.username)),
        el(
          "div",
          { className: "link-name" },
          el("strong", {}, link.username),
          el("span", { className: "muted small" }, `Linked ${formatDate(link.linked_at)}`),
        ),
        unlink,
      ),
      el(
        "div",
        { className: "link-stats" },
        stat(link.both_like, "you both like", `match:${link.user_id}`, true),
        stat(link.to_try, `${link.username} likes, new to you`, `partner:${link.user_id}`),
      ),
      el(
        "p",
        { className: "muted small" },
        `You like ${recipesText(link.you_like)}, ${link.username} likes ${formatCount(link.they_like)}.`,
      ),
      openPicks ? pickStats(link) : null,
    );
  }

  // Movies and TV, and Date ideas (CLAUDE.md section 22): filled in once they load.
  function pickStats(link) {
    const box = el("div", { className: "link-picks" });
    linkPickStats(link.user_id).then((rows) => {
      box.replaceChildren(
        ...rows.map((row) =>
          el(
            "div",
            { className: "link-pick" },
            el("h4", {}, row.label),
            el(
              "div",
              { className: "link-stats" },
              stat(row.both_like, "you both like", `match:${link.user_id}`, true, row.kind),
              stat(row.to_try, `${link.username} likes, new to you`, `partner:${link.user_id}`, false, row.kind),
            ),
          ),
        ),
      );
    });
    return box;
  }

  function showCode(code, expiresAt) {
    const copy = el("button", { type: "button", className: "button small" }, "Copy");
    copy.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(code);
        toast("Copied.");
      } catch {
        toast("Could not copy. Read it out instead.");
      }
    });
    const share = navigator.share
      ? el(
          "button",
          {
            type: "button",
            className: "button small",
            onClick: () => navigator.share({ text: `My Tastebud link code: ${code}` }).catch(() => {}),
          },
          "Share",
        )
      : null;
    const cancel = el("button", { type: "button", className: "button small" }, "Cancel");
    cancel.addEventListener("click", async () => {
      try {
        await api("DELETE", "/links/invite");
      } catch {
        // It runs out on its own anyway.
      }
      drawCodeButton(false);
    });
    codeBox.replaceChildren(
      el("div", { className: "link-code", "aria-label": `Your code: ${code.split("").join(" ")}` }, code),
      el("p", { className: "muted small" }, `Works once, for ${minutesLeft(expiresAt)} minutes.`),
      el("div", { className: "row-links" }, copy, share, cancel),
    );
  }

  function drawCodeButton(waiting) {
    const make = el("button", { type: "button", className: "button" }, waiting ? "Show a new code" : "Show my code");
    make.addEventListener("click", async () => {
      make.disabled = true;
      try {
        const invite = await api("POST", "/links/invite");
        showCode(invite.code, invite.expires_at);
      } catch (err) {
        make.disabled = false;
        toast(errorText(err, "Could not make a code."));
      }
    });
    codeBox.replaceChildren(make);
    if (waiting) codeBox.append(el("p", { className: "muted small" }, "Your last code is still waiting. A new one replaces it."));
  }

  enterForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    enterMessage.textContent = "";
    const code = enterInput.value.trim();
    if (!code) return;
    try {
      const link = await api("POST", "/links", { code });
      enterInput.value = "";
      const already = link.both_like
        ? ` You already both like ${formatCount(link.both_like)} recipe${link.both_like === 1 ? "" : "s"}.`
        : "";
      toast(`Linked with ${link.username}.${already}`, 4000);
      load();
    } catch (err) {
      enterMessage.textContent = errorText(err, "Could not link.");
    }
  });

  async function load() {
    try {
      const data = await api("GET", "/links");
      maxLinks = data.max_links;
      list.replaceChildren(
        ...(data.links.length
          ? data.links.map(card)
          : [el("p", { className: "muted" }, "You're not linked with anyone yet.")]),
      );
      const full = data.links.length >= maxLinks;
      enterForm.hidden = full;
      if (full) codeBox.replaceChildren(el("p", { className: "muted small" }, `You can link with up to ${maxLinks} people.`));
      else if (!codeBox.querySelector(".link-code")) drawCodeButton(Boolean(data.invite_expires_at));
    } catch (err) {
      list.replaceChildren(el("p", { className: "error" }, errorText(err, "Could not load your links.")));
    }
  }

  load();
  return overlay;
}

// --- "It's a match!" -----------------------------------------------------------------------

function namesText(users) {
  const names = users.map((u) => u.username);
  if (names.length <= 1) return names[0] || "";
  return `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`;
}

/**
 * The match screen.
 *   recipe: the recipe card data (photo, title)
 *   users: the linked accounts that like it too ([{id, username}])
 *   me: your username
 *   more: how many other new matches there are (0 for a live match)
 *   onOpen(): show the recipe. onSeeAll(): open the matches (only when more > 0).
 */
export function showMatch({ recipe, users, me, more = 0, onOpen, onSeeAll, openLabel = "Open recipe", placeholder = "🍽" }) {
  const reduce = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
  const photo = recipe.thumb_url
    ? el("img", { className: "match-photo", src: recipe.thumb_url, alt: "" })
    : el("div", { className: "match-photo empty" }, placeholder);
  const hearts = el("div", { className: "match-hearts", "aria-hidden": "true" });
  if (!reduce) {
    for (let i = 0; i < 14; i += 1) {
      const heart = el("span", { className: "match-heart" }, "♥");
      heart.style.left = `${5 + Math.random() * 90}%`;
      heart.style.animationDelay = `${0.3 + Math.random() * 1.6}s`;
      heart.style.fontSize = `${14 + Math.random() * 22}px`;
      heart.style.setProperty("--drift", `${Math.round(Math.random() * 80 - 40)}px`);
      hearts.append(heart);
    }
  }
  let overlay = null;
  const done = (then) => () => {
    overlay.close();
    then?.();
  };
  const buttons = el(
    "div",
    { className: "match-buttons" },
    el("button", { type: "button", className: "button primary match-open", onClick: done(onOpen) }, openLabel),
    more > 0 && onSeeAll
      ? el("button", { type: "button", className: "button match-more", onClick: done(onSeeAll) }, `See all ${formatCount(more + 1)} new matches`)
      : null,
    el("button", { type: "button", className: "button match-keep", onClick: done() }, "Keep swiping"),
  );
  const backdropPhoto = el("div", { className: "match-blur", "aria-hidden": "true" });
  if (recipe.thumb_url) backdropPhoto.style.backgroundImage = `url("${recipe.thumb_url}")`;
  const body = el(
    "div",
    { className: `match-screen${reduce ? " still" : ""}` },
    backdropPhoto,
    hearts,
    el("h2", { className: "match-title" }, "It's a match!"),
    el("p", { className: "match-sub" }, `You and ${namesText(users)} both like`),
    el(
      "div",
      { className: "match-row" },
      el("span", { className: "match-face me" }, initial(me)),
      el("div", { className: "match-photo-ring" }, photo),
      el("span", { className: "match-face them" }, initial(users[0]?.username)),
    ),
    el("p", { className: "match-recipe" }, recipe.title || "this one"),
    buttons,
  );
  overlay = openOverlay({ kind: "match", body, label: "It's a match" });
  // A buzz on phones (only allowed once you've tapped the page).
  if (!reduce && navigator.userActivation?.hasBeenActive) navigator.vibrate?.([40, 60, 40]);
  setTimeout(() => overlay.box.querySelector(".match-open")?.focus({ preventScroll: true }), 50);
  return overlay;
}

/** Matches made while you were away: show the newest with "It's a match!", once.
 * canShow(): false when now is a bad time (another sheet is open). */
export async function checkNewMatches({ me, canShow = () => true, onOpen, onSeeAll }) {
  let data;
  try {
    data = await api("GET", "/recipes/matches/new");
  } catch {
    return;
  }
  // Not over another sheet: they stay new until the next look.
  if (!data.items.length || !canShow()) return;
  api("POST", "/recipes/matches/seen").catch(() => {});
  const first = data.items[0];
  showMatch({
    recipe: first.recipe,
    users: [first.user],
    me,
    more: data.total - 1,
    onOpen: () => onOpen(first.recipe),
    onSeeAll: () => onSeeAll(data.items),
  });
}
