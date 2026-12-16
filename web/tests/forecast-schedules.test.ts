import { beforeEach, describe, expect, it, vi } from 'vitest';

import { makeSchedule } from './fixtures/schedules';
import { ScheduleActions } from '../src/lib/components/forecast-setup/schedule-actions.svelte';
import {
	buildScheduleCreateRequest,
	buildScheduleUpdate,
	canSubmitSchedule,
	defaultSeasonDates,
	scheduleDisplayStatus,
	scheduleForJobs,
	type ScheduleSettings
} from '../src/lib/components/forecast-setup/schedule-helpers';
import { ApiError, type ForecastScheduleOut } from '../src/lib/api';

const apiMocks = vi.hoisted(() => ({
	runForecastScheduleNow: vi.fn(),
	updateForecastSchedule: vi.fn(),
	deleteForecastSchedule: vi.fn()
}));

vi.mock('../src/lib/api', async () => {
	const actual = await vi.importActual<typeof import('../src/lib/api')>('../src/lib/api');
	return { ...actual, ...apiMocks };
});

function settings(overrides: Partial<ScheduleSettings> = {}): ScheduleSettings {
	return {
		name: ' Daily AIFS ',
		cadenceKind: 'weekdays',
		cadenceWeekdays: [4, 0],
		leadDay: 30,
		endDate: '2026-07-01',
		noEndDate: false,
		modelIds: ['aifs2', 'fuxi'],
		initSource: 'ifs',
		coverage: 'global',
		...overrides
	};
}

const standalone = makeSchedule({
	blend_id: null,
	model_source_ids: ['fuxi', 'aifs2'],
	init_source: 'ifs',
	cadence_kind: 'weekdays',
	params: { extent: 'global' }
});
const blendSchedule = makeSchedule({ init_source: 'ifs' });

describe('schedule-helpers', () => {
	it('distinguishes an ended schedule with an error from a successful finish', () => {
		const completed = makeSchedule({ status: 'completed' });
		expect(scheduleDisplayStatus(completed).short).toBe('Done');
		expect(scheduleDisplayStatus({ ...completed, last_error: 'The run was canceled.' }).short).toBe(
			'Ended'
		);
	});
	it('shows waiting for data ahead of active', () => {
		const status = scheduleDisplayStatus(
			makeSchedule({ waiting_reason: 'Waiting for GFS 2026-05-14 00Z init data' })
		);
		expect(status.tone).toBe('waiting');
	});

	it('finds the schedule behind a forecast by its latest run or its source', () => {
		const fromSource = makeSchedule({ id: 'a', last_job_id: null, source_forecast_id: 'job-9' });
		const fromLastRun = makeSchedule({ id: 'b', last_job_id: 'job-5' });
		expect(scheduleForJobs([fromSource, fromLastRun], ['job-5'])?.id).toBe('b');
		expect(scheduleForJobs([fromSource, fromLastRun], ['job-9'])?.id).toBe('a');
		expect(scheduleForJobs([fromSource, fromLastRun], ['job-1'])).toBeNull();
	});

	it('computes default season dates including cross-year windows', () => {
		const now = new Date('2026-04-10T00:00:00Z');
		expect(
			defaultSeasonDates(
				{
					name: 'Kiremt',
					starts: '05-01',
					ends: '07-31'
				},
				now
			)
		).toEqual({ startDate: '2026-05-01', endDate: '2026-07-31' });

		expect(
			defaultSeasonDates(
				{
					name: 'Austral',
					starts: '11-01',
					ends: '02-15'
				},
				now
			)
		).toEqual({ startDate: '2026-11-01', endDate: '2027-02-15' });

		expect(
			defaultSeasonDates(
				{ name: 'Winter', starts: '12-01', ends: '02-28' },
				new Date('2027-01-15T00:00:00Z')
			)
		).toEqual({ startDate: '2026-12-01', endDate: '2027-02-28' });
	});

	it('uses the selected start year for Kiremt and for seasons that cross New Year', () => {
		const now = new Date('2026-12-16T00:00:00Z');
		const kiremt = { name: 'Kiremt', starts: '05-01', ends: '07-31' };
		expect(defaultSeasonDates(kiremt, now, 2027)).toEqual({
			startDate: '2027-05-01',
			endDate: '2027-07-31'
		});
		expect(
			defaultSeasonDates({ name: 'Winter', starts: '11-01', ends: '02-15' }, now, 2027)
		).toEqual({
			startDate: '2027-11-01',
			endDate: '2028-02-15'
		});
	});

	it('builds an open-ended standalone schedule request', () => {
		const fields = {
			...settings({ noEndDate: true }),
			targetKind: 'standalone' as const,
			blendId: '',
			modelNames: [],
			standaloneModelIds: ['aifs'],
			extent: 'global' as const,
			initSource: 'gfs',
			startDate: '2026-05-01',
			seasonYear: undefined,
			workspaceId: 'ws-42',
			seasonWindow: null
		};
		expect(canSubmitSchedule(fields, 0)).toBe(true);
		expect(canSubmitSchedule({ ...fields, cadenceWeekdays: [] }, 0)).toBe(false);
		expect(canSubmitSchedule({ ...fields, extent: null }, 0)).toBe(false);
		expect(buildScheduleCreateRequest(fields)).toMatchObject({
			name: 'Daily AIFS',
			workspace_id: 'ws-42',
			models: ['aifs'],
			cadence_kind: 'weekdays',
			cadence_weekdays: [0, 4],
			lead_day: 30,
			start_date: '2026-05-01',
			end_date: null,
			params: { init_source: 'gfs', extent: 'global' }
		});
	});

	it('covers the chosen study area on a standalone schedule but not on a blend one', () => {
		const area = { level: 'adm0' as const, units: ['Ethiopia'] };
		const fields = {
			...settings(),
			targetKind: 'standalone' as const,
			blendId: 'blend-1',
			modelNames: ['aifs_eth'],
			standaloneModelIds: ['aifs'],
			extent: area,
			initSource: 'gfs',
			startDate: '2026-05-01',
			seasonYear: undefined
		};
		expect(buildScheduleCreateRequest(fields).params?.extent).toEqual(area);
		expect(
			buildScheduleCreateRequest({ ...fields, targetKind: 'blend' }).params
		).not.toHaveProperty('extent');
	});

	it('changes a standalone schedule cadence and clears its end date', () => {
		expect(buildScheduleUpdate(settings({ noEndDate: true }), standalone)).toEqual({
			name: 'Daily AIFS',
			cadence_kind: 'weekdays',
			cadence_weekdays: [0, 4],
			lead_day: 30,
			end_date: null
		});
	});

	it('keeps a blend schedule on its cadence and clears an emptied end date', () => {
		expect(buildScheduleUpdate(settings({ endDate: '' }), blendSchedule)).toEqual({
			name: 'Daily AIFS',
			end_date: null
		});
		expect(buildScheduleUpdate(settings({ noEndDate: true }), blendSchedule)).toEqual({
			name: 'Daily AIFS',
			end_date: '2026-07-01'
		});
	});

	it('sends only the forecast settings that changed', () => {
		const area = { lat_min: 5, lat_max: 15, lon_min: 30, lon_max: 40 };
		const update = buildScheduleUpdate(
			settings({ modelIds: ['fuxi'], initSource: 'gfs', coverage: 'study_area' }),
			standalone,
			area
		);
		expect(update).toMatchObject({ models: ['fuxi'], init_source: 'gfs', extent: area });

		const unchanged = buildScheduleUpdate(settings(), standalone, area);
		for (const key of ['models', 'init_source', 'extent']) {
			expect(unchanged).not.toHaveProperty(key);
		}
	});

	it('changes only the initialization source of a blend schedule', () => {
		const update = buildScheduleUpdate(
			settings({ modelIds: ['fuxi'], initSource: 'gfs', coverage: 'study_area' }),
			blendSchedule
		);
		expect(update).toEqual({ name: 'Daily AIFS', end_date: '2026-07-01', init_source: 'gfs' });
	});
});

