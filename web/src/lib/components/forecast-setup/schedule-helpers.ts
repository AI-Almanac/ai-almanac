/**
 * Pure formatting and request-building helpers for forecast schedules.
 */
import type {
	CadenceKind,
	ForecastScheduleCreate,
	ForecastScheduleOut,
	ForecastSchedulePreviewRequest,
	ForecastScheduleUpdate
} from '#lib/api/forecast-schedules.js';
import type { SeasonWindow } from '#lib/api/workspace-settings.js';
import { formatDay } from '#lib/format/dates.js';
import type { DataSource } from '#lib/api/data-sources.js';
import type { ForecastModel } from '#lib/api/forecasts.js';
import type { FocusAreaValue } from '#lib/api/jobs.js';
import { crossesNewYear, seasonStartYearOn } from '#lib/workspace/season-form.js';
import { chosenExtent, type ForecastCoverage, type ForecastExtent } from './forecast-form';

export type WeekdayOption = {
	/** Python weekday: 0 = Mon .. 6 = Sun. */
	value: number;
	short: string;
	label: string;
};

export const WEEKDAY_OPTIONS: readonly WeekdayOption[] = [
	{ value: 0, short: 'Mon', label: 'Monday' },
	{ value: 1, short: 'Tue', label: 'Tuesday' },
	{ value: 2, short: 'Wed', label: 'Wednesday' },
	{ value: 3, short: 'Thu', label: 'Thursday' },
	{ value: 4, short: 'Fri', label: 'Friday' },
	{ value: 5, short: 'Sat', label: 'Saturday' },
	{ value: 6, short: 'Sun', label: 'Sunday' }
];

export const ROLLOUT_DAY_OPTIONS = [15, 30, 45] as const;

/** Blend schedules always roll out the blend's full horizon. */
const BLEND_LEAD_DAY = 45;

export type StandaloneCadence = Exclude<CadenceKind, 'blend'>;

export type ScheduleTone = 'active' | 'waiting' | 'paused' | 'completed';

export type ScheduleDisplayStatus = {
	label: string;
	/** For tight spaces such as the products list. */
	short: string;
	tone: ScheduleTone;
};

export function scheduleDisplayStatus(schedule: ForecastScheduleOut): ScheduleDisplayStatus {
	if (schedule.status === 'active' && schedule.waiting_reason) {
		return { label: 'Waiting for data', short: 'Waiting', tone: 'waiting' };
	}
	switch (schedule.status) {
		case 'active':
			return { label: 'Active', short: 'Active', tone: 'active' };
		case 'paused':
			return { label: 'Paused', short: 'Paused', tone: 'paused' };
		case 'completed':
			return schedule.last_error
				? { label: 'Ended with an error', short: 'Ended', tone: 'completed' }
				: { label: 'Completed', short: 'Done', tone: 'completed' };
	}
}

/** The server's cadence wording plus where each run starts from, e.g. "Daily, 30-day rollout · GFS". */
export function scheduleCadenceLine(
	schedule: Pick<ForecastScheduleOut, 'cadence_description' | 'init_source'>
): string {
	return `${schedule.cadence_description} using\u00a0${schedule.init_source.toUpperCase()}`;
}

export function formatScheduleDay(iso: string | null | undefined): string {
	return iso ? formatDay(iso) : '—';
}

/** The schedule that keeps one of these forecast jobs up to date, if any. */
export function scheduleForJobs(
	schedules: readonly ForecastScheduleOut[],
	jobIds: readonly string[]
): ForecastScheduleOut | null {
	const ids = new Set(jobIds);
	return (
		schedules.find(
			(s) =>
				(s.last_job_id != null && ids.has(s.last_job_id)) ||
				(s.source_forecast_id != null && ids.has(s.source_forecast_id))
		) ?? null
	);
}

/**
 * Default start and end ISO dates (YYYY-MM-DD) for a schedule form.
 * Uses the workspace's season window when available, otherwise today through +90 days.
 */
export function defaultSeasonDates(
	seasonWindow: SeasonWindow | null | undefined,
	now: Date = new Date(),
	seasonYear?: number
): { startDate: string; endDate: string } {
	if (seasonWindow) {
		const year = seasonYear ?? seasonStartYearOn(seasonWindow, now);
		const endYear = crossesNewYear(seasonWindow) ? year + 1 : year;
		return {
			startDate: `${year}-${seasonWindow.starts}`,
			endDate: `${endYear}-${seasonWindow.ends}`
		};
	}
	if (seasonYear != null) {
		return { startDate: `${seasonYear}-01-01`, endDate: `${seasonYear}-12-31` };
	}
	const startDate = now.toISOString().slice(0, 10);
	const end = new Date(now.getTime() + 90 * 24 * 60 * 60 * 1000);
	return {
		startDate,
		endDate: end.toISOString().slice(0, 10)
	};
}

