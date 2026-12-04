/**
 * Map store objects are fetched with the current session, and an expired one is
 * refreshed once, as API requests are.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const auth = vi.hoisted(() => ({
	token: 'old',
	refreshAuthTokens: vi.fn(async () => false)
}));
vi.mock('../src/lib/auth', async () => ({
	...(await vi.importActual<object>('../src/lib/auth')),
	authHeaders: () => ({ Authorization: `Bearer ${auth.token}` }),
	refreshAuthTokens: auth.refreshAuthTokens
}));

import { mapStoreFetch } from '../src/lib/api/forecasts';

const sent: string[] = [];

beforeEach(() => {
	auth.token = 'old';
	sent.length = 0;
	auth.refreshAuthTokens.mockReset().mockResolvedValue(false);
	vi.stubGlobal(
		'fetch',
		vi.fn(async (request: Request) => {
			sent.push(request.headers.get('Authorization') ?? '');
			return new Response(null, { status: auth.token === 'new' ? 200 : 401 });
		})
	);
});

afterEach(() => vi.unstubAllGlobals());

describe('mapStoreFetch', () => {
	it('retries once with the refreshed session when the old one has expired', async () => {
		auth.refreshAuthTokens.mockImplementation(async () => {
			auth.token = 'new';
			return true;
		});

		const response = await mapStoreFetch(new Request('http://api/jobs/fc-1/maps/v1/x/zarr.json'));

		expect(response.status).toBe(200);
		expect(sent).toEqual(['Bearer old', 'Bearer new']);
	});

	it('gives up after one try when the session cannot be refreshed', async () => {
		const response = await mapStoreFetch(new Request('http://api/jobs/fc-1/maps/v1/x/zarr.json'));

		expect(response.status).toBe(401);
		expect(sent).toEqual(['Bearer old']);
	});
});
