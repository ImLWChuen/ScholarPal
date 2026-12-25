const LOCALHOST_ORIGIN_RE = /^https?:\/\/(localhost|127\.0\.0\.1|\[::1\])(:\d+)?$/i;

/**
 * Resolve API base URL safely:
 * - Unset or empty string resolves to `""` (same-origin `/api/v1/...` on Vercel).
 * - Strips trailing slashes so callers never produce `//api/v1/...`.
 * - Guards production builds against accidentally bundled localhost origins.
 */
export function resolveApiBaseUrl(
  rawApiUrl: string | undefined | null = import.meta.env.VITE_API_URL,
  isProd: boolean = Boolean(import.meta.env.PROD)
): string {
  const trimmed = (rawApiUrl ?? "").trim().replace(/\/+$/, "");
  if (!trimmed) {
    return "";
  }
  if (isProd && LOCALHOST_ORIGIN_RE.test(trimmed)) {
    return "";
  }
  return trimmed;
}

const API_BASE_URL = resolveApiBaseUrl();

let accessToken: string | null = null;
let refreshPromise: Promise<string | null> | null = null;

export function setAccessToken(token: string | null): void {
  accessToken = token;
}

export function getAccessToken(): string | null {
  return accessToken;
}

export class ApiError extends Error {
  status: number;
  details: unknown;

  constructor(status: number, message: string, details?: unknown) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.details = details;
  }
}

async function parseErrorMessage(response: Response): Promise<{ message: string; details: unknown }> {
  try {
    const body = await response.json();
    if (typeof body?.detail === "string") {
      return { message: body.detail, details: body };
    }
    if (Array.isArray(body?.detail)) {
      const msgs = body.detail
        .map((err: { loc?: unknown[]; msg?: string }) => {
          const field = Array.isArray(err.loc) ? err.loc[err.loc.length - 1] : undefined;
          return field ? `${String(field)}: ${err.msg ?? "Invalid value"}` : err.msg ?? "Invalid value";
        })
        .join("; ");
      return { message: msgs || "Validation failed", details: body.detail };
    }
    if (typeof body?.message === "string") {
      return { message: body.message, details: body };
    }
    return { message: `Request failed (${response.status})`, details: body };
  } catch {
    return { message: `API Error: ${response.status} ${response.statusText}`, details: null };
  }
}

async function tryRefreshToken(): Promise<string | null> {
  if (refreshPromise) {
    return refreshPromise;
  }

  refreshPromise = (async () => {
    try {
      const url = `${API_BASE_URL}/api/v1/auth/refresh`;
      const res = await fetch(url, {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
      });
      if (!res.ok) {
        setAccessToken(null);
        return null;
      }
      const data = (await res.json()) as { access_token?: string };
      if (data.access_token) {
        setAccessToken(data.access_token);
        return data.access_token;
      }
      setAccessToken(null);
      return null;
    } catch {
      setAccessToken(null);
      return null;
    } finally {
      refreshPromise = null;
    }
  })();

  return refreshPromise;
}

async function executeRequest(
  endpoint: string,
  options?: RequestInit & { skipAuthRefresh?: boolean }
): Promise<Response> {
  const url = endpoint.startsWith("http") ? endpoint : `${API_BASE_URL}${endpoint}`;
  const isFormData = typeof FormData !== "undefined" && options?.body instanceof FormData;
  const headers: Record<string, string> = {
    ...(isFormData ? {} : { "Content-Type": "application/json" }),
    ...(options?.headers as Record<string, string> | undefined),
  };

  if (accessToken && !headers.Authorization) {
    headers.Authorization = `Bearer ${accessToken}`;
  }

  let response = await fetch(url, {
    ...options,
    credentials: "include",
    headers,
  });

  const isAuthEndpoint =
    endpoint.includes("/auth/login") ||
    endpoint.includes("/auth/register") ||
    endpoint.includes("/auth/refresh");

  if (response.status === 401 && !isAuthEndpoint && !options?.skipAuthRefresh) {
    const newToken = await tryRefreshToken();
    if (newToken) {
      const retryHeaders = { ...headers, Authorization: `Bearer ${newToken}` };
      response = await fetch(url, {
        ...options,
        credentials: "include",
        headers: retryHeaders,
      });
    }
  }

  if (!response.ok) {
    const { message, details } = await parseErrorMessage(response);
    throw new ApiError(response.status, message, details);
  }

  return response;
}

export async function apiClientWithHeaders<T>(
  endpoint: string,
  options?: RequestInit & { skipAuthRefresh?: boolean }
): Promise<{ data: T; headers: Headers }> {
  const response = await executeRequest(endpoint, options);
  const data = response.status === 204 ? (undefined as T) : ((await response.json()) as T);
  return { data, headers: response.headers };
}

export async function apiClient<T>(
  endpoint: string,
  options?: RequestInit & { skipAuthRefresh?: boolean }
): Promise<T> {
  const { data } = await apiClientWithHeaders<T>(endpoint, options);
  return data;
}
