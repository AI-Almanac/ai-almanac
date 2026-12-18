import type { BlendForecastData } from '#lib/api/index.js';
import type { ForecastOverlay } from '../map-layers/forecastOverlay.svelte';
import { positionsBounds, shapeBounds } from '#lib/geo/bbox.js';
import type { OverlayDrawing } from '../map-layers/overlayOnMap';
import { valueAt, type FieldFrames } from '#lib/map-fields/fieldStore.js';
import {
	ONSET_HORIZON_DAYS,
	DAILY_BINS,
	WEEKLY_BINS,
	fmtDate,
	dayToIso,
	isoToDay,
	fmtProb,
	onsetHasPassed,
	ONSET_PASSED_COLOR,
	rampColor,
	type OnsetBins
} from '#lib/onset.js';
import {
	buildAdm3ForecastGeoJson,
	buildGridForecastGeoJson,
	type ForecastFeatureCollection
} from '../blend-map/adm3';
import { areaView, type Place } from './viewport';

/** File order may differ from the calendar order used by playback and issue-to-issue changes. */
export function chronologicalIssues(data: BlendForecastData): BlendForecastData {
	const dates = data.issue_dates;
	if (dates.every((date, i) => !i || dates[i - 1] <= date)) return data;
	const order = dates.map((_, i) => i).sort((a, b) => dates[a].localeCompare(dates[b]));
	const sorted = <T>(rows: T[]) => order.map((i) => rows[i]);
	return {
		...data,
		issue_dates: sorted(dates),
		points: data.points.map((point) => ({
			...point,
			probs: sorted(point.probs),
			climatology: point.climatology && sorted(point.climatology)
		}))
	};
}

export type OnsetRow = { passed: boolean; probs: number[] | null };
export type Plane = {
	label: string;
	selected: boolean;
	notice?: string;
	reference?: boolean;
	rainfall?: OverlayDrawing;
	series?: FieldFrames;
	onset?: {
		cells: ForecastFeatureCollection;
		geometry: ReturnType<typeof onsetGeometry>;
		colours: (string | null)[];
		rows: OnsetRow[];
		values: (number | null)[];
	};
	lines?: GeoJSON.FeatureCollection<GeoJSON.MultiLineString>;
};

export type Timeline = {
	kind: 'rainfall' | 'blends' | 'windows';
	unit: 'day' | 'week';
	steps: number[];
	labels: string[];
	index: number;
	cumulative: boolean;
};

export function chance(row: OnsetRow, bin: number, cumulative: boolean): number | null {
	if (row.passed || row.probs?.[bin] == null) return null;
	if (!cumulative) return row.probs[bin];
	let sum = 0;
	for (let i = 0; i <= bin; i++) {
		if (row.probs[i] == null) return null;
		sum += row.probs[i];
	}
	return Math.min(1, sum);
}

export type DailyRain = {
	issue: string;
	models: ReturnType<ForecastOverlay['dailyModels']>;
};

export function rainAtPoint(source: FieldFrames | null | undefined, place: Place, steps: number[]) {
	if (!source) return steps.map(() => null);
	return steps.map((day) =>
		valueAt(source, place.lon, place.lat, source.descriptor.step.values.indexOf(day))
	);
}

/** Keep each model on its actual lead days, with gaps where a run stops early. */
export function dailyAxis({ issue, models }: DailyRain) {
	const last = Math.max(
		0,
		...models.map(({ frames }) => frames?.descriptor.step.values.at(-1) ?? 0)
	);
	const steps = Array.from({ length: Math.min(last, ONSET_HORIZON_DAYS) }, (_, i) => i + 1);
	const start = isoToDay(issue);
	return { steps, labels: steps.map((day) => fmtDate(dayToIso(start + day))) };
}

export function rainWindow(time: Timeline, days: number) {
	const { binDays, laterIndex } = time.unit === 'week' ? WEEKLY_BINS : DAILY_BINS;
	const first = time.index * binDays;
	const end = time.index === laterIndex ? days : Math.min(days, first + binDays);
	return {
		start: time.cumulative ? 0 : first,
		end,
		focus: first >= end ? -1 : time.cumulative ? end - 1 : first,
		period: (i: number) => Math.min(laterIndex, Math.floor(i / binDays))
	};
}

export function pointSeries(plane: Plane, place: Place, idx: number | undefined, time: Timeline) {
	if (plane.series) return rainAtPoint(plane.series, place, time.steps);
	const row = idx === undefined ? undefined : plane.onset?.rows[idx];
	return time.steps.map((step) => (row ? chance(row, step - 1, time.cumulative) : null));
}

export type CellHit = Place & { key: string };

/** A pin can leave the viewport while tiles change models or become forecast windows.
 * Only a location's stable key can be reused across differently ordered grids. */
