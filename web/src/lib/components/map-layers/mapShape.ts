/**
 * Whether a map is drawn flat or as a globe, and where its camera starts on
 * each. A forecast round the whole world opens on the globe; one over a
 * region opens flat, where its area reads largest.
 */
import type { LngLatBoundsLike, ProjectionSpecification } from 'maplibre-gl';
import { fieldExtent } from '#lib/map-fields/areaMask.js';
import { wrapsLongitude, type RegularGrid } from '#lib/map-fields/fieldStore.js';

export type MapShape = 'flat' | 'globe';

export const MAP_SHAPE_LABELS: Record<MapShape, string> = { flat: 'Flat map', globe: 'Globe' };

// Close enough that the globe fills a stage panel, far enough to see a whole hemisphere.
const GLOBE_ZOOM = 1.5;

export function defaultShape(grid: RegularGrid | null | undefined): MapShape {
	return grid && wrapsLongitude(grid) ? 'globe' : 'flat';
}

export function projectionFor(shape: MapShape): ProjectionSpecification {
	return { type: shape === 'globe' ? 'globe' : 'mercator' };
}

export type MapCamera = { fit: LngLatBoundsLike } | { center: [number, number]; zoom: number };

type ScreenPoint = { x: number; y: number };

// Further than this, in screen pixels, and the place under the pointer is not where it points.
const OFF_EARTH_PX = 1;

/**
 * Whether the pointer is beside the globe rather than on it. MapLibre still
 * gives a pointer there a place, the nearest one on the globe's edge, so that
 * place drawn back on screen lands away from the pointer. On the flat map the
 * two always meet.
 */
export function pointerOffTheEarth(pointer: ScreenPoint, placeOnScreen: ScreenPoint): boolean {
	return Math.hypot(placeOnScreen.x - pointer.x, placeOnScreen.y - pointer.y) > OFF_EARTH_PX;
}

/** The cells' own edges, or for a grid round the world the whole (Mercator-clamped) world. */
function gridBounds(grid: RegularGrid): LngLatBoundsLike {
	const { west, south, east, north } = fieldExtent(grid);
	return [
		[west, south],
		[east, north]
	];
}

/**
 * Where the camera starts for a grid. A whole world fitted on the globe would
 * leave a small ball in the middle of the panel, so it is turned to face
 * `focus` (the forecast's area) at a fixed zoom instead.
 */
export function cameraFor(
	shape: MapShape,
	grid: RegularGrid,
	focus: [number, number] = [0, 0]
): MapCamera {
	if (shape === 'globe' && wrapsLongitude(grid)) return { center: focus, zoom: GLOBE_ZOOM };
	return { fit: gridBounds(grid) };
}
