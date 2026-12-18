// ---- Jobs: submission, streaming, results, metrics ----------------------------
import type { components } from '../api-types.gen';
import { authHeaders } from '../auth';
import { addBreadcrumb } from '../breadcrumbs';
import { BASE_URL, request } from './core';

export type JobStatus =
	'queued' | 'starting' | 'running' | 'canceling' | 'canceled' | 'complete' | 'failed';

export type JobBlendParams = {
	forecast_years?: string | null;
	obs_years?: string | null;
	training_years?: string;
	cv_holdout_years?: string;
	true_holdout_years?: string | null;
	formula_text?: string | null;
	threshold_mm?: number | null;
	cutoff_month_day?: string | null;
	issue_end_month_day?: string | null;
	ref_onset_month_day?: string | null;
	mok_month_day?: string | null;
	fixed_cutoff_month_day?: string | null;
	focus_area?: FocusAreaValue | null;
};

export type Job = {
	id: string;
	job_type?: 'benchmark' | 'blend' | 'forecast' | string;
	status: JobStatus;
	dataset_id: string;
	model_name: string;
	model_display_name: string;
	model_source_id?: string | null;
	model_dir?: string;
	obs_dir?: string;
	params?: JobParams;
	blend_name?: string | null;
	model_source_ids?: string[] | null;
	blend_params?: JobBlendParams | null;
	blend_id?: string | null;
	forecast_model_ids?: string[] | null;
	init_source?: string | null;
	season_year?: number | null;
	region_id?: string | null;
	region_name?: string | null;
	romp_region?: string | null;
	created_at?: string;
	started_at?: string;
	completed_at?: string;
	error?: string | null;
	is_owner?: boolean;
	visibility?: 'private' | 'shared' | 'example';
	run_id?: string | null;
};

export type JobParams = {
	// Essential
	region?: string;
	start_date?: string;
	end_date?: string;
	event_type?: string;
	// Common
	start_year_clim?: number;
	end_year_clim?: number;
	max_forecast_day?: number;
	init_days?: string;
	date_filter_year?: number | null;
	parallel?: boolean;
	// Advanced — obs overrides
	obs?: string;
	obs_file_pattern?: string;
	obs_var?: string;
	model_var?: string;
	file_pattern?: string;
	// Advanced — wet/dry spell thresholds & onset rule
	wet_threshold?: number;
	wet_init?: number;
	wet_spell?: number;
	dry_spell?: number;
	dry_extent?: number;
	onset_rule?: string | null;
	onset_rule_params?: Record<string, unknown> | null;
	mok?: string | null;
	fallback_date?: string | null;
	// Advanced — verification schedule
	verification_window_list?: [number, number][] | null;
	tolerance_days_list?: number[] | null;
	day_bins?: [number, number][] | null;
	// Advanced — probabilistic
	probabilistic?: boolean;
	members?: string;
	onset_percentage_threshold?: number | null;
	// Advanced — reference model
	ref_model?: string;
	ref_model_dir?: string;
	ref_model_source_id?: string | null;
	// Advanced — masks/thresholds
	nc_mask?: string;
	focus_area?: FocusAreaValue | null;
	thresh_file?: string;
	thresh_var?: string | null;
};

export type SubmitJobParams = {
	dataset_id: string;
	model_name: string;
	params: JobParams;
	run_id?: string;
};

export type ModelConfig = {
	id: string;
	display_name: string;
	region: string;
	model_type: string;
	model_dir: string;
	model_var: string;
	unit_cvt: number | null;
	file_pattern: string;
	probabilistic: boolean;
	members: string | null;
	init_days: string;
	date_filter_year?: number | null;
	start_date: string;
	end_date: string;
	start_year_clim: number;
	end_year_clim: number;
	// Absent for sources registered before gaps were detected: unknown, not gap-free.
	missing_years?: number[];
	// The live forecast model this data was produced by, when linked at registration.
	forecast_model_id?: string | null;
	// Absent for sources registered before grid steps were recorded.
	grid_step_deg?: number | null;
	// Forecast lead-day horizon recorded at registration, when available.
	forecast_steps?: number | null;
};

export type JobResult = {
	name: string;
	type: 'figure' | 'output';
	url: string;
};

