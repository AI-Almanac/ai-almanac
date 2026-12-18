// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from 'vitest';

const authMocks = vi.hoisted(() => ({
	authHeaders: vi.fn<() => Record<string, string>>(() => ({})),
	refreshAuthTokens: vi.fn(async () => false),
	login: vi.fn()
}));

vi.mock('../src/lib/auth', () => authMocks);

import { isAnonRoute } from '../src/lib/anon-routes';
import { blindCompare } from '../src/lib/api/assistant';
import { sendChatMessage } from '../src/lib/api/chat';
import { request } from '../src/lib/api/core';

describe('isAnonRoute', () => {
	it('allows the public read-only pages', () => {
		for (const path of ['/', '/benchmarks', '/blends', '/forecasts', '/privacy']) {
			expect(isAnonRoute(path)).toBe(true);
		}
		expect(isAnonRoute('/benchmarks/')).toBe(true);
	});

	it('allows every user guide page, and the old almanac addresses that lead to it', () => {
		for (const path of [
			'/guide',
			'/guide/add-data',
			'/guide/models/graphcast',
			'/almanac/glossary'
		]) {
			expect(isAnonRoute(path)).toBe(true);
		}
		expect(isAnonRoute('/guidebook')).toBe(false);
	});

	it('keeps everything else behind the sign-in prompt', () => {
		for (const path of ['/user', '/settings', '/data-sources', '/benchmarks/nested']) {
			expect(isAnonRoute(path)).toBe(false);
		}
	});
});

describe('request without a token', () => {
	beforeEach(() => {
		authMocks.authHeaders.mockReturnValue({});
		authMocks.refreshAuthTokens.mockClear();
		authMocks.login.mockClear();
	});

	it('sends the request anonymously instead of throwing', async () => {
		const fetchMock = vi
			.spyOn(globalThis, 'fetch')
			.mockResolvedValue(new Response(JSON.stringify([{ id: 'example' }]), { status: 200 }));

		await expect(request('/jobs')).resolves.toEqual([{ id: 'example' }]);
		const headers = fetchMock.mock.calls[0][1]?.headers as Record<string, string>;
		expect('Authorization' in headers).toBe(false);
	});

	it('throws on 401 without attempting a token refresh or redirect', async () => {
		vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response('nope', { status: 401 }));

		await expect(request('/jobs', { method: 'POST' })).rejects.toThrow('401');
		expect(authMocks.refreshAuthTokens).not.toHaveBeenCalled();
		expect(authMocks.login).not.toHaveBeenCalled();
	});
});

describe('request with a token', () => {
	beforeEach(() => {
		vi.restoreAllMocks();
		authMocks.authHeaders.mockReturnValue({ Authorization: 'Bearer tok' });
		authMocks.refreshAuthTokens.mockClear();
		authMocks.login.mockClear();
	});

	it('still refreshes and retries once on 401', async () => {
		authMocks.refreshAuthTokens.mockResolvedValue(true);
		vi.spyOn(globalThis, 'fetch')
			.mockResolvedValueOnce(new Response('expired', { status: 401 }))
			.mockResolvedValueOnce(new Response(JSON.stringify({ ok: true }), { status: 200 }));

		await expect(request('/jobs')).resolves.toEqual({ ok: true });
		expect(authMocks.refreshAuthTokens).toHaveBeenCalledTimes(1);
	});

	it('reopens a refused chat stream once and never repeats a partial response', async () => {
		authMocks.refreshAuthTokens.mockResolvedValue(true);
		const fetch = vi
			.spyOn(globalThis, 'fetch')
			.mockResolvedValueOnce(new Response('expired', { status: 401 }))
			.mockResolvedValueOnce(new Response('data: {"type":"text_delta","content":"hello"}\n\n'));
		const events = sendChatMessage('test', 'Hello');
		expect((await events.next()).value).toMatchObject({ content: 'hello' });
		await expect(events.next()).rejects.toThrow('terminal event');
		expect(authMocks.refreshAuthTokens).toHaveBeenCalledOnce();
		expect(fetch).toHaveBeenCalledTimes(2);
		expect(fetch.mock.calls[1][1]?.body).toBe(fetch.mock.calls[0][1]?.body);
	});

	it('reports an interrupted comparison when the stream closes before both answers finish', async () => {
		const fetch = vi
			.spyOn(globalThis, 'fetch')
			.mockResolvedValueOnce(
				new Response('data: {"type":"text_delta","variant":0,"content":"Partial"}\n\n')
			);
		const events = blindCompare('Compare the forecasts', ['first', 'second']);
		expect((await events.next()).value).toMatchObject({ content: 'Partial' });
		await expect(events.next()).rejects.toThrow('before the comparison finished');
		expect(fetch).toHaveBeenCalledOnce();
	});

	it('throws when the refresh fails', async () => {
		authMocks.refreshAuthTokens.mockResolvedValue(false);
		vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response('expired', { status: 401 }));

		await expect(request('/jobs')).rejects.toThrow('401');
		expect(authMocks.refreshAuthTokens).toHaveBeenCalledTimes(1);
	});
});
