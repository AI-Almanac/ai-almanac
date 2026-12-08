import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
	CAPTURE_TIMEOUT_MS,
	captureMap,
	type CapturableMap
} from '../src/lib/components/metric-map/exportImage';

/** A map that draws, and finishes loading, only when the test says so. */
function fakeMap(loaded: boolean) {
	const listeners = new Map<string, Set<() => void>>();
	const map = {
		loaded: () => loaded,
		once: (event: string, listener: () => void) => {
			listeners.set(event, (listeners.get(event) ?? new Set()).add(listener));
			return map;
		},
		off: (event: string, listener: () => void) => {
			listeners.get(event)?.delete(listener);
			return map;
		},
		triggerRepaint: vi.fn(),
		getCanvas: () => 'the canvas' as unknown as HTMLCanvasElement
	};
	const emit = (event: string) => {
		const waiting = [...(listeners.get(event) ?? [])];
		listeners.get(event)?.clear();
		waiting.forEach((listener) => listener());
	};
	return { map: map as unknown as CapturableMap, repaint: map.triggerRepaint, emit };
}

describe('capturing the map for export', () => {
	beforeEach(() => vi.useFakeTimers());
	afterEach(() => vi.useRealTimers());

	const read = (canvas: HTMLCanvasElement) => `copy of ${canvas}`;

	it('copies the frame it asked for when the map is already drawn', async () => {
		const { map, emit, repaint } = fakeMap(true);

		const captured = captureMap(map, CAPTURE_TIMEOUT_MS, read);
		await vi.advanceTimersByTimeAsync(0);
		expect(repaint).toHaveBeenCalledTimes(1);
		emit('render');

		await expect(captured).resolves.toBe('copy of the canvas');
	});

	it('waits for tiles still arriving after a pan or a basemap switch', async () => {
		const { map, emit, repaint } = fakeMap(false);

		const captured = captureMap(map, CAPTURE_TIMEOUT_MS, read);
		await vi.advanceTimersByTimeAsync(1000);
		expect(repaint).not.toHaveBeenCalled();

		emit('idle');
		await vi.advanceTimersByTimeAsync(0);
		emit('render');
		await expect(captured).resolves.toBe('copy of the canvas');
	});

	it('captures what there is when the tiles take too long', async () => {
		const { map, emit, repaint } = fakeMap(false);

		const captured = captureMap(map, CAPTURE_TIMEOUT_MS, read);
		await vi.advanceTimersByTimeAsync(CAPTURE_TIMEOUT_MS);
		expect(repaint).toHaveBeenCalledTimes(1);
		emit('render');

		await expect(captured).resolves.toBe('copy of the canvas');
	});

	it('gives up when the map never redraws, as in a hidden tab', async () => {
		const { map } = fakeMap(true);

		const captured = captureMap(map, CAPTURE_TIMEOUT_MS, read);
		const outcome = expect(captured).rejects.toThrow('did not redraw');
		await vi.advanceTimersByTimeAsync(CAPTURE_TIMEOUT_MS);

		await outcome;
	});
});