export function pointIndices(
	planes: Plane[],
	place: Place | null | undefined,
	hits: (CellHit | undefined)[],
	offscreen: boolean
) {
	const here = (hit?: CellHit) => hit && hit.lon === place?.lon && hit.lat === place.lat;
	const shared = offscreen ? hits.find(here) : undefined;
	return planes.map((plane, i) => {
		const indices = plane.onset?.geometry.indices;
		const hit = hits[i];
		const index = hit && here(hit) ? indices?.get(hit.key) : undefined;
		return index ?? (shared && indices?.get(shared.key));
	});
}

export function pointValue(plane: Plane, place: Place, idx?: number) {
	const rain = plane.rainfall;
	if (rain) return valueAt(rain.frames, place.lon, place.lat, rain.frame);
	return idx === undefined ? null : (plane.onset?.values[idx] ?? null);
}

export function reading(plane: Plane, value: number | null, idx?: number) {
	if (plane.notice) return plane.notice;
	if (idx != null && plane.onset?.rows[idx]?.passed) return 'Passed';
	if (value === null) return '—';
	const rain = plane.rainfall;
	return rain ? rain.overlay.reading(value, rain.frames.descriptor.encoding.max) : fmtProb(value);
}

export function rainfallPlane(
	label: string,
	selected: boolean,
	frames: FieldFrames | null | undefined,
	frame: number,
	overlay: OverlayDrawing['overlay'],
	display: OverlayDrawing['display']
): Plane {
	if (!frames || frame < 0)
		return {
			label,
			selected,
			series: frames ?? undefined,
			notice: frames === undefined ? 'Loading…' : 'Unavailable'
		};
	return {
		label,
		selected,
		series: frames,
		rainfall: { overlay, frames, frame, display, area: null, next: null }
	};
}

export function windowIndices(bins: OnsetBins, selected: number) {
	const count = Math.min(5, bins.count);
	const first = Math.max(0, Math.min(selected - 2, bins.count - count));
	return Array.from({ length: count }, (_, i) => first + i);
}

export function onsetGeometry(
	data: BlendForecastData,
	step: { dx: number; dy: number },
	boundaries: GeoJSON.FeatureCollection | null
) {
	const initial = () => ({ color: '#000000', opacity: 0 });
	const districts = boundaries && buildAdm3ForecastGeoJson(data, boundaries, initial);
	const box =
		(districts && shapeBounds(districts)) ??
		positionsBounds(data.points.map((p) => [p.lon, p.lat]))!;
	const keys = data.points.map((pt) => pt.id ?? [pt.lat, pt.lon].join('_'));
	const indices = new Map(keys.map((key, i) => [key, i]));
	const home = areaView(box, step.dx, step.dy);
	const focus = data.points.reduce((best, p) =>
		Math.hypot(p.lon - home.lon, p.lat - home.lat) <
		Math.hypot(best.lon - home.lon, best.lat - home.lat)
			? p
			: best
	);
	return {
		keys,
		indices,
		focus: { lon: focus.lon, lat: focus.lat },
		home,
		cells: districts ?? buildGridForecastGeoJson(data, step, initial)
	};
}

/** Older day-level outputs can borrow weekly climatology only for the same place and issue. */
export function baselineAt(data: BlendForecastData, date: string, weekly?: BlendForecastData) {
	const index = data.issue_dates.indexOf(date);
	const week = weekly?.issue_dates.indexOf(date) ?? -1;
	const key = (p: BlendForecastData['points'][number]) => p.id ?? `${p.lat}_${p.lon}`;
	const fallback =
		week >= 0 && weekly !== data
			? new Map(weekly?.points.map((p) => [key(p), p.climatology?.[week]]))
			: null;
	return data.points.map((pt) => pt.climatology?.[index] ?? fallback?.get(key(pt)) ?? null);
}

export function onsetIssue(data: BlendForecastData, date: string, consensus: (number | null)[]) {
	const issue = data.issue_dates.indexOf(date);
	if (issue < 0) return null;
	return data.points.map((pt, i) => ({
		passed: onsetHasPassed(date, consensus[i] ?? null),
		probs: pt.probs[issue]?.some((p) => p > 0) ? pt.probs[issue] : null
	}));
}

export function onsetPlane(
	label: string,
	selected: boolean,
	geometry: ReturnType<typeof onsetGeometry>,
	issue: NonNullable<ReturnType<typeof onsetIssue>>,
	bin: number,
	max: number,
	reversed: boolean,
	cumulative = false,
	reference = false
): Plane {
	const values = issue.map((row) => chance(row, bin, cumulative));
	const colours = values.map((v, i) =>
		issue[i].passed ? ONSET_PASSED_COLOR : v == null ? null : rampColor(v / max, reversed)
	);
	return {
		label,
		selected,
		reference,
		onset: { cells: geometry.cells, geometry, rows: issue, values, colours }
	};
}
