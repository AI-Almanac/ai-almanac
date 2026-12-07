import { describe, expect, it } from 'vitest';
import {
	AreaOutlineError,
	fieldExtent,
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

describe('field extent', () => {
	it('reaches one cell past the outermost cell centres', () => {
		const extent = fieldExtent({ lon0: 70, lat0: 10, dlon: 2, dlat: 2, nx: 3, ny: 2 });

		expect(extent).toEqual({ west: 68, east: 76, south: 8, north: 14 });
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
