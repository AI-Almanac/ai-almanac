/**
 * Where a smoothed field may draw: an outline (a country's border) rasterized onto
 * the field's lon/lat extent. A grid's cells rarely follow a coastline, so the
 * field layer clips to this instead of to its cells' edges.
 */
import { wrapsLongitude, type RegularGrid } from './fieldStore';

export type LonLatBounds = { west: number; south: number; east: number; north: number };

/** Antialiased coverage, 0 outside the outline and 255 inside; row 0 is the north edge. */
export type AreaMask = {
	bounds: LonLatBounds;
	width: number;
	height: number;
	coverage: Uint8Array;
};

/** Rings of [lon, lat] positions; holes are rings too, filled even-odd. */
export type OutlineRings = [number, number][][];

// Mercator ends here; a field drawn past it would be clipped anyway.
const MAX_LATITUDE = 85;
const MAX_MASK_SIDE = 1024;

export class AreaOutlineError extends Error {}

/**
 * The extent a field draws over: one cell past its outermost cell centres, so a
 * clipped field can reach an outline that runs beyond the cells' own edges. A
 * grid that wraps the globe spans exactly one world, joined at the antimeridian.
 */
export function fieldExtent(grid: RegularGrid): LonLatBounds {
	const { lon0, lat0, dlon, dlat, nx, ny } = grid;
	const wraps = wrapsLongitude(grid);
	return {
		west: wraps ? -180 : lon0 - dlon,
		east: wraps ? 180 : lon0 + dlon * nx,
		south: Math.max(lat0 - dlat, -MAX_LATITUDE),
		north: Math.min(lat0 + dlat * ny, MAX_LATITUDE)
	};
}

function isPosition(value: unknown): value is [number, number] {
	return (
		Array.isArray(value) &&
		value.length >= 2 &&
		typeof value[0] === 'number' &&
		typeof value[1] === 'number'
	);
}

function ringsOf(geometry: unknown): OutlineRings {
	const { type, coordinates } = (geometry ?? {}) as { type?: string; coordinates?: unknown };
	const polygons =
		type === 'Polygon' ? [coordinates] : type === 'MultiPolygon' ? (coordinates as unknown[]) : [];
	return polygons.flatMap((polygon) =>
		Array.isArray(polygon)
			? polygon.filter(
					(ring): ring is [number, number][] => Array.isArray(ring) && ring.every(isPosition)
				)
			: []
	);
}

/** The polygon rings of a GeoJSON FeatureCollection, or AreaOutlineError when it has none. */
export function outlineRings(geojson: unknown): OutlineRings {
	const features = (geojson as { type?: string; features?: unknown })?.features;
	if (!Array.isArray(features)) throw new AreaOutlineError('The area outline is not GeoJSON');
	const rings = features.flatMap((feature) =>
		ringsOf((feature as { geometry?: unknown }).geometry)
	);
	if (rings.length === 0) throw new AreaOutlineError('The area outline has no polygons');
	return rings;
}

/** Mask dimensions that keep a cell of the mask square in degrees. */
export function maskSize(bounds: LonLatBounds, maxSide = MAX_MASK_SIDE) {
	const lonSpan = bounds.east - bounds.west;
	const latSpan = bounds.north - bounds.south;
	const scale = maxSide / Math.max(lonSpan, latSpan);
	return {
		width: Math.max(1, Math.round(lonSpan * scale)),
		height: Math.max(1, Math.round(latSpan * scale))
	};
}

function canvas2d(width: number, height: number) {
	const canvas =
		typeof OffscreenCanvas === 'undefined'
			? Object.assign(document.createElement('canvas'), { width, height })
			: new OffscreenCanvas(width, height);
	const context = canvas.getContext('2d') as
		CanvasRenderingContext2D | OffscreenCanvasRenderingContext2D | null;
	if (!context) throw new AreaOutlineError('This browser cannot draw the area outline');
	return context;
}

/** The outline's coverage over the bounds, drawn with the browser's 2D canvas. */
export function rasterizeArea(rings: OutlineRings, bounds: LonLatBounds): AreaMask {
	const { width, height } = maskSize(bounds);
	const x = (lon: number) => ((lon - bounds.west) / (bounds.east - bounds.west)) * width;
	const y = (lat: number) => ((bounds.north - lat) / (bounds.north - bounds.south)) * height;
	const path = new Path2D();
	for (const ring of rings) {
		ring.forEach(([lon, lat], i) =>
			i === 0 ? path.moveTo(x(lon), y(lat)) : path.lineTo(x(lon), y(lat))
		);
		path.closePath();
	}
	const context = canvas2d(width, height);
	context.fillStyle = '#fff';
	context.fill(path, 'evenodd');
	const pixels = context.getImageData(0, 0, width, height).data;
	const coverage = new Uint8Array(width * height);
	for (let i = 0; i < coverage.length; i++) coverage[i] = pixels[i * 4 + 3];
	return { bounds, width, height, coverage };
}

/** Whether a point lies inside the outline (at least half covered); false off the mask. */
export function insideArea(mask: AreaMask, lon: number, lat: number): boolean {
	const { west, south, east, north } = mask.bounds;
	const x = Math.floor(((lon - west) / (east - west)) * mask.width);
	const y = Math.floor(((north - lat) / (north - south)) * mask.height);
	if (x < 0 || y < 0 || x >= mask.width || y >= mask.height) return false;
	return mask.coverage[y * mask.width + x] >= 128;
}
