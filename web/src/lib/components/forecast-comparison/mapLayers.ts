import type {
	GeoJSONSource,
	Map as MapLibreMap,
	StyleSpecification,
	SymbolLayerSpecification
} from 'maplibre-gl';
import { feature } from 'topojson-client';
import type { Topology, GeometryCollection } from 'topojson-specification';
import { OverlayOnMap } from '../map-layers/overlayOnMap';
import type { Plane } from './fields';
import { unwrapRing } from './viewport';

async function readCountries() {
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

let atlas: ReturnType<typeof readCountries> | undefined;
export const countries = () => (atlas ??= readCountries());

const names: SymbolLayerSpecification = {
	id: 'place-names',
	source: 'places',
	type: 'symbol',
	filter: ['>=', ['zoom'], ['get', 'minZoom']],
	layout: {
		'text-field': ['get', 'name'],
		'symbol-sort-key': ['get', 'priority'],
		'text-font': ['Arial', 'sans-serif'],
		'text-size': ['interpolate', ['linear'], ['zoom'], 2, 10, 6, 12],
		'text-max-width': 9,
		'text-padding': 8
	},
	paint: {
		'text-color': '#fafbff',
		'text-halo-color': 'rgba(10,25,44,.86)',
		'text-halo-width': 1.28
	}
};

export function showGeography(map: MapLibreMap, boundaries: boolean, labels: boolean) {
	const show = (id: string, on: boolean) => {
		if (map.getLayer(id)) map.setLayoutProperty(id, 'visibility', on ? 'visible' : 'none');
	};
	show('area-halo', boundaries);
	show('area-borders', boundaries);
	show('place-names', labels);
}

export function comparisonStyle(): StyleSpecification {
	return {
		version: 8,
		sources: {
			places: { type: 'geojson', data: { type: 'FeatureCollection', features: [] } },
			areas: { type: 'geojson', data: { type: 'FeatureCollection', features: [] } },
			countries: { type: 'geojson', data: { type: 'FeatureCollection', features: [] } }
		},
		layers: [
			{ id: 'water', type: 'background', paint: { 'background-color': '#102335' } },
			{ id: 'land', type: 'fill', source: 'countries', paint: { 'fill-color': '#284052' } },
			{
				id: 'borders',
				type: 'line',
				source: 'countries',
				paint: { 'line-color': 'rgba(222,238,246,.7)', 'line-width': 0.65 }
			},
			{
				id: 'area-halo',
				type: 'line',
				source: 'areas',
				paint: { 'line-color': 'rgba(13,21,42,.38)', 'line-width': 1.7 }
			},
			{
				id: 'area-borders',
				type: 'line',
				source: 'areas',
				paint: { 'line-color': 'rgba(241,248,255,.62)', 'line-width': 0.67 }
			},
			names
		]
	};
}

export async function loadCountries(map: MapLibreMap) {
	const source = map.getSource<GeoJSONSource>('countries');
	const data = await countries();
	if (source && map.getSource('countries') === source) await source.setData(data);
}

export class ComparisonLayers {
	private rainfall = new OverlayOnMap('rainfall');
	private cells?: GeoJSON.FeatureCollection;
	private previous?: (string | null)[];
	private lines(map: MapLibreMap, lines: Plane['lines']) {
		const source = map.getSource<GeoJSONSource>('outlines');
		if (!lines) {
			if (source) {
				map.removeLayer('contours');
				map.removeSource('outlines');
			}
			return;
		}
		if (source) {
			void source.setData(lines);
			return;
		}
		map.addSource('outlines', { type: 'geojson', data: lines });
		map.addLayer(
			{
				id: 'contours',
				source: 'outlines',
				type: 'line',
				paint: { 'line-color': ['get', 'color'], 'line-width': 1.75 }
			},
			'borders'
		);
	}

	draw(map: MapLibreMap, plane: Plane, hitCells?: GeoJSON.FeatureCollection) {
		const { rainfall, onset } = plane;
		this.lines(map, plane.lines);
		this.rainfall.draw(
			map,
			rainfall ?? null,
			{ frame: rainfall?.frame ?? 0, nextShare: 0 },
			() => 'borders'
		);
		// Enlarged contours still need transparent cells to resolve a pin to a district.
		const cells = onset?.cells ?? hitCells;
		if (this.cells !== cells || !!this.previous !== !!onset) {
			if (this.cells) {
				map.removeLayer('onset');
				map.removeSource('cells');
			}
			this.previous = undefined;
			this.cells = cells;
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
		onset?.colours.forEach((colour, id) => {
			if (colour !== this.previous?.[id])
				map.setFeatureState({ source: 'cells', id }, { color: colour ?? 'transparent' });
		});
		this.previous = onset?.colours;
	}
}
