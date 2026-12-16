import { LngLat } from 'maplibre-gl';
import type { Map as MapLibreMap } from 'maplibre-gl';
import { markerPosition, wrap, type Place, type Viewport } from './viewport';

export function coordinates(map: MapLibreMap, place: Place): [number, number] {
	const lon = map.getCenter().lng;
	return [lon + wrap(place.lon - lon), place.lat];
}

/** Any map can lead a gesture. Followers never rebroadcast a camera update. */
export class LinkedMaps {
	private maps = new Set<MapLibreMap>();
	private syncing = false;
	private home?: Viewport;
	private initialZoom = 0;
	private pitch = 0;
	private center?: Place;
	private zoom = 1;
	private pending?: number;

	constructor(private changed: (zoom: number, center: Place) => void) {}

	private first(): MapLibreMap | undefined {
		return this.maps.values().next().value;
	}

	connect(map: MapLibreMap) {
		this.maps.add(map);
		map.on('move', () => {
			if (this.syncing || this.pending !== undefined || !this.center) return;
			const { lng, lat } = map.getCenter();
			this.center = { lon: wrap(lng), lat };
			this.zoom = 2 ** (map.getZoom() - this.initialZoom);
			this.synchronize(map);
		});
		if (this.home) this.layout(this.home, this.pitch);
		return () => {
			this.maps.delete(map);
			if (!this.maps.size && this.pending !== undefined) cancelAnimationFrame(this.pending);
		};
	}

	private synchronize(leader?: MapLibreMap) {
		if (!this.center) return;
		this.syncing = true;
		try {
			const center = this.center;
			for (const map of this.maps) {
				if (map !== leader)
					map.jumpTo({
						center: [center.lon, center.lat],
						zoom: this.initialZoom + Math.log2(this.zoom),
						pitch: this.pitch
					});
			}
			this.changed(this.zoom, center);
		} finally {
			this.syncing = false;
		}
	}

	layout(home: Viewport, pitch: number) {
		if (
			!this.home ||
			(['lon', 'lat', 'width', 'height'] as const).some((k) => this.home![k] !== home[k])
		) {
			this.center = undefined;
			this.zoom = 1;
		}
		this.home = home;
		this.pitch = pitch;
		// Measure all containers together after Svelte has applied their new layout.
		if (this.pending !== undefined) cancelAnimationFrame(this.pending);
		this.pending = requestAnimationFrame(() => this.fit(home));
	}

	private fit(home: Viewport) {
		this.pending = undefined;
		const first = this.first();
		if (!first) return;
		this.syncing = true;
		try {
			for (const map of this.maps) {
				map.setMinZoom(-2);
				map.resize();
			}
			const { lon, lat, width, height } = home;
			const camera = first.cameraForBounds([
				[lon - width / 2, Math.max(-85, lat - height / 2)],
				[lon + width / 2, Math.min(85, lat + height / 2)]
			]);
			const flatZoom =
				width === 360 ? Math.log2(first.getContainer().clientWidth / 512) : (camera?.zoom ?? 0);
			// Leave room for the near edge of the tilted map.
			this.initialZoom = Math.max(
				-2,
				flatZoom - Math.log2(1 + Math.tan((this.pitch * Math.PI) / 180) / 3)
			);
			const focus = camera?.center && LngLat.convert(camera.center);
			this.center ??= width === 360 || !focus ? home : { lon: focus.lng, lat: focus.lat };
			for (const map of this.maps) map.setMinZoom(this.initialZoom);
		} finally {
			this.syncing = false;
		}
		this.synchronize();
	}

	reset() {
		if (!this.home) return;
		this.center = undefined;
		this.zoom = 1;
		this.layout(this.home, this.pitch);
	}

	zoomBy(delta: number, anchor?: Place) {
		const map = this.first();
		if (map)
			map.zoomTo(map.getZoom() + delta, { around: anchor ? coordinates(map, anchor) : undefined });
	}

	offset(place: Place, dx: number, dy: number) {
		const map = this.first();
		if (!map) return;
		const point = map.project(coordinates(map, place));
		const { clientWidth, clientHeight } = map.getContainer();
		const { lng, lat } = map.unproject([
			point.x + (dx * clientWidth) / 60,
			point.y + (dy * clientHeight) / 60
		]);
		return { lon: wrap(lng), lat };
	}

	marker(place: Place, inset: number) {
		const map = this.first();
		if (!map) return null;
		const { clientWidth, clientHeight } = map.getContainer();
		return markerPosition(map.project(coordinates(map, place)), clientWidth, clientHeight, inset);
	}
}