describe('ScheduleActions', () => {
	beforeEach(() => {
		vi.clearAllMocks();
	});

	it('reports why an update could not start, without a refresh', async () => {
		apiMocks.runForecastScheduleNow.mockRejectedValueOnce(
			new ApiError(409, 'GFS 2026-05-14 00Z init data is not available yet.', '409')
		);
		const onChanged = vi.fn();
		const actions = new ScheduleActions(() => makeSchedule(), { onChanged });

		expect(await actions.runNow()).toBe(false);
		expect(actions.feedback).toEqual({
			tone: 'warn',
			message: 'GFS 2026-05-14 00Z init data is not available yet.'
		});
		expect(actions.busy).toBe(false);
		expect(onChanged).not.toHaveBeenCalled();
	});

	it('does not start a second update while one is running', async () => {
		const actions = new ScheduleActions(() => makeSchedule({ active_job_id: 'job-running' }));
		expect(await actions.runNow()).toBe(false);
		expect(apiMocks.runForecastScheduleNow).not.toHaveBeenCalled();
	});

	it('confirms an update started and refreshes', async () => {
		apiMocks.runForecastScheduleNow.mockResolvedValueOnce({});
		const onChanged = vi.fn();
		const actions = new ScheduleActions(() => makeSchedule(), { onChanged });

		expect(await actions.runNow()).toBe(true);
		expect(actions.feedback).toEqual({ tone: 'info', message: 'Forecast update started.' });
		expect(onChanged).toHaveBeenCalledOnce();
	});

	it('pauses an active schedule and resumes a paused one', async () => {
		apiMocks.updateForecastSchedule.mockResolvedValue(makeSchedule());
		let schedule = makeSchedule();
		const actions = new ScheduleActions(() => schedule);

		await actions.togglePause();
		expect(apiMocks.updateForecastSchedule).toHaveBeenLastCalledWith('sched-1', {
			status: 'paused'
		});
		schedule = makeSchedule({ status: 'paused' });
		await actions.togglePause();
		expect(apiMocks.updateForecastSchedule).toHaveBeenLastCalledWith('sched-1', {
			status: 'active'
		});
	});

	it('deletes only once the user confirms', async () => {
		apiMocks.deleteForecastSchedule.mockResolvedValue(undefined);
		let answer = false;
		const actions = new ScheduleActions(() => makeSchedule(), { confirm: () => answer });

		expect(await actions.remove()).toBe(false);
		expect(apiMocks.deleteForecastSchedule).not.toHaveBeenCalled();
		answer = true;
		expect(await actions.remove()).toBe(true);
		expect(apiMocks.deleteForecastSchedule).toHaveBeenCalledWith('sched-1');
	});
});
