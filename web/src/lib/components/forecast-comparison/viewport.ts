import type { RegularGrid } from '#lib/map-fields/fieldStore.js';
import { wrapsLongitude } from '#lib/map-fields/fieldStore.js';
import type { Bounds } from '#lib/geo/bbox.js';

export type Place = { lon: number; lat: number };
export type Point = { x: number; y: number };
export type Viewport = Place & { width: number; height: number };

export function wrap(lon: number) {
	return lon - 360 * Math.floor((lon + 180) / 360);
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

export function zoomTo(home: Viewport, focus: Place, zoom: number): Viewport {
	const width = home.width / zoom;
	const height = home.height / zoom;
	const limit = (offset: number, room: number) => Math.min(room, Math.max(-room, offset));
	return {
		lon:
			home.width === 360
				? wrap(focus.lon)
				: wrap(home.lon + limit(wrap(focus.lon - home.lon), (home.width - width) / 2)),
		lat: home.lat + limit(focus.lat - home.lat, (home.height - height) / 2),
		width,
		height
	};
}

// Match the plane's CSS perspective. The near edge stays full width and
// the far edge contracts by 1 / (1 + depth). All screen coordinates are fractions.
export function project(view: Viewport, place: Place, depth: number): Point | null {
	const x = wrap(place.lon - view.lon) / view.width;
	const y = 0.5 - (place.lat - view.lat) / view.height;
	if (Math.abs(x) > 0.5 || y < 0 || y > 1) return null;
	const w = 1 + depth * (1 - y);
	return { x: 0.5 + x / w, y: y / w };
}

export function locate(view: Viewport, point: Point, depth: number): Place | null {
	const y = (point.y * (1 + depth)) / (1 + point.y * depth);
	const x = (point.x - 0.5) * (1 + depth * (1 - y));
	if (Math.abs(x) > 0.5 || y < 0 || y > 1) return null;
	return { lon: wrap(view.lon + x * view.width), lat: view.lat + (0.5 - y) * view.height };
}
