// All API calls to the NeuroSales gateway at :8000
// Vite proxy routes /auth, /api, /graph, /health, /ws → localhost:8000

const API_BASE = import.meta.env.VITE_API_BASE || "";

async function req(method, path, body, token) {
  const headers = { "Content-Type": "application/json" };
  if (token) headers["Authorization"] = `Bearer ${token}`;
  const res = await fetch(`${API_BASE}${path}`, {   // ← was just `path`
    method, headers,
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  if (!res.ok) {
    let msg = `${res.status}`;
    try { const e = await res.json(); msg = e.detail || msg; } catch {}
    throw new Error(msg);
  }
  return res.json();
}

export const api = {
  login: async (username, password) => {
    const res = await fetch(`${API_BASE}/auth/token`, {   // ← add API_BASE here too
      method: "POST",
      headers: { "Content-Type": "application/x-www-form-urlencoded" },
      body: new URLSearchParams({ username, password }),
    });
    if (!res.ok) {
      let msg = "Login failed";
      try { const e = await res.json(); msg = e.detail || msg; } catch {}
      throw new Error(msg);
    }
    return res.json(); // { access_token, token_type, expires_in }
  },

  // GET /auth/me
  me: (tok) => req("GET", "/auth/me", undefined, tok),

  // GET /health
  health: () => req("GET", "/health"),

  // POST /api/v1/research → { job_id, status, domain, ... }
  startResearch: (domain, token, opts = {}) =>
    req("POST", "/api/v1/research", {
      domain,
      max_iterations:       opts.max_iterations       ?? 3,
      confidence_threshold: opts.confidence_threshold ?? 0.72,
      mode:                 "full",
    }, token),

  // GET /api/v1/research/{job_id} → { job_id, status, progress, phase, result, error }
  getJob: (jobId, token) =>
    req("GET", `/api/v1/research/${jobId}`, undefined, token),

  // DELETE /api/v1/research/{job_id}
  cancelJob: (jobId, token) =>
    req("DELETE", `/api/v1/research/${jobId}`, undefined, token),

  // GET /graph/companies/top?limit=N → { companies: [...] }
  getTopCompanies: (token, limit = 50) =>
    req("GET", `/api/v1/graph/companies/top?limit=${limit}`, undefined, token),

  // GET /graph/company/{domain} → { company, persons, intents, campaigns }
  getCompany: (domain, token) =>
    req("GET", `/api/v1/graph/company/${encodeURIComponent(domain)}`, undefined, token),

  // POST /api/v1/outreach/send → { status, email_id, provider_id, delivery_mode, ... }
  sendOutreachEmail: (payload, token) =>
    req("POST", "/api/v1/outreach/send", payload, token),

  // POST /api/v1/rag/ask → { answer, sources, used_graph, used_rag, question }
  askGraph: (question, domain, token) =>
    req("POST", "/api/v1/rag/ask", { question, domain, top_k: 5 }, token),
};

// WebSocket to /ws/{jobId} — gateway bridges to orchestrator SSE
export function openJobSocket(jobId, onEvent) {
  const proto = location.protocol === "https:" ? "wss:" : "ws:";
  const wsHost = API_BASE ? API_BASE.replace(/^https?/, proto.slice(0, -1)) : `${proto}//${location.host}`;
  const ws = new WebSocket(`${wsHost}/ws/${jobId}`);
  ws.onopen    = () => {};
  ws.onmessage = (e) => {
    try       { onEvent(JSON.parse(e.data)); }
    catch (_) { onEvent({ type: "log", message: e.data }); }
  };
  ws.onerror  = () => onEvent({ type: "ws_error" });
  ws.onclose  = (e) => onEvent({ type: "ws_closed", code: e.code });
  return ws;
}
