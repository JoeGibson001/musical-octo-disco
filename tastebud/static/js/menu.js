// The burger menu: a panel that slides in from the right over the video.

import { el } from "./format.js";
import { openOverlay } from "./sheets.js";

/**
 * items: [{ label, onSelect, hint?, current? }] (null entries are skipped)
 * user: the logged-in user or null
 */
export function openMenu({ user, version, items }) {
  const list = el("nav", { className: "menu-list", "aria-label": "Main menu" });
  let overlay = null;
  for (const item of items) {
    if (!item) continue;
    list.append(
      el(
        "button",
        {
          type: "button",
          className: `menu-item${item.current ? " current" : ""}`,
          onClick: () => {
            overlay.close();
            item.onSelect();
          },
        },
        el("span", {}, item.label),
        item.hint ? el("span", { className: "menu-hint" }, item.hint) : null,
      ),
    );
  }
  const body = el(
    "div",
    { className: "menu" },
    el(
      "div",
      { className: "menu-head" },
      el("img", { className: "menu-logo", src: "/static/icons/icon-192.png", alt: "", width: 40, height: 40 }),
      el(
        "div",
        {},
        el("div", { className: "menu-brand" }, "Tastebud"),
        el("div", { className: "muted small" }, user ? `Logged in as ${user.username}` : "Watching as a guest"),
      ),
    ),
    list,
    el("div", { className: "menu-foot muted small" }, `v${version}`),
  );
  overlay = openOverlay({ kind: "panel", body, label: "Menu" });
  return overlay;
}
