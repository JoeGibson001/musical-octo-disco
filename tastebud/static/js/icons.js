// Inline SVG icons (24x24, drawn with currentColor). No icon font, no CDN.

const svg = (body, extra = "") =>
  `<svg viewBox="0 0 24 24" width="24" height="24" aria-hidden="true" focusable="false" ` +
  `fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" ` +
  `stroke-linejoin="round"${extra}>${body}</svg>`;

export const icons = {
  burger: svg('<path d="M4 7h16M4 12h16M4 17h16"/>'),
  close: svg('<path d="M6 6l12 12M18 6L6 18"/>'),
  soundOn: svg(
    '<path d="M4 10v4h4l5 4V6L8 10H4z"/><path d="M16.5 8.5a5 5 0 0 1 0 7"/>' +
      '<path d="M19 6a8.5 8.5 0 0 1 0 12"/>',
  ),
  soundOff: svg('<path d="M4 10v4h4l5 4V6L8 10H4z"/><path d="M17 9.5l5 5M22 9.5l-5 5"/>'),
  info: svg('<circle cx="12" cy="12" r="9"/><path d="M12 11v6M12 7.5v.5"/>'),
  heart: svg(
    '<path d="M12 20s-7-4.4-8.8-9.1C2 7.6 4.2 4.5 7.5 4.5c2 0 3.4 1.1 4.5 2.6 1.1-1.5 ' +
      '2.5-2.6 4.5-2.6 3.3 0 5.5 3.1 4.3 6.4C19 15.6 12 20 12 20z"/>',
  ),
  like: svg(
    '<path d="M7 11v9H4a1 1 0 0 1-1-1v-7a1 1 0 0 1 1-1h3z"/>' +
      '<path d="M7 11l4-7a2 2 0 0 1 3 1.7V10h4.6a2 2 0 0 1 2 2.3l-1.2 6.5a2 2 0 0 1-2 1.7H7"/>',
  ),
  nope: svg('<path d="M7 7l10 10M17 7L7 17"/>'),
  undo: svg('<path d="M9 14L4 9l5-5"/><path d="M4 9h10.5a5.5 5.5 0 0 1 0 11H11"/>'),
  plus: svg('<path d="M12 5v14M5 12h14"/>'),
  bookmark: svg('<path d="M6 4h12v16l-6-4-6 4z"/>'),
  play: svg('<path d="M8 5l11 7-11 7z"/>', ' class="filled"'),
  pause: svg('<path d="M8 5v14M16 5v14"/>'),
  back: svg('<path d="M15 5l-7 7 7 7"/>'),
  next: svg('<path d="M9 5l7 7-7 7"/>'),
  external: svg('<path d="M14 4h6v6M20 4l-9 9"/><path d="M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5"/>'),
};

export function iconButton(name, label, className = "icon-button") {
  const button = document.createElement("button");
  button.type = "button";
  button.className = className;
  button.setAttribute("aria-label", label);
  button.title = label;
  button.innerHTML = icons[name];
  return button;
}
