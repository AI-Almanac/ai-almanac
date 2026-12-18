import { wrapsLongitude, decodeCode } from '#lib/map-fields/fieldStore.js';
import type { Plane } from './fields';
import { wrap } from './viewport';
const ink = ['#007e8c', '#c75b0d', '#806590', '#4267bb', '#ac3878', '#5a822c'];
const strokes = ['#55e7f2', '#ffad51', '#d6a0ff', '#99c2ff', '#ff86b7', '#99e774'];
export function sourceColor(i: number, dark = false) {
	return (dark ? strokes : ink)[i % ink.length];
}
export function passes(value: number, threshold: number) {
	return value + 1e-9 >= threshold;
}

type Lines = GeoJSON.Position[][];

/** Cancel shared edges so adjacent grid cells or districts form a single outline. */
function onsetEdges({ cells, values }: NonNullable<Plane['onset']>, threshold: number): Lines {
	const edges = new Map<string, GeoJSON.Position[]>();
	for (const { geometry, properties } of cells.features) {
		const value = values[properties.idx];
		if (value == null || !passes(value, threshold) || geometry.type === 'Point') continue;
		const polygons = geometry.type === 'Polygon' ? [geometry.coordinates] : geometry.coordinates;
		for (const polygon of polygons)
			for (const ring of polygon) {
				for (let j = 1; j < ring.length; j++) {
					const a = ring[j - 1],
						b = ring[j];
					const key = [a, b]
						.map(([x, y]) => x.toFixed(6) + ',' + y.toFixed(6))
						.sort()
						.join('/');
					if (!edges.delete(key)) edges.set(key, [a, b]);
				}
			}
	}
	return [...edges.values()];
}

/** Emit just the transitions between cells. Join straight runs before sending them to MapLibre. */
function transitions(
	lines: Lines,
	rows: number,
	columns: number,
	inside: (x: number, y: number) => boolean,
	point: (x: number, y: number) => GeoJSON.Position
) {
	for (let y = 0; y <= rows; y++) {
		let start = -1;
		for (let x = 0; x <= columns; x++) {
			const edge = x < columns && inside(x, y - 1) !== inside(x, y);
			if (edge && start < 0) start = x;
			if (start >= 0 && (!edge || x - start >= columns / 4)) {
				lines.push([point(start, y), point(x, y)]);
				start = edge ? x : -1;
			}
		}
	}
}

function rainEdges({ frames, frame }: NonNullable<Plane['rainfall']>, threshold: number): Lines {
	const { nx, ny, lon0, lat0, dlon, dlat } = frames.grid;
	const global = wrapsLongitude(frames.grid);
	const start = frame * nx * ny;
	const mask = new Uint8Array(nx * ny);
	const { encoding } = frames.descriptor;
	for (let k = 0; k < mask.length; k++) {
		const value = decodeCode(frames.codes[start + k], encoding);
		mask[k] = Number(value != null && passes(value, threshold));
	}
	const wet = (x: number, y: number) => {
		if (global && x === -1) x = nx - 1;
		if (x < 0 || x >= nx || y < 0 || y >= ny) return false;
		return mask[y * nx + x] === 1;
	};
	const pos = (x: number, y: number) => [
		wrap(lon0 + (x - 0.5) * dlon),
		Math.max(-85, Math.min(85, lat0 + (y - 0.5) * dlat))
	];
	const lines: Lines = [];
	transitions(lines, ny, nx, wet, pos);
	transitions(
		lines,
		global ? nx - 1 : nx,
		ny,
		(y, x) => wet(x, y),
		(y, x) => pos(x, y)
	);
	for (const [a, b] of lines) b[0] = a[0] + wrap(b[0] - a[0]);
	return lines;
}

export function outlines(
	planes: Plane[],
	threshold: number,
	solo: number | null
): GeoJSON.FeatureCollection<GeoJSON.MultiLineString> {
	const features = planes.flatMap((plane, i): GeoJSON.Feature<GeoJSON.MultiLineString>[] => {
		if (solo !== null && solo !== i) return [];
		const coordinates = plane.onset
			? onsetEdges(plane.onset, threshold)
			: plane.rainfall
				? rainEdges(plane.rainfall, threshold)
				: [];
		return coordinates.length
			? [
					{
						type: 'Feature',
						properties: { color: sourceColor(i, true) },
						geometry: { type: 'MultiLineString', coordinates }
					}
				]
			: [];
	});
	return { type: 'FeatureCollection', features };
}
