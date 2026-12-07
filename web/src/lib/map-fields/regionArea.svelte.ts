/**
 * A forecast region's country border, which a smoothed field is clipped to: coarse
 * cells rarely follow a coastline. Fetched once per region; until it arrives, or
 * if it cannot be read, the field stops at its own cells.
 */
import { getRegionBoundary } from '$lib/api/regions';
import {
	fieldExtent,
	outlineRings,
	rasterizeArea,
	type AreaMask,
	type OutlineRings
} from './areaMask';
import type { RegularGrid } from './fieldStore';

export class RegionArea {
	private outline = $state.raw<{ region: string; rings: OutlineRings } | null>(null);
	private requested: string | null = null;

	constructor(private readonly region: () => string | null | undefined) {}

	/** Fetch the current region's border if it is not already loaded or loading. */
	load(): void {
		const region = this.region();
		if (!region || region === this.requested) return;
		this.requested = region;
		getRegionBoundary(region, 'adm0')
			.then(({ geojson }) => {
				if (this.region() === region) this.outline = { region, rings: outlineRings(geojson) };
			})
			.catch(() => {
				if (this.requested === region) this.requested = null;
			});
	}

	/** The border's coverage over a grid's extent; null without a border for this region. */
	maskFor(grid: RegularGrid | undefined): AreaMask | null {
		const outline = this.outline;
		if (!grid || !outline || outline.region !== this.region()) return null;
		try {
			return rasterizeArea(outline.rings, fieldExtent(grid));
		} catch {
			return null;
		}
	}
}
