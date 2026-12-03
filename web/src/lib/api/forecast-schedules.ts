// ---- Forecast Schedules ------------------------------------------------------
import { request } from './core';
import type { Forecast, ForecastParams } from './forecasts';
import type { SeasonWindow } from './workspace-settings';

export type ForecastScheduleStatus = 'active' | 'paused' | 'completed' | 'failed';
export type CadenceKind = 'blend' | 'daily' | 'weekly' | 'weekdays';

export type ForecastScheduleResourceEstimate = {
	gpu_minutes_per_run: number;
	runs_per_week: number;
	gpu_hours_per_week: number;
	remaining_runs: number | null;
	total_gpu_hours: number | null;
	is_heavy: boolean;
	warning: string | null;
};

export type ForecastSchedulePreviewRequest = {
	source_forecast_id?: string | null;
	blend_id?: string | null;
	models?: string[] | null;
	forecast_model_ids?: string[] | null;
	init_source?: string;
	init_time?: string;
	cadence_kind?: CadenceKind | null;
	cadence_weekdays?: number[] | null;
	lead_day?: number;
	season?: SeasonWindow | null;
	season_year?: number | null;
	start_date?: string | null;
	end_date?: string | null;
	params?: ForecastParams;
};

export type ForecastSchedulePreviewOut = {
	is_blend: boolean;
	cadence_kind: CadenceKind;
	cadence_weekdays: number[];
	cadence_description: string;
	lead_day: number;
	init_source: string;
	init_time: string;
	start_date: string;
	end_date: string | null;
	first_issue_date: string | null;
	first_due_at: string | null;
	resource_estimate: ForecastScheduleResourceEstimate;
};

export type ForecastScheduleCreate = ForecastSchedulePreviewRequest & {
	name?: string | null;
	workspace_id?: string | null;
};

export type ForecastScheduleUpdate = {
	name?: string | null;
	status?: 'active' | 'paused';
	end_date?: string | null;
	clear_end_date?: boolean;
	cadence_kind?: CadenceKind | null;
	cadence_weekdays?: number[] | null;
	lead_day?: number | null;
};

export type ForecastScheduleOut = {
	id: string;
	user_id: string;
	workspace_id: string | null;
	name: string;
	status: ForecastScheduleStatus;
	source_forecast_id: string | null;
	blend_id: string | null;
	model_source_ids: string[] | null;
	init_source: string;
	init_time: string;
	cadence_kind: CadenceKind;
	cadence_weekdays: number[] | null;
	cadence_description?: string;
	lead_day: number;
	season_window?: SeasonWindow | null;
	season_year: number | null;
	start_date: string;
	end_date: string | null;
	params?: ForecastParams;
	next_issue_date: string | null;
	next_due_at: string | null;
	active_job_id: string | null;
	last_job_id: string | null;
	last_run_issue_date: string | null;
	last_checked_at: string | null;
	waiting_since: string | null;
	waiting_reason: string | null;
	last_error: string | null;
	consecutive_failures: number;
	created_at: string;
	updated_at: string;
	resource_estimate?: ForecastScheduleResourceEstimate | null;
};

export type ForecastScheduleRunNowOut = {
	schedule: ForecastScheduleOut;
	forecast: Forecast;
};

export async function previewForecastSchedule(
	body: ForecastSchedulePreviewRequest
): Promise<ForecastSchedulePreviewOut> {
	return request<ForecastSchedulePreviewOut>('/forecast-schedules/preview', {
		method: 'POST',
		body: JSON.stringify(body)
	});
}

export async function createForecastSchedule(
	body: ForecastScheduleCreate
): Promise<ForecastScheduleOut> {
	return request<ForecastScheduleOut>('/forecast-schedules', {
		method: 'POST',
		body: JSON.stringify(body)
	});
}

export async function listForecastSchedules(workspaceId?: string): Promise<ForecastScheduleOut[]> {
	const query = workspaceId ? `?workspace_id=${encodeURIComponent(workspaceId)}` : '';
	return request<ForecastScheduleOut[]>(`/forecast-schedules${query}`);
}

export async function getForecastSchedule(id: string): Promise<ForecastScheduleOut> {
	return request<ForecastScheduleOut>(`/forecast-schedules/${encodeURIComponent(id)}`);
}

export async function updateForecastSchedule(
	id: string,
	body: ForecastScheduleUpdate
): Promise<ForecastScheduleOut> {
	return request<ForecastScheduleOut>(`/forecast-schedules/${encodeURIComponent(id)}`, {
		method: 'PATCH',
		body: JSON.stringify(body)
	});
}

export async function deleteForecastSchedule(id: string): Promise<void> {
	await request<void>(`/forecast-schedules/${encodeURIComponent(id)}`, {
		method: 'DELETE'
	});
}

export async function runForecastScheduleNow(
	id: string,
	force = false
): Promise<ForecastScheduleRunNowOut> {
	return request<ForecastScheduleRunNowOut>(
		`/forecast-schedules/${encodeURIComponent(id)}/run-now`,
		{
			method: 'POST',
			body: JSON.stringify({ force })
		}
	);
}
