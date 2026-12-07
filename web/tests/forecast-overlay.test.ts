import { render, screen, waitFor } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import ForecastOverlayProbe from './fixtures/ForecastOverlayProbe.svelte';
import { isoToDay } from '../src/lib/onset';

const store = vi.hoisted(() => ({ frames: vi.fn() }));
vi.mock('../src/lib/map-fields/fieldStore', async () => {
	const actual = await vi.importActual<typeof import('../src/lib/map-fields/fieldStore')>(
		'../src/lib/map-fields/fieldStore'
	);
	return {
		...actual,
		openFieldStore: vi.fn(async () => ({
			issueDays: [isoToDay('2026-06-01'), isoToDay('2026-06-04')],
			grid: { lon0: 70, lat0: 8, dlon: 1, dlat: 1, nx: 2, ny: 2 },
			descriptors: new Map(),
			frames: store.frames
		}))
	};
});

const fuxi = { model_id: 'FuXi', url: '/jobs/j/maps/v1/raw/FuXi', variables: ['tp', 'tp_week'] };
const week1 = { variable: 'tp_week', step: 1 };
const weekFrames = { descriptor: { step: { unit: 'week', values: [1, 2] } } };

describe('ForecastOverlay', () => {
	beforeEach(() => store.frames.mockReset());

	it('draws the next issue date after one fails to load, and retries the one that failed', async () => {
		store.frames.mockRejectedValueOnce(new Error('network')).mockResolvedValue(weekFrames);
		const view = render(ForecastOverlayProbe, {
			props: { sources: [fuxi], issueIso: '2026-06-01', lead: week1 }
		});
		await waitFor(() => expect(screen.getByTestId('gap').textContent).toBe('failed'));

		await view.rerender({ sources: [fuxi], issueIso: '2026-06-04', lead: week1 });
		await waitFor(() => expect(screen.getByTestId('gap').textContent).toBe('drawn'));

		await view.rerender({ sources: [fuxi], issueIso: '2026-06-01', lead: week1 });
		await waitFor(() => expect(screen.getByTestId('gap').textContent).toBe('drawn'));
	});

	it('says there is nothing for an issue date its store does not hold', async () => {
		store.frames.mockResolvedValue(weekFrames);
		render(ForecastOverlayProbe, {
			props: { sources: [fuxi], issueIso: '2026-07-09', lead: week1 }
		});

		await waitFor(() => expect(screen.getByTestId('gap').textContent).toBe('no-issue'));
	});
});
