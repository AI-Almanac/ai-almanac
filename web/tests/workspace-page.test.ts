// @vitest-environment jsdom
import { fireEvent, render, screen, waitFor, within } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import WorkspacePage from '../src/routes/workspace/[id]/+page.svelte';
import { account } from '../src/lib/account.svelte';
import { lastOpenedWorkspace } from '../src/lib/workspace/last-opened';
import {
	ApiError,
	type ArtifactProvenance,
	type WorkspaceArtifact,
	type WorkspaceDetail
} from '../src/lib/api';
import { metricsFor, provenanceStep, workspaceArtifact, workspaceJob } from './fixtures/workspace';
import { makeSchedule } from './fixtures/schedules';
import { setPageUrl } from './fixtures/page-state.svelte';

const nav = vi.hoisted(() => ({ goto: vi.fn() }));

vi.mock('$app/state', () => import('./fixtures/page-state.svelte'));
vi.mock('$app/navigation', () => ({ goto: nav.goto }));

vi.mock('../src/lib/components/ChatPanel.svelte', async () => ({
	default: (await import('./fixtures/ChatPanelStub.svelte')).default
}));
vi.mock('../src/lib/components/SplitResizer.svelte', async () => ({
	default: (await import('./fixtures/StubComponent.svelte')).default
}));
vi.mock('../src/lib/components/ResultsViewer.svelte', async () => ({
	default: (await import('./fixtures/StubComponent.svelte')).default
}));
vi.mock('../src/lib/components/AllMetricsPanel.svelte', async () => ({
	default: (await import('./fixtures/StubComponent.svelte')).default
}));
vi.mock('../src/lib/components/blend/BlendSkillPanel.svelte', async () => ({
	default: (await import('./fixtures/StubComponent.svelte')).default
}));
vi.mock('../src/lib/components/workspace/NewBlendPanel.svelte', async () => ({
	default: (await import('./fixtures/StubComponent.svelte')).default
}));
vi.mock('../src/lib/components/benchmark-setup/BenchmarkForm.svelte', async () => ({
	default: (await import('./fixtures/StubComponent.svelte')).default
}));

const api = vi.hoisted(() => ({
	getWorkspace: vi.fn(),
	getWorkspaceSummary: vi.fn(),
	linkWorkspaceJob: vi.fn(),
	listAddableJobs: vi.fn(),
	getRegions: vi.fn(),
	getDatasets: vi.fn(),
	getRompDefaults: vi.fn(),
	getGuardrailThresholds: vi.fn(),
	getCapabilities: vi.fn(),
	listForecastSchedules: vi.fn(),
	getForecastModels: vi.fn(),
	getInitSources: vi.fn(),
	getArtifactProvenance: vi.fn(),
	getJob: vi.fn(),
	getJobMetrics: vi.fn(),
	getMetricDefinitions: vi.fn(),
	watchWorkspace: vi.fn(),
	renameWorkspaceArtifact: vi.fn(),
	renameWorkspaceAnalysis: vi.fn(),
	hideWorkspaceAnalysis: vi.fn(),
	unhideWorkspaceAnalysis: vi.fn(),
	describeWorkspace: vi.fn(),
	deleteJob: vi.fn()
}));

vi.mock('../src/lib/api', async () => {
	const actual = await vi.importActual<typeof import('../src/lib/api')>('../src/lib/api');
	return { ...actual, ...api };
});

const workspace: WorkspaceDetail = {
	id: 'ws-1',
	name: 'Ethiopia 2026',
	description: '',
	created_at: '2026-09-22T00:00:00Z',
	updated_at: '2026-09-22T00:00:00Z',
	untitled: false,
	settings: { blend_search_start: null },
	jobs: [
		workspaceJob({ id: 'job-1', run_id: 'run-1', completed_at: '2026-09-22T00:00:00Z' }),
		workspaceJob({ id: 'job-2', run_id: 'run-1', model_name: 'fuxi', status: 'running' })
	],
	artifacts: [
		workspaceArtifact({
			id: 'art-1',
			label: 'job1_spatial_metrics_AIFS_1-15',
			title: 'AIFS · days 1–15',
			group: 'Spatial metrics',
			job_id: 'job-1',
			step_id: 'step-1',
			run_job_ids: ['job-1'],
			kind: 'metrics',
			format: 'netcdf',
			breadcrumb: ['benchmark.job'],
			summary: {
				dims: { lat: 10, lon: 12 },
				variables: { far: { dims: ['lat', 'lon'], long_name: 'False alarm rate', units: '1' } }
			}
		}),
		workspaceArtifact({
			id: 'art-2',
			label: 'far_map',
			title: 'False alarm rate map',
			group: 'Figures',
			step_id: 'step-2',
			turn_id: 'turn-abcdef12',
			run_job_ids: ['job-1'],
			breadcrumb: ['benchmark.job', 'figure.plot_map']
		})
	],
	analyses: [],
	hidden_analyses: []
};

