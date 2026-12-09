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

/** The middle of the rings' longitude and latitude extent; null for no points. */
export function ringsCentre(rings: OutlineRings): [number, number] | null {
	let [west, east, south, north] = [Infinity, -Infinity, Infinity, -Infinity];
	for (const ring of rings) {
		for (const [lon, lat] of ring) {
			[west, east] = [Math.min(west, lon), Math.max(east, lon)];
			[south, north] = [Math.min(south, lat), Math.max(north, lat)];
		}
	}
	return west <= east ? [(west + east) / 2, (south + north) / 2] : null;
}

export class RegionArea {
	private outline = $state.raw<{ region: string; rings: OutlineRings } | null>(null);
	private requested: string | null = null;

	/** The middle of the border's extent, for turning a globe to face the region; null until it loads. */
	readonly centre = $derived.by((): [number, number] | null => {
		const outline = this.outline;
		if (!outline || outline.region !== this.region()) return null;
		return ringsCentre(outline.rings);
	});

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
