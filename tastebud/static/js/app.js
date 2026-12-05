// Phase 1 shell: log in, show who is logged in, log out.
import { api, ApiError } from "./api.js";

const $ = (id) => document.getElementById(id);

function show(view) {
  for (const id of ["login-view", "home-view"]) $(id).hidden = id !== view;
}

async function refresh() {
  const me = await api("GET", "/auth/me");
  $("version").textContent = me.version;
  if (me.user) {
    $("who").textContent = me.user.username;
    $("role").textContent = me.user.role === "admin" ? "(admin)" : "";
    show("home-view");
  } else {
    show("login-view");
  }
}

$("login-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const button = form.querySelector("button");
  $("login-error").textContent = "";
  button.disabled = true;
  try {
    await api("POST", "/auth/login", {
      username: form.username.value,
      password: form.password.value,
    });
    form.password.value = "";
    await refresh();
  } catch (err) {
    $("login-error").textContent =
      err instanceof ApiError ? err.message : "Could not reach Tastebud.";
  } finally {
    button.disabled = false;
  }
});

$("logout").addEventListener("click", async () => {
  try {
    await api("POST", "/auth/logout");
  } finally {
    await refresh();
  }
});

refresh().catch(() => {
  $("login-error").textContent = "Could not reach Tastebud.";
  show("login-view");
});