const areaOutlines: WorkspaceArtifact = {
	...workspace.artifacts[1],
	id: 'art-3',
	label: 'adm1_outlines',
	title: 'Region outlines',
	kind: 'table',
	format: 'geojson',
	run_job_ids: [],
	supporting: true
};

const laterRun: WorkspaceDetail['jobs'][number] = {
	...workspace.jobs[0],
	id: 'job-3',
	run_id: 'run-2',
	status: 'running',
	model_name: 'graphcast',
	created_at: '2026-09-23T00:00:00Z',
	completed_at: null,
	scope: { place: 'Kenya long rains onset', years: null, lead_days: null }
};

const provenance: ArtifactProvenance = {
	artifact: {
		id: 'art-2',
		label: 'far_map',
		filename: 'far_map.png',
		kind: 'figure',
		format: 'png',
		content_hash: 'abc',
		provenance_step_id: 'step-2'
	},
	artifacts: [],
	producers: ['step-2'],
	lineage: '',
	steps: [
		provenanceStep({
			id: 'step-2',
			completed_at: '2026-09-22T00:00:00Z',
			primitive: 'figure.plot_map',
			description: 'Plotted the false alarm rate map for AIFS, days 1–15.',
			params: { variable: 'false_alarm_rate', artifact: 'job1_spatial_metrics' },
			display_params: { variable: 'false_alarm_rate' },
			outputs: ['art-2'],
			turn_id: 'turn-abcdef12',
			model_name: 'claude-sonnet-4-6'
		})
	]
};

beforeEach(() => {
	vi.clearAllMocks();
	localStorage.clear();
	// Wide enough for the products list to start open.
	window.innerWidth = 1440;
	setPageUrl('http://localhost/workspace/ws-1');
	api.getWorkspace.mockResolvedValue(workspace);
	// Most tests run without the header's summary, as when it cannot be read.
	api.getWorkspaceSummary.mockRejectedValue(new Error('no summary'));
	api.linkWorkspaceJob.mockResolvedValue([]);
	api.listAddableJobs.mockResolvedValue([]);
	api.getRegions.mockResolvedValue([]);
	api.getDatasets.mockResolvedValue([]);
	api.getRompDefaults.mockResolvedValue(null);
	api.getGuardrailThresholds.mockResolvedValue(null);
	api.getCapabilities.mockResolvedValue({ chat: false });
	api.getArtifactProvenance.mockResolvedValue(provenance);
	api.getJob.mockImplementation(async (id: string) => ({ id, status: 'complete' }));
	api.getMetricDefinitions.mockResolvedValue([]);
	api.getJobMetrics.mockImplementation(async (id: string) =>
		metricsFor(id, 'aifs', { '1-15': 6.4 }, { '1-15': 11.9 })
	);
	api.watchWorkspace.mockResolvedValue(undefined);
});

/** A signed-in user who may use workspaces. */
const signedIn = (id: string): NonNullable<typeof account.account> => ({
	id,
	subject: 'user',
	email: null,
	display_name: null,
	role: 'user',
	deployment_mode: 'shared',
	capabilities: {
		can_admin: false,
		can_browse_fs: false,
		can_manage_data: false,
		can_use_forecasting: false,
		can_use_workspaces: true,
		can_run_code: false
	}
});

/** The products list; the stage beside it repeats the shown run's title and lists its files. */
const productsList = () => screen.getByRole('navigation', { name: 'Products' });

async function enterName(name: string, value: string, scope: () => HTMLElement = productsList) {
	await screen.findByRole('navigation', { name: 'Products' });
	await fireEvent.click(within(scope()).getByRole('button', { name: `Rename ${name}` }));
	const field = screen.getByRole('textbox', { name: /New name/ });
	await fireEvent.input(field, { target: { value } });
	await fireEvent.keyDown(field, { key: 'Enter' });
}

