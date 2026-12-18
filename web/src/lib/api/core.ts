// API base URL — read at runtime from `window.__ALMANAC_CONFIG__` (injected by
// the backend's `/config.js`) so a single built SPA can target any backend.
// Falls back to the build-time Vite env (dev), then to same-origin.
import { authHeaders, login, refreshAuthTokens } from '../auth';
import { addBreadcrumb } from '../breadcrumbs';

declare global {
	interface Window {
		__ALMANAC_CONFIG__?: {
			apiUrl?: string;
			authMode?: 'none' | 'proxy' | 'globus';
			submittedByEnabled?: boolean;
			version?: string;
			feedbackEnabled?: boolean;
			setupRequired?: boolean;
		};
	}
}

// The backend's `/config.js` is authoritative for deployments: when it is
// present, its `apiUrl` wins even when empty ("" means same-origin). Only fall
// back to the build-time Vite env (dev, where `/config.js` 404s) otherwise. A
// truthy `||` chain here would discard a same-origin "" in favour of a leaked
// build-time VITE_API_URL — which is exactly how a stray web/.env once pointed
// production at localhost.
const runtimeConfig = typeof window !== 'undefined' ? window.__ALMANAC_CONFIG__ : undefined;
export const BASE_URL =
	typeof runtimeConfig?.apiUrl === 'string'
		? runtimeConfig.apiUrl
		: import.meta.env.VITE_API_URL || '';

export function usesBearerAuth(
	config: Window['__ALMANAC_CONFIG__'],
	globusClientId: string | undefined
): boolean {
	if (config) return config.authMode === 'globus';
	return Boolean(globusClientId);
}

export const USE_BEARER_AUTH = usesBearerAuth(runtimeConfig, import.meta.env.VITE_GLOBUS_CLIENT_ID);

/** A request the server refused, carrying its explanation for showing to the user. */
export class ApiError extends Error {
	readonly status: number;
	readonly detail: string;

	constructor(status: number, detail: string, message: string) {
		super(message);
		this.status = status;
		this.detail = detail;
	}
}

/** FastAPI explains a refusal in `detail`; anything else is shown as sent. */
function refusalDetail(body: string): string {
	try {
		const detail = JSON.parse(body)?.detail;
		if (Array.isArray(detail)) {
			const messages = detail.map((issue) => issue?.msg).filter((msg) => typeof msg === 'string');
			if (messages.length) return messages.join(' ');
		}
		return typeof detail === 'string' ? detail : body;
	} catch {
		return body;
	}
}

/** What to tell the user about a failed call: the server's explanation when it gave one. */
export function failureMessage(e: unknown): string {
	// A gateway or proxy error can arrive with no body, and an empty message shows nothing.
	if (e instanceof ApiError)
		return e.detail || `The request failed (error ${e.status}). Try again.`;
	return e instanceof Error ? e.message : String(e);
}

/** Why the first of these calls failed, or null when none did: for choices a form needs. */
export function failureOf(...results: PromiseSettledResult<unknown>[]): string | null {
	const failed = results.find((result) => result.status === 'rejected');
	return failed ? failureMessage(failed.reason) : null;
}

/** A settled call's value, or the fallback when it failed: for choices a form can do without. */
export function settled<T>(result: PromiseSettledResult<T>, fallback: T): T {
	return result.status === 'fulfilled' ? result.value : fallback;
}

/** Open an authenticated response, including a stream that the caller will consume. */
export async function requestResponse(
	path: string,
	init: RequestInit = {},
	retry = false
): Promise<Response> {
	// No stored token means the user never signed in (or signed out): send the
	// request anonymously — public endpoints answer with example data, private
	// ones 401 and throw below. Redirecting to Globus here bounced first-time
	// visitors off-site before they saw the app (#182).
	const headers = authHeaders();
	const hadToken = 'Authorization' in headers;

	const method = init.method ?? 'GET';
	const start = performance.now();
	let res: Response;
	try {
		res = await fetch(`${BASE_URL}${path}`, {
			...init,
			headers: { 'Content-Type': 'application/json', ...headers, ...init.headers }
		});
	} catch (e) {
		addBreadcrumb('api', `${method} ${path} network error`, {
			method,
			path,
			error: e instanceof Error ? e.message : String(e)
		});
		throw e;
	}

	const durationMs = Math.round(performance.now() - start);
	addBreadcrumb('api', `${method} ${path} ${res.status} (${durationMs}ms)`, {
		method,
		path,
		status: res.status,
		durationMs,
		requestId: res.headers.get('x-request-id') ?? undefined
	});

	// A 401 only means "session expired" when the request carried a token;
	// anonymous 401s (a visitor poking a private endpoint) just throw.
	if (res.status === 401 && hadToken) {
		if (!retry && (await refreshAuthTokens())) {
			return requestResponse(path, init, true);
		}
		// Refresh failed (or already retried once): the session is truly
		// expired. Send the user to re-authenticate instead of letting every
		// call site's Promise.allSettled swallow this as an empty result.
		if (USE_BEARER_AUTH) {
			login(window.location.pathname + window.location.search);
		}
	}

	if (!res.ok) {
		const body = await res.text();
		addBreadcrumb('api', `${method} ${path} failed (${res.status})`, {
			method,
			path,
			status: res.status,
			body,
			requestId: res.headers.get('x-request-id') ?? undefined
		});
		throw new ApiError(
			res.status,
			refusalDetail(body),
			`${method} ${path} failed (${res.status}): ${body}`
		);
	}
	return res;
}

export async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
	const res = await requestResponse(path, init);
	if (res.status === 204 || res.headers.get('content-length') === '0') {
		return undefined as T;
	}
	return res.json();
}
