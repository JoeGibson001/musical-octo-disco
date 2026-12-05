// A first, small admin screen: import videos, manage watches and today's
// schedule, see the job history, choose proxy or direct per source, manage
// yt-dlp plugins, and choose which sources guests can see.
// The full admin menu comes in Phase 7.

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

  // --- watches ---
  const watchList = el("div", { className: "jobs" }, el("p", { className: "muted" }, "Loading..."));
  const scheduleBox = el("div", { className: "jobs" });
  const kind = el(
    "select",
    { name: "kind" },
    el("option", { value: "creator" }, "Creator"),
    el("option", { value: "tag" }, "Tag"),
    el("option", { value: "url" }, "URL"),
  );
  const source = el("select", { name: "source" });
  const watchName = el("input", { name: "name", placeholder: "andy_cooks", autocomplete: "off", autocapitalize: "none" });
  const watchUrl = el("input", { type: "url", name: "url", placeholder: "https://www.youtube.com/playlist?list=...", autocomplete: "off", inputMode: "url" });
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
    else if (!s) preview.textContent = "Add a source first.";
    else if (!suffix) preview.textContent = `${s.name} has no ${kind.value} URL suffix yet.`;
    else preview.textContent = `Checks ${s.base_url.replace(/\/$/, "")}${suffix.replace("{name}", encodeURIComponent(name || "name"))}`;
  }
  for (const input of [kind, source, watchName]) {
    input.addEventListener("input", syncWatchForm);
    input.addEventListener("change", syncWatchForm);
  }

  watchForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    watchError.textContent = "";
    const body =
      kind.value === "url"
        ? { kind: "url", url: watchUrl.value.trim() }
        : { kind: kind.value, source_id: Number(source.value), name: watchName.value.trim() };
    const button = watchForm.querySelector("button");
    button.disabled = true;
    try {
      const made = await api("POST", "/admin/watches", body);
      toast(`Watching ${made.label}.`);
      watchName.value = "";
      watchUrl.value = "";
      syncWatchForm();
      loadWatches();
    } catch (err) {
      watchError.textContent = err instanceof ApiError ? err.message : "Could not add the watch.";
    } finally {
      button.disabled = false;
    }
  });

  async function loadWatches() {
    try {
      const [list, day] = await Promise.all([api("GET", "/admin/watches"), api("GET", "/admin/schedule")]);
      watchList.replaceChildren(
        ...(list.length ? list.map(watchRow) : [el("p", { className: "muted" }, "Nothing watched yet.")]),
      );
      scheduleBox.replaceChildren(...scheduleRows(day));
    } catch (err) {
      watchList.replaceChildren(el("p", { className: "error" }, err instanceof ApiError ? err.message : "Could not load watches."));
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
        await api("PATCH", `/admin/watches/${w.id}`, { enabled: toggle.checked });
        loadWatches();
      } catch (err) {
        toggle.checked = !toggle.checked;
        toast(err instanceof ApiError ? err.message : "Could not change it.");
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
            await api("POST", `/admin/watches/${w.id}/check`);
            toast(`Checking ${w.label}.`);
            loadWatches();
            refreshJobs();
          } catch (err) {
            toast(err instanceof ApiError ? err.message : "Could not start the check.");
          }
        },
      },
      "Check now",
    );
    const remove = el(
      "button",
      {
        type: "button",
        className: "button small danger",
        onClick: async () => {
          if (remove.dataset.armed !== "1") {
            remove.dataset.armed = "1";
            remove.textContent = "Stop watching?";
            setTimeout(() => {
              remove.dataset.armed = "";
              remove.textContent = "Remove";
            }, 4000);
            return;
          }
          try {
            await api("DELETE", `/admin/watches/${w.id}`);
            toast(`Stopped watching ${w.label}.`);
            loadWatches();
          } catch (err) {
            toast(err instanceof ApiError ? err.message : "Could not remove it.");
          }
        },
      },
      "Remove",
    );
    return el(
      "div",
      { className: "job watch" },
      el(
        "div",
        { className: "watch-head" },
        el("span", { className: "badge" }, w.kind),
        el("span", { className: "job-url" }, w.label),
        el("label", { className: "toggle mini" }, toggle),
      ),
      el("p", { className: "muted small" }, `${next} · ${last} · ${w.total_new} imported in all`),
      w.cooldown_until ? el("p", { className: "error small" }, `${w.source_key} is cooling down until ${formatDateTime(w.cooldown_until)} after a rate limit.`) : null,
      w.last_status === "failed" && w.last_error ? el("p", { className: "error small" }, w.last_error) : null,
      el("div", { className: "row-links" }, check, w.cooldown_until ? resetButton(w.source_key) : null, remove),
    );
  }

  function resetButton(key) {
    return el(
      "button",
      {
        type: "button",
        className: "button small",
        onClick: async () => {
          try {
            await api("DELETE", `/admin/cooldowns/${encodeURIComponent(key)}`);
            toast(`Rate limiter reset for ${key}. Use Check now to try again.`);
          } catch (err) {
            toast(err instanceof ApiError ? err.message : "Could not reset it.");
          }
          loadWatches();
        },
      },
      "Reset rate limiter",
    );
  }

  function scheduleRows(day) {
    const rows = [];
    for (const c of day.cooldowns) {
      rows.push(
        el("p", { className: "error small" }, `${c.source_key} cooling down until ${formatDateTime(c.until)} (strike ${c.strikes}).`),
        el("div", { className: "row-links" }, resetButton(c.source_key)),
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

  // --- sources: proxy or direct ---
  const sourceBox = el("div", {}, el("p", { className: "muted" }, "Loading..."));
  async function loadSources() {
    try {
      const [list, status] = await Promise.all([
        api("GET", "/admin/sources"),
        api("GET", "/admin/importer/status").catch(() => null),
      ]);
      const proxy = status ? status.proxy : null;
      const note = !status
        ? "Couldn't reach the importer to check its proxy."
        : proxy
          ? `Proxy: ${proxy}. Ticked sources are fetched through it; unticked ones connect directly. DNS is always encrypted.`
          : "No proxy is set on this server (PROXY_URL), so every source connects directly. DNS is always encrypted.";
      sourceBox.replaceChildren(
        el("p", { className: "muted small" }, note),
        el("div", { className: "checks" }, ...list.map((s) => sourceRow(s))),
      );
    } catch (err) {
      sourceBox.replaceChildren(el("p", { className: "error" }, err instanceof ApiError ? err.message : "Could not load."));
    }
  }

  function sourceRow(s) {
    const box = el("input", { type: "checkbox", checked: s.use_proxy });
    box.addEventListener("change", async () => {
      box.disabled = true;
      try {
        await api("PATCH", `/admin/sources/${s.id}`, { use_proxy: box.checked });
        toast(box.checked ? `${s.name} goes through the proxy.` : `${s.name} connects directly.`);
      } catch (err) {
        box.checked = !box.checked;
        toast(err instanceof ApiError ? err.message : "Could not save.");
      } finally {
        box.disabled = false;
      }
    });
    return el("label", { className: "check" }, box, el("span", {}, `${s.name}: use the proxy`));
  }

  // --- yt-dlp plugins ---
  const pluginBox = el("div", {}, el("p", { className: "muted" }, "Loading..."));
  let pluginTimer = null;
  async function loadPlugins() {
    clearTimeout(pluginTimer);
    try {
      pluginBox.replaceChildren(...pluginRows(await api("GET", "/admin/plugins")));
    } catch (err) {
      const message = err instanceof ApiError ? err.message : "Could not load plugins.";
      pluginBox.replaceChildren(
        el("p", { className: "error small" }, message),
        el("p", { className: "muted small" }, "If the importer is restarting, this clears in a few seconds."),
      );
      if (overlay.box.isConnected) pluginTimer = setTimeout(loadPlugins, 5000);
    }
  }

  function pluginRows(info) {
    const rows = [
      el("p", { className: "muted small" }, `Folder: ${info.folder} (on Unraid: appdata/tastebud/importer/yt-dlp-plugins). Each plugin is a folder or zip holding yt_dlp_plugins/extractor/*.py.`),
    ];
    if (info.restart_pending) {
      rows.push(el("p", { className: "small" }, "The importer restarts to load the change once it isn't busy."));
      if (overlay.box.isConnected) pluginTimer = setTimeout(loadPlugins, 5000);
    }
    for (const error of info.errors) rows.push(el("p", { className: "error small" }, error));
    if (!info.plugins.length) rows.push(el("p", { className: "muted small" }, "No plugins yet."));
    for (const p of info.plugins) rows.push(pluginRow(p, info.loaded_at));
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
      rows.push(el("p", { className: pip && !pip.ok ? "error small" : "muted small" }, `EXTRA_PIP_PACKAGES: ${info.extra_pip_packages || "(none)"}: ${state}`));
      if (pip && pip.output) {
        rows.push(el("details", { className: "job" }, el("summary", {}, "pip output"), el("pre", { className: "log" }, pip.output)));
      }
    }
    return rows;
  }

  // An override plugin replaces a built-in extractor rather than adding one.
  function describeClass(c) {
    if (!c.replaces) return c.name;
    return `${c.name} (replaces ${c.replaces}${c.active ? "" : ", but isn't used: see the error above"})`;
  }

  function pluginRow(p, loadedAt) {
    const loaded = p.loaded.map(describeClass).join(", ");
    const state = !p.valid
      ? "No yt_dlp_plugins folder, so yt-dlp ignores it."
      : loaded
        ? `Loaded: ${loaded}`
        : loadedAt && new Date(p.modified_at) < new Date(loadedAt)
          ? "Loaded, but it adds no extractors or post-processors."
          : "Not loaded yet (waiting for the importer to restart).";
    const remove = el(
      "button",
      {
        type: "button",
        className: "button small danger",
        onClick: async () => {
          if (remove.dataset.armed !== "1") {
            remove.dataset.armed = "1";
            remove.textContent = "Remove plugin?";
            setTimeout(() => {
              remove.dataset.armed = "";
              remove.textContent = "Remove";
            }, 4000);
            return;
          }
          try {
            await api("DELETE", `/admin/plugins/${encodeURIComponent(p.name)}`);
            toast(`Removed ${p.name}. The importer restarts to unload it.`);
          } catch (err) {
            toast(err instanceof ApiError ? err.message : "Could not remove it.");
          }
          loadPlugins();
        },
      },
      "Remove",
    );
    return el(
      "div",
      { className: "job watch" },
      el("div", { className: "watch-head" }, el("span", { className: "badge" }, p.kind), el("span", { className: "job-url" }, p.name)),
      el("p", { className: p.valid ? "muted small" : "error small" }, state),
      el("div", { className: "row-links" }, remove),
    );
  }

  function pluginForm() {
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
            toast(err instanceof ApiError ? err.message : "Could not restart it.");
          }
          loadPlugins();
        },
      },
      "Restart importer",
    );
    const form = el(
      "form",
      { className: "form" },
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
        loadPlugins();
      } catch (err) {
        error.textContent = err instanceof ApiError ? err.message : "Could not upload it.";
        button.disabled = false;
      }
    });
    return form;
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
      sourceList = sources.filter((s) => s.is_enabled);
      source.replaceChildren(...sourceList.map((s) => el("option", { value: String(s.id) }, s.name)));
      syncWatchForm();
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
    el(
      "a",
      { className: "button admin-advanced", href: "/admin" },
      "Advanced admin: videos, tags, creators, users and access",
    ),
    el("h3", {}, "Import videos"),
    importForm,
    el(
      "div",
      { className: "section-head" },
      el("h3", {}, "Watches"),
      el("button", { type: "button", className: "button small", onClick: () => loadWatches() }, "Refresh"),
    ),
    el("p", { className: "muted small" }, "Each watch is checked once a day, at a random time; the day's checks are spread evenly so the sites aren't hit all at once."),
    watchList,
    el("details", { className: "job" }, el("summary", {}, "Add a watch"), watchForm),
    el("details", { className: "job" }, el("summary", {}, "Today's schedule"), scheduleBox),
    el(
      "div",
      { className: "section-head" },
      el("h3", {}, "Recent imports"),
      el("button", { type: "button", className: "button small", onClick: () => refreshJobs() }, "Refresh"),
    ),
    jobs,
    el("h3", {}, "Sources"),
    sourceBox,
    el("h3", {}, "yt-dlp plugins"),
    pluginBox,
    pluginForm(),
    el("h3", {}, "Guest access"),
    visibility,
    el("p", { className: "muted small" }, "The media library, users and the rest of the admin tools arrive in a later update."),
  );

  refreshJobs();
  loadVisibility();
  loadSources();
  loadPlugins();
  loadWatches();
  syncWatchForm();
  return overlay;
}
