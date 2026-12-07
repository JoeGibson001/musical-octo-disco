// Small wrapper around fetch for /api/v1. Adds the CSRF header on writes.

export class ApiError extends Error {
  // code and detail: set for structured errors (e.g. "allowance", the experimental
  // daily allowance, with daily, used and resets_at in detail).
  constructor(status, message, code = null, detail = null) {
    super(message);
    this.status = status;
    this.code = code;
    this.detail = detail;
  }
}

function readCookie(name) {
  const prefix = `${name}=`;
  for (const part of document.cookie.split("; ")) {
    if (part.startsWith(prefix)) return decodeURIComponent(part.slice(prefix.length));
  }
  return "";
}

// body: a plain object (sent as JSON) or a File/Blob (sent as it is, e.g. a plugin zip).
export async function api(method, path, body) {
  const headers = { Accept: "application/json" };
  const raw = body instanceof Blob;
  if (body !== undefined) headers["Content-Type"] = raw ? body.type || "application/octet-stream" : "application/json";
  if (method !== "GET") {
    const csrf = readCookie("tastebud_csrf");
    if (csrf) headers["X-CSRF-Token"] = csrf;
  }

  const response = await fetch(`/api/v1${path}`, {
    method,
    headers,
    body: body === undefined ? undefined : raw ? body : JSON.stringify(body),
    credentials: "same-origin",
  });

  const data = response.status === 204 ? null : await response.json().catch(() => null);
  if (!response.ok) {
    // Experimental timed mode: no timer running, or the cooldown after one.
    if (response.status === 423 && data?.detail?.code === "timed") {
      window.dispatchEvent(new CustomEvent("tastebud:locked", { detail: data.detail }));
      throw new ApiError(423, "Set a timer to keep going.");
    }
    // Experimental obsession mode: only one creator until midnight.
    if (response.status === 423 && data?.detail?.code === "obsession") {
      window.dispatchEvent(new CustomEvent("tastebud:obsession", { detail: data.detail }));
      throw new ApiError(423, `Only ${data.detail.name} until midnight.`, "obsession", data.detail);
    }
    if (response.status === 423 && data?.detail?.code === "allowance") {
      throw new ApiError(423, `That's your ${data.detail.daily} for today.`, "allowance", data.detail);
    }
    const detail = typeof data?.detail === "string" ? data.detail : "Something went wrong.";
    throw new ApiError(response.status, detail);
  }
  return data;
}
