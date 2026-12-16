import type { GeoJSONSource, Map as MapLibreMap, StyleSpecification } from 'maplibre-gl';
import { feature } from 'topojson-client';
import type { Topology, GeometryCollection } from 'topojson-specification';
import { OverlayOnMap } from '../map-layers/overlayOnMap';
import type { Plane } from './fields';
import { unwrapRing } from './viewport';

async function countries() {
	const { default: raw } = await import('world-atlas/countries-50m.json?raw');
	const atlas: Topology<{ countries: GeometryCollection }> = JSON.parse(raw);
	const data = feature(atlas, atlas.objects.countries);
	for (const { geometry } of data.features) {
		if (geometry.type === 'Polygon') geometry.coordinates = geometry.coordinates.map(unwrapRing);
		if (geometry.type === 'MultiPolygon')
			geometry.coordinates = geometry.coordinates.map((polygon) => polygon.map(unwrapRing));
	}
	return data;
}

let atlas: ReturnType<typeof countries> | undefined;

export function comparisonStyle(): StyleSpecification {
	return {
		version: 8,
		sources: { countries: { type: 'geojson', data: { type: 'FeatureCollection', features: [] } } },
		layers: [
			{ id: 'water', type: 'background', paint: { 'background-color': '#102335' } },
			{ id: 'land', type: 'fill', source: 'countries', paint: { 'fill-color': '#284052' } },
			{
				id: 'borders',
				type: 'line',
				source: 'countries',
				paint: { 'line-color': 'rgba(222,238,246,.7)', 'line-width': 0.65 }
			}
		]
	};
}

export async function loadCountries(map: MapLibreMap) {
	const source = map.getSource<GeoJSONSource>('countries');
	const data = await (atlas ??= countries());
	if (source && map.getSource('countries') === source) await source.setData(data);
}

export class ComparisonLayers {
	private rainfall = new OverlayOnMap('rainfall');
	private cells?: GeoJSON.FeatureCollection;

	draw(map: MapLibreMap, plane: Plane) {
		const { rainfall, onset } = plane;
		this.rainfall.draw(
			map,
			rainfall ?? null,
			{ frame: rainfall?.frame ?? 0, nextShare: 0 },
			() => 'borders'
		);
		if (this.cells !== onset?.cells) {
			if (this.cells) {
				map.removeLayer('onset');
				map.removeSource('cells');
			}
			this.cells = onset?.cells;
			if (this.cells) {
				map.addSource('cells', { type: 'geojson', data: this.cells });
				map.addLayer(
					{
						id: 'onset',
						type: 'fill',
						source: 'cells',
						paint: {
							'fill-color': ['coalesce', ['feature-state', 'color'], 'transparent'],
							'fill-antialias': false
						}
					},
					'borders'
				);
			}
		}
		onset?.colours.forEach((colour, id) =>
			map.setFeatureState({ source: 'cells', id }, { color: colour ?? 'transparent' })
		);
	}
}
