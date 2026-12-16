import type { BlendForecastData } from '#lib/api/index.js';
import { positionsBounds, shapeBounds } from '#lib/geo/bbox.js';
import { bandColour, type ColourBands } from '#lib/map-fields/colourBands.js';
import { codeTop, decodeCode, valueAt, type FieldFrames } from '#lib/map-fields/fieldStore.js';
import {
	fmtProb,
	onsetHasPassed,
	ONSET_PASSED_COLOR,
	rampColor,
	type OnsetBins
} from '#lib/onset.js';
import { buildAdm3ForecastGeoJson } from '../blend-map/adm3';
import { rainfallReading } from '../rainfall-map/season-rainfall';
import { areaView, type Place, type Viewport, wrap } from './viewport';

export type Plane = {
	label: string;
	selected: boolean;
	notice?: string;
	paint?: (context: CanvasRenderingContext2D) => void;
	read?: (place: Place) => string | null;
};

// Colour one native frame once. Panning and zooming only resample this image.
function rainfallImage(frames: FieldFrames, frame: number, bands: ColourBands) {
	const { nx, ny } = frames.grid;
	const image = document.createElement('canvas');
	image.width = nx;
	image.height = ny;
	const ctx = image.getContext('2d')!;
	const pixels = ctx.createImageData(nx, ny);
	const encoding = frames.descriptor.encoding;
	const palette = new Uint32Array(codeTop(encoding) + 1);
	const rgba = new Uint8ClampedArray(palette.buffer);
	for (let code = 1; code < palette.length; code++) {
		const value = decodeCode(code, encoding)!;
		const colour = parseInt(bandColour(bands, value).slice(1), 16);
		rgba.set(
			[colour >> 16, (colour >> 8) & 255, colour & 255, 220 * Math.min(1, value / bands.edges[0])],
			4 * code
		);
	}
	const out = new Uint32Array(pixels.data.buffer);
	const start = frame * nx * ny;
	for (let i = 0; i < out.length; i++) out[i] = palette[frames.codes[start + i]];
	ctx.putImageData(pixels, 0, 0);
	return image;
}

export function rainfallPlane(
	label: string,
	selected: boolean,
	frames: FieldFrames | null | undefined,
	frame: number,
	bands: ColourBands
): Plane {
	if (!frames || frame < 0)
		return { label, selected, notice: frames === undefined ? 'Loading…' : 'Unavailable' };
	const { lon0, lat0, dlon, dlat, nx, ny } = frames.grid;
	const image = rainfallImage(frames, frame, bands);
	return {
		label,
		selected,
		paint(ctx) {
			ctx.imageSmoothingEnabled = false;
			ctx.drawImage(
				image,
				wrap(lon0 + ((nx - 1) * dlon) / 2) - (nx * dlon) / 2,
				lat0 - dlat / 2,
				nx * dlon,
				ny * dlat
			);
		},
		read({ lon, lat }) {
			const value = valueAt(frames, lon, lat, frame);
			return value == null ? null : rainfallReading(value, frames.descriptor.encoding.max);
		}
	};
}

export function windowIndices(bins: OnsetBins, selected: number) {
	const count = Math.min(5, bins.count);
	const first = Math.max(0, Math.min(selected - 2, bins.count - count));
	return Array.from({ length: count }, (_, i) => first + i);
}

// Natural Earth shares vertices at ±180°. Keep a ring on one copy of the world.
export function unwrapRing(line: GeoJSON.Position[]) {
	let previous = line[0]?.[0];
	return line.map(([lon, lat]) => {
		const x = previous + wrap(lon - previous);
		previous = x;
		return [x, lat];
	});
}

export function pathOf(lines: GeoJSON.Position[][]) {
	const path = new Path2D();
	for (const line of lines) {
		unwrapRing(line).forEach(([x, y], i) => (i === 0 ? path.moveTo(x, y) : path.lineTo(x, y)));
	}
	return path;
}

export function onsetGeometry(
	data: BlendForecastData,
	step: { dx: number; dy: number },
	boundaries: GeoJSON.FeatureCollection | null
) {
	const districts =
		boundaries && buildAdm3ForecastGeoJson(data, boundaries, () => ({ color: '', opacity: 1 }));
	const box =
		(districts && shapeBounds(districts)) ??
		positionsBounds(data.points.map((p) => [p.lon, p.lat]))!;
	const { dx, dy } = step;
	const cells = districts
		? districts.features.map(({ geometry, properties }) => {
				const rings =
					geometry.type === 'MultiPolygon'
						? geometry.coordinates.flat()
						: geometry.type === 'Polygon'
							? geometry.coordinates
							: [];
				return { idx: properties.idx, path: pathOf(rings) };
			})
		: data.points.map(({ lon, lat }, idx) => {
				const path = new Path2D();
				path.rect(lon - dx / 2, lat - dy / 2, dx, dy);
				return { idx, path };
			});
	let last: Place | undefined;
	let found: number | undefined;
	const hit = document.createElement('canvas').getContext('2d')!;
	const middle = (box.lon_min + box.lon_max) / 2;
	return {
		home: areaView(box, dx, dy),
		cells,
		index(place: Place) {
			if (place === last) return found;
			last = place;
			const x = middle + wrap(place.lon - middle);
			found = cells.find((cell) => hit.isPointInPath(cell.path, x, place.lat, 'evenodd'))?.idx;
			return found;
		}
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
		paint(ctx) {
			for (const { idx, path } of geometry.cells) {
				const colour = colours[idx];
				if (!colour) continue;
				ctx.fillStyle = colour;
				ctx.fill(path, 'evenodd');
			}
		},
		read(place) {
			const idx = geometry.index(place);
			if (idx == null) return null;
			const { passed, probs } = issue[idx];
			if (passed) return 'Passed';
			return probs?.[bin] == null ? null : fmtProb(probs[bin]);
		}
	};
}

// Draw the same longitude interval on every plane, including across 180°.
export function paintPlane(
	canvas: HTMLCanvasElement,
	view: Viewport,
	plane: Plane,
	borders: Path2D | undefined
) {
	const ctx = canvas.getContext('2d')!;
	const { width, height } = canvas;
	ctx.fillStyle = '#102335';
	ctx.fillRect(0, 0, width, height);
	const sx = width / view.width,
		sy = height / view.height;
	ctx.save();
	ctx.translate(width / 2 - view.lon * sx, height / 2 + view.lat * sy);
	ctx.scale(sx, -sy);
	const drawCopies = (paint: () => void) => {
		for (const shift of [-360, 0, 360]) {
			ctx.save();
			ctx.translate(shift, 0);
			paint();
			ctx.restore();
		}
	};
	if (borders) {
		ctx.fillStyle = '#284052';
		drawCopies(() => ctx.fill(borders, 'evenodd'));
	}
	if (plane.paint) drawCopies(() => plane.paint!(ctx));
	if (borders) {
		ctx.lineWidth = 1.25 / sx;
		ctx.strokeStyle = 'rgba(222,238,246,.7)';
		drawCopies(() => ctx.stroke(borders));
	}
	ctx.restore();
}
