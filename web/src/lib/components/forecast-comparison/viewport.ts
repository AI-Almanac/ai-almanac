import type { RegularGrid } from '#lib/map-fields/fieldStore.js';
import { wrapsLongitude } from '#lib/map-fields/fieldStore.js';
import type { Bounds } from '#lib/geo/bbox.js';

export type Place = { lon: number; lat: number };
export type Point = { x: number; y: number };
export type Viewport = Place & { width: number; height: number };

export function wrap(lon: number) {
	return lon - 360 * Math.floor((lon + 180) / 360);
}

// Natural Earth shares vertices at ±180°. Keep each ring on one world copy.
export function unwrapRing(line: GeoJSON.Position[]) {
	let previous = line[0]?.[0];
	return line.map(([lon, lat]) => {
		if (Math.abs(lon - previous) > 180) lon = previous + wrap(lon - previous);
		previous = lon;
		return [lon, lat];
	});
}

export function gridView(grid: RegularGrid): Viewport {
	const { lon0, lat0, nx, ny, dlon, dlat } = grid;
	return {
		lon: wrapsLongitude(grid) ? 0 : wrap(lon0 + ((nx - 1) * dlon) / 2),
		lat: lat0 + ((ny - 1) * dlat) / 2,
		width: Math.min(360, nx * dlon),
		height: Math.min(180, ny * dlat)
	};
}

export function areaView(box: Bounds, dx: number, dy: number): Viewport {
	return {
		lon: wrap((box.lon_min + box.lon_max) / 2),
		lat: (box.lat_min + box.lat_max) / 2,
		width: Math.min(360, (box.lon_max - box.lon_min + dx) * 1.12),
		height: Math.min(180, (box.lat_max - box.lat_min + dy) * 1.12)
	};
}

/** Use the largest equal maps that fit the stage, including every caption. Sizes are in rem. */
export function gridLayout(width: number, height: number, count: number, aspect: number) {
	const compact = height < 18 || width < 24;
	const gap = compact ? 0.4 : 0.7;
	const caption = compact ? 1.7 : 2;
	function fit(columns: number) {
		const rows = Math.max(1, Math.ceil(count / columns));
		const room = Math.max(0, (width - (columns - 1) * gap) / columns);
		const row = Math.max(0, (height - (rows - 1) * gap) / rows - caption);
		// Regional maps may show more of their surroundings in a wide tile.
		return {
			columns,
			gap,
			caption,
			width: Math.min(room, Math.max(8, row * Math.max(1.72, aspect))),
			height: Math.min(row, room / aspect)
		};
	}
	// Keep the summary in the bottom right unless only one row fits in landscape.
	if (count === 4) return fit(height < 11.5 && width >= 34 ? 4 : 2);
	let best = fit(1);
	for (let columns = 2; columns <= count; columns++) {
		const candidate = fit(columns);
		if (candidate.width * candidate.height > best.width * best.height) best = candidate;
	}
	return best;
}

/** A single column with readings to the right, even on short screens. */
export function stackLayout(width: number, height: number, count: number, aspect: number) {
	const gap = height < 18 ? 0.35 : 0.5;
	const row = Math.max(0, (height - gap * (count - 1)) / Math.max(1, count));
	const caption = Math.min(row < 3.4 ? 14 : 10.5, width * 0.32);
	const room = width - caption;
	return {
		columns: 1,
		gap,
		caption,
		width: Math.min(room, Math.max(9, row * Math.max(5, aspect * 3.2))),
		height: Math.min(row, room / 1.65)
	};
}

// A narrow field of view keeps the far edge readable even at a steep pitch.
export const FIELD_OF_VIEW = 6;
export const MAX_STACK_PITCH = 75;

// Tilt wide maps further so geography fills each row without flattening the labels.
export function initialStackPitch(width: number, height: number) {
	if (!width || !height) return 58;
	const angle = Math.acos(Math.min(1, (1.8 * height) / width));
	return Math.min(MAX_STACK_PITCH, Math.max(58, Math.round((angle * 180) / Math.PI)));
}

export function stackPerspective(pitch: number) {
	const radians = (pitch * Math.PI) / 180;
	const depth = Math.tan(radians) * Math.tan((FIELD_OF_VIEW * Math.PI) / 360);
	return { pitch, inset: depth / (1 + depth), compression: Math.cos(radians) };
}

export function markerPosition(point: Point, width: number, height: number, inset = 0) {
	if (!width || !height) return null;
	const x = point.x / width;
	const y = point.y / height;
	const edge = inset * (1 - y);
	if (y < 0 || y > 1 || x < edge || x > 1 - edge) return null;
	return { x, y };
}
