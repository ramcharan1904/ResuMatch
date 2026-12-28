/**
 * Every call to the backend goes through this file — no component ever calls `fetch`
 * directly.
 *
 * The reason is that talking to a server involves a pile of details that have nothing to
 * do with drawing a screen: building a request body, noticing a non-2xx status, digging
 * the message out of FastAPI's `{"detail": "..."}` error shape. Left in components, that
 * plumbing gets copy-pasted and drifts. Kept here, a component's job stays "call this,
 * get data or get an Error".
 *
 * Paths are relative (`/api/...`), never `http://localhost:8000/...`. The Vite dev server
 * proxies `/api` to the backend (see vite.config.js), and in production both are served
 * from the same origin — so the same string works in both places with no build-time
 * switch.
 */

const API_BASE = "/api";

/** Pulls a human-readable message out of a failed response. */
async function errorMessageFrom(response) {
  try {
    const body = await response.json();
    if (typeof body.detail === "string") return body.detail;
  } catch {
    // Not JSON — a proxy error page or a crash. Fall through to the generic message.
  }
  return `Something went wrong (HTTP ${response.status}).`;
}

/**
 * Wraps fetch with the two things fetch does not do for you.
 *
 * First: fetch only rejects when the network itself fails. A 400 or a 502 is, as far as
 * fetch is concerned, a successful round-trip — it hands you the response and moves on.
 * If you forget to check `response.ok`, an error page gets treated as data. So we check.
 *
 * Second: a genuine network failure throws a browser-generated message ("Failed to
 * fetch") that tells the user nothing. We replace it with something actionable.
 *
 * Returns the raw Response so callers can choose `.json()` or `.blob()` — the export
 * endpoint returns a binary document, not JSON.
 */
async function send(path, options) {
  let response;
  try {
    response = await fetch(`${API_BASE}${path}`, options);
  } catch {
    throw new Error(
      "Couldn't reach the server. Make sure the backend is running on port 8000.",
    );
  }

  if (!response.ok) {
    throw new Error(await errorMessageFrom(response));
  }
  return response;
}

/** Stage 1 — score the uploaded resume against the job description. */
export async function analyze({ resumeFile, jobUrl, jobText }) {
  // A file cannot be sent as JSON, so this endpoint takes multipart/form-data. FormData
  // is the browser's built-in builder for that format; the keys must match the parameter
  // names in api.py's `analyze` signature.
  const formData = new FormData();
  formData.append("resume", resumeFile);
  formData.append("job_url", jobUrl);
  formData.append("job_text", jobText);

  // Deliberately no Content-Type header. multipart requires a randomly generated
  // "boundary" string in that header, and the browser only adds it when it is left to
  // set the header itself. Setting it by hand silently breaks the upload.
  const response = await send("/analyze", { method: "POST", body: formData });
  return response.json();
}
