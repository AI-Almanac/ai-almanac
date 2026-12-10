import { describe, expect, it } from 'vitest';
import {
	AreaOutlineError,
	fieldExtent,
	insideArea,
	maskSize,
	outlineRings
} from '../src/lib/map-fields/areaMask';

const square = [
	[70, 10],
	[72, 10],
	[72, 12],
	[70, 10]
];

describe('area outlines', () => {
	it('reads the rings of polygons and multipolygons alike', () => {
		const rings = outlineRings({
			type: 'FeatureCollection',
			features: [
				{ type: 'Feature', geometry: { type: 'Polygon', coordinates: [square] } },
				{ type: 'Feature', geometry: { type: 'MultiPolygon', coordinates: [[square], [square]] } }
			]
		});

		expect(rings).toHaveLength(3);
		expect(rings[0][1]).toEqual([72, 10]);
	});

	it('refuses an outline with nothing to fill', () => {
		expect(() => outlineRings({ type: 'FeatureCollection', features: [] })).toThrow(
			AreaOutlineError
		);
		expect(() => outlineRings('not geojson')).toThrow(AreaOutlineError);
	});
});

describe('area masks', () => {
	// 4 x 2 pixels over 0..4 degrees east, 0..2 north; only the north-west pixel is covered.
	const mask = {
		bounds: { west: 0, south: 0, east: 4, north: 2 },
		width: 4,
		height: 2,
		coverage: new Uint8Array([255, 0, 0, 0, 0, 0, 0, 0])
	};

	it('reads coverage with row 0 at the north edge', () => {
		expect(insideArea(mask, 0.5, 1.5)).toBe(true);
		expect(insideArea(mask, 0.5, 0.5)).toBe(false);
		expect(insideArea(mask, 1.5, 1.5)).toBe(false);
	});

	it('treats points off the mask as outside', () => {
		expect(insideArea(mask, -1, 1.5)).toBe(false);
		expect(insideArea(mask, 0.5, 3)).toBe(false);
	});
});

describe('field extent', () => {
	it('reaches one cell past the outermost cell centres', () => {
		const extent = fieldExtent({ lon0: 70, lat0: 10, dlon: 2, dlat: 2, nx: 3, ny: 2 });

		expect(extent).toEqual({ west: 68, east: 76, south: 8, north: 14 });
	});

	it('spans exactly one world for a grid round the globe', () => {
		const extent = fieldExtent({
			lon0: -180,
			lat0: -90,
			dlon: 0.25,
			dlat: 0.25,
			nx: 1440,
			ny: 721
		});

		expect(extent).toEqual({ west: -180, east: 180, south: -85, north: 85 });
	});

	it('stops where the map projection does', () => {
		const extent = fieldExtent({ lon0: 0, lat0: -90, dlon: 1, dlat: 1, nx: 2, ny: 181 });

		expect(extent.south).toBe(-85);
		expect(extent.north).toBe(85);
	});

	it('keeps mask pixels square in degrees', () => {
		expect(maskSize({ west: 68, east: 98, south: 6, north: 36 }, 1000)).toEqual({
			width: 1000,
			height: 1000
		});
		expect(maskSize({ west: 0, east: 40, south: 0, north: 10 }, 400)).toEqual({
			width: 400,
			height: 100
		});
	});
});
