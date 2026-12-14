/** Latitude/longitude boxes: drawing them, outlining them and comparing them. */
import type { FeatureCollection, Position } from 'geojson';

export type Bounds = { lat_min: number; lat_max: number; lon_min: number; lon_max: number };

export type BoxFields = { latMin: string; latMax: string; lonMin: string; lonMax: string };

export type BoxFieldResult = { box: Bounds; error: null } | { box: null; error: string };

export type LngLat = { lng: number; lat: number };

const EDGES = ['lat_min', 'lat_max', 'lon_min', 'lon_max'] as const;

const EMPTY: FeatureCollection = { type: 'FeatureCollection', features: [] };

/** Bounds read from untrusted JSON, or null unless every edge is a number. */
export function parseBounds(raw: unknown): Bounds | null {
	if (typeof raw !== 'object' || raw === null) return null;
	const box = raw as Record<string, unknown>;
	if (!EDGES.every((edge) => typeof box[edge] === 'number')) return null;
	const [lat_min, lat_max, lon_min, lon_max] = EDGES.map((edge) => box[edge] as number);
	return { lat_min, lat_max, lon_min, lon_max };
}

function roundToHundredth(n: number): number {
	return Math.round(n * 100) / 100;
}

/** The box with two opposite corners at `a` and `b`, to the hundredth of a degree. */
export function boxBetween(a: LngLat, b: LngLat): Bounds {
	return {
		lat_min: roundToHundredth(Math.min(a.lat, b.lat)),
		lat_max: roundToHundredth(Math.max(a.lat, b.lat)),
		lon_min: roundToHundredth(Math.min(a.lng, b.lng)),
		lon_max: roundToHundredth(Math.max(a.lng, b.lng))
	};
}

/** A box with no area: both corners on one line. */
export function isDegenerate(box: Bounds): boolean {
	return box.lat_min === box.lat_max || box.lon_min === box.lon_max;
}

/** The box as a single polygon, or an empty collection for no box. */
export function boxOutline(box: Bounds | null): FeatureCollection {
	if (!box) return EMPTY;
	const { lat_min, lat_max, lon_min, lon_max } = box;
	const ring = [
		[lon_min, lat_min],
		[lon_max, lat_min],
		[lon_max, lat_max],
		[lon_min, lat_max],
		[lon_min, lat_min]
	];
	return {
		type: 'FeatureCollection',
		features: [
			{ type: 'Feature', properties: {}, geometry: { type: 'Polygon', coordinates: [ring] } }
		]
	};
}

function polygonPositions(shape: FeatureCollection): Position[] {
	return shape.features.flatMap(({ geometry }) => {
		if (geometry.type === 'Polygon') return geometry.coordinates.flat();
		if (geometry.type === 'MultiPolygon') return geometry.coordinates.flat(2);
		return [];
	});
}

/** The smallest box around a shape's polygons, or null when it has none. */
export function shapeBounds(shape: FeatureCollection): Bounds | null {
	return positionsBounds(polygonPositions(shape));
}

/** The smallest box around the positions, or null when there are none. */
export function positionsBounds(positions: Position[]): Bounds | null {
	const [first, ...rest] = positions;
	if (!first) return null;
	// Reduced rather than spread: a district boundary has more points than a call takes arguments.
	return rest.reduce<Bounds>(
		(box, [lon, lat]) => ({
			lat_min: Math.min(box.lat_min, lat),
			lat_max: Math.max(box.lat_max, lat),
			lon_min: Math.min(box.lon_min, lon),
			lon_max: Math.max(box.lon_max, lon)
		}),
		{ lat_min: first[1], lat_max: first[1], lon_min: first[0], lon_max: first[0] }
	);
}

/** A grid this wide goes all the way round; the gap at its seam is one grid step. */
const WHOLE_GLOBE_DEG = 350;

function spansWholeGlobe(box: Bounds): boolean {
	return box.lon_max - box.lon_min >= WHOLE_GLOBE_DEG;
}

/** Whether two longitude spans meet on the circle, so 0..360 and -180..180 compare. */
function longitudesMeet(a: Bounds, b: Bounds): boolean {
	if (spansWholeGlobe(a) || spansWholeGlobe(b)) return true;
	return [-360, 0, 360].some(
		(turn) => Math.max(a.lon_min, b.lon_min + turn) <= Math.min(a.lon_max, b.lon_max + turn)
	);
}

/** Whether two boxes share any point, edges included, in either longitude convention. */
export function overlaps(a: Bounds, b: Bounds): boolean {
	return Math.max(a.lat_min, b.lat_min) <= Math.min(a.lat_max, b.lat_max) && longitudesMeet(a, b);
}

function formatEdge(value: number): string {
	if (!Number.isFinite(value)) return '';
	return String(value === 0 ? 0 : value);
}

/** Format a bounding box for the four numeric coordinate fields without rounding. */
export function boxToFields(box: Bounds | null): BoxFields {
	if (!box) return { latMin: '', latMax: '', lonMin: '', lonMax: '' };
	return {
		latMin: formatEdge(box.lat_min),
		latMax: formatEdge(box.lat_max),
		lonMin: formatEdge(box.lon_min),
		lonMax: formatEdge(box.lon_max)
	};
}

function parseFinite(raw: string): number | null {
	const trimmed = raw.trim();
	if (!trimmed) return null;
	const value = Number(trimmed);
	return Number.isFinite(value) ? value : null;
}

/**
 * Parse and validate four coordinate inputs against backend FocusBox rules:
 * finite numbers, -90 <= lat_min < lat_max <= 90, -180 <= lon_min < lon_max <= 360, non-degenerate.
 */
export function parseBoxFields(fields: BoxFields): BoxFieldResult {
	const lat_min = parseFinite(fields.latMin);
	const lat_max = parseFinite(fields.latMax);
	const lon_min = parseFinite(fields.lonMin);
	const lon_max = parseFinite(fields.lonMax);

	if (lat_min === null || lat_max === null || lon_min === null || lon_max === null) {
		return { box: null, error: 'Enter all four coordinates as numbers.' };
	}
	if (lat_min < -90 || lat_min > 90 || lat_max < -90 || lat_max > 90) {
		return { box: null, error: 'Latitude must be between -90° and 90°.' };
	}
	if (lon_min < -180 || lon_min > 360 || lon_max < -180 || lon_max > 360) {
		return { box: null, error: 'Longitude must be between -180° and 360°.' };
	}
	if (lat_min >= lat_max) {
		return { box: null, error: 'South latitude must be less than north latitude.' };
	}
	if (lon_min >= lon_max) {
		return { box: null, error: 'West longitude must be less than east longitude.' };
	}

	const box: Bounds = { lat_min, lat_max, lon_min, lon_max };
	if (isDegenerate(box)) {
		return { box: null, error: 'Box must cover a non-zero area.' };
	}
	return { box, error: null };
}
