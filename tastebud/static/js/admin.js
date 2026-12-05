// A first, small admin screen: import videos, watch the job history, and choose
// which sources guests can see. The full admin menu comes in Phase 7.

import { api, ApiError } from "./api.js";
import { el, formatDateTime } from "./format.js";
import { openOverlay, toast } from "./sheets.js";

const MODE_LABELS = {
  all: "All sources, including new ones",
  all_except: "All sources except the ticked ones",
  only: "Only the ticked sources",
};

export function openAdmin({ onLibraryChanged }) {
  const body = el("div", { className: "admin" });
  const overlay = openOverlay({ title: "Admin", body });
  let pollTimer = null;
  const stopPolling = () => clearTimeout(pollTimer);
  const observer = new MutationObserver(() => {
    if (!overlay.box.isConnected) {
      stopPolling();
      observer.disconnect();
    }
  });
  observer.observe(document.body, { childList: true });

  // --- import ---
  const url = el("input", {
    type: "url",
    name: "url",
    placeholder: "https://www.youtube.com/@andy_cooks/shorts",
    required: true,
    autocomplete: "off",
    inputMode: "url",
  });
  const limit = el("input", { type: "number", name: "limit", min: 1, max: 500, value: 10 });
  const importError = el("p", { className: "error", role: "alert" });
  const importForm = el(
    "form",
    { className: "form" },
    el("label", {}, "Video, channel or playlist URL", url),
    el("label", {}, "Most recent videos to fetch", limit),
    el("button", { type: "submit", className: "button primary" }, "Import"),
    importError,
  );
  importForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    importError.textContent = "";
    const button = importForm.querySelector("button");
    button.disabled = true;
    try {
      await api("POST", "/admin/import", { url: url.value.trim(), limit: Number(limit.value) || null });
      toast("Import started.");
      url.value = "";
      refreshJobs();
    } catch (err) {
      importError.textContent = err instanceof ApiError ? err.message : "Could not start the import.";
    } finally {
      button.disabled = false;
    }
  });

  // --- jobs ---
  const jobs = el("div", { className: "jobs" }, el("p", { className: "muted" }, "Loading..."));
  let sawRunning = false;
  async function refreshJobs() {
    stopPolling();
    let list;
    try {
      list = await api("GET", "/admin/jobs?limit=15");
    } catch (err) {
      jobs.replaceChildren(el("p", { className: "error" }, err instanceof ApiError ? err.message : "Could not load jobs."));
      return;
    }
    jobs.replaceChildren(
      ...(list.length ? list.map(jobRow) : [el("p", { className: "muted" }, "No imports yet.")]),
    );
    const running = list.some((j) => j.status === "queued" || j.status === "running");
    if (sawRunning && !running) onLibraryChanged?.();
    sawRunning = running;
    if (running && overlay.box.isConnected) pollTimer = setTimeout(refreshJobs, 4000);
  }

  function jobRow(job) {
    const counts = `${job.found} found, ${job.new} new, ${job.skipped} already had, ${job.failed} failed`;
    const details = el(
      "details",
      { className: "job" },
      el(
        "summary",
        {},
        el("span", { className: `badge badge-${job.status}` }, job.status),
        el("span", { className: "job-url" }, job.url),
      ),
      el("p", { className: "muted small" }, `${formatDateTime(job.created_at)} · ${counts}`),
      job.error ? el("p", { className: "error small" }, job.error) : null,
    );
    details.addEventListener("toggle", async () => {
      if (!details.open || details.querySelector("pre")) return;
      try {
        const full = await api("GET", `/admin/jobs/${job.id}`);
        details.append(el("pre", { className: "log" }, full.log || "(empty log)"));
      } catch {
        details.append(el("p", { className: "error small" }, "Could not load the log."));
      }
    });
    return details;
  }

  // --- guest visibility ---
  const visibility = el("div", {}, el("p", { className: "muted" }, "Loading..."));
  async function loadVisibility() {
    try {
      const [rules, sources] = await Promise.all([
        api("GET", "/admin/visibility"),
        api("GET", "/admin/sources"),
      ]);
      visibility.replaceChildren(visibilityForm(rules[0], sources));
    } catch (err) {
      visibility.replaceChildren(el("p", { className: "error" }, err instanceof ApiError ? err.message : "Could not load."));
    }
  }

  function visibilityForm(rule, sources) {
    const mode = el(
      "select",
      { name: "mode" },
      ...Object.entries(MODE_LABELS).map(([value, label]) =>
        el("option", { value, selected: value === rule.mode }, label),
      ),
    );
    const boxes = sources.map((s) =>
      el(
        "label",
        { className: "check" },
        el("input", { type: "checkbox", value: String(s.id), checked: rule.source_ids.includes(s.id) }),
        el("span", {}, s.name),
      ),
    );
    const list = el("div", { className: "checks" }, ...boxes);
    const sync = () => {
      list.hidden = mode.value === "all";
    };
    mode.addEventListener("change", sync);
    sync();
    const form = el(
      "form",
      { className: "form" },
      el("label", {}, "Guests (not logged in) can watch", mode),
      list,
      el("button", { type: "submit", className: "button" }, "Save"),
    );
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      const ids = boxes.map((b) => b.querySelector("input")).filter((i) => i.checked).map((i) => Number(i.value));
      try {
        await api("PUT", "/admin/visibility/guest", { mode: mode.value, source_ids: ids });
        toast("Guest access saved.");
      } catch (err) {
        toast(err instanceof ApiError ? err.message : "Could not save.");
      }
    });
    return form;
  }

  body.append(
    el("h3", {}, "Import videos"),
    importForm,
    el(
      "div",
      { className: "section-head" },
      el("h3", {}, "Recent imports"),
      el("button", { type: "button", className: "button small", onClick: () => refreshJobs() }, "Refresh"),
    ),
    jobs,
    el("h3", {}, "Guest access"),
    visibility,
    el("p", { className: "muted small" }, "Watches, the media library, users and the rest of the admin tools arrive in a later update."),
  );

  refreshJobs();
  loadVisibility();
  return overlay;
}
