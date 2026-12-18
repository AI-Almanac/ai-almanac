import { LngLat } from 'maplibre-gl';
import type { Map as MapLibreMap } from 'maplibre-gl';
import {
	stackPerspective,
	markerPosition,
	wrap,
	type Place,
	type Point,
	type Viewport
} from './viewport';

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

	bounds() {
		const map = this.first();
		if (!map?.getBounds) return null;
		const bounds = map.getBounds();
		// Only the near edge spans the full width of the clipped stack.
		const { clientWidth, clientHeight } = map.getContainer();
		return {
			west: this.pitch ? map.unproject([0, clientHeight]).lng : bounds.getWest(),
			east: this.pitch ? map.unproject([clientWidth, clientHeight]).lng : bounds.getEast(),
			south: bounds.getSouth(),
			north: bounds.getNorth()
		};
	}

	moveTo(place: Place) {
		this.center = { lon: wrap(place.lon), lat: Math.max(-85, Math.min(85, place.lat)) };
		this.synchronize();
	}

	private first(): MapLibreMap | undefined {
		return this.maps.values().next().value;
	}

	connect(map: MapLibreMap) {
		this.maps.add(map);
		const onMove = () => {
			if (this.syncing || this.pending !== undefined || !this.center) return;
			const { lng, lat } = map.getCenter();
			this.center = { lon: wrap(lng), lat };
			this.zoom = 2 ** (map.getZoom() - this.initialZoom);
			this.synchronize(map);
		};
		map.on('move', onMove);
		if (this.home) this.layout(this.home, this.pitch);
		return () => {
			map.off('move', onMove);
			this.maps.delete(map);
			if (!this.maps.size && this.pending !== undefined) {
				cancelAnimationFrame(this.pending);
				this.pending = undefined;
			}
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

	layout(home: Viewport, pitch = 0) {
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
			const { compression, inset } = stackPerspective(this.pitch);
			const horizontalZoom = Math.log2((first.getContainer().clientWidth / 512) * (360 / width));
			const fitZoom =
				width === 360
					? horizontalZoom
					: Math.min(horizontalZoom, (camera?.zoom ?? 0) - Math.log2(compression));
			this.initialZoom = Math.max(-2, fitZoom + Math.log2(1 - inset));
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

	at(point: Point) {
		const map = this.first();
		if (!map) return;
		const { clientWidth, clientHeight } = map.getContainer();
		const { lng, lat } = map.unproject([point.x * clientWidth, point.y * clientHeight]);
		return { lon: wrap(lng), lat };
	}

	marker(place: Place, inset = 0) {
		const map = this.first();
		if (!map) return null;
		const { clientWidth, clientHeight } = map.getContainer();
		return markerPosition(map.project(coordinates(map, place)), clientWidth, clientHeight, inset);
	}
}
