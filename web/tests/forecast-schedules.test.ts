import { fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import ForecastForm from '../src/lib/components/forecast-setup/ForecastForm.svelte';
import ScheduleCard from '../src/lib/components/forecast-setup/ScheduleCard.svelte';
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
import {
	SCHEDULING_CONTEXT,
	type ForecastScheduling
} from '../src/lib/components/forecast-setup/scheduling-context';
import {
	ApiError,
	type Blend,
	type ForecastModel,
	type ForecastScheduleOut,
	type ForecastSchedulePreviewOut,
	type InitSource
} from '../src/lib/api';

const apiMocks = vi.hoisted(() => ({
	createForecast: vi.fn(),
	createForecastSchedule: vi.fn(),
	previewForecastSchedule: vi.fn(),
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
		...overrides
	};
}

describe('schedule-helpers', () => {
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
					onset_search_start: '05-01',
					reference_onset: '06-01',
					last_issue_date: '07-31'
				},
				now
			)
		).toEqual({ startDate: '2026-05-01', endDate: '2026-07-31' });

		expect(
			defaultSeasonDates(
				{
					name: 'Austral',
					onset_search_start: '11-01',
					reference_onset: '12-01',
					last_issue_date: '02-15'
				},
				now
			)
		).toEqual({ startDate: '2026-11-01', endDate: '2027-02-15' });
	});

	it('builds an open-ended standalone schedule request', () => {
		const fields = {
			...settings({ noEndDate: true }),
			targetKind: 'standalone' as const,
			blendId: '',
			modelNames: [],
			standaloneModelIds: ['aifs'],
			initSource: 'gfs',
			startDate: '2026-05-01',
			seasonYear: undefined,
			workspaceId: 'ws-42',
			seasonWindow: null
		};
		expect(canSubmitSchedule(fields, 0)).toBe(true);
		expect(canSubmitSchedule({ ...fields, cadenceWeekdays: [] }, 0)).toBe(false);
		expect(buildScheduleCreateRequest(fields)).toMatchObject({
			name: 'Daily AIFS',
			workspace_id: 'ws-42',
			models: ['aifs'],
			cadence_kind: 'weekdays',
			cadence_weekdays: [0, 4],
			lead_day: 30,
			start_date: '2026-05-01',
			end_date: null
		});
	});

	it('changes a standalone schedule cadence and clears its end date', () => {
		expect(buildScheduleUpdate(settings({ noEndDate: true }), false)).toEqual({
			name: 'Daily AIFS',
			cadence_kind: 'weekdays',
			cadence_weekdays: [0, 4],
			lead_day: 30,
			end_date: null
		});
	});

	it('keeps a blend schedule on its cadence and clears an emptied end date', () => {
		expect(buildScheduleUpdate(settings({ endDate: '' }), true)).toEqual({
			name: 'Daily AIFS',
			end_date: null
		});
		expect(buildScheduleUpdate(settings({ noEndDate: true }), true)).toEqual({
			name: 'Daily AIFS',
			end_date: '2026-07-01'
		});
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

describe('ScheduleCard', () => {
	it('shows why a schedule is waiting and that an update is in flight', () => {
		render(ScheduleCard, {
			props: {
				schedule: makeSchedule({
					waiting_reason: 'Waiting for GFS 2026-05-14 00Z initialization data',
					active_job_id: 'job-running',
					last_error: 'Previous attempt timed out'
				})
			}
		});

		expect(screen.getByText('Waiting for data')).toBeTruthy();
		expect(screen.getByText(/Waiting for GFS 2026-05-14 00Z/)).toBeTruthy();
		expect(screen.getByText(/Previous attempt timed out/)).toBeTruthy();
		const running = screen.getByRole('button', { name: 'Running…' }) as HTMLButtonElement;
		expect(running.disabled).toBe(true);
	});
});

describe('ForecastForm scheduling mode', () => {
	const blends: Blend[] = [
		{
			id: 'blend-1',
			name: 'Ethiopia Blend',
			status: 'complete',
			model_names: ['AIFS'],
			forecast_models: { AIFS: 'aifs' },
			created_at: '2026-01-01T00:00:00Z'
		}
	];
	const forecastModels: ForecastModel[] = [
		{ id: 'aifs', display_name: 'ECMWF AIFS', resolution_deg: 0.25, description: 'AIFS' }
	];
	const initSources: InitSource[] = [{ id: 'gfs', display_name: 'GFS' }];

	function schedulingIn(workspaceId: string): ForecastScheduling {
		return { enabled: true, schedules: [], workspaceId, refresh: vi.fn(async () => {}) };
	}

	beforeEach(() => {
		vi.clearAllMocks();
	});

	it('offers only a single run where scheduling is not available', () => {
		render(ForecastForm, {
			props: {
				blends,
				forecastModels,
				initSources,
				onSubmitted: vi.fn(),
				onCancel: vi.fn()
			}
		});
		expect(screen.queryByRole('tab', { name: 'Schedule automatic updates' })).toBeNull();
	});

	it('previews GPU warning without blocking and creates a workspace-scoped schedule', async () => {
		const previewOut: ForecastSchedulePreviewOut = {
			is_blend: true,
			cadence_kind: 'blend',
			cadence_weekdays: [0, 3],
			cadence_description: 'Follows blend cadence (Mon & Thu), 45-day rollout',
			lead_day: 45,
			init_source: 'gfs',
			start_date: '2026-05-01',
			end_date: '2026-07-31',
			first_issue_date: '2026-05-04',
			first_due_at: '2026-05-04T04:00:00Z',
			resource_estimate: {
				gpu_minutes_per_run: 18,
				runs_per_week: 2,
				gpu_hours_per_week: 2.4,
				remaining_runs: 26,
				total_gpu_hours: 7.8,
				is_heavy: true,
				warning: 'Heavy local GPU load: ~2.4 GPU-hours/week.'
			}
		};
		const created = makeSchedule();
		apiMocks.previewForecastSchedule.mockResolvedValue(previewOut);
		apiMocks.createForecastSchedule.mockResolvedValue(created);
		const onScheduleCreated = vi.fn();
		const scheduling = schedulingIn('ws-1');

		render(ForecastForm, {
			props: {
				blends,
				forecastModels,
				initSources,
				startBlendId: 'blend-1',
				startModelNames: ['AIFS'],
				onSubmitted: vi.fn(),
				onScheduleCreated,
				onCancel: vi.fn()
			},
			context: new Map([[SCHEDULING_CONTEXT, scheduling]])
		});

		await fireEvent.click(screen.getByRole('tab', { name: 'Schedule automatic updates' }));

		expect(screen.getByText(/Blend cadence locked:/)).toBeTruthy();

		await waitFor(() => {
			expect(screen.getByText(/Heavy local GPU load: ~2.4 GPU-hours\/week\./)).toBeTruthy();
		});

		const submitBtn = screen.getByRole('button', { name: 'Create schedule' }) as HTMLButtonElement;
		expect(submitBtn.disabled).toBe(false);
		await fireEvent.click(submitBtn);

		await waitFor(() => {
			expect(apiMocks.createForecastSchedule).toHaveBeenCalledWith(
				expect.objectContaining({
					blend_id: 'blend-1',
					workspace_id: 'ws-1',
					cadence_kind: 'blend',
					lead_day: 45
				})
			);
			expect(scheduling.refresh).toHaveBeenCalled();
			expect(onScheduleCreated).toHaveBeenCalledWith(created);
		});
	});
});
