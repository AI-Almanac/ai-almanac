/**
 * The forecast fields a map can draw over its onset chances, as data: which
 * store variable holds each, how it is drawn, and how a value reads.
 *
 * A new layer is a new entry here once its variable is in the forecast's map
 * store. A new way of drawing (isolines, wind particles) is a new `style` kind
 * with its renderer in `overlayOnMap.ts`.
 */
import type { RainfallMapSource } from '$lib/api';
import type { FieldView } from '$lib/map-fields/FieldLayer';
import type { FieldFrames } from '$lib/map-fields/fieldStore';
import type { OnsetBins } from '$lib/onset';
import {
	RAINFALL_STOPS,
	formatRainfall,
	rainfallReading
} from '$lib/components/rainfall-map/season-rainfall';

export type StepUnit = 'day' | 'week';

/** A colour field; values below `fadeBelow` fade out so what lies beneath shows. */
export type FillStyle = {
	kind: 'fill';
	stops: string[];
	fadeBelow: Record<StepUnit, number>;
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
	/** What the forecaster picks it by. */
	label: string;
	/** The quantity alone, for legends and hover readings. */
	quantity: string;
	/** The store variable holding it, by the onset window's length. */
	variables: Record<StepUnit, string>;
	style: OverlayStyle;
	/** A scale end, e.g. `0.0 mm`. */
	formatValue: (value: number) => string;
	/** A hovered value; `cap` is the most its encoding can hold. */
	reading: (value: number, cap: number) => string;
};

export const RAINFALL_OVERLAY: MapOverlay = {
	id: 'rainfall',
	label: 'Forecast rainfall',
	quantity: 'Rainfall',
	variables: { day: 'tp', week: 'tp_week' },
	style: { kind: 'fill', stops: RAINFALL_STOPS, fadeBelow: { day: 1, week: 5 }, opacity: 0.65 },
	formatValue: formatRainfall,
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

/** The frame holding that lead, or -1 when the forecast stops short of it. */
export function leadFrame(frames: FieldFrames, lead: OverlayLead): number {
	return frames.descriptor.step.values.indexOf(lead.step);
}

/** How a fill draws one frame of its field. */
export function fillView(
	style: FillStyle,
	frames: FieldFrames,
	frame: number,
	scaleMax: number,
	display: Pick<LayerDisplay, 'opacity' | 'smooth'>
): FieldView {
	return {
		frame,
		smooth: display.smooth,
		scaleMin: 0,
		scaleMax,
		fadeBelow: style.fadeBelow[frames.descriptor.step.unit],
		opacity: style.opacity * display.opacity
	};
}

/** A colour ramp as a CSS gradient, for legends. */
export function rampGradient(stops: string[]): string {
	return `linear-gradient(to right, ${stops.join(', ')})`;
}
