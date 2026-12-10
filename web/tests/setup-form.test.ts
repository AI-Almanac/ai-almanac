import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { Dataset, ModelConfig } from '../src/lib/api';
import type { BenchmarkStore } from '../src/lib/benchmarks.svelte';

const api = vi.hoisted(() => ({
	getModelsScoredWith: vi.fn()
}));

vi.mock('../src/lib/api', async () => {
	const actual = await vi.importActual<typeof import('../src/lib/api')>('../src/lib/api');
	return {
		...actual,
		getModelsScoredWith: api.getModelsScoredWith
	};
});

import { BenchmarkSetupForm } from '../src/lib/components/benchmark-setup/setup-form.svelte';

function modelConfig(overrides: Partial<ModelConfig> = {}): ModelConfig {
	return {
		id: 'fuxi',
		display_name: 'FuXi',
		region: 'india',
		model_type: 'graph',
		model_dir: '/models/fuxi',
		model_var: 'tp',
		unit_cvt: null,
		file_pattern: '{}.nc',
		probabilistic: false,
		members: null,
		init_days: '0,3',
		start_date: '2015-05-01',
		end_date: '2024-09-30',
		start_year_clim: 2015,
		end_year_clim: 2024,
		...overrides
	};
}

function dataset(overrides: Partial<Dataset> = {}): Dataset {
	return {
		id: 'obs-india',
		name: 'IMD Rainfall',
		status: 'ready',
		region: 'india',
		is_demo: false,
		created_at: '2026-06-01T00:00:00Z',
		obs_year_start: 2018,
		obs_year_end: 2022,
		...overrides
	};
}

function setupForm(): BenchmarkSetupForm {
	const store = {} as BenchmarkStore;
	const form = new BenchmarkSetupForm(
		() => store,
		() => {}
	);
	form.datasets = [dataset()];
	form.regions = [
		{
			id: 'india',
			display_name: 'India',
			romp_region: 'India',
			description: '',
			has_data: true,
			source_count: 1,
			lat_min: 6,
			lat_max: 36,
			lon_min: 68,
			lon_max: 98,
			land_only: true,
			shp_only: false,
			is_builtin: true,
			boundary_iso: 'IND'
		}
	];
	return form;
}