export type JobArtifact = {
	id: string;
	kind: string;
	filename: string;
	media_type: string;
	size_bytes: number;
	checksum: string;
	created_at: string;
	url: string;
};

/** The models that have data where an observation dataset does. */
export async function getModelsScoredWith(datasetId: string) {
	return request<ModelConfig[]>(`/jobs/models?dataset_id=${encodeURIComponent(datasetId)}`);
}

export async function getJobs() {
	return request<Job[]>('/jobs');
}

export async function submitJob(params: SubmitJobParams) {
	return request<Job>('/jobs', {
		method: 'POST',
		body: JSON.stringify(params)
	});
}

export async function getJob(id: string) {
	return request<Job>(`/jobs/${id}`);
}

export async function getJobResults(id: string) {
	return request<JobResult[]>(`/jobs/${id}/results`);
}

export async function getJobLogs(id: string) {
	return request<{ logs: string }>(`/jobs/${id}/logs`);
}

export async function deleteJob(id: string): Promise<void> {
	await request<void>(`/jobs/${id}`, { method: 'DELETE' });
}

export async function cancelJob(id: string): Promise<Job> {
	return request<Job>(`/jobs/${id}/cancel`, { method: 'POST' });
}

export async function unshareJob(id: string): Promise<Job> {
	return request<Job>(`/jobs/${id}/unshare`, { method: 'POST' });
}

export async function promoteJobToExample(id: string): Promise<Job> {
	return request<Job>(`/jobs/${id}/example`, { method: 'POST' });
}

export async function getJobArtifacts(id: string): Promise<JobArtifact[]> {
	return request<JobArtifact[]>(`/jobs/${id}/artifacts`);
}

// One of the blend's small CV summary CSVs, read server-side so the browser never fetches
// the outputs bucket directly. Empty string until publication indexes it.
export async function getBlendSummary(
	id: string,
	table: 'pooled' | 'yearly' = 'pooled'
): Promise<components['schemas']['BlendSummary']> {
	return request(`/jobs/${id}/blend-summary?table=${table}`);
}

/**
 * Fetch a result file (figure/output) as an object URL for display.
 * Cached in memory by URL so repeated views don't re-fetch. The cache is
 * LRU-bounded: evicted entries have their object URLs revoked so the blobs
 * can be garbage collected during long sessions.
 */
const blobCache = new Map<string, string>();
const BLOB_CACHE_MAX_ENTRIES = 100;

function rememberBlob(resultUrl: string, objectUrl: string): void {
	blobCache.set(resultUrl, objectUrl);
	while (blobCache.size > BLOB_CACHE_MAX_ENTRIES) {
		const oldest = blobCache.keys().next().value!;
		URL.revokeObjectURL(blobCache.get(oldest)!);
		blobCache.delete(oldest);
	}
}

export async function fetchResultBlob(resultUrl: string): Promise<string> {
	const hit = blobCache.get(resultUrl);
	if (hit) {
		// Re-insert to mark as most recently used.
		blobCache.delete(resultUrl);
		blobCache.set(resultUrl, hit);
		return hit;
	}

	const res = await fetch(`${BASE_URL}${resultUrl}`, {
		headers: authHeaders(),
		redirect: 'manual'
	});

	let blob: Blob;
	if (res.type === 'opaqueredirect') {
		const location = res.headers.get('Location');
		if (!location) throw new Error('Redirect response missing Location header');
		const gcsRes = await fetch(location);
		if (!gcsRes.ok) {
			addBreadcrumb('api', `GET ${resultUrl} redirect fetch failed (${gcsRes.status})`, {
				path: resultUrl,
				status: gcsRes.status
			});
			throw new Error(`Failed to fetch result: ${gcsRes.status}`);
		}
		blob = await gcsRes.blob();
	} else if (res.ok) {
		// Local dev: backend served the file directly.
		blob = await res.blob();
	} else {
		addBreadcrumb('api', `GET ${resultUrl} failed (${res.status})`, {
			path: resultUrl,
			status: res.status
		});
		throw new Error(`Failed to fetch result: ${res.status}`);
	}

	const objectUrl = URL.createObjectURL(blob);
	rememberBlob(resultUrl, objectUrl);
	return objectUrl;
}

