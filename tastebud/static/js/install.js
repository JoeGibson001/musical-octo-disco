// "Install Tastebud as an app": shown after logging in (unless it is already installed
// or the user said not to), and from Settings. Steps for Android and for iPhone / iPad,
// the one for this device first. Where the browser offers it (Android Chrome), an
// Install button opens the browser's own install prompt.

import { el } from "./format.js";
import { openOverlay } from "./sheets.js";

const HIDE_KEY = "tastebud.installHelp.hidden";

let deferredPrompt = null;

/** Keep the browser's install prompt for the Install button (call once at start). */
export function captureInstallPrompt() {
  window.addEventListener("beforeinstallprompt", (event) => {
    event.preventDefault();
    deferredPrompt = event;
  });
  window.addEventListener("appinstalled", () => {
    deferredPrompt = null;
  });
}

/** Running as the installed app (home screen), not in a browser tab. */
export function isInstalled() {
  return window.matchMedia?.("(display-mode: standalone)").matches || window.navigator.standalone === true;
}

function platform() {
  const ua = navigator.userAgent || "";
  // iPadOS reports itself as a Mac; touch points give it away.
  if (/iPhone|iPad|iPod/.test(ua) || (/Macintosh/.test(ua) && navigator.maxTouchPoints > 1)) return "ios";
  if (/Android/.test(ua)) return "android";
  return "other";
}

const shareIcon =
  '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" ' +
  'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 3v12M8 7l4-4 4 4"/>' +
  '<path d="M6 11H5a1 1 0 0 0-1 1v8a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-8a1 1 0 0 0-1-1h-1"/></svg>';
const menuIcon =
  '<svg viewBox="0 0 24 24" width="18" height="18" fill="currentColor" aria-hidden="true">' +
  '<circle cx="12" cy="5" r="2"/><circle cx="12" cy="12" r="2"/><circle cx="12" cy="19" r="2"/></svg>';

function icon(markup) {
  const span = el("span", { className: "install-icon" });
  span.innerHTML = markup;
  return span;
}

function steps(title, items, current) {
  return el(
    "section",
    { className: `install-steps${current ? " current" : ""}` },
    el("h3", {}, title, current ? el("span", { className: "install-this" }, "This device") : null),
    el("ol", {}, ...items.map((parts) => el("li", {}, ...parts))),
  );
}

function androidSteps(current) {
  return steps(
    "Android (Chrome)",
    [
      ["Tap the menu button ", icon(menuIcon), " at the top right."],
      ["Tap ", el("strong", {}, "Install app"), " (or ", el("strong", {}, "Add to Home screen"), ")."],
      ["Tap ", el("strong", {}, "Install"), ". Tastebud gets its own icon on your home screen."],
    ],
    current,
  );
}

function iosSteps(current) {
  return steps(
    "iPhone and iPad (Safari)",
    [
      ["Tap the Share button ", icon(shareIcon), " (at the bottom on iPhone, at the top on iPad)."],
      ["Scroll down and tap ", el("strong", {}, "Add to Home Screen"), "."],
      ["Tap ", el("strong", {}, "Add"), ". Open Tastebud from its new icon on your home screen."],
    ],
    current,
  );
}

/**
 * Show the install steps. After a login (`afterLogin`), it is skipped when the app is
 * already installed or the user ticked "Don't show this again".
 */
export function openInstallHelp({ afterLogin = false } = {}) {
  if (afterLogin && (isInstalled() || localStorage.getItem(HIDE_KEY) === "1")) return;
  const device = platform();
  const android = androidSteps(device === "android");
  const ios = iosSteps(device === "ios");
  const install = deferredPrompt
    ? el(
        "button",
        {
          type: "button",
          className: "button primary",
          onClick: async () => {
            const prompt = deferredPrompt;
            deferredPrompt = null;
            overlay.close();
            prompt.prompt();
            await prompt.userChoice.catch(() => null);
          },
        },
        "Install Tastebud",
      )
    : null;
  const hide = el("input", { type: "checkbox", checked: localStorage.getItem(HIDE_KEY) === "1" });
  hide.addEventListener("change", () => {
    if (hide.checked) localStorage.setItem(HIDE_KEY, "1");
    else localStorage.removeItem(HIDE_KEY);
  });
  const body = el(
    "div",
    { className: "install-help" },
    el(
      "p",
      { className: "muted" },
      isInstalled()
        ? "You're using the installed app. To install it on another phone, open Tastebud in its browser and:"
        : "Add Tastebud to your home screen and it opens full screen like any other app, with no browser bars.",
    ),
    install,
    ...(device === "ios" ? [ios, android] : [android, ios]),
    afterLogin ? el("label", { className: "check" }, hide, el("span", {}, "Don't show this again")) : null,
    el("button", { type: "button", className: "button", onClick: () => overlay.close() }, "Done"),
  );
  const overlay = openOverlay({ title: "Install as an app", body });
  return overlay;
}