describe('BenchmarkSetupForm', () => {
	beforeEach(() => {
		api.getModelsScoredWith.mockReset();
	});

	it('offers the models that have data where the chosen observations do', async () => {
		api.getModelsScoredWith.mockResolvedValue([modelConfig()]);
		const form = setupForm();

		form.setDatasetId('obs-india');
		await vi.waitFor(() => expect(form.models).toHaveLength(1));

		expect(form.selectedRegionId).toBe('india');
		expect(form.selectedModelIds).toEqual([]);
		expect(api.getModelsScoredWith).toHaveBeenCalledWith('obs-india');
	});

	it('can run on observations filed under no region', async () => {
		api.getModelsScoredWith.mockResolvedValue([modelConfig({ region: '' })]);
		const form = setupForm();
		form.datasets = [dataset({ id: 'obs-unfiled', region: null })];

		form.setDatasetId('obs-unfiled');
		await vi.waitFor(() => expect(form.models).toHaveLength(1));
		form.toggleModel('fuxi');

		expect(form.selectedRegionId).toBe('');
		expect(form.canRun).toBe(true);
	});

	it('drops a picked model that has no data where newly chosen observations do', async () => {
		api.getModelsScoredWith.mockResolvedValueOnce([modelConfig()]).mockResolvedValueOnce([]);
		const form = setupForm();
		form.datasets = [dataset(), dataset({ id: 'obs-elsewhere', region: null })];
		form.setDatasetId('obs-india');
		await vi.waitFor(() => expect(form.models).toHaveLength(1));
		form.toggleModel('fuxi');

		form.setDatasetId('obs-elsewhere');
		await vi.waitFor(() => expect(form.models).toHaveLength(0));

		expect(form.selectedModelIds).toEqual([]);
	});

	it('seeds model overrides clamped to the dataset coverage', async () => {
		api.getModelsScoredWith.mockResolvedValue([modelConfig()]);
		const form = setupForm();
		form.setDatasetId('obs-india');
		await vi.waitFor(() => expect(form.models).toHaveLength(1));

		form.toggleModel('fuxi');

		expect(form.selectedModelIds).toEqual(['fuxi']);
		const override = form.perModelOverrides.fuxi;
		expect(override.start_date).toBe('2018-05-01');
		expect(override.end_date).toBe('2022-09-30');
		expect(override.start_year_clim).toBe(2018);
		expect(override.end_year_clim).toBe(2022);
	});

	it('offers only models on the ground truth grid and drops off-grid picks', async () => {
		api.getModelsScoredWith.mockResolvedValue([
			modelConfig({ id: 'fuxi', grid_step_deg: 2 }),
			modelConfig({ id: 'aifs_v2', grid_step_deg: 0.25 })
		]);
		const form = setupForm();
		form.datasets = [
			dataset({ id: 'imd-2', grid_step_deg: 2 }),
			dataset({ id: 'imd-025', grid_step_deg: 0.25 })
		];
		form.setDatasetId('imd-2');
		await vi.waitFor(() => expect(form.models).toHaveLength(2));
		form.toggleModel('fuxi');

		form.setDatasetId('imd-025');

		expect(form.availableModels.map((model) => model.id)).toEqual(['aifs_v2']);
		expect(form.selectedModelIds).toEqual([]);
	});

	it('applies a chat-produced spec to the selection state', () => {
		api.getModelsScoredWith.mockResolvedValue([modelConfig()]);
		const form = setupForm();

		form.applySpec({
			intent: 'compare onset skill',
			status: 'runnable',
			region_id: 'india',
			region_name: 'India',
			romp_region: 'India',
			event_type: 'monsoon_onset',
			dataset_id: 'obs-india',
			dataset_name: 'IMD Rainfall',
			model_ids: ['fuxi'],
			model_names: ['FuXi'],
			forecast_window_days: 45,
			advanced_params: { wet_threshold: 5, per_model_params: { fuxi: { init_days: '0' } } },
			missing_fields: [],
			assumptions: []
		});

		expect(form.selectedRegionId).toBe('india');
		expect(form.selectedDatasetId).toBe('obs-india');
		expect(form.selectedModelIds).toEqual(['fuxi']);
		expect(form.forecastWindowDays).toBe(45);
		expect(form.sharedAdvancedParams).toEqual({ wet_threshold: 5 });
		expect(form.perModelOverrides).toEqual({ fuxi: { init_days: '0' } });
		expect(api.getModelsScoredWith).toHaveBeenCalledWith('obs-india');
	});

	it('reports the years and onset sections as customised only once the user changes them', async () => {
		api.getModelsScoredWith.mockResolvedValue([modelConfig()]);
		const form = setupForm();
		form.setDatasetId('obs-india');
		await vi.waitFor(() => expect(form.models).toHaveLength(1));
		form.toggleModel('fuxi');
		form.setSharedParam('obs_file_pattern', '{}.nc');

		expect(form.yearsCustomised).toBe(false);
		expect(form.onsetCustomised).toBe(false);

		form.setOverride('fuxi', 'start_date', '2019-05-01');
		form.setSharedParam('wet_spell', 5);

		expect(form.yearsCustomised).toBe(true);
		expect(form.onsetCustomised).toBe(true);
	});

	it('keeps the years section at its defaults across a dataset switch and a retyped default', async () => {
		api.getModelsScoredWith.mockResolvedValue([modelConfig()]);
		const form = setupForm();
		form.datasets = [
			dataset(),
			dataset({ id: 'obs-india-long', obs_year_start: 2000, obs_year_end: 2024 })
		];
		form.setDatasetId('obs-india');
		await vi.waitFor(() => expect(form.models).toHaveLength(1));
		form.toggleModel('fuxi');

		form.setDatasetId('obs-india-long');
		form.setOverride('fuxi', 'start_year_clim', '2018');

		expect(form.yearsCustomised).toBe(false);
	});
});

describe('adding a model from benchmark setup', () => {
	beforeEach(() => {
		api.getModelsScoredWith.mockReset();
	});

	it('selects the new model once it is offered with the chosen observations', async () => {
		api.getModelsScoredWith.mockResolvedValueOnce([]).mockResolvedValueOnce([modelConfig()]);
		const form = setupForm();
		form.setDatasetId('obs-india');
		await vi.waitFor(() => expect(api.getModelsScoredWith).toHaveBeenCalledTimes(1));

		await form.modelAdded('fuxi');

		expect(form.selectedModelIds).toEqual(['fuxi']);
	});

	it('says so when the model list cannot be refreshed after adding', async () => {
		api.getModelsScoredWith
			.mockResolvedValueOnce([])
			.mockRejectedValueOnce(new Error('Service unavailable'));
		const form = setupForm();
		form.setDatasetId('obs-india');
		await vi.waitFor(() => expect(api.getModelsScoredWith).toHaveBeenCalledTimes(1));

		await form.modelAdded('fuxi');

		expect(form.error).toContain('Your model was added');
		expect(form.selectedModelIds).toEqual([]);
	});

	it('leaves a new model on another grid unselected, and names it', async () => {
		api.getModelsScoredWith
			.mockResolvedValueOnce([])
			.mockResolvedValueOnce([modelConfig({ grid_step_deg: 0.25 })]);
		const form = setupForm();
		form.datasets = [dataset({ grid_step_deg: 1 })];
		form.setDatasetId('obs-india');
		await vi.waitFor(() => expect(api.getModelsScoredWith).toHaveBeenCalledTimes(1));

		await form.modelAdded('fuxi');

		expect(form.selectedModelIds).toEqual([]);
		expect(form.otherGridModels.map((model) => model.id)).toEqual(['fuxi']);
	});
});
