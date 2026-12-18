import { beforeEach, describe, expect, it, vi } from 'vitest';
import type * as maplibregl from 'maplibre-gl';

import { OverlayOnMap, type OverlayDrawing } from '../src/lib/components/map-layers/overlayOnMap';
import { RAINFALL_OVERLAY } from '../src/lib/components/map-layers/overlays';
import type { FieldFrames } from '../src/lib/map-fields/fieldStore';

const renderers = vi.hoisted(() => [] as FakeLayer[]);
type FakeLayer = {
	frames: FieldFrames;
	view: { frame: number };
	setFrames: ReturnType<typeof vi.fn>;
	setRamp: ReturnType<typeof vi.fn>;
	setArea: ReturnType<typeof vi.fn>;
	setView: ReturnType<typeof vi.fn>;
};

vi.mock('../src/lib/map-fields/FieldLayer', () => ({
	FieldLayer: vi.fn(function (
		this: FakeLayer,
		_id: string,
		frames: FieldFrames,
		_ramp: unknown,
		view: { frame: number }
	) {
		this.frames = frames;
		this.view = view;
		this.setFrames = vi.fn((next: FieldFrames) => (this.frames = next));
		this.setRamp = vi.fn();
		this.setArea = vi.fn();
		this.setView = vi.fn((next: { frame: number }) => (this.view = next));
		renderers.push(this);
	})
}));

function fakeMap() {
	const layers = new Set<string>();
	return {
		getLayer: (id: string) => (layers.has(id) ? {} : undefined),
		addLayer: vi.fn((layer: { id?: string }) => layers.add(layer.id ?? 'rainfall-layer')),
		removeLayer: vi.fn((id: string) => layers.delete(id))
	};
}

/** A 1×1 field whose code at each step is `base + step`, so stacked steps are recognisable. */
function weekFrames(base: number, steps = 3): FieldFrames {
	return {
		descriptor: { step: { unit: 'week', values: [1, 2, 3].slice(0, steps) } },
		grid: { lon0: 0, lat0: 0, dlon: 1, dlat: 1, nx: 1, ny: 1 },
		codes: Uint8Array.from({ length: steps }, (_, k) => base + k),
		steps
	} as unknown as FieldFrames;
}

function drawing(
	frames: FieldFrames,
	frame: number,
	next: FieldFrames | null = null
): OverlayDrawing {
	return {
		overlay: RAINFALL_OVERLAY,
		frames,
		frame,
		next,
		display: { opacity: 1, smooth: true },
		area: null
	};
}

describe('OverlayOnMap', () => {
	let map: ReturnType<typeof fakeMap>;
	let onMap: OverlayOnMap;

	beforeEach(() => {
		renderers.length = 0;
		map = fakeMap();
		onMap = new OverlayOnMap('rainfall-layer');
	});

	const draw = (d: OverlayDrawing | null, motion = { frame: d?.frame ?? 0, nextShare: 0 }) =>
		onMap.draw(map as unknown as maplibregl.Map, d, motion);

	it('draws every step of one date at the window being shown', () => {
		const today = weekFrames(10);
		draw(drawing(today, 1), { frame: 1.25, nextShare: 0 });

		expect(renderers).toHaveLength(1);
		expect(renderers[0].frames).toBe(today);
		expect(renderers[0].view.frame).toBe(1.25);
	});

	it('uploads only the visible global leads and reuses both slices during a crossfade', () => {
		const world = weekFrames(10);
		world.grid.dlon = 360;
		const show = (frame: number) =>
			draw(drawing(world, Math.floor(frame)), { frame, nextShare: 0 });
		show(1);
		const renderer = renderers[0];
		expect([...renderer.frames.codes]).toEqual([11]);
		expect(renderer.frames.steps).toBe(1);
		expect(renderer.view.frame).toBe(0);
		show(1.25);
		expect([...renderer.frames.codes]).toEqual([11, 12]);
		expect(renderer.view.frame).toBe(0.25);
		show(1.75);
		show(2);
		expect(renderer.setFrames).toHaveBeenCalledTimes(1);
		expect(renderer.view.frame).toBe(1);
		show(0);
		expect([...renderer.frames.codes]).toEqual([10]);
		expect(renderer.view.frame).toBe(0);
	});

	it('blends the window from this date into the next date’s while playing dates', () => {
		draw(drawing(weekFrames(10), 1, weekFrames(20)), { frame: 1, nextShare: 0.4 });

		expect(Array.from(renderers[0].frames.codes)).toEqual([11, 21]);
		expect(renderers[0].view.frame).toBe(0.4);
	});

	it('moves playback without uploading the same frames again', () => {
		const today = weekFrames(10);
		const next = weekFrames(20);
		draw(drawing(today, 1, next), { frame: 1, nextShare: 0.2 });
		draw(drawing(today, 1, next), { frame: 1, nextShare: 0.7 });
		draw(drawing(today, 1, next), { frame: 1, nextShare: 0.7 });

		expect(renderers).toHaveLength(1);
		expect(renderers[0].setFrames).not.toHaveBeenCalled();
		expect(renderers[0].view.frame).toBe(0.7);
	});

	it('stacks the new window when the window changes while playing dates', () => {
		const today = weekFrames(10);
		const next = weekFrames(20);
		draw(drawing(today, 1, next));
		draw(drawing(today, 2, next));

		expect(Array.from(renderers[0].frames.codes)).toEqual([12, 22]);
	});

	it('goes back to the whole date when playback stops, in the same layer', () => {
		const today = weekFrames(10);
		draw(drawing(today, 1, weekFrames(20)));
		draw(drawing(today, 1));

		expect(renderers).toHaveLength(1);
		expect(renderers[0].frames).toBe(today);
	});

	it('takes the layer off for nothing to draw, and makes a new one after', () => {
		draw(drawing(weekFrames(10), 0));
		draw(null);
		draw(drawing(weekFrames(10), 0));

		expect(map.removeLayer).toHaveBeenCalledTimes(1);
		expect(renderers).toHaveLength(2);
	});
});