describe('workspace page', () => {
	it('lands the stage on the newest run, marked in the list with its status, with its finished results', async () => {
		render(WorkspacePage);

		expect(
			await screen.findByRole('heading', { name: 'Ethiopia Kiremt onset · AIFS, FuXi' })
		).toBeTruthy();
		const shown = within(productsList()).getByRole('button', { current: true });
		expect(shown.textContent).toContain('Ethiopia Kiremt onset · AIFS, FuXi');
		expect(within(productsList()).getByText('Running · 1 of 2 done')).toBeTruthy();
		await waitFor(() => expect(api.getJob).toHaveBeenCalledWith('job-1'));
		expect(api.getJob).not.toHaveBeenCalledWith('job-2');
		expect(screen.getByText(/1 model is still running/)).toBeTruthy();
	});

	it('counts queued jobs separately while a model runs', async () => {
		api.getWorkspace.mockResolvedValue({
			...workspace,
			jobs: [
				...workspace.jobs,
				workspaceJob({ id: 'job-3', run_id: 'run-1', model_name: 'graphcast', status: 'queued' })
			]
		});
		render(WorkspacePage);
		expect(await screen.findByText(/1 model is still running\. 1 model is queued\./)).toBeTruthy();
	});
	it('restores a file from the URL, checks it against the record and shows how it was made', async () => {
		setPageUrl('http://localhost/workspace/ws-1?artifact=art-2');
		render(WorkspacePage);

		expect(await screen.findByRole('heading', { name: 'False alarm rate map' })).toBeTruthy();
		expect(await screen.findByText('Files match the record')).toBeTruthy();
		expect(api.getArtifactProvenance).toHaveBeenCalledWith('ws-1', 'art-2', true);

		await fireEvent.click(screen.getByRole('tab', { name: 'How this was made' }));
		expect(
			await screen.findByText('Plotted the false alarm rate map for AIFS, days 1–15.')
		).toBeTruthy();
		expect(screen.getAllByText(/Run by the assistant/).length).toBeGreaterThan(0);
		expect(
			screen.queryByText('Matches the record'),
			'only problems are called out per step'
		).toBeNull();
		expect(screen.queryByText(/This exact file was made/)).toBeNull();
		expect(screen.queryByText('Full trace')).toBeNull();

		await fireEvent.click(screen.getByRole('button', { name: 'Verify again' }));
		await waitFor(() => expect(api.getArtifactProvenance).toHaveBeenCalledTimes(2));
	});

	it('opens an analysis on the stage, with its other files a press away there', async () => {
		api.getWorkspace.mockResolvedValue({
			...workspace,
			artifacts: [...workspace.artifacts, areaOutlines]
		});
		render(WorkspacePage);

		await screen.findByRole('navigation', { name: 'Products' });
		const entry = within(productsList()).getByText(/^Analysis from /);
		expect(within(productsList()).getByText('2 files')).toBeTruthy();
		await fireEvent.click(entry);

		expect(nav.goto).toHaveBeenLastCalledWith('/workspace/ws-1?artifact=art-2', expect.anything());
		expect(await screen.findByRole('heading', { name: 'False alarm rate map' })).toBeTruthy();
		expect(within(productsList()).getByRole('button', { current: true }).textContent).toContain(
			'Analysis from'
		);

		const files = within(screen.getByRole('navigation', { name: 'Files in this analysis' }));
		await fireEvent.click(files.getByRole('button', { name: 'Region outlines' }));
		expect(nav.goto).toHaveBeenLastCalledWith('/workspace/ws-1?artifact=art-3', expect.anything());
		expect(await screen.findByRole('heading', { name: 'Region outlines' })).toBeTruthy();
	});

	it('hides an analysis on the stage from the list, keeping it a press away to show again', async () => {
		setPageUrl('http://localhost/workspace/ws-1?artifact=art-2');
		render(WorkspacePage);
		await screen.findByRole('navigation', { name: 'Products' });
		const analysisName = within(productsList()).getByText(/^Analysis from /).textContent ?? '';

		await fireEvent.click(
			within(productsList()).getByRole('button', { name: `Hide ${analysisName} from this list` })
		);

		expect(api.hideWorkspaceAnalysis).toHaveBeenCalledWith('ws-1', 'turn-abcdef12');
		expect(nav.goto).toHaveBeenLastCalledWith(
			expect.not.stringContaining('artifact'),
			expect.anything()
		);
		expect(within(productsList()).queryByRole('button', { name: analysisName })).toBeNull();

		await fireEvent.click(
			within(productsList()).getByRole('button', { name: 'Hidden analyses (1)' })
		);
		await fireEvent.click(
			within(productsList()).getByRole('button', {
				name: `Show ${analysisName} in the list again`
			})
		);

		expect(api.unhideWorkspaceAnalysis).toHaveBeenCalledWith('ws-1', 'turn-abcdef12');
		expect(await within(productsList()).findByText(analysisName)).toBeTruthy();
		expect(within(productsList()).queryByText(/Hidden analyses/)).toBeNull();
		expect(within(productsList()).getByRole('button', { current: true }).textContent).not.toContain(
			analysisName
		);
	});

	it('lands a workspace the page moves to on its own newest run, not on what the last one lacked', async () => {
		render(WorkspacePage);
		await screen.findByRole('heading', { name: 'Ethiopia Kiremt onset · AIFS, FuXi' });

		api.getWorkspace.mockResolvedValue({
			...workspace,
			id: 'ws-2',
			jobs: [...workspace.jobs, laterRun]
		});
		setPageUrl('http://localhost/workspace/ws-2');

		// The list is drawn again for the new workspace, so it is looked up on each try.
		await waitFor(() =>
			expect(within(productsList()).getByText('Kenya long rains onset · GraphCast')).toBeTruthy()
		);
		expect(api.getWorkspace).toHaveBeenLastCalledWith('ws-2');
		expect(
			screen.getByRole('heading', { name: 'Ethiopia Kiremt onset · AIFS, FuXi' })
		).toBeTruthy();
		expect(
			screen.queryByRole('heading', { name: 'Kenya long rains onset · GraphCast' })
		).toBeNull();
	});

	it('remembers the workspace for its user once the account has loaded', async () => {
		account.loaded = false;
		account.account = null;
		render(WorkspacePage);
		await screen.findByRole('button', { name: /Ethiopia 2026/ });
		expect(lastOpenedWorkspace(localStorage, null)).toBeNull();

		try {
			account.account = signedIn('u1');
			account.loaded = true;

			await waitFor(() => expect(lastOpenedWorkspace(localStorage, 'u1')).toBe('ws-1'));
			expect(lastOpenedWorkspace(localStorage, null)).toBeNull();
		} finally {
			account.account = null;
			account.loaded = false;
		}
	});

	it('asks for a name while the workspace is untitled, and shows it once given', async () => {
		const blank = { ...workspace, name: 'Untitled workspace', untitled: true };
		api.getWorkspace.mockResolvedValue({ ...blank, jobs: [], artifacts: [] });
		api.describeWorkspace.mockResolvedValue({ ...blank, name: 'Kiremt 2026', untitled: false });
		render(WorkspacePage);

		const name = await screen.findByRole('textbox', { name: 'Name it' });
		await fireEvent.input(name, { target: { value: 'Kiremt 2026' } });
		await fireEvent.click(screen.getByRole('button', { name: 'Save' }));

		expect(api.describeWorkspace).toHaveBeenCalledWith('ws-1', { name: 'Kiremt 2026' });
		expect(await screen.findByRole('heading', { level: 1, name: /Kiremt 2026/ })).toBeTruthy();
		expect(screen.queryByRole('textbox', { name: 'Name it' })).toBeNull();
	});

	it('opens the setup the assistant offers over the stage', async () => {
		api.getCapabilities.mockResolvedValue({ chat: true });
		render(WorkspacePage);

		await fireEvent.click(
			await screen.findByRole('button', { name: 'Assistant offers a blend setup' })
		);

		expect(await screen.findByRole('dialog', { name: 'New blend' })).toBeTruthy();
	});

	it('leaves a form the user has open alone when the assistant offers another', async () => {
		api.getCapabilities.mockResolvedValue({ chat: true });
		api.getWorkspace.mockResolvedValue({ ...workspace, jobs: [], artifacts: [] });
		render(WorkspacePage);
		await fireEvent.click(await screen.findByRole('button', { name: 'Run a benchmark' }));

		await fireEvent.click(screen.getByRole('button', { name: 'Assistant offers a blend setup' }));

		expect(screen.getByRole('dialog', { name: 'New benchmark' })).toBeTruthy();
		expect(screen.queryByRole('dialog', { name: 'New blend' })).toBeNull();
	});

	it('deletes a failed run from the stage and goes back to the overview', async () => {
		const failed = workspaceJob({
			id: 'job-7',
			run_id: 'run-7',
			status: 'failed',
			error: 'ROMP exited with status 1',
			created_at: '2026-09-23T00:00:00Z',
			scope: { place: 'Kenya long rains onset', years: null, lead_days: null }
		});
		setPageUrl('http://localhost/workspace/ws-1?run=run-7');
		api.getWorkspace.mockResolvedValue({ ...workspace, jobs: [...workspace.jobs, failed] });
		render(WorkspacePage);
		await fireEvent.click(await screen.findByRole('button', { name: 'Delete benchmark' }));

		api.getWorkspace.mockResolvedValue(workspace);
		await fireEvent.click(screen.getByRole('button', { name: 'Yes, delete' }));

		expect(api.deleteJob).toHaveBeenCalledWith('job-7');
		await waitFor(() =>
			expect(nav.goto).toHaveBeenLastCalledWith('/workspace/ws-1', expect.anything())
		);
		expect(within(productsList()).queryByText(/Kenya long rains onset/)).toBeNull();
	});

	it('adds an existing run picked by name and shows it on the stage', async () => {
		const kenya = {
			...workspace.jobs[0],
			id: 'job-9',
			run_id: 'run-9',
			model_name: 'graphcast',
			scope: { place: 'Kenya long rains onset', years: null, lead_days: null }
		};
		api.listAddableJobs.mockResolvedValue([kenya]);
		render(WorkspacePage);
		await screen.findByRole('navigation', { name: 'Products' });
		await fireEvent.click(within(productsList()).getByRole('button', { name: /New/ }));
		await fireEvent.click(screen.getByRole('menuitem', { name: 'Add an existing run' }));
		const picker = within(screen.getByRole('dialog', { name: 'Add an existing run' }));

		api.getWorkspace.mockResolvedValue({ ...workspace, jobs: [...workspace.jobs, kenya] });
		await fireEvent.click(await picker.findByRole('button', { name: /Kenya long rains onset/ }));

		await waitFor(() =>
			expect(nav.goto).toHaveBeenCalledWith('/workspace/ws-1?run=run-9', expect.anything())
		);
		expect(api.linkWorkspaceJob).toHaveBeenCalledWith('ws-1', 'job-9', 'added');
		expect(screen.queryByRole('dialog', { name: 'Add an existing run' })).toBeNull();
		expect(within(productsList()).getByText(/Kenya long rains onset/)).toBeTruthy();
	});

	it('closes the panel over the stage when a product is opened, and on Escape, handing focus back', async () => {
		setPageUrl('http://localhost/workspace/ws-1?artifact=art-2');
		render(WorkspacePage);
		await screen.findByRole('heading', { name: 'False alarm rate map' });
		const openPicker = async () => {
			await fireEvent.click(within(productsList()).getByRole('button', { name: /New/ }));
			await fireEvent.click(await screen.findByRole('menuitem', { name: 'Add an existing run' }));
			return screen.findByRole('dialog', { name: 'Add an existing run' });
		};

		const panel = await openPicker();
		expect(panel.contains(document.activeElement)).toBe(true);
		await fireEvent.click(within(productsList()).getByText('Ethiopia Kiremt onset · AIFS, FuXi'));
		expect(screen.queryByRole('dialog', { name: 'Add an existing run' })).toBeNull();
		expect(nav.goto).toHaveBeenLastCalledWith('/workspace/ws-1?run=run-1', {
			replace: true,
			reset: false
		});
		await screen.findByRole('heading', { name: 'Ethiopia Kiremt onset · AIFS, FuXi' });

		await fireEvent.keyDown(await openPicker(), { key: 'Escape' });
		expect(screen.queryByRole('dialog', { name: 'Add an existing run' })).toBeNull();
		expect(document.activeElement).toBe(
			within(productsList()).getByRole('button', { name: /New/ })
		);
	});

	it('moves the keyboard to the composer on opening and back to the opener on collapsing', async () => {
		api.getCapabilities.mockResolvedValue({ chat: true });
		render(WorkspacePage);

		await fireEvent.click(await screen.findByRole('button', { name: 'Collapse the assistant' }));
		const opener = await screen.findByRole('button', { name: 'Open the assistant' });
		await waitFor(() => expect(document.activeElement).toBe(opener));

		await fireEvent.click(opener);
		await waitFor(() =>
			expect(document.activeElement).toBe(
				screen.getByRole('textbox', { name: 'Ask the assistant' })
			)
		);
	});

	it('lets the open products list be made wider or narrower, and offers no handle once it is collapsed', async () => {
		render(WorkspacePage);

		const handle = await screen.findByRole('separator', { name: /Resize the products list/ });
		const shell = handle.parentElement as HTMLElement;
		Object.defineProperty(shell, 'clientWidth', { value: 1400 });
		const width = () => parseFloat(shell.style.getPropertyValue('--products-width'));
		await fireEvent.keyDown(handle, { key: 'ArrowRight' });
		const narrow = width();
		await fireEvent.keyDown(handle, { key: 'ArrowRight' });
		const wide = width();
		await fireEvent.keyDown(handle, { key: 'ArrowLeft' });

		expect(wide).toBeGreaterThan(narrow);
		expect(width()).toBe(narrow);

		await fireEvent.click(screen.getByRole('button', { name: 'Collapse the products list' }));

		expect(screen.queryByRole('separator', { name: /Resize the products list/ })).toBeNull();
	});

	it('offers the assistant as a bar on a narrow screen, opening to the conversation and closing again without unmounting it', async () => {
		window.innerWidth = 1000;
		api.getCapabilities.mockResolvedValue({ chat: true });
		render(WorkspacePage);

		const bar = await screen.findByRole('button', { name: 'Open the assistant' });
		const mounted = () =>
			screen
				.getByRole('complementary', { name: 'Assistant' })
				.querySelector('[data-testid="stub-component"]');
		expect(mounted()).toBeNull();
		expect(screen.queryByRole('separator', { name: /Resize the assistant/ })).toBeNull();

		await fireEvent.click(bar);
		const close = await screen.findByRole('button', { name: 'Collapse the assistant' });
		const conversation = mounted();
		expect(conversation).not.toBeNull();
		await waitFor(() =>
			expect(document.activeElement).toBe(
				screen.getByRole('textbox', { name: 'Ask the assistant' })
			)
		);

		await fireEvent.click(close);
		const reopened = await screen.findByRole('button', { name: 'Open the assistant' });
		await waitFor(() => expect(document.activeElement).toBe(reopened));
		expect(mounted()).toBe(conversation);
	});

	it('keeps the new conversation mounted when collapsing after a workspace switch', async () => {
		window.innerWidth = 1000;
		api.getCapabilities.mockResolvedValue({ chat: true });
		render(WorkspacePage);
		await fireEvent.click(await screen.findByRole('button', { name: 'Open the assistant' }));
		await screen.findByRole('button', { name: 'Collapse the assistant' });
		api.getWorkspace.mockResolvedValue({ ...workspace, id: 'ws-2', name: 'Second workspace' });
		setPageUrl('http://localhost/workspace/ws-2');
		await waitFor(() => expect(api.getWorkspace).toHaveBeenLastCalledWith('ws-2'));
		const close = await screen.findByRole('button', { name: 'Collapse the assistant' });
		const mounted = () =>
			within(screen.getByRole('complementary', { name: 'Assistant' })).getByTestId(
				'stub-component'
			);
		const conversation = mounted();
		await fireEvent.click(close);
		await screen.findByRole('button', { name: 'Open the assistant' });
		expect(mounted()).toBe(conversation);
	});

	it('renames a file on the stage, and an emptied name restores the original', async () => {
		setPageUrl('http://localhost/workspace/ws-1?artifact=art-2');
		api.renameWorkspaceArtifact.mockResolvedValue({ ...workspace.artifacts[1], title: 'far_map' });
		render(WorkspacePage);
		await screen.findByRole('heading', { name: 'False alarm rate map' });

		await enterName('False alarm rate map', '  ', () => document.body);

		expect(api.renameWorkspaceArtifact).toHaveBeenCalledWith('ws-1', 'art-2', null);
		expect(await screen.findByRole('heading', { name: 'far_map' })).toBeTruthy();
		expect(screen.queryByRole('textbox')).toBeNull();
	});

	it('names an analysis, and keeps the field open with the reason when a name is refused', async () => {
		api.renameWorkspaceAnalysis
			.mockRejectedValueOnce(
				new ApiError(400, 'Names can be at most 80 characters.', 'PATCH failed')
			)
			.mockResolvedValueOnce({ turn_id: 'turn-abcdef12', title: 'FAR map', named_by: 'user' });
		render(WorkspacePage);
		await screen.findByRole('navigation', { name: 'Products' });
		const heading = within(productsList()).getByText(/^Analysis from /).textContent!;

		await enterName(heading, 'x'.repeat(90));
		expect(await screen.findByRole('alert')).toHaveProperty(
			'textContent',
			'Names can be at most 80 characters.'
		);

		const field = screen.getByRole('textbox', { name: /New name/ });
		await fireEvent.input(field, { target: { value: 'FAR map' } });
		await fireEvent.keyDown(field, { key: 'Enter' });

		expect(api.renameWorkspaceAnalysis).toHaveBeenLastCalledWith(
			'ws-1',
			'turn-abcdef12',
			'FAR map'
		);
		expect(await within(productsList()).findByText('FAR map')).toBeTruthy();
	});

	it('switches back to an unissued schedule from the phone picker', async () => {
		window.innerWidth = 390;
		const schedule = makeSchedule({
			name: 'Kiremt Mondays',
			last_job_id: null,
			last_run_issue_date: null,
			blend_id: null,
			model_source_ids: ['aifs']
		});
		api.getCapabilities.mockResolvedValue({
			chat: false,
			forecast_scheduling: true,
			local_forecast_unsupported: true
		});
		api.listForecastSchedules.mockResolvedValue([schedule]);
		api.getForecastModels.mockResolvedValue([{ id: 'aifs', display_name: 'AIFS' }]);
		api.getInitSources.mockResolvedValue([{ id: 'gfs', display_name: 'GFS' }]);
		render(WorkspacePage);
		const picker = await screen.findByRole('combobox', { name: 'Switch product' });
		const option = (await within(picker).findByRole('option', {
			name: schedule.name
		})) as HTMLOptionElement;
		await fireEvent.change(picker, { target: { value: option.value } });
		expect(await screen.findByRole('heading', { name: 'Schedule settings' })).toBeTruthy();
		expect(
			within(productsList()).getByRole('button', { name: 'Forecasts: 1. Show the products list' })
		).toBeTruthy();
		expect(screen.getByRole('heading', { name: schedule.name })).toBeTruthy();
		expect((picker as HTMLSelectElement).value).toBe(option.value);
		expect(await screen.findByText(/This computer cannot run live forecasts/)).toBeTruthy();
		expect(await screen.findByText(/04:00 UTC/)).toBeTruthy();
	});

	it('lists products in the quick switcher and switches the active stage product when changed', async () => {
		window.innerWidth = 900;
		render(WorkspacePage);

		const switcher = (await screen.findByRole('combobox', {
			name: 'Switch product'
		})) as HTMLSelectElement;
		const groups = Array.from(switcher.querySelectorAll('optgroup')).map((group) => ({
			label: group.label,
			options: Array.from(group.querySelectorAll('option')).map((option) => ({
				value: option.value,
				text: option.textContent
			}))
		}));

		expect(groups).toEqual([
			{
				label: 'Benchmarks',
				options: [{ value: 'run:run-1', text: 'Ethiopia Kiremt onset · AIFS, FuXi' }]
			},
			{
				label: 'Analyses',
				options: [
					{
						value: 'analysis:turn-abcdef12',
						text: expect.stringMatching(/^Analysis from /)
					}
				]
			}
		]);
		expect(switcher.value).toBe('run:run-1');

		await fireEvent.change(switcher, { target: { value: 'analysis:turn-abcdef12' } });

		expect(nav.goto).toHaveBeenLastCalledWith('/workspace/ws-1?artifact=art-2', expect.anything());
		expect(await screen.findByRole('heading', { name: 'False alarm rate map' })).toBeTruthy();
		expect(switcher.value).toBe('analysis:turn-abcdef12');
	});
});
