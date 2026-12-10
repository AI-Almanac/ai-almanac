/**
 * A forecast region's country border, which a smoothed field is clipped to: coarse
 * cells rarely follow a coastline. Fetched once per region; until it arrives, or
 * if it cannot be read, the field stops at its own cells.
 */
import { getRegionBoundary } from '#lib/api/regions.js';
import { positionsBounds, type Bounds } from '#lib/geo/bbox.js';
import {
	fieldExtent,
	outlineRings,
	rasterizeArea,
	type AreaMask,
	type OutlineRings
} from './areaMask';
import { wrapsLongitude, type RegularGrid } from './fieldStore';

type Outline = { region: string; rings: OutlineRings; bounds: Bounds | null };

export class RegionArea {
	private outline = $state.raw<Outline | null>(null);
	private requested: string | null = null;
	/** The current region's border, once it has loaded. */
	private readonly current = $derived.by(() =>
		this.outline?.region === this.region() ? this.outline : null
	);

	/** The middle of the border's extent, for turning a globe to face the region; null until it loads. */
	readonly centre = $derived.by((): [number, number] | null => {
		const box = this.current?.bounds;
		return box ? [(box.lon_min + box.lon_max) / 2, (box.lat_min + box.lat_max) / 2] : null;
	});

	constructor(private readonly region: () => string | null | undefined) {}

	/** Fetch the current region's border if it is not already loaded or loading. */
	load(): void {
		const region = this.region();
		if (!region || region === this.requested) return;
		this.requested = region;
		getRegionBoundary(region, 'adm0')
			.then(({ geojson }) => {
				if (this.region() !== region) return;
				const rings = outlineRings(geojson);
				this.outline = { region, rings, bounds: positionsBounds(rings.flat()) };
			})
			.catch(() => {
				if (this.requested === region) this.requested = null;
			});
	}

	/**
	 * The border's coverage over a grid's extent; null without a border for this region,
	 * or for a grid round the whole world, which forecasts far beyond the region.
	 */
	maskFor(grid: RegularGrid | undefined): AreaMask | null {
		const outline = this.current;
		if (!grid || !outline || wrapsLongitude(grid)) return null;
		try {
			return rasterizeArea(outline.rings, fieldExtent(grid));
		} catch {
			return null;
		}
	}
}
