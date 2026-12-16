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

/** Fit as much of each map as possible without stretching it. Sizes are in rem.
 * Allow vertical scrolling when fitting every row would make the maps too small. */
export function gridLayout(width: number, height: number, count: number, aspect: number) {
	const gap = 1;
	const caption = 2;
	const maxColumns = Math.max(1, Math.min(count, Math.floor((width + gap) / 16)));
	let best = { columns: 1, width: 0 };
	for (let columns = 1; columns <= maxColumns; columns++) {
		const rows = Math.max(1, Math.ceil(count / columns));
		const room = (width - (columns - 1) * gap) / columns;
		const rowHeight = (height - 1.25 - (rows - 1) * gap) / rows - caption;
		const size = Math.min(room, rowHeight * aspect);
		if (size > best.width) best = { columns, width: size };
	}
	if (best.width < Math.min(15, width)) {
		return { columns: maxColumns, width: (width - (maxColumns - 1) * gap) / maxColumns };
	}
	return best;
}

// At MapLibre's default vertical field of view the camera is 1.5 screen
// heights away. Match the clipped edges to parallel meridians at this pitch.
export function stackPerspective(depth: number) {
	const inset = depth / (2 * (1 + depth));
	const pitch = (Math.atan((3 * depth) / (2 + depth)) * 180) / Math.PI;
	return { inset, pitch };
}

export function markerPosition(point: Point, width: number, height: number, inset: number) {
	const x = point.x / width;
	const y = point.y / height;
	const edge = inset * (1 - y);
	if (y < 0 || y > 1 || x < edge || x > 1 - edge) return null;
	return { x, y };
}
