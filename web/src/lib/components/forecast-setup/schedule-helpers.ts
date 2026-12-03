/**
 * Pure formatting and request-building helpers for forecast schedules.
 */
import type {
	CadenceKind,
	ForecastScheduleCreate,
	ForecastScheduleOut,
	ForecastSchedulePreviewRequest
} from '$lib/api/forecast-schedules';
import type { SeasonWindow } from '$lib/api/workspace-settings';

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

export type ScheduleBadgeTone = 'active' | 'waiting' | 'paused' | 'completed' | 'failed';

export function scheduleDisplayStatus(schedule: ForecastScheduleOut): {
	label: string;
	tone: ScheduleBadgeTone;
} {
	if (schedule.status === 'active' && schedule.waiting_reason) {
		return { label: 'Waiting for data', tone: 'waiting' };
	}
	switch (schedule.status) {
		case 'active':
			return { label: 'Active', tone: 'active' };
		case 'paused':
			return { label: 'Paused', tone: 'paused' };
		case 'completed':
			return { label: 'Completed', tone: 'completed' };
		case 'failed':
			return { label: 'Failed', tone: 'failed' };
	}
}

function weekdayNames(weekdays: number[] | null | undefined): string {
	if (!weekdays || weekdays.length === 0) return '';
	const sorted = [...new Set(weekdays)].sort((a, b) => a - b);
	return sorted
		.map((day) => WEEKDAY_OPTIONS.find((opt) => opt.value === day)?.short ?? String(day))
		.join(', ');
}

export function formatCadenceSummary(
	schedule: Pick<
		ForecastScheduleOut,
		'cadence_kind' | 'cadence_weekdays' | 'lead_day' | 'init_source' | 'init_time'
	>
): string {
	const days = weekdayNames(schedule.cadence_weekdays);
	let cadence: string;
	switch (schedule.cadence_kind) {
		case 'blend':
			cadence = days ? `Blend cadence (${days})` : 'Blend cadence';
			break;
		case 'daily':
			cadence = 'Daily';
			break;
		case 'weekly':
			cadence = days ? `Weekly (${days})` : 'Weekly';
			break;
		case 'weekdays':
			cadence = days || 'Custom weekdays';
			break;
	}
	const source = (schedule.init_source || 'gfs').toUpperCase();
	const initTime = schedule.init_time ? `${schedule.init_time}Z` : '00Z';
	return `${cadence} · ${schedule.lead_day}-day rollout · ${source} ${initTime}`;
}

export function formatScheduleDate(iso: string | null | undefined): string {
	if (!iso) return '—';
	return iso.slice(0, 10);
}

/**
 * Default start and end ISO dates (YYYY-MM-DD) for a schedule form.
 * Uses the workspace's season window when available, otherwise today through +90 days.
 */
export function defaultSeasonDates(
	seasonWindow: SeasonWindow | null | undefined,
	now: Date = new Date()
): { startDate: string; endDate: string } {
	const year = now.getUTCFullYear();
	if (seasonWindow?.onset_search_start && seasonWindow?.last_issue_date) {
		const startMmDd = seasonWindow.onset_search_start;
		const endMmDd = seasonWindow.last_issue_date;
		const endYear = endMmDd < startMmDd ? year + 1 : year;
		return {
			startDate: `${year}-${startMmDd}`,
			endDate: `${endYear}-${endMmDd}`
		};
	}
	const startDate = now.toISOString().slice(0, 10);
	const end = new Date(now.getTime() + 90 * 24 * 60 * 60 * 1000);
	return {
		startDate,
		endDate: end.toISOString().slice(0, 10)
	};
}

export type ScheduleFormFields = {
	targetKind: 'blend' | 'standalone';
	name: string;
	blendId: string;
	modelNames: string[];
	standaloneModelIds: string[];
	initSource: string;
	initTime: string;
	cadenceKind: Exclude<CadenceKind, 'blend'>;
	cadenceWeekdays: number[];
	leadDay: number;
	startDate: string;
	endDate: string;
	runUntilPaused: boolean;
	seasonYear: number | undefined;
	workspaceId?: string | null;
	seasonWindow?: SeasonWindow | null;
};

export function canSubmitSchedule(fields: ScheduleFormFields, unlinkedCount: number): boolean {
	if (!fields.startDate.trim()) return false;
	if (!fields.runUntilPaused && fields.endDate && fields.endDate < fields.startDate) return false;
	if (fields.targetKind === 'blend') {
		return fields.blendId !== '' && fields.modelNames.length > 0 && unlinkedCount === 0;
	}
	if (fields.standaloneModelIds.length === 0) return false;
	if (
		(fields.cadenceKind === 'weekly' || fields.cadenceKind === 'weekdays') &&
		fields.cadenceWeekdays.length === 0
	) {
		return false;
	}
	return fields.leadDay >= 1 && fields.leadDay <= 45;
}

export function buildSchedulePreviewRequest(
	fields: ScheduleFormFields
): ForecastSchedulePreviewRequest {
	const isBlend = fields.targetKind === 'blend';
	const initTime = fields.initTime.trim() || '00';
	const initSource = fields.initSource.trim() || 'gfs';
	const endDate = !isBlend && fields.runUntilPaused ? null : fields.endDate.trim() || null;

	return {
		...(isBlend
			? {
					blend_id: fields.blendId,
					cadence_kind: 'blend',
					lead_day: 45
				}
			: {
					models: fields.standaloneModelIds,
					cadence_kind: fields.cadenceKind,
					cadence_weekdays:
						fields.cadenceKind === 'daily'
							? null
							: [...fields.cadenceWeekdays].sort((a, b) => a - b),
					lead_day: fields.leadDay
				}),
		init_source: initSource,
		init_time: initTime,
		start_date: fields.startDate.trim(),
		end_date: endDate,
		...(fields.seasonWindow ? { season: fields.seasonWindow } : {}),
		...(fields.seasonYear != null && !Number.isNaN(fields.seasonYear)
			? { season_year: fields.seasonYear }
			: {}),
		params: {
			init_source: initSource,
			init_time: initTime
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
