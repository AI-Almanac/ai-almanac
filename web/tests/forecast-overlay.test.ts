// @vitest-environment jsdom
import { render, screen, waitFor } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import {
	nearestRead,
	prefetchOrder
} from '../src/lib/components/map-layers/forecastOverlay.svelte';
import ForecastOverlayProbe from './fixtures/ForecastOverlayProbe.svelte';
import { isoToDay } from '../src/lib/onset';
import type { FieldFrames } from '../src/lib/map-fields/fieldStore';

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
const weekFrames = {
	descriptor: { step: { unit: 'week', values: [1, 2] } },
	grid: { nx: 2, ny: 2 },
	codes: new Uint8Array(2 * 4).fill(100),
	steps: 2
};

describe('ForecastOverlay', () => {
	beforeEach(() => {
		store.frames.mockReset();
	});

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

	it('keeps a date’s failure when an earlier date fails after it', async () => {
		const rejectEarlier: ((error: Error) => void)[] = [];
		store.frames.mockImplementation((_variable: string, issue: number) =>
			issue === 0
				? new Promise((_resolve, reject) => rejectEarlier.push(reject))
				: Promise.reject(new Error('network'))
		);
		const view = render(ForecastOverlayProbe, {
			props: { sources: [fuxi], issueIso: '2026-06-01', lead: week1 }
		});
		await waitFor(() => expect(rejectEarlier).toHaveLength(1));

		await view.rerender({ sources: [fuxi], issueIso: '2026-06-04', lead: week1 });
		await waitFor(() => expect(screen.getByTestId('gap').textContent).toBe('failed'));
		rejectEarlier[0](new Error('network'));
		await new Promise((resolve) => setTimeout(resolve, 0));

		expect(screen.getByTestId('gap').textContent).toBe('failed');
	});

	it('draws the last date in place of the next while it loads, without calling it drawn', async () => {
		const pending: ((frames: unknown) => void)[] = [];
		store.frames.mockImplementation((_variable: string, issue: number) =>
			issue === 0 ? Promise.resolve(weekFrames) : new Promise((resolve) => pending.push(resolve))
		);
		const view = render(ForecastOverlayProbe, {
			props: { sources: [fuxi], issueIso: '2026-06-01', lead: week1 }
		});
		await waitFor(() => expect(screen.getByTestId('gap').textContent).toBe('drawn'));

		await view.rerender({ sources: [fuxi], issueIso: '2026-06-04', lead: week1 });
		expect(screen.getByTestId('gap').textContent).toBe('loading');
		expect(screen.getByTestId('stand-in').textContent).toBe('yes');
		pending.forEach((resolve) => resolve(weekFrames));
		await waitFor(() => expect(screen.getByTestId('gap').textContent).toBe('drawn'));
		expect(screen.getByTestId('stand-in').textContent).toBe('no');
	});

	it('reads the dates around the shown one only once it is in', async () => {
		let resolveShown: (frames: unknown) => void = () => undefined;
		store.frames.mockImplementation((_variable: string, issue: number) =>
			issue === 0 ? new Promise((resolve) => (resolveShown = resolve)) : Promise.resolve(weekFrames)
		);
		render(ForecastOverlayProbe, {
			props: { sources: [fuxi], issueIso: '2026-06-01', lead: week1 }
		});
		await waitFor(() => expect(store.frames).toHaveBeenCalledWith('tp_week', 0));
		expect(store.frames).not.toHaveBeenCalledWith('tp_week', 1);

		resolveShown(weekFrames);
		await waitFor(() => expect(store.frames).toHaveBeenCalledWith('tp_week', 1));
	});

	it('stands in only with a date the read-ahead reaches, nearest first', () => {
		const read = new Map([
			[2, weekFrames],
			[7, { ...weekFrames }]
		]) as unknown as Map<number, FieldFrames>;
		expect(nearestRead(read, 3)).toBe(read.get(2));
		expect(nearestRead(read, 6)).toBe(read.get(7));
		expect(nearestRead(read, 20)).toBeNull();
		expect(nearestRead(new Map(), 3)).toBeNull();
	});

	it('reads the date playback moves to first, then the nearest, inside the forecast', () => {
		expect(prefetchOrder(1, 4, -1, 2)).toEqual([2, 0, 3]);
		expect(prefetchOrder(1, 12, 9, 2)).toEqual([9, 2, 0, 3]);
		expect(prefetchOrder(1, 4, 2, 2)).toEqual([2, 0, 3]);
		expect(prefetchOrder(0, 1)).toEqual([]);
	});

	it('says there is nothing for an issue date its store does not hold', async () => {
		store.frames.mockResolvedValue(weekFrames);
		render(ForecastOverlayProbe, {
			props: { sources: [fuxi], issueIso: '2026-07-09', lead: week1 }
		});

		await waitFor(() => expect(screen.getByTestId('gap').textContent).toBe('no-issue'));
	});
});
