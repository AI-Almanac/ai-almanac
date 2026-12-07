/**
 * Keeps one overlay drawn on a MapLibre map: its renderer is made for the
 * overlay's style and fed each new frame, view and area, and is rebuilt when
 * the overlay changes. Each style kind has its renderer here.
 */
import type * as maplibregl from 'maplibre-gl';
import type { AreaMask } from '$lib/map-fields/areaMask';
import { FieldLayer } from '$lib/map-fields/FieldLayer';
import type { FieldFrames } from '$lib/map-fields/fieldStore';
import { interpolateStops } from '$lib/components/metric-map/gridData';
import { fillView, type LayerDisplay, type MapOverlay } from './overlays';

/** What to draw: one frame of an overlay's field, as the forecaster has it shown. */
export type OverlayDrawing = {
	overlay: MapOverlay;
	frames: FieldFrames;
	frame: number;
	scaleMax: number;
	display: Pick<LayerDisplay, 'opacity' | 'smooth'>;
	area: AreaMask | null;
};

export class OverlayOnMap {
	private renderer: FieldLayer | null = null;
	private drawnOverlay: MapOverlay | null = null;

	constructor(private readonly layerId: string) {}

	/** Draw it, beneath `beforeId` when that layer exists; null takes the overlay off. */
	draw(map: maplibregl.Map, drawing: OverlayDrawing | null, beforeId?: string): void {
		if (!drawing) return this.remove(map);
		const { overlay, frames, frame, scaleMax, display, area } = drawing;
		const view = fillView(overlay.style, frames, frame, scaleMax, display);
		if (this.renderer && this.drawnOverlay === overlay && map.getLayer(this.layerId)) {
			this.renderer.setFrames(frames);
			this.renderer.setView(view);
			this.renderer.setArea(area);
			return;
		}
		this.remove(map);
		const stops = overlay.style.stops;
		this.renderer = new FieldLayer(this.layerId, frames, (t) => interpolateStops(stops, t), view);
		this.renderer.setArea(area);
		this.drawnOverlay = overlay;
		map.addLayer(this.renderer, beforeId && map.getLayer(beforeId) ? beforeId : undefined);
	}

	remove(map: maplibregl.Map): void {
		if (map.getLayer(this.layerId)) map.removeLayer(this.layerId);
		this.forget();
	}

	/** After the map's style is replaced, which takes every custom layer with it. */
	forget(): void {
		this.renderer = null;
		this.drawnOverlay = null;
	}
}