/** Save one of a run's files to the user's downloads, under its own name. */
export async function downloadJobArtifact(artifact: JobArtifact): Promise<void> {
	const link = document.createElement('a');
	link.href = await fetchResultBlob(artifact.url);
	link.download = artifact.filename;
	link.click();
}

// ---- Job metrics / grid / cell -------------------------------------------------

export type MetricStats = {
	mean: number;
	min: number;
	max: number;
	p25: number;
	p50: number;
	p75: number;
	p90: number;
	unit: string;
};

export type CellCoverage = components['schemas']['CellCoverage'];
export type BenchmarkCoverageRequest = components['schemas']['BenchmarkCoverageRequest'];

export function previewBenchmarkCoverage(body: BenchmarkCoverageRequest) {
	return request<CellCoverage>('/jobs/coverage', { method: 'POST', body: JSON.stringify(body) });
}

export type WindowMetrics = {
	coverage?: CellCoverage | null;
	coverage_unavailable?: boolean;
	coverage_by_metric?: Record<string, CellCoverage>;
	window: string;
	model: string;
	tolerance_days: number | null;
	metrics: Record<string, MetricStats>;
	onset_rule?: string | null;
	onset_rule_params?: Record<string, unknown> | null;
	onset_rule_fingerprint?: string | null;
	momp_version?: string | null;
	onset_percentage_threshold?: number | null;
};

export type BboxExtent = {
	lat_min: number;
	lat_max: number;
	lon_min: number;
	lon_max: number;
};

/** A country, its states or regions, and the districts or zones inside those. */
export type FocusUnitLevel = 'adm0' | 'adm1' | 'adm2';

/** Named places picked on the map; outlines are attached at submission. */
export type FocusUnits = {
	level: FocusUnitLevel;
	units: string[];
	/** The country the places are in. Without it the run's region supplies the country. */
	iso?: string | null;
};

export type FocusAreaValue = BboxExtent | FocusUnits;

export function isFocusUnits(value: FocusAreaValue | null | undefined): value is FocusUnits {
	return value != null && 'units' in value;
}

export type GridInfo = {
	lats: number[];
	lons: number[];
};

export type JobMetrics = {
	job_id: string;
	windows: WindowMetrics[];
	grid: GridInfo | null;
	bbox: BboxExtent | null;
};

export type BboxFilter = Partial<BboxExtent>;

export async function getJobMetrics(id: string, bbox?: BboxFilter): Promise<JobMetrics> {
	const params = new URLSearchParams();
	if (bbox?.lat_min != null) params.set('lat_min', String(bbox.lat_min));
	if (bbox?.lat_max != null) params.set('lat_max', String(bbox.lat_max));
	if (bbox?.lon_min != null) params.set('lon_min', String(bbox.lon_min));
	if (bbox?.lon_max != null) params.set('lon_max', String(bbox.lon_max));
	const qs = params.size ? `?${params}` : '';
	return request<JobMetrics>(`/jobs/${id}/metrics${qs}`);
}

export type JobGridResponse = {
	job_id: string;
	model: string;
	window: string;
	metric: string;
	lats: number[];
	lons: number[];
	values: (number | null)[][];
	unit: string;
	min: number;
	max: number;
};

export type CellMetricComparison = {
	model: number | null;
	baseline: number | null;
	delta: number | null;
	unit: string;
};

export type CellMaePoint = {
	year: number;
	model: number | null;
	baseline: number | null;
	delta: number | null;
};

export type JobCellResponse = {
	job_id: string;
	model: string;
	window: string;
	requested_lat: number;
	requested_lon: number;
	lat: number;
	lon: number;
	metrics: Record<string, CellMetricComparison>;
	mae_series: CellMaePoint[];
	climatology_onset_doy?: number | null;
};

export type JobGrids = {
	job_id: string;
	grids: JobGridResponse[];
};

export async function getJobGrids(id: string): Promise<JobGrids> {
	return request<JobGrids>(`/jobs/${id}/grids`);
}

