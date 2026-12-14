// ---- Forecast Schedules ------------------------------------------------------
// Types bound to the generated OpenAPI schema (api-types.gen.ts).
import type { components } from '../api-types.gen';
import { request } from './core';

type Schemas = components['schemas'];

export type ForecastScheduleOut = Schemas['ScheduleOut'];
export type ForecastScheduleStatus = ForecastScheduleOut['status'];
export type CadenceKind = ForecastScheduleOut['cadence_kind'];
export type ForecastScheduleResourceEstimate = Schemas['ResourceEstimate'];
export type ForecastSchedulePreviewRequest = Schemas['SchedulePreviewRequest'];
export type ForecastSchedulePreviewOut = Schemas['SchedulePreviewOut'];
export type ForecastScheduleCreate = Schemas['ScheduleCreateRequest'];
export type ForecastScheduleUpdate = Schemas['ScheduleUpdateRequest'];
export type ForecastScheduleRunNowOut = Schemas['RunNowOut'];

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
