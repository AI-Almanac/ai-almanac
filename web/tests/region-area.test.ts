/**
 * The region border a smoothed field is clipped to. Tests have no 2D canvas, so the
 * border's rasterising is stood in for; what is tested is which grids get clipped.
 */
import { describe, expect, it, vi } from 'vitest';

import { RegionArea } from '../src/lib/map-fields/regionArea.svelte';
import type { RegularGrid } from '../src/lib/map-fields/fieldStore';

vi.mock('../src/lib/api/regions', () => ({
	getRegionBoundary: vi.fn(async () => ({
		metadata: {},
		geojson: {
			type: 'FeatureCollection',
			features: [
				{
					type: 'Feature',
					geometry: {
						type: 'Polygon',
						coordinates: [
							[
								[33, 3],
								[48, 3],
								[48, 15],
								[33, 3]
							]
						]
					}
				}
			]
		}
	}))
}));

vi.mock('../src/lib/map-fields/areaMask', async () => ({
	...(await vi.importActual<typeof import('../src/lib/map-fields/areaMask')>(
		'../src/lib/map-fields/areaMask'
	)),
	rasterizeArea: () => ({ border: true })
}));

const ETHIOPIA: RegularGrid = { lon0: 33, lat0: 3, dlon: 0.25, dlat: 0.25, nx: 61, ny: 49 };
const WORLD: RegularGrid = { lon0: -180, lat0: -90, dlon: 1, dlat: 1, nx: 360, ny: 181 };

describe('region area', () => {
	it('clips a regional field to the border but leaves a whole-world one whole', async () => {
		const area = new RegionArea(() => 'ethiopia');
		area.load();
		await vi.waitFor(() => expect(area.maskFor(ETHIOPIA)).not.toBeNull());

		expect(area.maskFor(WORLD)).toBeNull();
	});

	it('faces a globe to the middle of the border', async () => {
		const area = new RegionArea(() => 'ethiopia');
		expect(area.centre).toBeNull();

		area.load();

		await vi.waitFor(() => expect(area.centre).toEqual([40.5, 9]));
	});
});
