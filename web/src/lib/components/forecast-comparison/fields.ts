import type { BlendForecastData } from '#lib/api/index.js';
import { positionsBounds, shapeBounds } from '#lib/geo/bbox.js';
import type { OverlayDrawing } from '../map-layers/overlayOnMap';
import { valueAt, type FieldFrames } from '#lib/map-fields/fieldStore.js';
import {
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

export type Plane = {
	label: string;
	selected: boolean;
	notice?: string;
	rainfall?: OverlayDrawing;
	onset?: { cells: ForecastFeatureCollection; colours: (string | null)[] };
	read?: (place: Place, idx?: number) => string | null;
};

export function rainfallPlane(
	label: string,
	selected: boolean,
	frames: FieldFrames | null | undefined,
	frame: number,
	overlay: OverlayDrawing['overlay'],
	display: OverlayDrawing['display']
): Plane {
	if (!frames || frame < 0)
		return { label, selected, notice: frames === undefined ? 'Loading…' : 'Unavailable' };
	return {
		label,
		selected,
		rainfall: { overlay, frames, frame, display, area: null, next: null },
		read({ lon, lat }) {
			const value = valueAt(frames, lon, lat, frame);
			return value == null ? null : overlay.reading(value, frames.descriptor.encoding.max);
		}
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
	return {
		home: areaView(box, step.dx, step.dy),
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
	reversed: boolean
): Plane {
	const colours = issue.map(({ passed, probs }) =>
		passed
			? ONSET_PASSED_COLOR
			: probs?.[bin] == null
				? null
				: rampColor(probs[bin] / max, reversed)
	);
	return {
		label,
		selected,
		onset: { cells: geometry.cells, colours },
		read(_place, idx) {
			if (idx == null) return null;
			const { passed, probs } = issue[idx];
			if (passed) return 'Passed';
			return probs?.[bin] == null ? null : fmtProb(probs[bin]);
		}
	};
}
