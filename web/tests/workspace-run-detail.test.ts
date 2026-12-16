// @vitest-environment jsdom
import { fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import DeleteRun from '../src/lib/components/workspace/DeleteRun.svelte';
import RunDetail from '../src/lib/components/workspace/RunDetail.svelte';
import type { WorkspaceArtifact, WorkspaceJob } from '../src/lib/api';
import {
	SCHEDULING_CONTEXT,
	type ForecastScheduling
} from '../src/lib/components/forecast-setup/scheduling-context';
import { groupByRun, type Run } from '../src/lib/workspace/runs';
import { makeSchedule } from './fixtures/schedules';
import { workspaceArtifact, workspaceJob } from './fixtures/workspace';

vi.mock('../src/lib/components/blend/BlendSkillMap.svelte', async () => ({
	default: (await import('./fixtures/StubComponent.svelte')).default
}));
vi.mock('../src/lib/components/SkillCurveChart.svelte', async () => ({
	default: (await import('./fixtures/StubComponent.svelte')).default
}));
vi.mock('../src/lib/components/ResultsViewer.svelte', async () => ({
	default: (await import('./fixtures/StubComponent.svelte')).default
}));
vi.mock('../src/lib/components/AllMetricsPanel.svelte', async () => ({
	default: (await import('./fixtures/AllMetricsStub.svelte')).default
}));
// MapLibre needs a real WebGL context, which jsdom does not provide.
vi.mock('maplibre-gl', () => ({
	Map: class {
		addControl = vi.fn();
		on = vi.fn();
		once = vi.fn();
		remove = vi.fn();
		resize = vi.fn();
	},
	NavigationControl: class {},
	AttributionControl: class {},
	setWorkerUrl: () => {}
}));
vi.mock('maplibre-gl/dist/maplibre-gl.css', () => ({}));
vi.mock('maplibre-gl/dist/maplibre-gl-worker.mjs?worker&url', () => ({ default: '' }));

const api = vi.hoisted(() => ({
	getBlendSummary: vi.fn(),
	getJob: vi.fn(),
	getJobLogs: vi.fn(),
	cancelJob: vi.fn(),
	getBlendForecast: vi.fn(),
	getMetricDefinitions: vi.fn(async () => []),
	getRainfallMapSources: vi.fn(async () => [])
}));
vi.mock('../src/lib/api', async () => {
	const actual = await vi.importActual<typeof import('../src/lib/api')>('../src/lib/api');
	return { ...actual, ...api };
});
const skillApi = vi.hoisted(() => ({ getSkillByArea: vi.fn() }));
vi.mock('../src/lib/api/skill-by-area', () => skillApi);

const SUMMARY = [
	'id,brier,rps,auc,n,lat,lon,pietra,brier_week1,brier_week2,brier_week3,brier_week4,brier_later,auc_week1,auc_week2,auc_week3,auc_week4,auc_later,model,cv_method,brier_skill,rps_skill,AUC diff',
	'ALL,0.576,0.479,0.835,26622,,,0.487,0.088,0.113,0.118,0.119,0.137,0.890,0.787,0.737,0.716,0.881,blended_model,global,0.036,0.129,0.62'
].join('\n');

const blend = workspaceJob({
	id: 'blend-1',
	job_type: 'blend',
	run_id: 'run-b',
	model_name: 'AIFS-FuXi Ethiopia Blend',
	scope: { place: 'Ethiopia', years: { start: 2008, end: 2024 }, lead_days: null }
});

function summaryFile(jobId: string): WorkspaceArtifact {
	return workspaceArtifact({
		id: 'art-summary',
		label: 'summary_models_pooled_2008_2024',
		title: 'Summary models pooled · 2008–2024',
		group: 'Tables',
		job_id: jobId,
		run_job_ids: [jobId],
		kind: 'table',
		format: 'csv',
		breadcrumb: ['blend.job']
	});
}

function renderRun(run: Run) {
	return render(RunDetail, {
		run,
		workspaceId: 'ws-1',
		onOpenFile: vi.fn(),
		onDownload: vi.fn()
	});
}

function benchmark(overrides: Partial<WorkspaceJob>): WorkspaceJob {
	return workspaceJob({ id: 'bench-1', run_id: 'run-x', ...overrides });
}

describe('RunDetail for a benchmark under way', () => {
	const underWay: Run = {
		key: 'run-x',
		files: [],
		jobs: [
			benchmark({ id: 'bench-1', model_name: 'aifs', status: 'complete' }),
			benchmark({
				id: 'bench-2',
				model_name: 'fuxi',
				status: 'running',
				started_at: new Date(Date.now() - 70_000).toISOString(),
				expected_seconds: 180
			}),
			benchmark({ id: 'bench-3', model_name: 'fuxi_s2s', status: 'queued' })
		]
	};

	beforeEach(() => {
		api.getJob.mockReset().mockImplementation(async (id: string) => ({ id, status: 'complete' }));
		api.cancelJob.mockReset().mockResolvedValue({});
	});

	it('cancels every unfinished model only after a confirmation, and says it is cancelling', async () => {
		renderRun(underWay);

		await fireEvent.click(screen.getByRole('button', { name: 'Cancel run' }));
		expect(api.cancelJob).not.toHaveBeenCalled();
		await fireEvent.click(screen.getByRole('button', { name: 'Yes, cancel run' }));

		expect(api.cancelJob.mock.calls.map(([id]) => id)).toEqual(['bench-2', 'bench-3']);
		expect((await screen.findByRole('status')).textContent).toContain('Canceling…');
		expect(screen.queryByRole('button', { name: 'Cancel run' })).toBeNull();
	});

	it('keeps the run going when the confirmation is declined', async () => {
		renderRun(underWay);

		await fireEvent.click(screen.getByRole('button', { name: 'Cancel run' }));
		await fireEvent.click(screen.getByRole('button', { name: 'Keep running' }));

		expect(api.cancelJob).not.toHaveBeenCalled();
		expect(screen.getByRole('button', { name: 'Cancel run' })).toBeTruthy();
	});

	it('says so when the run could not be cancelled, and offers to try again', async () => {
		api.cancelJob.mockRejectedValue(new Error('The run has already stopped'));
		renderRun(underWay);

		await fireEvent.click(screen.getByRole('button', { name: 'Cancel run' }));
		await fireEvent.click(screen.getByRole('button', { name: 'Yes, cancel run' }));

		expect((await screen.findByRole('alert')).textContent).toContain('The run has already stopped');
		expect(screen.getByRole('button', { name: 'Cancel run' })).toBeTruthy();
	});
});

describe('RunDetail for a finished benchmark', () => {
	const finished: Run = {
		key: 'run-x',
		files: [],
		jobs: [benchmark({ status: 'complete', area_of_interest: ['West Gojjam'] })]
	};

	beforeEach(() => {
		api.getJob.mockReset().mockImplementation(async (id: string) => ({ id, status: 'complete' }));
		skillApi.getSkillByArea.mockReset().mockResolvedValue({
			areas_from: 'area_of_interest',
			level: 'adm2',
			models: ['aifs'],
			windows: ['1-15'],
			rows: [],
			not_covered: ['West Gojjam']
		});
	});

	it('keeps the selected window when leaving and returning to the zone table', async () => {
		skillApi.getSkillByArea.mockResolvedValue({
			areas_from: 'area_of_interest',
			level: 'adm2',
			models: ['aifs'],
			windows: ['1-15', '16-30'],
			rows: [],
			not_covered: ['West Gojjam']
		});
		renderRun(finished);
		await fireEvent.click(await screen.findByRole('tab', { name: 'By zone' }));
		await fireEvent.click(await screen.findByRole('button', { name: 'Days 16–30' }));
		await fireEvent.click(screen.getByRole('tab', { name: 'All metrics' }));
		await fireEvent.click(screen.getByRole('tab', { name: 'By zone' }));
		expect(await screen.findByRole('button', { name: 'Days 16–30', pressed: true })).toBeTruthy();
	});
	it('opens the by-zone view for this run from the stage', async () => {
		renderRun(finished);

		await fireEvent.click(await screen.findByRole('tab', { name: 'By zone' }));

		await waitFor(() => expect(skillApi.getSkillByArea).toHaveBeenCalledWith('ws-1', 'run-x', {}));
		expect(await screen.findByText('Not covered by this run')).toBeTruthy();
	});

	it('shows every metric of the run in place, with no link out to another page', async () => {
		renderRun(finished);

		await fireEvent.click(await screen.findByRole('tab', { name: 'All metrics' }));

		expect(await screen.findByTestId('all-metrics')).toBeTruthy();
		expect(screen.queryByRole('link', { name: /Benchmarks page/ })).toBeNull();
	});

	it('offers Edit settings & retry when onRetryRun is passed and toggles the fetched run log', async () => {
		api.getJobLogs.mockReset().mockResolvedValue({ logs: 'Traceback: missing obs file\n' });
		const onRetryRun = vi.fn();
		const failedRun: Run = {
			...finished,
			jobs: [
				benchmark({
					id: 'bench-fail',
					status: 'failed',
					error: 'The observations could not be read.'
				})
			]
		};
		render(RunDetail, {
			run: failedRun,
			workspaceId: 'ws-1',
			onOpenFile: vi.fn(),
			onDownload: vi.fn(),
			onRetryRun
		});

		await fireEvent.click(screen.getByRole('button', { name: 'Edit settings & retry' }));
		expect(onRetryRun).toHaveBeenCalledWith(failedRun);

		await fireEvent.click(screen.getByRole('button', { name: 'Show run log' }));
		await waitFor(() => expect(api.getJobLogs).toHaveBeenCalledWith('bench-fail'));
		expect(await screen.findByText(/Traceback: missing obs file/)).toBeTruthy();

		await fireEvent.click(screen.getByRole('button', { name: 'Hide run log' }));
		expect(screen.queryByText(/Traceback: missing obs file/)).toBeNull();
	});
});

describe('RunDetail for a blend', () => {
	beforeEach(() => {
		api.getBlendSummary.mockReset().mockResolvedValue({
			csv: SUMMARY.replace('0.890,0.787,0.737', ',0.787,').replace('26622', '12'),
			calendar: {
				first_issue: '08-01',
				last_issue: '10-31',
				earliest_onset: '08-01',
				member_onset: '08-01'
			}
		});
		api.getJob.mockReset();
	});

	it('shows the forecast skill of a finished blend in place', async () => {
		renderRun({ key: 'run-b', jobs: [blend], files: [summaryFile('blend-1')] });

		expect(await screen.findByRole('heading', { name: 'Forecast skill' })).toBeTruthy();
		expect(api.getBlendSummary).toHaveBeenCalledWith('blend-1');
		expect(screen.getByText(/1 Aug to 31 Oct/)).toBeTruthy();
		expect(screen.getByText(/12 forecast cases/)).toBeTruthy();
		expect(screen.getByText(/AUC is unavailable/)).toBeTruthy();
		expect(screen.queryByRole('link', { name: /blend/i })).toBeNull();
	});

	it('waits for the skill summary to be published before loading it', async () => {
		renderRun({ key: 'run-b', jobs: [blend], files: [] });

		await waitFor(() => expect(api.getBlendSummary).not.toHaveBeenCalled());
		expect(screen.queryByRole('heading', { name: 'Forecast skill' })).toBeNull();
	});
});

describe('RunDetail when another run opens in its place', () => {
	const runOf = (key: string, id: string): Run => ({
		key,
		files: [],
		jobs: [benchmark({ id, run_id: key, model_name: 'aifs', status: 'complete' })]
	});

	it('shows nothing of the last run while the next one’s results load', async () => {
		let finishLoading: (job: unknown) => void = () => {};
		api.getJob.mockImplementation((id: string) =>
			id === 'bench-a'
				? Promise.resolve({ id, status: 'complete' })
				: new Promise((done) => (finishLoading = done))
		);
		const view = renderRun(runOf('run-a', 'bench-a'));
		await fireEvent.click(await screen.findByRole('tab', { name: 'All metrics' }));
		expect(screen.getByTestId('all-metrics')).toBeTruthy();

		await view.rerender({
			run: runOf('run-b', 'bench-b'),
			workspaceId: 'ws-1',
			onOpenFile: vi.fn(),
			onDownload: vi.fn()
		});

		expect(screen.queryByTestId('all-metrics')).toBeNull();
		expect(screen.queryByRole('tab', { name: 'All metrics' })).toBeNull();
		finishLoading({ id: 'bench-b', status: 'complete' });
		expect(await screen.findByRole('tab', { name: 'Models and map' })).toBeTruthy();
		expect(screen.queryByTestId('all-metrics')).toBeNull();
	});
});

describe('DeleteRun', () => {
	it('limits removal to the latest scheduled rollout', async () => {
		const rollout = { job_type: 'forecast', schedule_id: 'daily' };
		const run = groupByRun(
			[
				workspaceJob({ ...rollout, id: 'old', created_at: '2026-12-14' }),
				workspaceJob({ ...rollout, id: 'new', created_at: '2026-12-15' })
			],
			[]
		).runs[0];
		const onRemoveFromWorkspace = vi.fn();
		render(DeleteRun, { run, onRemoveFromWorkspace, onDelete: vi.fn() });
		expect(screen.getByRole('button', { name: 'Delete latest rollout' })).toBeTruthy();
		await fireEvent.click(
			screen.getByRole('button', { name: 'Remove latest rollout from workspace' })
		);
		await fireEvent.click(screen.getByRole('button', { name: 'Yes, remove' }));
		expect(onRemoveFromWorkspace).toHaveBeenCalledWith(['new']);
	});

	it('offers non-destructive Remove from workspace even when a stopped run cannot be deleted', async () => {
		const onRemoveFromWorkspace = vi.fn().mockResolvedValue(undefined);
		const sharedRun: Run = {
			key: 'run-shared',
			files: [],
			jobs: [benchmark({ id: 'shared-1', status: 'complete', deletable: false })]
		};
		render(DeleteRun, {
			run: sharedRun,
			onDelete: vi.fn(),
			onRemoveFromWorkspace
		});

		expect(screen.queryByRole('button', { name: /Delete/ })).toBeNull();
		await fireEvent.click(screen.getByRole('button', { name: 'Remove from workspace' }));
		expect(
			screen.getByText(
				'Remove this benchmark from this workspace? The run itself stays in your account.'
			)
		).toBeTruthy();

		await fireEvent.click(screen.getByRole('button', { name: 'Yes, remove' }));
		expect(onRemoveFromWorkspace).toHaveBeenCalledWith(['shared-1']);
	});

	it('shows an inline error when removing from workspace fails and hides remove while running', async () => {
		const onRemoveFromWorkspace = vi.fn().mockRejectedValue(new Error('network down'));
		const stoppedRun: Run = {
			key: 'run-owned',
			files: [],
			jobs: [benchmark({ id: 'owned-1', status: 'complete', deletable: true })]
		};
		const view = render(DeleteRun, {
			run: stoppedRun,
			onDelete: vi.fn(),
			onRemoveFromWorkspace
		});

		expect(screen.getByRole('button', { name: 'Delete benchmark' })).toBeTruthy();
		await fireEvent.click(screen.getByRole('button', { name: 'Remove from workspace' }));
		await fireEvent.click(screen.getByRole('button', { name: 'Yes, remove' }));

		expect((await screen.findByRole('alert')).textContent).toContain('network down');

		await view.rerender({
			run: {
				key: 'run-running',
				files: [],
				jobs: [benchmark({ id: 'running-1', status: 'running', deletable: true })]
			},
			onDelete: vi.fn(),
			onRemoveFromWorkspace
		});
		expect(screen.queryByRole('button', { name: 'Remove from workspace' })).toBeNull();
	});
});

describe('RunDetail for a scheduled raw forecast', () => {
	const rawForecast = workspaceJob({ id: 'fc-raw', job_type: 'forecast', run_id: 'run-raw' });
	const run = groupByRun([rawForecast], []).runs[0];
	const scheduling: ForecastScheduling = {
		enabled: true,
		schedules: [makeSchedule({ blend_id: null, last_job_id: 'fc-raw' })],
		workspaceId: 'ws-1',
		refresh: vi.fn(async () => {})
	};

	function renderRun(headerUpdateJobId?: string) {
		render(RunDetail, {
			props: {
				run,
				workspaceId: 'ws-1',
				onOpenFile: vi.fn(),
				onDownload: vi.fn(),
				headerUpdateJobId
			},
			context: new Map([[SCHEDULING_CONTEXT, scheduling]])
		});
	}

	it('maps the rainfall of a forecast that has no onset map', async () => {
		renderRun();
		await waitFor(() => expect(api.getRainfallMapSources).toHaveBeenCalledWith('fc-raw'));
		expect(api.getBlendForecast).not.toHaveBeenCalled();
	});

	it('shows the schedule of a forecast that has no onset map', () => {
		renderRun();
		expect(screen.getByRole('button', { name: 'Update forecast' })).toBeTruthy();
		expect(screen.getByRole('button', { name: 'Pause' })).toBeTruthy();
	});

	it('leaves updating to the stage header when it already offers it', () => {
		renderRun('fc-raw');
		expect(screen.queryByRole('button', { name: 'Update forecast' })).toBeNull();
		expect(screen.getByRole('button', { name: 'Pause' })).toBeTruthy();
	});
});
