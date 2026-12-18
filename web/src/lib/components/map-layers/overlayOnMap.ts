/**
 * Keeps one overlay drawn on a MapLibre map: its renderer is made for the
 * overlay's style and fed each new frame, view and area, and is rebuilt when
 * the overlay changes. Each style kind has its renderer here.
 *
 * New data goes into the layer already on the map, so stepping between issue
 * dates swaps what is drawn without the layer ever leaving the map.
 */
import type * as maplibregl from 'maplibre-gl';
import type { AreaMask } from '#lib/map-fields/areaMask.js';
import { bandRamp, type ColourBands } from '#lib/map-fields/colourBands.js';
import { FieldLayer } from '#lib/map-fields/FieldLayer.js';
import { wrapsLongitude, type FieldFrames } from '#lib/map-fields/fieldStore.js';
import { binAcrossIssues } from '#lib/map-fields/onsetFrames.js';
import { fillBands, fillView, type LayerDisplay, type MapOverlay } from './overlays';

/** What to draw: one window of an overlay's field, as the forecaster has it shown. */
export type OverlayDrawing = {
	overlay: MapOverlay;
	frames: FieldFrames;
	/** The window's frame in `frames`. */
	frame: number;
	/** The next issue date's frames while playing dates, so one date blends into the next. */
	next: FieldFrames | null;
	display: Pick<LayerDisplay, 'opacity' | 'smooth'>;
	area: AreaMask | null;
};

/** Where playback is: a frame part way to the next window, or a share of the way to the next date. */
export type OverlayMotion = { frame: number; nextShare: number };

type Drawn = {
	overlay: MapOverlay;
	bands: ColourBands;
	area: AreaMask | null;
	frames: FieldFrames;
	next: FieldFrames | null;
	frame: number;
	uploaded: FieldFrames;
	first: number;
};

/** Keep small rollouts resident. A global map only needs the slices the shader samples. */
function uploadFor(drawing: OverlayDrawing, motion: OverlayMotion, kept: Drawn | null) {
	const { frames, next } = drawing;
	const frame = Math.round(drawing.frame);
	const same = kept && kept.frames === frames && kept.next === next;
	if (next) {
		if (same && kept.frame === frame) return kept;
		return { first: 0, uploaded: binAcrossIssues([frames, next], frame) };
	}
	if (!wrapsLongitude(frames.grid)) return { first: 0, uploaded: frames };
	const first = Math.floor(motion.frame);
	const end = Math.min(frames.steps, Math.ceil(motion.frame) + 1);
	if (same && kept.first <= first && kept.first + kept.uploaded.steps >= end) return kept;
	const size = frames.grid.nx * frames.grid.ny;
	const uploaded = {
		...frames,
		steps: end - first,
		codes: frames.codes.subarray(first * size, end * size),
		muted: frames.muted?.subarray(first * size, end * size)
	};
	return { first, uploaded };
}

export class OverlayOnMap {
	private renderer: FieldLayer | null = null;
	private drawn: Drawn | null = null;

	constructor(private readonly layerId: string) {}

	/**
	 * Draw it, beneath the layer `beneath` names when that layer exists; null takes the
	 * overlay off. `beneath` is asked only when the overlay is added, not on every frame.
	 */
	draw(
		map: maplibregl.Map,
		drawing: OverlayDrawing | null,
		motion: OverlayMotion,
		beneath: () => string | undefined = () => undefined
	): void {
		if (!drawing) return this.remove(map);
		const { overlay, frames, next, display, area } = drawing;
		const { uploaded, first } = uploadFor(drawing, motion, this.drawn);
		const bands = fillBands(overlay.style, frames);
		const frame = next ? motion.nextShare : motion.frame - first;
		const view = fillView(overlay.style, frames, frame, display);
		const kept = this.drawn;
		if (this.renderer && kept?.overlay === overlay && map.getLayer(this.layerId)) {
			if (kept.uploaded !== uploaded) this.renderer.setFrames(uploaded);
			if (kept.bands !== bands) this.renderer.setRamp(bandRamp(bands));
			if (kept.area !== area) this.renderer.setArea(area);
			this.renderer.setView(view);
		} else {
			this.remove(map);
			this.renderer = new FieldLayer(this.layerId, uploaded, bandRamp(bands), view);
			this.renderer.setArea(area);
			const beforeId = beneath();
			map.addLayer(this.renderer, beforeId && map.getLayer(beforeId) ? beforeId : undefined);
		}
		this.drawn = {
			overlay,
			bands,
			area,
			frames,
			next,
			frame: Math.round(drawing.frame),
			uploaded,
			first
		};
	}

	remove(map: maplibregl.Map): void {
		if (map.getLayer(this.layerId)) map.removeLayer(this.layerId);
		this.forget();
	}

	/** After the map's style is replaced, which takes every custom layer with it. */
	forget(): void {
		this.renderer = null;
		this.drawn = null;
	}
}
