import { fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import ForecastForm from '../src/lib/components/forecast-setup/ForecastForm.svelte';
import ScheduleList from '../src/lib/components/forecast-setup/ScheduleList.svelte';
import {
	buildScheduleCreateRequest,
	canSubmitSchedule,
	defaultSeasonDates,
	formatCadenceSummary,
	scheduleDisplayStatus
} from '../src/lib/components/forecast-setup/schedule-helpers';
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

function makeSchedule(overrides: Partial<ForecastScheduleOut> = {}): ForecastScheduleOut {
	return {
		id: 'sched-1',
		user_id: 'user-1',
		workspace_id: 'ws-1',
		name: 'Kiremt 2026 — Ethiopia Blend',
		status: 'active',
		source_forecast_id: null,
		blend_id: 'blend-1',
		model_source_ids: null,
		init_source: 'gfs',
		init_time: '00',
		cadence_kind: 'blend',
		cadence_weekdays: [0, 3],
		lead_day: 45,
		season_year: 2026,
		start_date: '2026-05-01',
		end_date: '2026-07-31',
		next_issue_date: '2026-05-14',
		next_due_at: '2026-05-14T04:00:00Z',
		active_job_id: null,
		last_job_id: 'job-123',
		last_run_issue_date: '2026-05-11',
		last_checked_at: null,
		waiting_since: null,
		waiting_reason: null,
		last_error: null,
		consecutive_failures: 0,
		created_at: '2026-05-01T00:00:00Z',
		updated_at: '2026-05-11T05:00:00Z',
		...overrides
	};
}

describe('schedule-helpers', () => {
	it('derives display status including Waiting for data', () => {
		expect(scheduleDisplayStatus(makeSchedule())).toEqual({ label: 'Active', tone: 'active' });
		expect(
			scheduleDisplayStatus(
				makeSchedule({ waiting_reason: 'Waiting for GFS 2026-05-14 00Z init data' })
			)
		).toEqual({ label: 'Waiting for data', tone: 'waiting' });
		expect(scheduleDisplayStatus(makeSchedule({ status: 'paused' }))).toEqual({
			label: 'Paused',
			tone: 'paused'
		});
		expect(scheduleDisplayStatus(makeSchedule({ status: 'completed' }))).toEqual({
			label: 'Completed',
			tone: 'completed'
		});
		expect(scheduleDisplayStatus(makeSchedule({ status: 'failed' }))).toEqual({
			label: 'Failed',
			tone: 'failed'
		});
	});

	it('formats cadence summaries for blend and standalone schedules', () => {
		expect(formatCadenceSummary(makeSchedule())).toBe(
			'Blend cadence (Mon, Thu) · 45-day rollout · GFS 00Z'
		);
		expect(
			formatCadenceSummary(
				makeSchedule({
					cadence_kind: 'daily',
					cadence_weekdays: null,
					lead_day: 30,
					init_source: 'ifs',
					init_time: '12'
				})
			)
		).toBe('Daily · 30-day rollout · IFS 12Z');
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

	it('validates and builds standalone schedule requests', () => {
		const fields = {
			targetKind: 'standalone' as const,
			name: 'Daily AIFS',
			blendId: '',
			modelNames: [],
			standaloneModelIds: ['aifs'],
			initSource: 'gfs',
			initTime: '00',
			cadenceKind: 'weekdays' as const,
			cadenceWeekdays: [4, 0],
			leadDay: 30,
			startDate: '2026-05-01',
			endDate: '2026-07-01',
			runUntilPaused: true,
			seasonYear: undefined,
			workspaceId: 'ws-42',
			seasonWindow: null
		};
		expect(canSubmitSchedule(fields, 0)).toBe(true);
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
});

describe('ScheduleList', () => {
	beforeEach(() => {
		vi.clearAllMocks();
	});

	it('renders waiting banner, error banner, and disables Update Now while in flight', () => {
		const waiting = makeSchedule({
			id: 'sched-wait',
			waiting_reason: 'Waiting for GFS 2026-05-14 00Z initialization data',
			last_checked_at: '2026-05-14T14:05:00Z'
		});
		const running = makeSchedule({
			id: 'sched-run',
			name: 'Running Schedule',
			active_job_id: 'job-running',
			last_error: 'Previous attempt timed out'
		});

		render(ScheduleList, { props: { schedules: [waiting, running] } });

		expect(screen.getByText('Waiting for data')).toBeTruthy();
		expect(screen.getByText(/Waiting for GFS 2026-05-14 00Z/)).toBeTruthy();
		expect(screen.getByText(/Previous attempt timed out/)).toBeTruthy();
		const runningBtn = screen.getByRole('button', { name: 'Running…' }) as HTMLButtonElement;
		expect(runningBtn.disabled).toBe(true);
	});

	it('triggers Update Now, Pause/Resume, Delete, and Last run link', async () => {
		const onChanged = vi.fn();
		const onOpenJob = vi.fn();
		const schedule = makeSchedule();
		apiMocks.runForecastScheduleNow.mockRejectedValueOnce(
			new ApiError(409, 'GFS 2026-05-14 00Z init data is not available yet.', '409')
		);
		apiMocks.updateForecastSchedule.mockResolvedValueOnce(makeSchedule({ status: 'paused' }));
		apiMocks.deleteForecastSchedule.mockResolvedValueOnce(undefined);
		const confirmSpy = vi.spyOn(window, 'confirm').mockReturnValue(true);

		render(ScheduleList, { props: { schedules: [schedule], onChanged, onOpenJob } });

		await fireEvent.click(screen.getByRole('button', { name: /Last run/ }));
		expect(onOpenJob).toHaveBeenCalledWith('job-123');

		await fireEvent.click(screen.getByRole('button', { name: 'Update Now' }));
		await waitFor(() => {
			expect(screen.getByText('GFS 2026-05-14 00Z init data is not available yet.')).toBeTruthy();
		});

		await fireEvent.click(screen.getByRole('button', { name: 'Pause' }));
		await waitFor(() => {
			expect(apiMocks.updateForecastSchedule).toHaveBeenCalledWith('sched-1', { status: 'paused' });
			expect(onChanged).toHaveBeenCalledTimes(1);
		});

		await fireEvent.click(screen.getByRole('button', { name: 'Delete' }));
		await waitFor(() => {
			expect(apiMocks.deleteForecastSchedule).toHaveBeenCalledWith('sched-1');
			expect(onChanged).toHaveBeenCalledTimes(2);
		});
		confirmSpy.mockRestore();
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

	beforeEach(() => {
		vi.clearAllMocks();
	});

	it('hides mode toggle when forecastSchedulingEnabled is false', () => {
		render(ForecastForm, {
			props: {
				blends,
				forecastModels,
				initSources,
				onSubmitted: vi.fn(),
				onCancel: vi.fn()
			}
		});
		expect(screen.queryByRole('radio', { name: 'Schedule automatic updates' })).toBeNull();
	});

	it('previews GPU warning without blocking and creates a workspace-scoped schedule', async () => {
		const previewOut: ForecastSchedulePreviewOut = {
			is_blend: true,
			cadence_kind: 'blend',
			cadence_weekdays: [0, 3],
			cadence_description: 'Blend cadence (Mon, Thu)',
			lead_day: 45,
			init_source: 'gfs',
			init_time: '00',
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

		render(ForecastForm, {
			props: {
				blends,
				forecastModels,
				initSources,
				startBlendId: 'blend-1',
				startModelNames: ['AIFS'],
				forecastSchedulingEnabled: true,
				workspaceId: 'ws-1',
				onSubmitted: vi.fn(),
				onScheduleCreated,
				onCancel: vi.fn()
			}
		});

		await fireEvent.click(screen.getByRole('radio', { name: 'Schedule automatic updates' }));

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
			expect(onScheduleCreated).toHaveBeenCalledWith(created);
		});
	});
});
