/**
 * API client.
 * - Access token lives only in memory (never localStorage/sessionStorage).
 * - Refresh token is an HttpOnly, SameSite=Strict cookie scoped to /api/v1/auth: JS cannot read it.
 * - On 401 we refresh once (single-flight) and retry.
 * - Errors are RFC 9457 problem+json; the correlation id is kept for support.
 */

export interface Problem {
  type?: string;
  title: string;
  status: number;
  detail: string;
  correlation_id?: string;
  errors?: Array<{ loc?: (string | number)[]; msg?: string; guard?: string }>;
}

export class ApiError extends Error {
  constructor(public problem: Problem) {
    super(problem.detail || problem.title);
  }
  get status() {
    return this.problem.status;
  }
}

let accessToken: string | null = null;
let refreshing: Promise<boolean> | null = null;
const listeners = new Set<(authed: boolean) => void>();

export function onAuthChange(fn: (authed: boolean) => void) {
  listeners.add(fn);
  return () => {
    listeners.delete(fn);
  };
}

function setToken(t: string | null) {
  accessToken = t;
  listeners.forEach((l) => l(t !== null));
}

export function refreshSession(): Promise<boolean> {
  if (!refreshing) {
    refreshing = fetch("/api/v1/auth/refresh", { method: "POST", credentials: "same-origin" })
      .then(async (r) => {
        if (!r.ok) {
          setToken(null);
          return false;
        }
        setToken((await r.json()).access_token);
        return true;
      })
      .catch(() => false)
      .finally(() => {
        refreshing = null;
      });
  }
  return refreshing;
}

async function toProblem(r: Response): Promise<Problem> {
  try {
    const body = await r.json();
    if (body && typeof body === "object" && "status" in body) return body as Problem;
  } catch {
    /* non-JSON error */
  }
  return { title: r.statusText || "Error", status: r.status, detail: `Request failed (${r.status})` };
}

type Opts = { method?: string; json?: unknown; form?: FormData; signal?: AbortSignal };

export async function api<T = unknown>(path: string, opts: Opts = {}, retried = false): Promise<T> {
  const headers: Record<string, string> = {};
  if (accessToken) headers.Authorization = `Bearer ${accessToken}`;
  let body: BodyInit | undefined;
  if (opts.json !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(opts.json);
  } else if (opts.form) {
    body = opts.form;
  }
  const r = await fetch(path, {
    method: opts.method ?? (body ? "POST" : "GET"),
    headers,
    body,
    credentials: "same-origin",
    signal: opts.signal,
  });
  if (r.status === 401 && !retried && !path.startsWith("/api/v1/auth/")) {
    if (await refreshSession()) return api<T>(path, opts, true);
  }
  if (!r.ok) throw new ApiError(await toProblem(r));
  if (r.status === 204) return undefined as T;
  return (await r.json()) as T;
}

export async function login(email: string, password: string, totp?: string): Promise<void> {
  const r = await fetch("/api/v1/auth/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    credentials: "same-origin",
    body: JSON.stringify({ email, password, totp_code: totp || null, use_cookie: true }),
  });
  if (!r.ok) throw new ApiError(await toProblem(r));
  setToken((await r.json()).access_token);
}

export async function logout(): Promise<void> {
  try {
    await fetch("/api/v1/auth/logout", { method: "POST", credentials: "same-origin" });
  } finally {
    setToken(null);
  }
}

/** Authenticated download: bytes are fetched with the bearer token, never via a public URL. */
export async function downloadAttachment(id: string, filename: string): Promise<void> {
  const go = () =>
    fetch(`/api/v1/attachments/${id}/download`, {
      headers: accessToken ? { Authorization: `Bearer ${accessToken}` } : {},
      credentials: "same-origin",
    });
  let r = await go();
  if (r.status === 401 && (await refreshSession())) r = await go();
  if (!r.ok) throw new ApiError(await toProblem(r));
  const url = URL.createObjectURL(await r.blob());
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.rel = "noopener";
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

export function problemMessage(e: unknown): string {
  if (e instanceof ApiError) {
    const p = e.problem;
    if (p.status === 422 && p.errors?.length && p.errors[0].loc) {
      return p.errors.map((x) => `${(x.loc ?? []).slice(-1)[0] ?? "field"}: ${x.msg}`).join("; ");
    }
    return p.correlation_id && p.status >= 500 ? `${p.detail} (ref ${p.correlation_id})` : p.detail;
  }
  return "Network error — please retry.";
}

/** Authenticated export download (REP-04). Query params are passed through to the server-side scoped search. */
export async function downloadExport(params: Record<string, string | string[] | null | undefined>,
                                     format: "csv" | "xlsx"): Promise<void> {
  const qs = new URLSearchParams({ format });
  for (const [k, v] of Object.entries(params)) {
    if (v == null || v === "") continue;
    (Array.isArray(v) ? v : [v]).forEach((x) => qs.append(k, x));
  }
  const go = () => fetch(`/api/v1/tickets/export?${qs}`, {
    headers: accessToken ? { Authorization: `Bearer ${accessToken}` } : {}, credentials: "same-origin" });
  let r = await go();
  if (r.status === 401 && (await refreshSession())) r = await go();
  if (!r.ok) throw new ApiError(await toProblem(r));
  const name = /filename="([^"]+)"/.exec(r.headers.get("content-disposition") ?? "")?.[1] ?? `export.${format}`;
  const url = URL.createObjectURL(await r.blob());
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

/** Authenticated download of any API path that returns a file. */
export async function downloadFile(path: string, fallbackName: string): Promise<void> {
  const go = () => fetch(path, { headers: accessToken ? { Authorization: `Bearer ${accessToken}` } : {}, credentials: "same-origin" });
  let r = await go();
  if (r.status === 401 && (await refreshSession())) r = await go();
  if (!r.ok) throw new ApiError(await toProblem(r));
  const name = /filename="([^"]+)"/.exec(r.headers.get("content-disposition") ?? "")?.[1] ?? fallbackName;
  const url = URL.createObjectURL(await r.blob());
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}
