import { bandColour, colourBands, type ColourBands } from '#lib/map-fields/colourBands.js';
import {
	codeTop,
	columnOf,
	decodeCode,
	rowOf,
	valueAt,
	type FieldFrames,
	type RegularGrid
} from '#lib/map-fields/fieldStore.js';
import { ONSET_PASSED_COLOR, deltaColor, rampColor } from '#lib/onset.js';
import { RAINFALL_OVERLAY, type MapOverlay } from '../map-layers/overlays';
import { formatRainfall } from '../rainfall-map/season-rainfall';
import type { Plane, Timeline } from './fields';
import type { Place } from './viewport';
import { outlines, passes, sourceColor } from './outlines';
export { passes, sourceColor };

export type Measure = 'Range' | 'Agreement' | 'Contours';
export const measures: Measure[] = ['Range', 'Agreement', 'Contours'];
const heat = ['#21384d', '#553d55', '#904955', '#cf5d47', '#f68a49', '#ffbe68', '#fff1b6'];
const counts = ['#304e63', '#3492af', '#75d5c3', '#ffe49a'];
export function summaryBands(
	time: Pick<Timeline, 'kind' | 'unit'>,
	measure: Measure,
	count: number
): ColourBands {
	if (measure === 'Range') {
		const edges =
			time.kind === 'rainfall'
				? time.unit === 'week'
					? [0, 5, 10, 25, 50, 100, 200]
					: [0, 1, 2, 5, 10, 20, 40]
				: [0, 3, 5, 10, 20, 35, 50];
		return colourBands(edges, heat);
	}
	const edges = Array.from({ length: count + 1 }, (_, i) => i);
	return colourBands(
		edges,
		edges.map((i) => (count <= 3 ? counts[i === count ? 3 : i] : rampColor(i / count)))
	);
}

export function thresholds(time: Timeline) {
	if (time.kind !== 'rainfall')
		return time.unit === 'day' && !time.cumulative
			? [1, 2, 5, 10, 15, 20, 25, 50]
			: [10, 20, 25, 30, 40, 50, 60, 70, 75, 80, 90];
	return RAINFALL_OVERLAY.style.bands[time.unit].edges;
}

/** Range and counts require the same set of forecasts throughout the map. */
export function summarize(values: (number | null)[], measure: Measure, threshold: number) {
	if (values.length < 2) return null;
	let low = Infinity,
		high = -Infinity,
		hits = 0;
	for (const value of values) {
		if (value == null) return null;
		low = Math.min(low, value);
		high = Math.max(high, value);
		if (passes(value, threshold)) hits++;
	}
	return measure === 'Range' ? high - low : hits;
}

export function pointSummary(
	planes: Plane[],
	values: (number | null)[],
	measure: Measure,
	threshold: number
) {
	const forecasts = [];
	for (const [i, plane] of planes.entries()) {
		if (plane.reference) continue;
		const value = values[i];
		// The highest rainfall code gives a lower bound, so the exact spread is unknown.
		if (measure === 'Range' && value === plane.rainfall?.frames.descriptor.encoding.max)
			return null;
		forecasts.push(value);
	}
	return summarize(forecasts, measure, threshold);
}

export function summaryReading(
	value: number | null,
	measure: Measure,
	rain: boolean,
	count: number
) {
	if (value === null) return '—';
	if (measure !== 'Range') return value + ' of ' + count;
	return rain ? formatRainfall(value) : Math.round(value * 100) + ' pp';
}

type Onset = NonNullable<Plane['onset']>;
function alignedValue(source: Onset, key: string) {
	const i = source.geometry.indices.get(key);
	return i == null ? null : source.values[i];
}

export function relativeToClimate(source: Plane, climate: Plane): Plane {
	const main = source.onset,
		normal = climate.onset;
	if (!main || !normal || source.reference) return source;
	const values = main.values.map((p, i) => {
		const ref = alignedValue(normal, main.geometry.keys[i]);
		return p != null && ref != null ? p - ref : null;
	});
	const colours = values.map((v, i) =>
		main.rows[i].passed ? ONSET_PASSED_COLOR : v == null ? null : deltaColor(v, 0.4)
	);
	return { ...source, onset: { ...main, values, colours } };
}

function onsetSummary(sources: Onset[], measure: Measure, threshold: number, bands: ColourBands) {
	const base = sources[0];
	const values = base.geometry.keys.map((key) =>
		summarize(
			sources.map((s) => alignedValue(s, key)),
			measure,
			threshold
		)
	);
	const colours = values.map((v, i) =>
		v == null
			? base.rows[i].passed
				? ONSET_PASSED_COLOR
				: null
			: bandColour(bands, measure === 'Range' ? 100 * v : v)
	);
	return { ...base, values, colours };
}

type Rain = NonNullable<Plane['rainfall']>;
const decoded = new WeakMap<FieldFrames, Float64Array>();
function decodeTable(frames: FieldFrames) {
	let values = decoded.get(frames);
	if (!values) {
		const { encoding } = frames.descriptor;
		values = Float64Array.from(
			{ length: codeTop(encoding) + 1 },
			(_, i) => decodeCode(i, encoding) ?? NaN
		);
		decoded.set(frames, values);
	}
	return values;
}

/** Keep diagnostic resolution independent of which model is selected. */
function finestGrid(sources: Rain[]) {
	return sources
		.map((s) => s.frames.grid)
		.sort(
			(a, b) =>
				a.dlon * a.dlat - b.dlon * b.dlat ||
				a.dlon - b.dlon ||
				a.lon0 - b.lon0 ||
				a.lat0 - b.lat0 ||
				b.nx - a.nx ||
				b.ny - a.ny
		)[0];
}

