/**
 * The forecast fields a map can draw over its onset chances, as data: which
 * store variable holds each, how it is drawn, and how a value reads.
 *
 * A new layer is a new entry here once its variable is in the forecast's map
 * store. A new way of drawing (isolines, wind particles) is a new `style` kind
 * with its renderer in `overlayOnMap.ts`.
 */
import type { RainfallMapSource } from '#lib/api/index.js';
import type { FieldView } from '#lib/map-fields/FieldLayer.js';
import { stepHasData, type FieldFrames } from '#lib/map-fields/fieldStore.js';
import type { OnsetBins } from '#lib/onset.js';
import { bandsTop, type ColourBands } from '#lib/map-fields/colourBands.js';
import { RAINFALL_BANDS, rainfallReading } from '#lib/components/rainfall-map/season-rainfall.js';

export type StepUnit = 'day' | 'week';

/** A field in fixed colour classes by window length; values below the first class
 * fade out so what lies beneath shows. */
export type FillStyle = {
	kind: 'fill';
	bands: Record<StepUnit, ColourBands>;
	opacity: number;
};

export type OverlayStyle = FillStyle;

/** How the forecaster has a layer shown, whatever it draws. */
export type LayerDisplay = {
	visible: boolean;
	/** 0 to 1, over the layer's own opacity. */
	opacity: number;
	smooth: boolean;
};

export type MapOverlay = {
	id: string;
	/** The quantity shown in the layer picker, legend and hover readings. */
	labels: Record<StepUnit, string>;
	/** The store variable holding it, by the onset window's length. */
	variables: Record<StepUnit, string>;
	style: OverlayStyle;
	/** A hovered value; `cap` is the most its encoding can hold. */
	reading: (value: number, cap: number) => string;
};

export const RAINFALL_OVERLAY: MapOverlay = {
	id: 'rainfall',
	labels: { day: '24-hour accumulated rainfall', week: '7-day accumulated rainfall' },
	variables: { day: 'tp', week: 'tp_week' },
	style: { kind: 'fill', bands: RAINFALL_BANDS, opacity: 0.85 },
	reading: rainfallReading
};

export const MAP_OVERLAYS: readonly MapOverlay[] = [RAINFALL_OVERLAY];

/** The models whose map store holds the overlay at every window length. */
export function sourcesWith(overlay: MapOverlay, sources: RainfallMapSource[]) {
	const needed = Object.values(overlay.variables);
	return sources.filter((source) => needed.every((v) => source.variables.includes(v)));
}

/** The overlays at least one of the forecast's models can draw. */
export function availableOverlays(sources: RainfallMapSource[]): MapOverlay[] {
	return MAP_OVERLAYS.filter((overlay) => sourcesWith(overlay, sources).length > 0);
}

/** Which stored step matches an onset window. Both count leads the same way:
 * week w is issue + 7(w-1)+1 .. 7w, day d is issue + d. */
export type OverlayLead = { variable: string; step: number };

/** The overlay's step for an onset window; the open-ended last window has none. */
export function overlayLead(overlay: MapOverlay, bins: OnsetBins, bin: number): OverlayLead | null {
	if (bin < 0 || bin >= bins.laterIndex) return null;
	const unit: StepUnit = bins.resolution === 'daily' ? 'day' : 'week';
	return { variable: overlay.variables[unit], step: bin + 1 };
}

/** The frame holding that lead, or -1 when the forecast stops short of it: past its
 * last step, or at a step its rollout was too short to fill. */
export function leadFrame(frames: FieldFrames, lead: OverlayLead): number {
	const frame = frames.descriptor.step.values.indexOf(lead.step);
	return frame >= 0 && stepHasData(frames, frame) ? frame : -1;
}

/** The colour classes a fill draws a field in, by its step length. */
export function fillBands(style: FillStyle, frames: FieldFrames): ColourBands {
	return style.bands[frames.descriptor.step.unit];
}

/** How a fill draws one frame of its field, on a scale fixed by its colour classes. */
export function fillView(
	style: FillStyle,
	frames: FieldFrames,
	frame: number,
	display: Pick<LayerDisplay, 'opacity' | 'smooth'>
): FieldView {
	const bands = fillBands(style, frames);
	return {
		frame,
		smooth: display.smooth,
		scaleMin: 0,
		scaleMax: bandsTop(bands),
		fadeBelow: bands.edges[0],
		opacity: style.opacity * display.opacity
	};
}

/**
 * The frame to draw at a fractional window position (window playback): part way
 * from one window's frame to the next's, or held on the first when the next has
 * none. -1 when the window at the position has none.
 */
export function windowPlaybackFrame(
	overlay: MapOverlay,
	frames: FieldFrames,
	bins: OnsetBins,
	position: number
): number {
	const bin = Math.floor(position);
	const frameOf = (b: number) => {
		const lead = overlayLead(overlay, bins, b);
		return lead ? leadFrame(frames, lead) : -1;
	};
	const from = frameOf(bin);
	if (from < 0) return -1;
	return frameOf(bin + 1) === from + 1 ? from + (position - bin) : from;
}
