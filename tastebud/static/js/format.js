// Formatting helpers: Australian dates in Sydney time, compact numbers, and
// turning a description into safe DOM (line breaks kept, links clickable).

const TIME_ZONE = "Australia/Sydney";

const dateFormat = new Intl.DateTimeFormat("en-AU", {
  day: "numeric",
  month: "short",
  year: "numeric",
  timeZone: TIME_ZONE,
});

const dateTimeFormat = new Intl.DateTimeFormat("en-AU", {
  day: "numeric",
  month: "short",
  year: "numeric",
  hour: "numeric",
  minute: "2-digit",
  timeZone: TIME_ZONE,
});

const compactFormat = new Intl.NumberFormat("en-AU", {
  notation: "compact",
  maximumFractionDigits: 1,
});

/** "5 Dec 2026" (en-AU can add a comma or full stop on some engines; strip them). */
export function formatDate(iso) {
  if (!iso) return "";
  return dateFormat.format(new Date(iso)).replace(/[,.]/g, "");
}

export function formatDateTime(iso) {
  if (!iso) return "";
  return dateTimeFormat.format(new Date(iso)).replace(/\./g, "");
}

export function formatCount(n) {
  return n === null || n === undefined ? "" : compactFormat.format(n);
}

export function formatDuration(seconds) {
  if (!seconds && seconds !== 0) return "";
  const s = Math.round(seconds);
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

const TOKEN = /(https?:\/\/[^\s<>"']+)|(#[\p{L}\p{N}_][\p{L}\p{N}_-]*)/gu;
const TRAILING = /[.,!?;:)\]}'"]+$/;

/**
 * Description text to DOM nodes. URLs become links that open in a new tab;
 * hashtags that match one of the video's tags call onTag(tag). URLs on one of
 * noLinkHosts (or a subdomain of one) stay plain text: the admin has turned off
 * links to that site. Never uses innerHTML.
 */
export function richText(text, { tags = [], onTag, noLinkHosts = [] } = {}) {
  const fragment = document.createDocumentFragment();
  const blocked = (url) => {
    let host;
    try {
      host = new URL(url).hostname.toLowerCase();
    } catch {
      return true; // not a real URL: don't link it
    }
    return noLinkHosts.some((h) => host === h || host.endsWith(`.${h}`));
  };
  const byName = new Map(tags.map((t) => [t.name.toLowerCase(), t]));
  let last = 0;
  for (const match of text.matchAll(TOKEN)) {
    let token = match[0];
    let start = match.index;
    if (match[1]) {
      const trail = token.match(TRAILING);
      if (trail) token = token.slice(0, -trail[0].length);
    }
    fragment.append(text.slice(last, start));
    if (match[1] && blocked(token)) {
      fragment.append(token);
    } else if (match[1]) {
      const a = document.createElement("a");
      a.href = token;
      a.textContent = token;
      a.target = "_blank";
      a.rel = "noopener noreferrer";
      fragment.append(a);
    } else {
      const tag = byName.get(token.slice(1).toLowerCase());
      if (tag && onTag) {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "inline-tag";
        button.textContent = token;
        button.addEventListener("click", () => onTag(tag));
        fragment.append(button);
      } else {
        fragment.append(token);
      }
    }
    last = start + token.length;
  }
  fragment.append(text.slice(last));
  return fragment;
}

/** Tiny element builder: el("p", {className: "x"}, "text", child). */
export function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value === undefined || value === null || value === false) continue;
    if (key === "dataset") Object.assign(node.dataset, value);
    else if (key.startsWith("on") && typeof value === "function") {
      node.addEventListener(key.slice(2).toLowerCase(), value);
    } else if (key in node && key !== "list") node[key] = value;
    else node.setAttribute(key, value === true ? "" : value);
  }
  node.append(...children.flat().filter((c) => c !== null && c !== undefined && c !== false));
  return node;
}

const FOUND_KINDS = {
  watch: "Watch",
  follow: "Following",
  fetch: "Fetch more",
  import: "Import",
  obsession: "Obsession mode",
};

/** What found a video: "Watch: @andy_cooks (job #3)", "Fetch more by rita: <url> (job #12)". */
export function foundByText(found) {
  if (!found) return null;
  let text = FOUND_KINDS[found.kind] || "Import";
  if (found.by) text += ` by ${found.by}`;
  if (found.label) text += `: ${found.label}`;
  if (found.job_id) text += ` (job #${found.job_id})`;
  return text;
}
