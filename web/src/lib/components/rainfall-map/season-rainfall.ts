/**
 * How a raw forecast's weekly rainfall is drawn: one cell per grid point, on a
 * scale shared by the four lead weeks so switching week compares like with like.
 */
import type { LeadWeek, ModelRainfall } from '$lib/api';
import { robustRange, type ColourRange } from '$lib/components/metric-map/colourRange';
import { gridCellBounds, interpolateStops } from '$lib/components/metric-map/gridData';
import { dayToIso, fmtDate, isoToDay } from '$lib/onset';

/** Dry to wet, light to dark blue. */
export const RAINFALL_STOPS = ['#f7fbff', '#c6dbef', '#6baed6', '#2171b5', '#08306b'];

export type RainfallCell = GeoJSON.Feature<
	GeoJSON.Polygon,
	{ color: string; rainfall: number; lat: number; lon: number }
>;

/** `Jun 2–Jun 8`: the calendar days a lead week covers for a forecast issued on `issueIso`. */
export function weekDates(issueIso: string, week: LeadWeek): string {
	const issue = isoToDay(issueIso);
	return `${fmtDate(dayToIso(issue + week.first_day))}–${fmtDate(dayToIso(issue + week.last_day))}`;
}

function weekValues(model: ModelRainfall): number[] {
	return model.weeks.flatMap((week) =>
		week.flatMap((row) => row.filter((value): value is number => value != null))
	);
}

/** From no rain up to where most weekly totals lie; null when the model has none. */
export function rainfallScale(model: ModelRainfall): ColourRange | null {
	const range = robustRange(weekValues(model));
	if (!range) return null;
	return { ...range, min: 0, clippedLow: false, max: Math.max(range.max, 1) };
}

/** Whether a lead week has any rainfall to draw (a short rollout leaves later weeks empty). */
export function hasWeek(model: ModelRainfall, weekIndex: number): boolean {
	return (model.weeks[weekIndex] ?? []).some((row) => row.some((value) => value != null));
}

export function rainfallCells(
	model: ModelRainfall,
	weekIndex: number,
	scale: ColourRange
): GeoJSON.FeatureCollection<GeoJSON.Polygon> {
	const { dlat, dlon } = gridCellBounds(model);
	const span = scale.max - scale.min || 1;
	const features: RainfallCell[] = [];
	(model.weeks[weekIndex] ?? []).forEach((row, i) =>
		row.forEach((rainfall, j) => {
			if (rainfall == null) return;
			const [lat, lon] = [model.lats[i], model.lons[j]];
			const ring = [
				[lon - dlon, lat - dlat],
				[lon + dlon, lat - dlat],
				[lon + dlon, lat + dlat],
				[lon - dlon, lat + dlat],
				[lon - dlon, lat - dlat]
			];
			features.push({
				type: 'Feature',
				properties: {
					color: interpolateStops(RAINFALL_STOPS, (rainfall - scale.min) / span),
					rainfall,
					lat,
					lon
				},
				geometry: { type: 'Polygon', coordinates: [ring] }
			});
		})
	);
	return { type: 'FeatureCollection', features };
}

export function formatRainfall(mm: number): string {
	return `${mm.toFixed(1)} mm`;
}
