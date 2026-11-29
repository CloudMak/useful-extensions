/** Error returned by the API: `{ error, message, details }`. */
export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public details: string[] = [],
  ) {
    super(message);
  }
}

/** Thrown when the request could not reach the server (offline, DNS, proxy down…). */
export class NetworkError extends Error {
  constructor(cause?: unknown) {
    super('Network error');
    this.cause = cause;
  }
}

export const isNetworkError = (e: unknown): e is NetworkError => e instanceof NetworkError;
export const isUnauthorized = (e: unknown) => e instanceof ApiError && e.status === 401;

type Listener = () => void;
const unauthorizedListeners = new Set<Listener>();
/** Called when any authenticated request returns 401 (session revoked or expired). */
export function onUnauthorized(l: Listener) {
  unauthorizedListeners.add(l);
  return () => {
    unauthorizedListeners.delete(l);
  };
}

export async function api<T>(path: string, init: RequestInit & { json?: unknown } = {}): Promise<T> {
  const { json, headers, ...rest } = init;
  let res: Response;
  try {
    res = await fetch(path, {
      credentials: 'same-origin',
      ...rest,
      headers: {
        Accept: 'application/json',
        ...(json !== undefined ? { 'Content-Type': 'application/json' } : {}),
        ...headers,
      },
      body: json !== undefined ? JSON.stringify(json) : rest.body,
    });
  } catch (e) {
    throw new NetworkError(e);
  }

  // A reverse proxy / tunnel that cannot reach the app behaves like "offline" for us.
  if (res.status === 502 || res.status === 503 || res.status === 504) throw new NetworkError(res.status);

  if (!res.ok) {
    let body: { error?: string; message?: string; details?: string[] } = {};
    try {
      body = await res.json();
    } catch {
      /* not JSON */
    }
    if (res.status === 401 && !path.startsWith('/api/auth/login')) unauthorizedListeners.forEach((l) => l());
    throw new ApiError(res.status, body.error ?? `http_${res.status}`, body.message ?? res.statusText, body.details ?? []);
  }

  if (res.status === 204) return undefined as T;
  const text = await res.text();
  return (text ? JSON.parse(text) : undefined) as T;
}

/** Downloads a file returned by an authenticated GET endpoint. */
export async function download(path: string, fallbackName: string) {
  let res: Response;
  try {
    res = await fetch(path, { credentials: 'same-origin' });
  } catch (e) {
    throw new NetworkError(e);
  }
  if (!res.ok) throw new ApiError(res.status, `http_${res.status}`, res.statusText);
  const blob = await res.blob();
  const disposition = res.headers.get('Content-Disposition') ?? '';
  const match = /filename\*=UTF-8''([^;]+)|filename="?([^";]+)"?/i.exec(disposition);
  const name = match ? decodeURIComponent(match[1] ?? match[2]) : fallbackName;
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
