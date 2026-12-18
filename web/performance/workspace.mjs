import { resolve, sep } from 'node:path';

const issues = ['2025-06-01', '2025-06-08'];
const models = ['fuxi', 'aifs', 'graphcast'];
const axis = (start, n, spacing = 0.25) => Array.from({ length: n }, (_, i) => start + i * spacing);
const lat = axis(-2, 80);
const lon = axis(28, 120);
const globalLat = axis(-90, 181, 1);
const globalLon = axis(-180, 360, 1);
const views = ['weekly_model', 'daily_model'].map((model) => ({ model, resolution: 'weekly' }));

const date = '2025-06-09T00:00:00Z';
const workspace = {
	id: 'sample',
	name: 'Seasonal outlook',
	settings: {},
	description: '',
	untitled: false,
	created_at: date,
	updated_at: date,
	artifacts: [],
	analyses: [],
	hidden_analyses: [],
	jobs: [
		{
			id: 'forecast',
			job_type: 'forecast',
			status: 'complete',
			blended: true,
			run_id: 'latest',
			models,
			region_id: null,
			created_at: date,
			completed_at: date,
			scope: { place: 'East Africa', years: null, lead_days: null }
		}
	]
};

function onset(model) {
	return {
		issue_dates: issues,
		available_views: views,
		region_id: null,
		onset_threshold: 20,
		points: lat.flatMap((y) =>
			lon.map((x) => ({
				id: y + '_' + x,
				lat: y,
				lon: x,
				probs: issues.map((_, i) => {
					const p = 0.2 + 0.1 * Math.sin(x + y + i) + (model === 'weekly_model' ? 0 : 0.05);
					return [p, 0.4 - p, 0.2, 0.2, 0.2];
				}),
				climatology: issues.map(() => [0.15, 0.15, 0.2, 0.3, 0.2])
			}))
		)
	};
}

// Serve the same Zarr v3 metadata and raw chunk bytes as the map store protocol.
// This exercises the real fetch, decoding, frame cache and rendering paths.
function rainfall(model, key, shortFirstModel, globalGrid) {
	const group = (attributes) => ({ json: { zarr_format: 3, node_type: 'group', attributes } });
	if (key === 'zarr.json') return group({ format: 'almanac-fields/1' });
	const [name, part] = key.split('/');
	const rows = globalGrid ? globalLat : lat;
	const columns = globalGrid ? globalLon : lon;
	const coords = { issue: issues.map((d) => Date.parse(d) / 86400000), lat: rows, lon: columns }[
		name
	];
	const weeks = name === 'tp_week';
	const steps = weeks ? 4 : 28;
	if (!coords && part === 'zarr.json')
		return group({
			units: 'mm',
			encoding: { dtype: 'uint8', transform: 'linear', min: 0, max: 254 },
			step: { unit: weeks ? 'week' : 'day', values: Array.from({ length: steps }, (_, i) => i + 1) }
		});
	const shape = coords ? [coords.length] : [issues.length, steps, rows.length, columns.length];
	const tile = globalGrid ? [128, 128] : [rows.length, columns.length];
	if (key.endsWith('zarr.json'))
		return {
			json: {
				zarr_format: 3,
				node_type: 'array',
				data_type: coords ? 'float64' : 'uint8',
				shape,
				chunk_grid: {
					name: 'regular',
					configuration: { chunk_shape: coords ? shape : [1, steps, ...tile] }
				},
				chunk_key_encoding: { name: 'default', configuration: { separator: '/' } },
				fill_value: 0,
				codecs: [{ name: 'bytes', configuration: { endian: 'little' } }],
				attributes: {}
			}
		};
	if (coords) return { body: Buffer.from(Float64Array.from(coords).buffer) };
	const codes = Buffer.alloc(steps * tile[0] * tile[1]);
	if (globalGrid) {
		// Distinguish the same cell offset in neighbouring tiles and in different models.
		const [row, column] = key.split('/').slice(-2).map(Number);
		codes.fill(1 + 10 * (models.indexOf(model) + 1) + row * 3 + column);
	} else {
		for (let i = 0; i < codes.length; i++) codes[i] = 1 + ((i + models.indexOf(model) * 17) % 150);
	}
	if (shortFirstModel && model === models[0]) codes.fill(0, (steps - 1) * tile[0] * tile[1]);
	return { body: codes };
}

export async function openWorkspace(
	page,
	build,
	{
		blended = true,
		globalGrid = false,
		jobs = [{ ...workspace.jobs[0], blended }],
		artifacts = workspace.artifacts,
		schedules = [],
		responses = {},
		secondProduct = false,
		shortFirstModel = false
	} = {}
) {
	const reads = [];
	const errors = [];
	const other = {
		...workspace.jobs[0],
		id: 'previous',
		run_id: 'earlier',
		status: 'failed',
		scope: { ...workspace.jobs[0].scope, place: 'West Africa' }
	};
	page.on('pageerror', (error) => errors.push(error.message));
	await page.route('**/*', async (route) => {
		const url = new URL(route.request().url());
		const path = url.pathname;
		if (url.host !== 'localhost') {
			// Keep the WebGL basemap, without fetching external tiles or fonts.
			return route.fulfill({
				json: { version: 8, sources: {}, layers: [{ id: 'land', type: 'background' }] }
			});
		}
		if (path.startsWith('/jobs/forecast/')) reads.push(path + url.search);
		if (path === '/jobs/forecast/maps')
			return route.fulfill({
				json: {
					raw: models.map((model_id) => ({
						model_id,
						variables: ['tp', 'tp_week'],
						url: '/jobs/forecast/maps/v1/raw/' + model_id
					})),
					onset: []
				}
			});
		if (path === '/jobs/forecast/blend-forecast')
			return route.fulfill({ json: onset(url.searchParams.get('model')) });
		const chunk = path.match(/^\/jobs\/forecast\/maps\/v1\/raw\/(\w+)\/(.+)$/);
		if (chunk) return route.fulfill(rainfall(chunk[1], chunk[2], shortFirstModel, globalGrid));
		if (path === '/auth/me')
			return route.fulfill({
				json: {
					id: 'tester',
					role: 'user',
					deployment_mode: 'personal',
					capabilities: { can_use_workspaces: true }
				}
			});
		if (path === '/config/capabilities')
			return route.fulfill({ json: { chat: false, forecast_scheduling: schedules.length > 0 } });
		if (path === '/forecast-schedules') return route.fulfill({ json: schedules });
		if (path === '/workspaces/sample')
			return route.fulfill({
				json: { ...workspace, artifacts, jobs: secondProduct ? [...jobs, other] : jobs }
			});
		if (Object.hasOwn(responses, path)) return route.fulfill({ json: responses[path] });
		if (path.endsWith('/summary'))
			return route.fulfill({ status: 404, json: { detail: 'No summary' } });
		if (path.endsWith('/events')) return route.fulfill({ status: 204 });
		if (path.startsWith('/_app/') || path === '/workspace/sample') {
			const file = resolve(build, path === '/workspace/sample' ? 'index.html' : path.slice(1));
			if (!file.startsWith(resolve(build) + sep)) return route.abort();
			return route.fulfill({ path: file });
		}
		return route.fulfill({ json: [] });
	});
	await page.goto('http://localhost/workspace/sample?run=latest');
	return { reads, errors };
}
