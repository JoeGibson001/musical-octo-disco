// Overlays: bottom sheets (info, login, settings, admin) and the burger panel.
// One overlay at a time. Tapping outside, the close button, Escape or dragging a
// sheet down closes it.

import { el } from "./format.js";
import { iconButton } from "./icons.js";

let current = null;

export function closeOverlay() {
  if (current) current.close();
}

export function overlayOpen() {
  return current !== null;
}

/**
 * Opens an overlay.
 *   kind: "sheet" (slides up from the bottom) or "panel" (slides in from the right)
 *   title: heading text (sheets only)
 *   body: a Node
 *   onClose: called once after it closes
 */
export function openOverlay({ kind = "sheet", title = "", body, onClose, label }) {
  closeOverlay();

  const backdrop = el("div", { className: "backdrop" });
  const closeButton = iconButton("close", "Close", "icon-button sheet-close");
  const header =
    kind === "sheet"
      ? el("header", { className: "sheet-header" }, el("div", { className: "grabber" }), el("h2", {}, title), closeButton)
      : null;
  const content = el("div", { className: `${kind}-content` }, body);
  const box = el(
    "section",
    { className: kind, role: "dialog", "aria-modal": "true", "aria-label": label || title || "Menu" },
    header,
    content,
  );
  document.body.append(backdrop, box);

  let closed = false;
  const overlay = {
    box,
    content,
    close() {
      if (closed) return;
      closed = true;
      document.removeEventListener("keydown", onKey);
      backdrop.classList.remove("open");
      box.classList.remove("open");
      box.style.transform = "";
      const done = () => {
        backdrop.remove();
        box.remove();
      };
      box.addEventListener("transitionend", done, { once: true });
      setTimeout(done, 400);
      if (current === overlay) current = null;
      if (onClose) onClose();
    },
  };

  const onKey = (event) => {
    if (event.key === "Escape") overlay.close();
  };
  document.addEventListener("keydown", onKey);
  backdrop.addEventListener("click", () => overlay.close());
  closeButton.addEventListener("click", () => overlay.close());
  if (header) dragToClose(header, box, () => overlay.close());

  current = overlay;
  // Force a layout at the closed position so adding "open" runs the transition.
  // (No requestAnimationFrame: it never fires in a background tab.)
  void box.getBoundingClientRect();
  backdrop.classList.add("open");
  box.classList.add("open");
  return overlay;
}

function dragToClose(handle, box, close) {
  let startY = null;
  let dy = 0;
  handle.addEventListener("pointerdown", (event) => {
    if (event.target.closest("button")) return;
    startY = event.clientY;
    dy = 0;
    handle.setPointerCapture(event.pointerId);
    box.classList.add("dragging");
  });
  handle.addEventListener("pointermove", (event) => {
    if (startY === null) return;
    dy = Math.max(0, event.clientY - startY);
    box.style.transform = `translateY(${dy}px)`;
  });
  const end = () => {
    if (startY === null) return;
    startY = null;
    box.classList.remove("dragging");
    if (dy > 80) close();
    else box.style.transform = "";
  };
  handle.addEventListener("pointerup", end);
  handle.addEventListener("pointercancel", end);
}

let toastTimer = null;

/** A short message at the top of the screen. */
export function toast(message, ms = 2500) {
  let node = document.getElementById("toast");
  if (!node) {
    node = el("div", { id: "toast", className: "toast", role: "status" });
    document.body.append(node);
  }
  node.textContent = message;
  node.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => node.classList.remove("show"), ms);
}
