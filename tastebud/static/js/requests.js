// The request panel (burger > Requests), for requesters and admins: import a URL,
// manage watches and follow recent imports. Everything else for admins lives on
// the advanced admin page (/admin).

import { api, ApiError } from "./api.js";
import { el, formatDateTime } from "./format.js";
import { openOverlay, toast } from "./sheets.js";

const errorText = (err, fallback) => (err instanceof ApiError ? err.message : fallback);

/** Import the latest videos of a creator or tag now (body: { kind, id, source_id }). */
export async function fetchMore(body) {
  try {
    const job = await api("POST", "/requests/fetch", body);
    toast(`Fetching up to ${job.limit} from ${job.label}. Follow it in Requests.`);
    return job;
  } catch (err) {
    toast(errorText(err, "Could not start the fetch."));
    return null;
  }
}

/** A button that needs a second press within 4 seconds. */
function confirmButton(label, confirmLabel, action) {
  const button = el("button", { type: "button", className: "button small danger" }, label);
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
    await action();
  });
  return button;
}

// videos: false when videos are off for this account (recipes only): no video wording.
export function openRequests({ isAdmin = false, videos = true, onLibraryChanged } = {}) {
  const body = el("div", { className: "admin" });
  const overlay = openOverlay({ title: "Requests", body });
  let pollTimer = null;
  const stopPolling = () => clearTimeout(pollTimer);
  const observer = new MutationObserver(() => {
    if (!overlay.box.isConnected) {
      stopPolling();
      observer.disconnect();
    }
  });
  observer.observe(document.body, { childList: true });

  // --- import a URL ---
  const url = el("input", {
    type: "url",
    name: "url",
    placeholder: videos ? "https://www.youtube.com/@andy_cooks/shorts" : "https://www.recipetineats.com/sitemap_index.xml",
    required: true,
    autocomplete: "off",
    inputMode: "url",
  });
  const limit = el("input", { type: "number", name: "limit", min: 1, max: 5000, value: 10 });
  const importError = el("p", { className: "error", role: "alert" });
  const importForm = el(
    "form",
    { className: "form" },
    el(
      "label",
      {},
      videos ? "Video, channel or playlist URL, or a page or sitemap on a recipe site" : "A recipe page, listing page or sitemap on a recipe site",
      url,
    ),
    el("label", {}, videos ? "Most recent videos (or new recipes) to fetch" : "New recipes to fetch", limit),
    el("button", { type: "submit", className: "button primary" }, "Import"),
    importError,
  );
  importForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    importError.textContent = "";
    const button = importForm.querySelector("button");
    button.disabled = true;
    try {
      await api("POST", "/requests/import", { url: url.value.trim(), limit: Number(limit.value) || null });
      toast("Import started.");
      url.value = "";
      refreshJobs();
    } catch (err) {
      importError.textContent = errorText(err, "Could not start the import.");
    } finally {
      button.disabled = false;
    }
  });

  // --- recent imports ---
  const jobs = el("div", { className: "jobs" }, el("p", { className: "muted" }, "Loading..."));
  let sawRunning = false;
  async function refreshJobs() {
    stopPolling();
    let list;
    try {
      list = await api("GET", "/requests/jobs?limit=15");
    } catch (err) {
      jobs.replaceChildren(el("p", { className: "error" }, errorText(err, "Could not load imports.")));
      return;
    }
    jobs.replaceChildren(...(list.length ? list.map(jobRow) : [el("p", { className: "muted" }, "No imports yet.")]));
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
        job.media === "recipe" ? el("span", { className: "badge" }, "recipes") : null,
        el("span", { className: "job-url" }, job.url),
      ),
      el("p", { className: "muted small" }, `${formatDateTime(job.created_at)} · ${counts}`),
      job.error ? el("p", { className: "error small" }, job.error) : null,
    );
    details.addEventListener("toggle", async () => {
      if (!details.open || details.querySelector("pre")) return;
      try {
        const full = await api("GET", `/requests/jobs/${job.id}`);
        details.append(el("pre", { className: "log" }, full.log || "(empty log)"));
      } catch {
        details.append(el("p", { className: "error small" }, "Could not load the log."));
      }
    });
    return details;
  }

  // --- watches ---
  const watchList = el("div", { className: "jobs" }, el("p", { className: "muted" }, "Loading..."));
  const kind = el(
    "select",
    { name: "kind" },
    el("option", { value: "creator" }, "Creator"),
    el("option", { value: "tag" }, "Tag"),
    el("option", { value: "url" }, "URL"),
  );
  const source = el("select", { name: "source" });
  const watchName = el("input", { name: "name", placeholder: "andy_cooks", autocomplete: "off", autocapitalize: "none" });
  const watchUrl = el("input", {
    type: "url",
    name: "url",
    placeholder: "https://www.youtube.com/playlist?list=...",
    autocomplete: "off",
    inputMode: "url",
  });
  const preview = el("p", { className: "muted small" });
  const watchError = el("p", { className: "error", role: "alert" });
  const sourceLabel = el("label", {}, "Source", source);
  const nameLabel = el("label", {}, "Creator handle", watchName);
  const urlLabel = el("label", {}, "Channel or playlist URL", watchUrl);
  let sourceList = [];
  const watchForm = el(
    "form",
    { className: "form" },
    el("label", {}, "Watch a", kind),
    sourceLabel,
    nameLabel,
    urlLabel,
    preview,
    el("button", { type: "submit", className: "button primary" }, "Add watch"),
    watchError,
  );

  function syncWatchForm() {
    const isUrl = kind.value === "url";
    sourceLabel.hidden = isUrl;
    nameLabel.hidden = isUrl;
    urlLabel.hidden = !isUrl;
    nameLabel.firstChild.textContent = kind.value === "tag" ? "Tag" : "Creator handle";
    watchName.placeholder = kind.value === "tag" ? "pasta" : "andy_cooks";
    const s = sourceList.find((x) => String(x.id) === source.value);
    const suffix = s ? (kind.value === "tag" ? s.tag_url_suffix : s.creator_url_suffix) : "";
    const name = watchName.value.trim().replace(/^[@#]+/, "");
    if (isUrl) preview.textContent = "";
    else if (!s) preview.textContent = "No sources to watch yet.";
    else if (!suffix) preview.textContent = `${s.name} has no ${kind.value} URL suffix yet (Admin > Sources).`;
    else preview.textContent = `Checks ${s.base_url.replace(/\/$/, "")}${suffix.replace("{name}", encodeURIComponent(name || "name"))}`;
  }
  for (const input of [kind, source, watchName]) {
    input.addEventListener("input", syncWatchForm);
    input.addEventListener("change", syncWatchForm);
  }

  watchForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    watchError.textContent = "";
    const payload =
      kind.value === "url"
        ? { kind: "url", url: watchUrl.value.trim() }
        : { kind: kind.value, source_id: Number(source.value), name: watchName.value.trim() };
    const button = watchForm.querySelector("button");
    button.disabled = true;
    try {
      const made = await api("POST", "/requests/watches", payload);
      toast(`Watching ${made.label}.`);
      watchName.value = "";
      watchUrl.value = "";
      syncWatchForm();
      loadWatches();
    } catch (err) {
      watchError.textContent = errorText(err, "Could not add the watch.");
    } finally {
      button.disabled = false;
    }
  });

  async function loadSources() {
    try {
      sourceList = await api("GET", "/requests/sources");
      source.replaceChildren(...sourceList.map((s) => el("option", { value: String(s.id) }, s.name)));
    } catch {
      sourceList = [];
    }
    syncWatchForm();
  }

  async function loadWatches() {
    try {
      const list = await api("GET", "/requests/watches");
      watchList.replaceChildren(
        ...(list.length ? list.map(watchRow) : [el("p", { className: "muted" }, "Nothing watched yet.")]),
      );
    } catch (err) {
      watchList.replaceChildren(el("p", { className: "error" }, errorText(err, "Could not load watches.")));
    }
  }

  function watchRow(w) {
    const last = w.last_checked_at
      ? `Last checked ${formatDateTime(w.last_checked_at)}: ${w.last_status === "done" ? `${w.last_new} new of ${w.last_found}` : "failed"}`
      : "Not checked yet";
    const next = !w.enabled
      ? "Off"
      : w.checking
        ? "Checking now"
        : w.next_run_at
          ? `Next ${formatDateTime(w.next_run_at)}`
          : "Next check tomorrow";
    const toggle = el("input", { type: "checkbox", checked: w.enabled, role: "switch", "aria-label": `Watch ${w.label}` });
    toggle.addEventListener("change", async () => {
      try {
        await api("PATCH", `/requests/watches/${w.id}`, { enabled: toggle.checked });
        loadWatches();
      } catch (err) {
        toggle.checked = !toggle.checked;
        toast(errorText(err, "Could not change it."));
      }
    });
    const check = el(
      "button",
      {
        type: "button",
        className: "button small",
        disabled: w.checking,
        onClick: async () => {
          try {
            await api("POST", `/requests/watches/${w.id}/check`);
            toast(`Checking ${w.label}.`);
            loadWatches();
            refreshJobs();
          } catch (err) {
            toast(errorText(err, "Could not start the check."));
          }
        },
      },
      "Check now",
    );
    const remove = confirmButton("Remove", "Stop watching?", async () => {
      try {
        await api("DELETE", `/requests/watches/${w.id}`);
        toast(`Stopped watching ${w.label}.`);
        loadWatches();
      } catch (err) {
        toast(errorText(err, "Could not remove it."));
      }
    });
    const edit = el("button", { type: "button", className: "button small", onClick: () => openEdit() }, "Edit");
    const row = el(
      "div",
      { className: "job watch" },
      el(
        "div",
        { className: "watch-head" },
        el("span", { className: "badge" }, w.media === "recipe" ? "recipes" : w.kind),
        w.origin === "follow" ? el("span", { className: "badge" }, "followed") : null,
        el("span", { className: "job-url" }, w.label),
        el("label", { className: "toggle mini" }, toggle),
      ),
      // Plain text, never a link (sources can be set not to link back).
      el("p", { className: "watch-url small" }, w.url),
      el("p", { className: "muted small" }, `${next} · ${last} · ${w.total_new} imported in all`),
      w.cooldown_until
        ? el(
            "p",
            { className: "error small" },
            `${w.source_key} is cooling down until ${formatDateTime(w.cooldown_until)} after a rate limit.` +
              (isAdmin ? " Reset it in Admin > Importer." : ""),
          )
        : null,
      w.last_status === "failed" && w.last_error ? el("p", { className: "error small" }, w.last_error) : null,
      el("div", { className: "row-links" }, check, edit, remove),
    );

    // Rename the watch, or point it at another URL (it then starts again like a new watch).
    function openEdit() {
      const name = el("input", { name: "label", value: w.label, maxLength: 255, required: true, autocomplete: "off" });
      const url = el("input", {
        name: "url",
        type: "url",
        value: w.url,
        required: true,
        inputMode: "url",
        autocomplete: "off",
        autocapitalize: "none",
        spellcheck: false,
      });
      const error = el("p", { className: "error", role: "alert" });
      const save = el("button", { type: "submit", className: "button small primary" }, "Save");
      const form = el(
        "form",
        { className: "form job watch watch-edit" },
        el("label", {}, "Name", name),
        el("label", {}, "URL", url),
        el(
          "p",
          { className: "muted small" },
          videos
            ? "A new URL is checked like a new watch: the first check takes the latest videos, not just new ones."
            : "A new URL is checked like a new watch: the first check takes the latest recipes, not just new ones.",
        ),
        error,
        el(
          "div",
          { className: "row-links" },
          save,
          el("button", { type: "button", className: "button small", onClick: () => form.replaceWith(row) }, "Cancel"),
        ),
      );
      form.addEventListener("submit", async (event) => {
        event.preventDefault();
        error.textContent = "";
        const changes = {};
        if (name.value.trim() !== w.label) changes.label = name.value.trim();
        if (url.value.trim() !== w.url) changes.url = url.value.trim();
        if (!Object.keys(changes).length) {
          form.replaceWith(row);
          return;
        }
        save.disabled = true;
        try {
          const saved = await api("PATCH", `/requests/watches/${w.id}`, changes);
          toast(`Saved ${saved.label}.`);
          loadWatches();
        } catch (err) {
          error.textContent = errorText(err, "Could not save it.");
          save.disabled = false;
        }
      });
      row.replaceWith(form);
      name.focus();
    }
    return row;
  }

  // (append would show a null as the text "null")
  const parts = [
    el("h3", {}, videos ? "Import videos" : "Import recipes"),
    importForm,
    el(
      "div",
      { className: "section-head" },
      el("h3", {}, "Watches"),
      el("button", { type: "button", className: "button small", onClick: () => loadWatches() }, "Refresh"),
    ),
    el(
      "p",
      { className: "muted small" },
      "Each watch is checked once a day, at a random time; the day's checks are spread evenly so the sites aren't hit all at once.",
    ),
    watchList,
    el("details", { className: "job" }, el("summary", {}, "Add a watch"), watchForm),
    el(
      "div",
      { className: "section-head" },
      el("h3", {}, "Recent imports"),
      el("button", { type: "button", className: "button small", onClick: () => refreshJobs() }, "Refresh"),
    ),
    jobs,
    videos
      ? el("p", { className: "muted small" }, "Tip: tap a creator or tag in a video's info to fetch more of it or watch it.")
      : null,
    isAdmin
      ? el(
          "a",
          { className: "button admin-advanced", href: "/admin" },
          videos ? "Admin: sources, importer, videos, users" : "Admin: sources, importer, recipes, users",
        )
      : null,
  ];
  body.append(...parts.filter(Boolean));

  refreshJobs();
  loadSources();
  loadWatches();
  return overlay;
}
