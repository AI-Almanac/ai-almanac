// @vitest-environment jsdom
import { fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { WorkspaceJob } from '../src/lib/api';

const api = vi.hoisted(() => ({
	listBlends: vi.fn(),
	getForecastModels: vi.fn(),
	getInitSources: vi.fn(),
	createForecast: vi.fn(),
	checkForecast: vi.fn(),
	createForecastSchedule: vi.fn(),
	previewForecastSchedule: vi.fn()
}));
vi.mock('../src/lib/api', async () => {
	const actual = await vi.importActual<typeof import('../src/lib/api')>('../src/lib/api');
	return { ...actual, ...api };
});

import { SCHEDULING_CONTEXT } from '../src/lib/components/forecast-setup/scheduling-context';
import NewForecastPanel from '../src/lib/components/workspace/NewForecastPanel.svelte';
import { workspaceJob } from './fixtures/workspace';

const blendJobs = [
	workspaceJob({ id: 'blend-1', job_type: 'blend', created_at: '2026-09-01T00:00:00Z' }),
	workspaceJob({ id: 'blend-2', job_type: 'blend', created_at: '2026-10-01T00:00:00Z' }),
	workspaceJob({
		id: 'blend-3',
		job_type: 'blend',
		status: 'running',
		created_at: '2026-11-01T00:00:00Z'
	})
];

beforeEach(() => {
	vi.clearAllMocks();
	api.listBlends.mockResolvedValue([
		{ id: 'blend-1', name: 'Older blend', status: 'complete', model_names: ['aifs_eth'] },
		{
			id: 'blend-2',
			name: 'Kiremt blend',
			status: 'complete',
			model_names: ['aifs_eth'],
			forecast_models: { aifs_eth: 'aifs' }
		},
		{ id: 'blend-3', name: 'Still training', status: 'running', model_names: ['aifs_eth'] }
	]);
	api.getForecastModels.mockResolvedValue([{ id: 'aifs', display_name: 'AIFS' }]);
	api.getInitSources.mockResolvedValue([{ id: 'gfs', display_name: 'GFS analysis' }]);
	api.createForecast.mockResolvedValue({ id: 'forecast-9' });
	api.checkForecast.mockResolvedValue({ season: null, models: [], can_run: true });
});

function renderPanel(jobs: WorkspaceJob[] = blendJobs, seasonYear: number | null = null) {
	const onStarted = vi.fn().mockResolvedValue(undefined);
	const onCancel = vi.fn();
	render(NewForecastPanel, { jobs, seasonYear, onStarted, onCancel });
	return { onStarted, onCancel };
}

describe('NewForecastPanel', () => {
	it('opens on the workspace’s newest finished blend and offers only finished blends', async () => {
		renderPanel();

		const blend = (await screen.findByLabelText('Blend')) as HTMLSelectElement;

		expect(blend.value).toBe('blend-2');
		expect(screen.getByRole('option', { name: 'Older blend' })).toBeTruthy();
		expect(screen.queryByRole('option', { name: 'Still training' })).toBeNull();
	});

	it('leaves the blend to be chosen in a workspace that has none', async () => {
		renderPanel([]);

		expect(((await screen.findByLabelText('Blend')) as HTMLSelectElement).value).toBe('');
		expect(
			(screen.getByRole('button', { name: 'Run forecast' }) as HTMLButtonElement).disabled
		).toBe(true);
	});

	it('waits for a matching schedule preview and moves both dates on a season change', async () => {
		api.previewForecastSchedule.mockImplementation(
			async ({ start_date, end_date, season_year }) => ({
				start_date: start_date ?? season_year + '-05-01',
				end_date: end_date ?? season_year + '-07-31',
				first_issue_date: end_date === '2027-05-02' ? null : '2027-05-03',
				resource_estimate: {
					gpu_minutes_per_run: 24,
					gpu_hours_per_week: 0.4,
					remaining_runs: end_date === '2027-05-02' ? 0 : 13
				}
			})
		);
		const refresh = vi.fn();
		const onCreated = vi.fn();
		const saved = { id: 'scheduled', active_job_id: null };
		api.createForecastSchedule.mockResolvedValue(saved);
		render(NewForecastPanel, {
			context: new Map([
				[SCHEDULING_CONTEXT, { enabled: true, workspaceId: 'workspace', refresh, onCreated }]
			]),
			props: {
				jobs: blendJobs,
				seasonYear: 2027,
				seasonWindow: { name: 'Kiremt', starts: '05-01', ends: '07-31' },
				onStarted: vi.fn(),
				onCancel: vi.fn()
			}
		});
		await fireEvent.click(await screen.findByText('Schedule automatic updates'));
		expect(
			await screen.findByText(/Every scheduled run uses all blend members \(AIFS\)/)
		).toBeTruthy();
		expect(screen.queryByLabelText('AIFS')).toBeNull();
		const submit = screen.getByRole('button', { name: 'Create schedule' }) as HTMLButtonElement;
		const start = screen.getByLabelText('Start date') as HTMLInputElement;
		const end = screen.getByLabelText('End date') as HTMLInputElement;
		expect([start.value, end.value]).toEqual(['2027-05-01', '2027-07-31']);
		expect(submit.disabled).toBe(true);
		await waitFor(() => expect(submit.disabled).toBe(false));
		await fireEvent.input(end, { target: { value: '2027-05-02' } });
		expect(submit.disabled).toBe(true);
		await screen.findByText(/No issue dates match/);
		expect(submit.disabled).toBe(true);
		await fireEvent.change(screen.getByRole('combobox', { name: /Season/ }), {
			target: { value: 'other' }
		});
		await fireEvent.input(screen.getByLabelText('Year the season starts'), {
			target: { value: '2028' }
		});
		expect([start.value, end.value]).toEqual(['2028-05-01', '2028-07-31']);
		await waitFor(() =>
			expect(api.previewForecastSchedule).toHaveBeenLastCalledWith(
				expect.objectContaining({ season_year: 2028 })
			)
		);
		await waitFor(() => expect(submit.disabled).toBe(false));
		await fireEvent.click(submit);
		await waitFor(() => expect(onCreated).toHaveBeenCalledWith(saved));
		expect(refresh).toHaveBeenCalledOnce();
		expect(api.createForecastSchedule).toHaveBeenCalledWith(
			expect.objectContaining({
				blend_id: 'blend-2',
				season_year: 2028,
				start_date: '2028-05-01',
				end_date: '2028-07-31'
			})
		);
	});

	it('retries a failed preview and uses the trained dates without a workspace season', async () => {
		const scheduling = { enabled: true, workspaceId: 'west', refresh: vi.fn(), onCreated: vi.fn() };
		api.previewForecastSchedule.mockRejectedValueOnce(new Error('Offline')).mockResolvedValue({
			start_date: '2027-05-12',
			end_date: '2027-07-31',
			first_issue_date: '2027-05-13',
			resource_estimate: { remaining_runs: 12, gpu_minutes_per_run: 24, gpu_hours_per_week: 0.4 }
		});
		api.createForecastSchedule.mockResolvedValue({ id: 'summer', active_job_id: null });
		render(NewForecastPanel, {
			context: new Map([[SCHEDULING_CONTEXT, scheduling]]),
			props: { jobs: blendJobs, seasonYear: 2027, onStarted: vi.fn(), onCancel: vi.fn() }
		});
		await fireEvent.click(await screen.findByText('Schedule automatic updates'));
		const submit = screen.getByRole('button', { name: 'Create schedule' }) as HTMLButtonElement;
		await fireEvent.click(await screen.findByRole('button', { name: 'Retry preview' }));
		expect(submit.disabled).toBe(true);
		await waitFor(() => expect(submit.disabled).toBe(false));
		expect(api.previewForecastSchedule).toHaveBeenCalledTimes(2);
		expect(api.previewForecastSchedule.mock.calls[1][0]).not.toHaveProperty('start_date');
		expect(api.previewForecastSchedule.mock.calls[1][0]).not.toHaveProperty('end_date');
		expect((screen.getByLabelText('Start date') as HTMLInputElement).value).toBe('2027-05-12');
		expect((screen.getByLabelText('End date') as HTMLInputElement).value).toBe('2027-07-31');
		await fireEvent.click(submit);
		expect(api.createForecastSchedule).toHaveBeenCalledWith(
			expect.objectContaining({
				start_date: '2027-05-12',
				end_date: '2027-07-31',
				workspace_id: 'west'
			})
		);
	});

	it.each(['create', 'refresh'])(
		'keeps the result in its original workspace when switching during %s',
		async (stage) => {
			const deferred = Promise.withResolvers<void>();
			const onStarted = vi.fn();
			const scheduling = {
				enabled: true,
				workspaceId: 'west',
				refresh: vi.fn(async () => {
					if (stage === 'refresh') await deferred.promise;
				}),
				onCreated: vi.fn()
			};
			api.previewForecastSchedule.mockResolvedValue({
				start_date: '2027-05-01',
				end_date: '2027-07-31',
				first_issue_date: '2027-05-03',
				resource_estimate: { remaining_runs: 13, gpu_minutes_per_run: 24, gpu_hours_per_week: 0.4 }
			});
			api.createForecastSchedule.mockImplementation(async () => {
				if (stage === 'create') await deferred.promise;
				return {
					id: 'saved',
					workspace_id: 'west',
					active_job_id: stage === 'create' ? 'first' : null
				};
			});
			render(NewForecastPanel, {
				context: new Map([[SCHEDULING_CONTEXT, scheduling]]),
				props: { jobs: blendJobs, seasonYear: 2027, onStarted, onCancel: vi.fn() }
			});
			await fireEvent.click(await screen.findByText('Schedule automatic updates'));
			const submit = screen.getByRole('button', { name: 'Create schedule' }) as HTMLButtonElement;
			await waitFor(() => expect(submit.disabled).toBe(false));
			await fireEvent.click(submit);
			await waitFor(() =>
				expect(
					stage === 'create' ? api.createForecastSchedule : scheduling.refresh
				).toHaveBeenCalledOnce()
			);
			scheduling.workspaceId = 'east';
			deferred.resolve();
			await waitFor(() => expect(submit.disabled).toBe(false));
			expect(scheduling.onCreated).not.toHaveBeenCalled();
			expect(onStarted).not.toHaveBeenCalled();
			if (stage === 'create') expect(scheduling.refresh).not.toHaveBeenCalled();
		}
	);

	it('runs the forecast for the workspace’s season year and hands it to the workspace', async () => {
		const { onStarted } = renderPanel(blendJobs, 2025);

		await fireEvent.click(await screen.findByLabelText('AIFS'));
		await fireEvent.click(screen.getByRole('button', { name: 'Run forecast' }));

		await waitFor(() => expect(onStarted).toHaveBeenCalledWith(['forecast-9']));
		expect(api.createForecast).toHaveBeenCalledWith({
			blend_id: 'blend-2',
			forecast_model_ids: ['aifs_eth'],
			season_year: 2025,
			params: { init_source: 'gfs' }
		});
	});

	it('says so when the forecast started but could not be added to the workspace', async () => {
		const { onStarted } = renderPanel();
		onStarted.mockRejectedValue(new Error('offline'));

		await fireEvent.click(await screen.findByLabelText('AIFS'));
		await fireEvent.click(screen.getByRole('button', { name: 'Run forecast' }));

		expect((await screen.findByRole('alert')).textContent).toContain('could not be added');
	});

	it('refreshes model links in place without flashing the loading state', async () => {
		api.listBlends.mockResolvedValueOnce([
			{
				id: 'blend-2',
				name: 'Kiremt blend',
				status: 'complete',
				model_names: ['aifs_eth', 'fuxi_eth'],
				forecast_models: { aifs_eth: 'aifs' }
			}
		]);
		api.getForecastModels.mockResolvedValue([
			{ id: 'aifs', display_name: 'AIFS' },
			{ id: 'fuxi', display_name: 'FuXi' }
		]);

		renderPanel();

		const refreshBtn = await screen.findByRole('button', { name: 'Refresh models' });
		expect(screen.getByRole('link', { name: 'data source settings' }).getAttribute('target')).toBe(
			'_blank'
		);

		api.listBlends.mockResolvedValueOnce([
			{
				id: 'blend-2',
				name: 'Kiremt blend',
				status: 'complete',
				model_names: ['aifs_eth', 'fuxi_eth'],
				forecast_models: { aifs_eth: 'aifs', fuxi_eth: 'fuxi' }
			}
		]);

		await fireEvent.click(refreshBtn);

		expect(screen.queryByText('Loading…')).toBeNull();
		expect(await screen.findByLabelText('FuXi')).toBeTruthy();
		expect(screen.queryByRole('button', { name: 'Refresh models' })).toBeNull();
		expect(api.listBlends).toHaveBeenCalledTimes(2);
		expect(api.getForecastModels).toHaveBeenCalledTimes(2);
		expect(api.getInitSources).toHaveBeenCalledTimes(2);
	});
});
