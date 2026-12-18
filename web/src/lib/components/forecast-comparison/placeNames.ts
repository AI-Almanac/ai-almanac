import polylabel from 'polylabel';
import { adminFeatureName } from '../blend-map/adm3';

// A polygon can occupy several tiles or islands. Give each place one anchor,
// in the part with the most room for its name, before MapLibre clips the tiles.
export function placeNames(
	areas: GeoJSON.FeatureCollection
): GeoJSON.FeatureCollection<GeoJSON.Point> {
	const features: GeoJSON.Feature<GeoJSON.Point>[] = [];
	for (const feature of areas.features) {
		const { geometry, properties } = feature;
		const name = adminFeatureName(feature) ?? properties?.ADM2_EN ?? properties?.ADM1_EN;
		if (!name || (geometry.type !== 'Polygon' && geometry.type !== 'MultiPolygon')) continue;
		const polygons = geometry.type === 'Polygon' ? [geometry.coordinates] : geometry.coordinates;
		let best: ReturnType<typeof polylabel> | undefined;
		for (const polygon of polygons) {
			if (!polygon[0]?.length) continue;
			const anchor = polylabel(polygon as [number, number][][], 0.02);
			if (anchor.distance > (best?.distance ?? 0)) best = anchor;
		}
		if (!best) continue;
		// At zoom zero the world spans 512 map units. Let smaller areas appear on zoom.
		const minZoom = Math.ceil(Math.log2((6 * 360) / (512 * best.distance)));
		features.push({
			type: 'Feature',
			geometry: { type: 'Point', coordinates: [best[0], best[1]] },
			properties: { name, minZoom, priority: -best.distance }
		});
	}
	return { type: 'FeatureCollection', features };
}