/** How often a standalone schedule runs, how far it rolls out, and until when. */
export type ScheduleCadence = {
	cadenceKind: StandaloneCadence;
	cadenceWeekdays: number[];
	leadDay: number;
	endDate: string;
	noEndDate: boolean;
};

function needsWeekdays(kind: StandaloneCadence): boolean {
	return kind === 'weekly' || kind === 'weekdays';
}

/** The weekdays kept when the cadence changes: weekly runs on one day, custom on at least one. */
export function weekdaysForCadence(kind: StandaloneCadence, weekdays: number[]): number[] {
	if (kind === 'weekly') return [weekdays[0] ?? 0];
	if (kind === 'weekdays' && weekdays.length === 0) return [0, 3];
	return weekdays;
}

export function toggleWeekday(kind: StandaloneCadence, weekdays: number[], day: number): number[] {
	if (kind === 'weekly') return [day];
	return weekdays.includes(day)
		? weekdays.filter((d) => d !== day)
		: [...weekdays, day].sort((a, b) => a - b);
}

/** The end date a schedule asks for; blend schedules always keep theirs. */
function chosenEndDate(cadence: ScheduleCadence, isBlend: boolean): string {
	return isBlend || !cadence.noEndDate ? cadence.endDate.trim() : '';
}

export function cadenceValid(
	cadence: ScheduleCadence,
	startDate: string,
	isBlend: boolean
): boolean {
	const endDate = chosenEndDate(cadence, isBlend);
	if ((isBlend || !cadence.noEndDate) && (!endDate || endDate < startDate)) return false;
	if (isBlend) return true;
	if (needsWeekdays(cadence.cadenceKind) && cadence.cadenceWeekdays.length === 0) return false;
	return cadence.leadDay >= 1 && cadence.leadDay <= BLEND_LEAD_DAY;
}

function cadenceRequest(cadence: ScheduleCadence) {
	return {
		cadence_kind: cadence.cadenceKind,
		cadence_weekdays:
			cadence.cadenceKind === 'daily' ? null : [...cadence.cadenceWeekdays].sort((a, b) => a - b),
		lead_day: cadence.leadDay
	};
}

export type ScheduleFormFields = ScheduleCadence & {
	targetKind: 'blend' | 'standalone';
	name: string;
	blendId: string;
	modelNames: string[];
	standaloneModelIds: string[];
	/** Where a schedule without a blend covers; unused by a blend. */
	extent: ForecastExtent | null;
	initSource: string;
	startDate: string;
	seasonYear: number | undefined;
	workspaceId?: string | null;
	seasonWindow?: SeasonWindow | null;
};

export function canSubmitSchedule(fields: ScheduleFormFields, unlinkedCount: number): boolean {
	const isBlend = fields.targetKind === 'blend';
	const startDate = fields.startDate.trim();
	if (!startDate || !cadenceValid(fields, startDate, isBlend)) return false;
	return isBlend
		? fields.blendId !== '' && fields.modelNames.length > 0 && unlinkedCount === 0
		: fields.standaloneModelIds.length > 0 && fields.extent != null;
}

export function buildSchedulePreviewRequest(
	fields: ScheduleFormFields
): ForecastSchedulePreviewRequest {
	const isBlend = fields.targetKind === 'blend';
	const initSource = fields.initSource.trim() || 'gfs';

	return {
		...(isBlend
			? { blend_id: fields.blendId, cadence_kind: 'blend', lead_day: BLEND_LEAD_DAY }
			: { models: fields.standaloneModelIds, ...cadenceRequest(fields) }),
		init_source: initSource,
		start_date: fields.startDate.trim(),
		end_date: chosenEndDate(fields, isBlend) || null,
		...(fields.seasonWindow ? { season: fields.seasonWindow } : {}),
		...(fields.seasonYear != null && !Number.isNaN(fields.seasonYear)
			? { season_year: fields.seasonYear }
			: {}),
		params: {
			init_source: initSource,
			...(!isBlend && fields.extent ? { extent: fields.extent } : {})
		}
	};
}