export function resampled(planes: Plane[], grid: RegularGrid) {
	return planes.some((p) => {
		const source = p.rainfall?.frames.grid;
		return (
			source &&
			(source.dlon !== grid.dlon ||
				source.dlat !== grid.dlat ||
				source.lon0 !== grid.lon0 ||
				source.lat0 !== grid.lat0)
		);
	});
}

/** A coarse cell edge can cross a finer cell. Label that cell at its sampling point. */
export function cellSummary(
	planes: Plane[],
	grid: RegularGrid,
	place: Place,
	measure: Measure,
	threshold: number
) {
	const i = columnOf(grid, place.lon),
		j = rowOf(grid, place.lat);
	if (i < 0 || j < 0 || i >= grid.nx || j >= grid.ny) return null;
	const lon = grid.lon0 + grid.dlon * i,
		lat = grid.lat0 + grid.dlat * j;
	const values = planes.map(({ rainfall: r }) => (r ? valueAt(r.frames, lon, lat, r.frame) : null));
	return pointSummary(planes, values, measure, threshold);
}

/** Sample every source at the finest grid's cell centres, including across ±180°.
 * Resolve each axis once, instead of projecting and decoding every model per pixel. */
function alignedRain({ frames, frame }: Rain, grid: RegularGrid, measure: Measure) {
	const src = frames.grid,
		table = decodeTable(frames);
	const x = Int32Array.from({ length: grid.nx }, (_, i) =>
		columnOf(src, grid.lon0 + grid.dlon * i)
	);
	const y = Int32Array.from({ length: grid.ny }, (_, i) => rowOf(src, grid.lat0 + grid.dlat * i));
	const start = frame * src.nx * src.ny;
	const cap = measure === 'Range' ? codeTop(frames.descriptor.encoding) : -1;
	return (i: number, j: number) => {
		const col = x[i],
			row = y[j];
		if (col < 0 || col >= src.nx || row < 0 || row >= src.ny) return NaN;
		const code = frames.codes[start + row * src.nx + col];
		return code === cap ? NaN : table[code];
	};
}

// Reuse the renderer and change just its frame during playback.
const overlays = new WeakMap<ColourBands, MapOverlay>();
function classOverlay(bands: ColourBands): MapOverlay {
	const existing = overlays.get(bands);
	if (existing) return existing;
	// Class IDs are integers. Draw each boundary halfway between two classes.
	const classes = colourBands(
		bands.edges.map((_, i) => (i === 0 ? 0 : i - 0.5)),
		bands.colours
	);
	const overlay: MapOverlay = {
		...RAINFALL_OVERLAY,
		style: { kind: 'fill', bands: { day: classes, week: classes }, opacity: 1 }
	};
	overlays.set(bands, overlay);
	return overlay;
}

export function rainSummary(
	sources: Rain[],
	measure: Measure,
	threshold: number,
	bands: ColourBands
): Rain {
	const grid = finestGrid(sources);
	const { descriptor } = sources[0].frames;
	const samplers = sources.map((s) => alignedRain(s, grid, measure));
	const codes = new Uint8Array(grid.nx * grid.ny);
	for (let j = 0; j < grid.ny; j++) {
		for (let i = 0; i < grid.nx; i++) {
			let low = Infinity,
				high = -Infinity,
				hits = 0;
			for (const at of samplers) {
				const v = at(i, j);
				if (Number.isNaN(v)) {
					low = NaN;
					break;
				}
				low = Math.min(low, v);
				high = Math.max(high, v);
				if (passes(v, threshold)) hits++;
			}
			if (Number.isNaN(low)) continue;
			let band = hits;
			if (measure === 'Range') {
				band = 0;
				while (band + 1 < bands.edges.length && high - low >= bands.edges[band + 1]) band++;
			}
			codes[j * grid.nx + i] = 1 + band;
		}
	}
	const overlay = classOverlay(bands);
	const frames: FieldFrames = {
		grid,
		steps: 1,
		codes,
		descriptor: {
			...descriptor,
			kind: 'category',
			step: { unit: descriptor.step.unit, values: [1] },
			encoding: { dtype: 'uint8', min: 0, max: 254, transform: 'linear' }
		}
	};
	return {
		overlay,
		frames,
		frame: 0,
		area: null,
		next: null,
		display: { smooth: false, opacity: 1 }
	};
}

export function summaryPlane(
	planes: Plane[],
	measure: Measure,
	threshold: number,
	bands: ColourBands,
	solo: number | null
): Plane {
	const base = { label: measure, selected: false };
	const sources = planes.filter((p) => !p.reference);
	if (measure === 'Contours') {
		return { ...base, lines: outlines(planes, threshold, solo) };
	}
	const gap = sources.find((s) => s.notice);
	if (gap) return { ...base, notice: gap.notice };
	const rain = sources.flatMap((s) => (s.rainfall ? [s.rainfall] : []));
	if (rain.length === sources.length)
		return { ...base, rainfall: rainSummary(rain, measure, threshold, bands) };
	const onset = sources.flatMap((s) => (s.onset ? [s.onset] : []));
	if (onset.length === sources.length)
		return { ...base, onset: onsetSummary(onset, measure, threshold, bands) };
	return { ...base, notice: 'Unavailable' };
}
