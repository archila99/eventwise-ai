// JSON API client. State-changing requests carry the header the server requires
// (other websites cannot add it without a CORS preflight, which is refused).

const HEADERS = { "X-EventWise-Request": "1" };

export class ApiError extends Error {
  constructor(message, status) { super(message); this.status = status; }
}

async function parse(response) {
  if (response.status === 204) return null;
  const type = response.headers.get("content-type") || "";
  const body = type.includes("application/json") ? await response.json() : await response.text();
  if (!response.ok) {
    const message = (body && (body.detail || body.message)) || `Request failed (${response.status})`;
    throw new ApiError(typeof message === "string" ? message : JSON.stringify(message), response.status);
  }
  return body;
}

export async function api(path, { method = "GET", body, form } = {}) {
  const init = { method, headers: method === "GET" ? {} : { ...HEADERS } };
  if (form) init.body = form;
  else if (body !== undefined) { init.body = JSON.stringify(body); init.headers["Content-Type"] = "application/json"; }
  let response;
  try { response = await fetch(path, init); }
  catch { throw new ApiError("The EventWise server is not reachable. Is it running?", 0); }
  return parse(response);
}

export function query(params) {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (Array.isArray(v)) v.forEach((x) => q.append(k, x));
    else if (v !== undefined && v !== null && v !== "") q.append(k, v);
  }
  const s = q.toString();
  return s ? `?${s}` : "";
}

// POST that answers with Server-Sent Events; calls onEvent for every event.
export async function stream(path, body, onEvent, signal) {
  let response;
  try {
    response = await fetch(path, {
      method: "POST", signal,
      headers: { ...HEADERS, "Content-Type": "application/json", Accept: "text/event-stream" },
      body: JSON.stringify(body || {}),
    });
  } catch (err) {
    if (err.name === "AbortError") throw err;
    throw new ApiError("The EventWise server is not reachable. Is it running?", 0);
  }
  if (!response.ok) await parse(response);
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let cut;
    while ((cut = buffer.indexOf("\n\n")) >= 0) {
      const chunk = buffer.slice(0, cut);
      buffer = buffer.slice(cut + 2);
      for (const line of chunk.split("\n")) {
        if (line.startsWith("data: ")) onEvent(JSON.parse(line.slice(6)));
      }
    }
  }
}