export async function getJobCell(
	id: string,
	model: string,
	window: string,
	lat: number,
	lon: number
): Promise<JobCellResponse> {
	const params = new URLSearchParams({ model, window, lat: String(lat), lon: String(lon) });
	return request<JobCellResponse>(`/jobs/${id}/cell?${params}`);
}

// ---- Job skill scores (probabilistic runs only) ------------------------------

/** One lead-time bin from ROMP's binned_skill_scores_*.csv. */
export type SkillBin = {
	bin: string;
	label: string;
	lead_day_min: number;
	lead_day_max: number;
	brier_skill_score: number | null;
	auc: number | null;
	auc_ref: number | null;
	brier_score_forecast: number | null;
	brier_score_climatology: number | null;
};

export type ReliabilityBin = components['schemas']['ReliabilityBin'];

export type WindowSkillScores = {
	model: string;
	window: string;
	/** Keyed by romp.yaml metric id, plus reference keys like `auc_ref`, `brier_score_climatology`, `ranked_probability_score_climatology`. */
	overall: Record<string, number | null>;
	bins: SkillBin[];
	reliability?: ReliabilityBin[];
};

export type JobSkillScores = {
	job_id: string;
	windows: WindowSkillScores[];
	onset_rule?: string | null;
	onset_rule_params?: Record<string, unknown> | null;
	onset_rule_fingerprint?: string | null;
	momp_version?: string | null;
	onset_percentage_threshold?: number | null;
};

/**
 * Probabilistic skill scores for a job. Deterministic jobs produce no skill
 * CSVs, so an empty `windows` array is a normal response rather than an error.
 */
export async function getJobSkillScores(id: string): Promise<JobSkillScores> {
	return request<JobSkillScores>(`/jobs/${id}/skill-scores`);
}

// ---- Blend per-grid-point skill ----------------------------------------------

/** One metric's per-point blend skill, indexed `values[latIndex][lonIndex]`. */
export type BlendCellGrid = {
	metric: string;
	label: string;
	lats: number[];
	lons: number[];
	values: (number | null)[][];
	/** Forecast cases behind each value. Several issues may share one season. */
	counts: (number | null)[][];
	/**
	 * Symmetric extent of the diverging ramp, clipped to a percentile. Skill is a
	 * ratio, so one point with a near-zero baseline would otherwise set a scale
	 * that renders everything else neutral.
	 */
	scale_max_abs: number | null;
	value_min: number | null;
	value_max: number | null;
	/** Points beyond the ramp, rendered at its ends. */
	clipped: number;
};

/** The week-level blend, and the day-level blend that newer jobs also train. */
export type BlendModel = 'blended_model' | 'blended_forest';

export type BlendCellMetrics = {
	job_id: string;
	/** The blend these skill values score. */
	blend_model: BlendModel;
	baseline_model: string;
	/** Blends the per-point summary scores; older jobs have only the week-level one. */
	available_models: BlendModel[];
	cell_size_deg: number | null;
	min_observations: number;
	grids: BlendCellGrid[];
	/** Named administrative units, when the domain is not a grid. Exactly one of grids/areas is populated. */
	areas: BlendAreaMetric[];
	/** Region whose boundaries the areas belong to. */
	region_id: string | null;
};

/** Skill at one named administrative unit, located by its centroid. */
export type BlendAreaSkill = {
	id: string;
	lat: number;
	lon: number;
	skill: number | null;
	count: number | null;
};

/** One metric's skill per named area, sharing the grid's scale fields. */
export type BlendAreaMetric = {
	metric: string;
	label: string;
	areas: BlendAreaSkill[];
	scale_max_abs: number | null;
	value_min: number | null;
	value_max: number | null;
	clipped: number;
};

export type SkillLayer = BlendCellGrid | BlendAreaMetric;

/**
 * One blend's per-grid-point skill. A run whose per-cell summary is missing, or
 * which lacks that blend or the baseline rows, returns empty `grids` rather than
 * an error.
 */
export async function getBlendCellMetrics(
	id: string,
	model: BlendModel = 'blended_model'
): Promise<BlendCellMetrics> {
	const params = new URLSearchParams({ model });
	return request<BlendCellMetrics>(`/jobs/${id}/blend-cell-metrics?${params}`);
}