export function buildScheduleCreateRequest(fields: ScheduleFormFields): ForecastScheduleCreate {
	const preview = buildSchedulePreviewRequest(fields);
	const trimmedName = fields.name.trim();
	return {
		...preview,
		...(trimmedName ? { name: trimmedName } : {}),
		...(fields.workspaceId ? { workspace_id: fields.workspaceId } : {})
	};
}

/** What each later run forecasts: its models, where it starts from, and the area it covers. */
export type ScheduleForecast = {
	modelIds: string[];
	initSource: string;
	/** Null for a schedule saved without an area: each model archive covers its own. */
	coverage: ForecastCoverage | null;
};

/** A schedule model that is a registered archive, not a live model from the list. */
export type RegisteredModel = {
	id: string;
	name: string;
	/** The live model the archive is linked to, which decides where it can start from. */
	modelId: string | null;
};

/** The schedule's models that the live model list doesn't name, so they can still be shown. */
export function registeredModelsOf(
	modelIds: readonly string[],
	forecastModels: readonly ForecastModel[],
	sources: readonly DataSource[]
): RegisteredModel[] {
	const live = new Set(forecastModels.map((model) => model.id));
	return modelIds
		.filter((id) => !live.has(id))
		.map((id) => {
			const source = sources.find((candidate) => candidate.id === id);
			const linked = source?.metadata?.forecast_model_id;
			return {
				id,
				name: source?.name ?? 'Registered model',
				modelId: typeof linked === 'string' ? linked : null
			};
		});
}

/** What can be changed on an existing schedule. */
export type ScheduleSettings = ScheduleCadence & ScheduleForecast & { name: string };

/** The area a schedule covers now; a blend schedule covers its blend's. */
export function scheduleExtent(schedule: ForecastScheduleOut): ForecastExtent | null {
	return (schedule.params.extent as ForecastExtent | undefined) ?? null;
}

function coverageOf(extent: ForecastExtent | null): ForecastCoverage | null {
	if (extent === null) return null;
	return extent === 'global' ? 'global' : 'study_area';
}

export function scheduleSettingsOf(schedule: ForecastScheduleOut): ScheduleSettings {
	return {
		name: schedule.name,
		cadenceKind: schedule.cadence_kind === 'blend' ? 'weekly' : schedule.cadence_kind,
		cadenceWeekdays: schedule.cadence_weekdays.length > 0 ? [...schedule.cadence_weekdays] : [0],
		leadDay: schedule.lead_day,
		endDate: schedule.end_date ?? '',
		noEndDate: !schedule.end_date,
		modelIds: [...(schedule.model_source_ids ?? [])],
		initSource: schedule.init_source,
		coverage: coverageOf(scheduleExtent(schedule))
	};
}

export function scheduleSettingsValid(
	settings: ScheduleSettings,
	startDate: string,
	isBlend: boolean
): boolean {
	if (settings.name.trim() === '' || !cadenceValid(settings, startDate, isBlend)) return false;
	return isBlend || settings.modelIds.length > 0;
}

function sameMembers(a: readonly string[], b: readonly string[]): boolean {
	return a.length === b.length && a.every((item) => b.includes(item));
}

/**
 * Only what changed, so saving a new name leaves the forecast as it was. Switching
 * back to the study area takes the workspace's; keeping it keeps the schedule's own.
 */
function forecastChanges(
	settings: ScheduleSettings,
	schedule: ForecastScheduleOut,
	area: FocusAreaValue | null
): Partial<ForecastScheduleUpdate> {
	const before = scheduleSettingsOf(schedule);
	const changes: Partial<ForecastScheduleUpdate> = {};
	if (settings.initSource !== before.initSource) changes.init_source = settings.initSource;
	if (schedule.blend_id) return changes;
	if (!sameMembers(settings.modelIds, before.modelIds)) changes.models = settings.modelIds;
	const extent = settings.coverage ? chosenExtent(settings.coverage, area) : null;
	if (settings.coverage !== before.coverage && extent) changes.extent = extent;
	return changes;
}

/**
 * A blend schedule follows the blend's cadence, models and area, so only its name,
 * end date and initialization data source change. A null end date clears it.
 */
export function buildScheduleUpdate(
	settings: ScheduleSettings,
	schedule: ForecastScheduleOut,
	area: FocusAreaValue | null = null
): ForecastScheduleUpdate {
	const isBlend = Boolean(schedule.blend_id);
	const endDate = chosenEndDate(settings, isBlend);
	return {
		name: settings.name.trim(),
		...(isBlend ? {} : cadenceRequest(settings)),
		end_date: endDate || null,
		...forecastChanges(settings, schedule, area)
	};
}
