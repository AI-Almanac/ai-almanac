import { describe, expect, it } from 'vitest';
import type { FeatureCollection } from 'geojson';

import {
	boxBetween,
	boxOutline,
	boxToFields,
	isDegenerate,
	overlaps,
	parseBounds,
	parseBoxFields,
	shapeBounds
} from '../src/lib/geo/bbox';

const ethiopia = { lat_min: 3, lat_max: 15, lon_min: 33, lon_max: 48 };

describe('a box drawn between two corners', () => {
	it('spans them whichever way it was dragged, to the hundredth of a degree', () => {
		expect(boxBetween({ lng: 40.123, lat: 9.987 }, { lng: 35.001, lat: 4.5 })).toEqual({
			lat_min: 4.5,
			lat_max: 9.99,
			lon_min: 35,
			lon_max: 40.12
		});
	});

	it('has no area when both corners share a line', () => {
		expect(isDegenerate(boxBetween({ lng: 40, lat: 9 }, { lng: 40, lat: 12 }))).toBe(true);
		expect(isDegenerate(ethiopia)).toBe(false);
	});

	it('is outlined as one closed polygon, and nothing is outlined for no box', () => {
		const outline = boxOutline(ethiopia);
		expect(outline.features).toHaveLength(1);
		const ring = (outline.features[0].geometry as { coordinates: number[][][] }).coordinates[0];
		expect(ring[0]).toEqual(ring[ring.length - 1]);
		expect(boxOutline(null).features).toEqual([]);
	});
});

describe('the box around a shape', () => {
	it('covers every polygon in it', () => {
		const shape: FeatureCollection = {
			type: 'FeatureCollection',
			features: [
				{
					type: 'Feature',
					properties: {},
					geometry: {
						type: 'Polygon',
						coordinates: [
							[
								[33, 3],
								[40, 15],
								[33, 3]
							]
						]
					}
				},
				{
					type: 'Feature',
					properties: {},
					geometry: {
						type: 'MultiPolygon',
						coordinates: [
							[
								[
									[48, 8],
									[45, 4],
									[48, 8]
								]
							]
						]
					}
				}
			]
		};
		expect(shapeBounds(shape)).toEqual(ethiopia);
	});

	it('is missing for a shape with no polygons', () => {
		expect(shapeBounds({ type: 'FeatureCollection', features: [] })).toBeNull();
	});
});

describe('comparing boxes', () => {
	it('counts touching edges as overlapping, and separate boxes as not', () => {
		expect(overlaps(ethiopia, { lat_min: 15, lat_max: 20, lon_min: 40, lon_max: 42 })).toBe(true);
		expect(overlaps(ethiopia, { lat_min: 8, lat_max: 30, lon_min: 68, lon_max: 97 })).toBe(false);
	});

	it('compares a box stored 0 to 360 with one stored -180 to 180 where their data is', () => {
		const americas = { lat_min: -10, lat_max: 30, lon_min: -100, lon_max: -60 };
		expect(overlaps(americas, { ...americas, lon_min: 260, lon_max: 300 })).toBe(true);
		expect(overlaps(americas, { ...americas, lon_min: 310, lon_max: 340 })).toBe(false);
		expect(overlaps(americas, { ...americas, lon_min: 0, lon_max: 359.75 })).toBe(true);
	});
});

describe('bounds read from detected metadata', () => {
	it('are trusted only when every edge is a number', () => {
		expect(parseBounds({ ...ethiopia, extra: 'kept out' })).toEqual(ethiopia);
		expect(parseBounds({ ...ethiopia, lat_max: '15' })).toBeNull();
		expect(parseBounds(null)).toBeNull();
	});
});

describe('formatting a box for numeric fields', () => {
	it('returns empty strings when there is no box', () => {
		expect(boxToFields(null)).toEqual({ latMin: '', latMax: '', lonMin: '', lonMax: '' });
	});

	it('preserves full finite precision without silent rounding and normalizes -0', () => {
		expect(boxToFields({ lat_min: -0, lat_max: 9.123, lon_min: 35.5, lon_max: 48.0 })).toEqual({
			latMin: '0',
			latMax: '9.123',
			lonMin: '35.5',
			lonMax: '48'
		});
	});

	it('leaves non-finite edges blank', () => {
		expect(
			boxToFields({ lat_min: Number.NaN, lat_max: 15, lon_min: 33, lon_max: Infinity })
		).toEqual({
			latMin: '',
			latMax: '15',
			lonMin: '33',
			lonMax: ''
		});
	});
});

describe('parsing and validating numeric box fields', () => {
	it('accepts valid boxes including decimals, negatives, whitespace, and 0–360 longitudes', () => {
		expect(
			parseBoxFields({ latMin: ' 3 ', latMax: '15.25', lonMin: '33', lonMax: '48.5' })
		).toEqual({
			box: { lat_min: 3, lat_max: 15.25, lon_min: 33, lon_max: 48.5 },
			error: null
		});

		expect(parseBoxFields({ latMin: '-10', latMax: '30', lonMin: '260', lonMax: '300' })).toEqual({
			box: { lat_min: -10, lat_max: 30, lon_min: 260, lon_max: 300 },
			error: null
		});

		expect(parseBoxFields({ latMin: '-90', latMax: '90', lonMin: '-180', lonMax: '360' })).toEqual({
			box: { lat_min: -90, lat_max: 90, lon_min: -180, lon_max: 360 },
			error: null
		});
	});

	it('rejects empty, whitespace, or non-finite values', () => {
		for (const bad of ['', '   ', 'abc', 'NaN', 'Infinity', '-Infinity']) {
			const res = parseBoxFields({ latMin: bad, latMax: '15', lonMin: '33', lonMax: '48' });
			expect(res.box).toBeNull();
			expect(res.error).toMatch(/numbers/i);
		}
	});

	it('rejects out-of-range latitudes and longitudes', () => {
		expect(
			parseBoxFields({ latMin: '-90.1', latMax: '15', lonMin: '33', lonMax: '48' }).box
		).toBeNull();
		expect(
			parseBoxFields({ latMin: '3', latMax: '90.1', lonMin: '33', lonMax: '48' }).box
		).toBeNull();
		expect(
			parseBoxFields({ latMin: '3', latMax: '15', lonMin: '-180.1', lonMax: '48' }).box
		).toBeNull();
		expect(
			parseBoxFields({ latMin: '3', latMax: '15', lonMin: '33', lonMax: '360.1' }).box
		).toBeNull();
	});

	it('rejects inverted or degenerate boxes', () => {
		const invertedLat = parseBoxFields({ latMin: '15', latMax: '3', lonMin: '33', lonMax: '48' });
		expect(invertedLat.box).toBeNull();
		expect(invertedLat.error).toMatch(/south.*north/i);

		const equalLat = parseBoxFields({ latMin: '10', latMax: '10', lonMin: '33', lonMax: '48' });
		expect(equalLat.box).toBeNull();

		const invertedLon = parseBoxFields({ latMin: '3', latMax: '15', lonMin: '48', lonMax: '33' });
		expect(invertedLon.box).toBeNull();
		expect(invertedLon.error).toMatch(/west.*east/i);

		const equalLon = parseBoxFields({ latMin: '3', latMax: '15', lonMin: '40', lonMax: '40' });
		expect(equalLon.box).toBeNull();
	});
});
