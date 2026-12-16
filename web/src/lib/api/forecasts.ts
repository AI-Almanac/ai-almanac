// ---- Forecasts ---------------------------------------------------------------
import type { components, operations } from '../api-types.gen';
import { authHeaders, refreshAuthTokens } from '../auth';
import { BASE_URL, request } from './core';
import { type JobStatus } from './jobs';

export type Forecast = {
	id: string;
	blend_id: string;
	blended: boolean;
	status: JobStatus;
	forecast_model_ids: string[];
	init_time: string | null;
	init_source?: string;
	region_id?: string | null;
	created_at: string;
	completed_at?: string | null;
	error?: string | null;
	is_owner?: boolean;
	visibility?: 'private' | 'shared' | 'example';
	run_id?: string | null;
};

// The generated schema marks fields the server defaults as required; a request may leave them out.
export type ForecastParams = Partial<components['schemas']['ForecastParams']>;
export type ForecastCreate = Omit<components['schemas']['ForecastCreate'], 'params'> & {
	params?: ForecastParams;
};
/** What a forecast would plan and cost, or why it can't run. */
export type ForecastCheck = components['schemas']['ForecastCheckOut'];
export type SeasonState = components['schemas']['SeasonState'];

export type ForecastModel = {
	id: string;
	display_name: string;
	resolution_deg: number;
	description: string;
	/** Init sources this model can start from; absent means any. */
	init_sources?: string[];
};

export async function listForecasts(): Promise<Forecast[]> {
	return request<Forecast[]>('/forecasts');
}

export async function createForecast(body: ForecastCreate): Promise<Forecast> {
	return request<Forecast>('/forecasts', { method: 'POST', body: JSON.stringify(body) });
}

export async function checkForecast(body: ForecastCreate): Promise<ForecastCheck> {
	return request<ForecastCheck>('/forecasts/check', {
		method: 'POST',
		body: JSON.stringify(body)
	});
}

// The outcome of updating a forecast: a new run, or — when nothing the forecast
// scores has changed since it ran — the forecast itself, marked up to date.
export type ForecastUpdate = {
	forecast: Forecast;
	up_to_date: boolean;
};

// Re-run an existing forecast with its original parameters, so the cumulative
// season rollout reuses the cache and only fills in newly-elapsed init dates.
// `force` runs it even when nothing it scores has changed.
export async function refreshForecast(
	forecastId: string,
	{ force = false }: { force?: boolean } = {}
): Promise<ForecastUpdate> {
	const query = force ? '?force=true' : '';
	return request<ForecastUpdate>(`/forecasts/${forecastId}/refresh${query}`, { method: 'POST' });
}

export async function getForecastModels(): Promise<ForecastModel[]> {
	return request<ForecastModel[]>('/forecasts/models');
}

// Initialization data source a live rollout starts from (e.g. GFS, ERA5).
export type InitSource = {
	id: string;
	display_name: string;
};

export async function getInitSources(): Promise<InitSource[]> {
	return request<InitSource[]>('/forecasts/init-sources');
}

// A trajectory set: the deterministic season rollout for one
// (model_name, init_source, season) triple, shared across every blend/region
// that uses the model. Backs the admin coverage view.
export type TrajectorySet = {
	id: string;
	model_name: string;
	init_source: string | null;
	season: string | null;
	status: string;
	covered_init_dates: string[] | null;
	storage_prefix?: string | null;
	created_at: string;
	started_at?: string | null;
	completed_at?: string | null;
	error?: string | null;
};

export async function getTrajectorySets(): Promise<TrajectorySet[]> {
	return request<TrajectorySet[]>('/forecasts/trajectories');
}

// Which blend's probabilities a forecast view shows, and how they are binned.
// Bound to the generated query parameters so a backend rename is a TS error.
type BlendForecastQuery = NonNullable<
	operations['get_blend_forecast_jobs__job_id__blend_forecast_get']['parameters']['query']
>;
export type BlendForecastModel = NonNullable<BlendForecastQuery['model']>;
export type BlendForecastResolution = NonNullable<BlendForecastQuery['resolution']>;
export type BlendForecastView = { model: BlendForecastModel; resolution: BlendForecastResolution };

export const DEFAULT_BLEND_FORECAST_VIEW: BlendForecastView = {
	model: 'weekly_model',
	resolution: 'weekly'
};

// probs[date_idx] holds one probability per onset bin: Week 1..4 + Later for the
// weekly resolution, Day 1..28 + Later for daily (see OnsetBins in #lib/onset).
export type BlendForecastPoint = {
	id?: string;
	lat: number;
	lon: number;
	probs: number[][];
	climatology?: (number[] | null)[];
};

export type BlendForecastData = {
	issue_dates: string[];
	points: BlendForecastPoint[];
	// Rainfall threshold (mm) that defines "onset"; null if the CSV omits it.
	onset_threshold: number | null;
	region_id: string | null;
	// Region display name and its onset definition (e.g. India → Modified
	// Moron–Robertson), so the UI can name what "onset" means here.
	region_name: string | null;
	onset_definition: string | null;
	// Views this forecast's outputs can serve; older forecasts offer only the default.
	available_views: BlendForecastView[];
};

export async function getBlendForecast(
	jobId: string,
	view: BlendForecastView = DEFAULT_BLEND_FORECAST_VIEW
): Promise<BlendForecastData> {
	const q = new URLSearchParams(view);
	return request<BlendForecastData>(`/jobs/${jobId}/blend-forecast?${q}`);
}

/** One model's map store: a raw forecast's quantized rainfall, read by the map layer. */
export type RainfallMapSource = components['schemas']['RawMapSourceOut'];

/** A raw forecast's rainfall map stores, one per model. */
export async function getRainfallMapSources(jobId: string): Promise<RainfallMapSource[]> {
	return (await request<components['schemas']['MapSourcesOut']>(`/jobs/${jobId}/maps`)).raw;
}

export type OnsetMapSource = components['schemas']['OnsetMapSourceOut'];

/** A forecast's onset map stores, one per forecast view it offers. */
export async function getOnsetMapSources(jobId: string): Promise<OnsetMapSource[]> {
	return (await request<components['schemas']['MapSourcesOut']>(`/jobs/${jobId}/maps`)).onset;
}

/** Fetches a map store object with the current session, refreshing it once if it
 * has expired, as API requests do. */
export async function mapStoreFetch(request: Request): Promise<Response> {
	const send = () => {
		const authed = new Request(request);
		new Headers(authHeaders()).forEach((value, name) => authed.headers.set(name, value));
		return fetch(authed);
	};
	const response = await send();
	if (response.status !== 401 || !(await refreshAuthTokens())) return response;
	return send();
}

/** Where the map layer reads a store from; the API may be same-origin (an empty base). */
export function mapStoreUrl(source: { url: string }): string {
	return new URL(`${BASE_URL}${source.url}`, window.location.href).href;
}
