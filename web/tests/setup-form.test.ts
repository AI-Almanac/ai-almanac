import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { Dataset, ModelConfig } from '../src/lib/api';
import type { BenchmarkStore } from '../src/lib/benchmarks.svelte';

const api = vi.hoisted(() => ({
	getDatasets: vi.fn(),
	getModelsScoredWith: vi.fn(),
	updateChatBenchmarkConfig: vi.fn()
}));

vi.mock('../src/lib/api', async () => {
	const actual = await vi.importActual<typeof import('../src/lib/api')>('../src/lib/api');
	return {
		...actual,
		getDatasets: api.getDatasets,
		getModelsScoredWith: api.getModelsScoredWith,
		updateChatBenchmarkConfig: api.updateChatBenchmarkConfig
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
		api.updateChatBenchmarkConfig.mockReset();
	});

	it.each([
		{ level: 'adm2' as const, units: ['West Shewa', 'South West Shewa'], iso: 'ETH' },
		{ lat_min: 8, lat_max: 10, lon_min: 37, lon_max: 39 }
	])('keeps the workspace scoring area when the first observations set a region', async (area) => {
		api.getModelsScoredWith.mockResolvedValue([modelConfig()]);
		const form = setupForm();
		form.datasets = [dataset({ id: 'rain', region: 'ethiopia' }), dataset()];
		await form.startFrom({ datasetId: '', modelIds: [], sharedParams: { focus_area: area } });
		await form.setDatasetId('rain');
		form.toggleModel('fuxi');
		expect(form.sharedAdvancedParams.focus_area).toEqual(area);
		expect(form.selectedRegionId).toBe('ethiopia');
		await form.setDatasetId('obs-india');
		expect(form.sharedAdvancedParams.focus_area).toEqual(area);
	});

	it('offers the models that have data where the chosen observations do', async () => {
		api.getModelsScoredWith.mockResolvedValue([modelConfig()]);
		const form = setupForm();

		await form.setDatasetId('obs-india');

		expect(form.availableModels.map((model) => model.id)).toEqual(['fuxi']);
		expect(form.selectedRegionId).toBe('india');
		expect(form.selectedModelIds).toEqual([]);
		expect(api.getModelsScoredWith).toHaveBeenCalledWith('obs-india');
	});

	it('can run on observations filed under no region', async () => {
		api.getModelsScoredWith.mockResolvedValue([modelConfig({ region: '' })]);
		const form = setupForm();
		form.datasets = [dataset({ id: 'obs-unfiled', region: null })];

		await form.setDatasetId('obs-unfiled');
		form.toggleModel('fuxi');

		expect(form.selectedRegionId).toBe('');
		expect(form.canRun).toBe(true);
	});

	it('drops a picked model that has no data where newly chosen observations do', async () => {
		api.getModelsScoredWith.mockResolvedValueOnce([modelConfig()]).mockResolvedValueOnce([]);
		const form = setupForm();
		form.datasets = [dataset(), dataset({ id: 'obs-elsewhere', region: null })];
		await form.setDatasetId('obs-india');
		form.toggleModel('fuxi');

		await form.setDatasetId('obs-elsewhere');

		expect(form.availableModels).toEqual([]);
		expect(form.selectedModelIds).toEqual([]);
	});

	it('keeps the latest dataset’s models when a previous request finishes late', async () => {
		const first = Promise.withResolvers<ModelConfig[]>();
		api.getModelsScoredWith
			.mockReturnValueOnce(first.promise)
			.mockResolvedValueOnce([modelConfig({ id: 'aifs' })]);
		const form = setupForm();
		form.datasets = [dataset(), dataset({ id: 'obs-elsewhere' })];

		const pending = form.setDatasetId('obs-india');
		await form.setDatasetId('obs-elsewhere');
		form.toggleModel('aifs');
		first.resolve([modelConfig()]);
		await pending;

		expect(form.availableModels.map((model) => model.id)).toEqual(['aifs']);
		expect(form.selectedModelIds).toEqual(['aifs']);
	});

	it('seeds model overrides clamped to the dataset coverage', async () => {
		api.getModelsScoredWith.mockResolvedValue([modelConfig()]);
		const form = setupForm();
		await form.setDatasetId('obs-india');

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
		await form.setDatasetId('imd-2');
		form.toggleModel('fuxi');

		await form.setDatasetId('imd-025');

		expect(form.availableModels.map((model) => model.id)).toEqual(['aifs_v2']);
		expect(form.selectedModelIds).toEqual([]);
	});

	it('applies a chat-produced spec to the selection state', async () => {
		api.getModelsScoredWith.mockResolvedValue([modelConfig()]);
		const form = setupForm();

		await form.applySpec({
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
		await form.setDatasetId('obs-india');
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
		await form.setDatasetId('obs-india');
		form.toggleModel('fuxi');

		await form.setDatasetId('obs-india-long');
		form.setOverride('fuxi', 'start_year_clim', '2018');

		expect(form.yearsCustomised).toBe(false);
	});

	it('cleans stale flat legacy keys and threshold fields when switching to Two-stage', async () => {
		const submitRuns = vi.fn().mockResolvedValue({ runId: 'run-1', jobs: [] });
		const acceptSubmittedJobs = vi.fn();
		api.getModelsScoredWith.mockResolvedValue([modelConfig({ forecast_steps: 60 })]);
		const form = new BenchmarkSetupForm(
			() => ({ submitRuns, acceptSubmittedJobs }) as unknown as BenchmarkStore,
			() => {}
		);
		form.datasets = [dataset()];
		await form.setDatasetId('obs-india');
		form.toggleModel('fuxi');

		form.setSharedParam('wet_threshold', 20);
		form.setSharedParam('wet_spell', 5);
		form.setSharedParam('thresh_file', '/thresholds/india.nc');
		form.setSharedParam('thresh_var', 'rain_thresh');

		form.setOnsetRule('two_stage');
		form.setOnsetRuleParam('stage1_days', '7');
		form.setOnsetRuleParam('stage2_days', '14');
		form.setOnsetRuleParam('inclusive', false);
		form.setSharedParam('mok', '06-01');

		await form.runBenchmark();

		expect(submitRuns).toHaveBeenCalledTimes(1);
		const submitted = submitRuns.mock.calls[0][0].sharedParams;
		expect(submitted.onset_rule).toBe('two_stage');
		expect(submitted.onset_rule_params).toEqual({
			stage1_days: 7,
			stage2_days: 14,
			inclusive: false
		});
		expect(submitted.mok).toBe('06-01');
		expect(submitted.wet_threshold).toBeUndefined();
		expect(submitted.wet_spell).toBeUndefined();
		expect(submitted.thresh_file).toBeUndefined();
		expect(submitted.thresh_var).toBeUndefined();
	});

	it('preserves verification presets, ref_model_source_id, thresh_var, and onset_percentage_threshold', async () => {
		const submitRuns = vi.fn().mockResolvedValue({ runId: 'run-2', jobs: [] });
		const acceptSubmittedJobs = vi.fn();
		api.getModelsScoredWith.mockResolvedValue([
			modelConfig({ id: 'aifs', probabilistic: true, members: '11', forecast_steps: 45 }),
			modelConfig({ id: 'ecmwf', display_name: 'ECMWF', forecast_steps: 45 })
		]);
		const form = new BenchmarkSetupForm(
			() => ({ submitRuns, acceptSubmittedJobs }) as unknown as BenchmarkStore,
			() => {}
		);
		form.datasets = [dataset()];
		await form.setDatasetId('obs-india');
		form.toggleModel('aifs');
		form.setOverride('aifs', 'onset_percentage_threshold', '0.6');
		form.applyVerificationPreset('operational_weekly');
		form.setReferenceModelSourceId('ecmwf');
		form.setSharedParam('thresh_file', '/data/thresh.nc');
		form.setSharedParam('thresh_var', 'onset_mm');

		expect(form.forecastWindowDays).toBe(28);
		expect(form.verificationPreset).toBe('operational_weekly');

		await form.runBenchmark();

		const call = submitRuns.mock.calls[0][0];
		expect(call.sharedParams.max_forecast_day).toBe(28);
		expect(call.sharedParams.verification_window_list).toEqual([
			[1, 7],
			[8, 14],
			[15, 21],
			[22, 28]
		]);
		expect(call.sharedParams.tolerance_days_list).toEqual([2, 3, 4, 5]);
		expect(call.sharedParams.day_bins).toEqual([
			[1, 7],
			[8, 14],
			[15, 21],
			[22, 28]
		]);
		expect(call.sharedParams.ref_model_source_id).toBe('ecmwf');
		expect(call.sharedParams.thresh_file).toBe('/data/thresh.nc');
		expect(call.sharedParams.thresh_var).toBe('onset_mm');
		expect(call.perModelOverrides.aifs.onset_percentage_threshold).toBe(0.6);

		// Standard 15-day preset clears custom schedule lists and resets to 30 days.
		form.applyVerificationPreset('standard_15');
		expect(form.forecastWindowDays).toBe(30);
		expect(form.verificationPreset).toBe('standard_15');
	});

	it('blocks submission when onset rule lookahead exceeds selected model forecast_steps', async () => {
		api.getModelsScoredWith.mockResolvedValue([modelConfig({ id: 'short', forecast_steps: 35 })]);
		const form = setupForm();
		await form.setDatasetId('obs-india');
		form.toggleModel('short');

		form.setOnsetRule('two_stage');
		form.setOnsetRuleParam('stage1_days', '10');
		form.setOnsetRuleParam('stage2_days', '10');

		expect(form.onsetValidationErrors.length).toBeGreaterThan(0);
		expect(form.canRun).toBe(false);
	});

	it('emits explicit null for cleared advanced params when syncing in a chat session', async () => {
		api.getModelsScoredWith.mockResolvedValue([
			modelConfig({ id: 'fuxi', forecast_steps: 60 }),
			modelConfig({ id: 'ecmwf', display_name: 'ECMWF', forecast_steps: 60 })
		]);
		const form = setupForm();
		form.chatSessionId = 'chat-1';
		const initialSpec = {
			intent: 'compare onset skill',
			status: 'runnable' as const,
			region_id: 'india',
			region_name: 'India',
			romp_region: 'India',
			event_type: 'monsoon_onset',
			dataset_id: 'obs-india',
			dataset_name: 'IMD Rainfall',
			model_ids: ['fuxi'],
			model_names: ['FuXi'],
			forecast_window_days: 28,
			advanced_params: {
				onset_rule: 'two_stage',
				onset_rule_params: { stage1_days: 7, stage2_days: 14 },
				verification_window_list: [
					[1, 7],
					[8, 14],
					[15, 21],
					[22, 28]
				],
				tolerance_days_list: [2, 3, 4, 5],
				day_bins: [
					[1, 7],
					[8, 14],
					[15, 21],
					[22, 28]
				],
				ref_model_source_id: 'ecmwf',
				mok: '06-01',
				thresh_file: '/thresholds/india.nc',
				thresh_var: 'rain_thresh',
				wet_threshold: 25,
				wet_spell: 5
			},
			missing_fields: [],
			assumptions: []
		};
		await form.applySpec(initialSpec);

		api.updateChatBenchmarkConfig.mockResolvedValue({
			benchmark_config: { ...initialSpec, forecast_window_days: 30, advanced_params: {} },
			benchmark_validation: {
				can_run: true,
				status: 'runnable',
				missing_fields: [],
				errors: [],
				warnings: []
			}
		});

		// Reset rule, verification preset, baseline model, MOK, threshold, and wet params.
		form.setOnsetRule('legacy');
		form.applyVerificationPreset('standard_15');
		form.setReferenceModelSourceId('');
		form.setSharedParam('mok', '');
		form.setSharedParam('thresh_file', '');
		form.setSharedParam('thresh_var', '');
		form.setSharedParam('wet_threshold', '');
		form.setOnsetRuleParam('wet_spell', '');

		await form.syncBenchmarkConfig();

		expect(api.updateChatBenchmarkConfig).toHaveBeenCalledTimes(1);
		const sentPatch = api.updateChatBenchmarkConfig.mock.calls[0][1];
		expect(sentPatch.forecast_window_days).toBe(30);
		expect(sentPatch.advanced_params).toMatchObject({
			onset_rule: null,
			onset_rule_params: null,
			verification_window_list: null,
			tolerance_days_list: null,
			day_bins: null,
			ref_model_source_id: null,
			mok: null,
			thresh_file: null,
			thresh_var: null,
			wet_threshold: null,
			wet_spell: null
		});
	});

	it('emits explicit null for deleted legacy keys when switching to two_stage in a chat session', async () => {
		api.getModelsScoredWith.mockResolvedValue([modelConfig({ id: 'fuxi', forecast_steps: 60 })]);
		const form = setupForm();
		form.chatSessionId = 'chat-2';
		const initialSpec = {
			intent: 'compare onset skill',
			status: 'runnable' as const,
			region_id: 'india',
			region_name: 'India',
			romp_region: 'India',
			event_type: 'monsoon_onset',
			dataset_id: 'obs-india',
			dataset_name: 'IMD Rainfall',
			model_ids: ['fuxi'],
			model_names: ['FuXi'],
			forecast_window_days: 30,
			advanced_params: {
				wet_threshold: 25,
				wet_spell: 5,
				dry_spell: 7,
				dry_extent: 10,
				thresh_file: '/thresholds/india.nc',
				thresh_var: 'rain_thresh'
			},
			missing_fields: [],
			assumptions: []
		};
		await form.applySpec(initialSpec);

		api.updateChatBenchmarkConfig.mockResolvedValue({
			benchmark_config: { ...initialSpec, advanced_params: { onset_rule: 'two_stage' } },
			benchmark_validation: {
				can_run: true,
				status: 'runnable',
				missing_fields: [],
				errors: [],
				warnings: []
			}
		});

		form.setOnsetRule('two_stage');
		await form.syncBenchmarkConfig();

		const sentPatch = api.updateChatBenchmarkConfig.mock.calls[0][1];
		expect(sentPatch.advanced_params).toMatchObject({
			onset_rule: 'two_stage',
			wet_threshold: null,
			wet_spell: null,
			dry_spell: null,
			dry_extent: null,
			thresh_file: null,
			thresh_var: null
		});
	});

	it('preserves forecastWindowDays when starting from a 45-day run', async () => {
		api.getModelsScoredWith.mockResolvedValue([modelConfig({ id: 'fuxi', forecast_steps: 60 })]);
		const form = setupForm();

		await form.startFrom({
			regionId: 'india',
			datasetId: 'obs-india',
			modelIds: ['fuxi'],
			forecastWindowDays: 45,
			sharedParams: {
				verification_window_list: [
					[1, 15],
					[16, 30],
					[31, 45]
				],
				tolerance_days_list: [3, 5, 7],
				day_bins: [
					[1, 5],
					[6, 10],
					[11, 15],
					[16, 20],
					[21, 25],
					[26, 30],
					[31, 35],
					[36, 40],
					[41, 45]
				]
			}
		});

		expect(form.forecastWindowDays).toBe(45);
		expect(form.verificationPreset).toBe('extended_45');
	});

	it('clears stale ref_model_source_id when changing to a dataset where that model is unavailable', async () => {
		api.getModelsScoredWith
			.mockResolvedValueOnce([
				modelConfig({ id: 'fuxi', grid_step_deg: 2 }),
				modelConfig({ id: 'ecmwf', display_name: 'ECMWF', grid_step_deg: 2 })
			])
			.mockResolvedValueOnce([modelConfig({ id: 'aifs', grid_step_deg: 0.25 })]);
		const form = setupForm();
		form.datasets = [
			dataset({ id: 'obs-india', grid_step_deg: 2 }),
			dataset({ id: 'obs-elsewhere', region: null, grid_step_deg: 0.25 })
		];

		await form.setDatasetId('obs-india');
		form.toggleModel('fuxi');
		form.setReferenceModelSourceId('ecmwf');
		expect(form.sharedAdvancedParams.ref_model_source_id).toBe('ecmwf');

		await form.setDatasetId('obs-elsewhere');

		expect(form.sharedAdvancedParams.ref_model_source_id).toBeNull();
	});
});

it('selects observations registered from an empty benchmark and loads compatible models', async () => {
	const form = setupForm();
	form.datasets = [];
	api.getDatasets.mockResolvedValue([dataset({ obs_file_pattern: 'rain-{}.nc' })]);
	api.getModelsScoredWith.mockResolvedValue([modelConfig()]);
	await form.observationsAdded('obs-india');
	expect(form.selectedDataset?.name).toBe('IMD Rainfall');
	expect(form.selectedRegionId).toBe('india');
	expect(form.sharedAdvancedParams.obs_file_pattern).toBe('rain-{}.nc');
	expect(api.getModelsScoredWith).toHaveBeenCalledWith('obs-india');
});

describe('adding a model from benchmark setup', () => {
	beforeEach(() => {
		api.getModelsScoredWith.mockReset();
	});

	it('selects the new model once it is offered with the chosen observations', async () => {
		api.getModelsScoredWith.mockResolvedValueOnce([]).mockResolvedValueOnce([modelConfig()]);
		const form = setupForm();
		await form.setDatasetId('obs-india');

		await form.modelAdded('fuxi');

		expect(form.selectedModelIds).toEqual(['fuxi']);
	});

	it('says so when the model list cannot be refreshed after adding', async () => {
		api.getModelsScoredWith
			.mockResolvedValueOnce([])
			.mockRejectedValueOnce(new Error('Service unavailable'));
		const form = setupForm();
		await form.setDatasetId('obs-india');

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
		await form.setDatasetId('obs-india');

		await form.modelAdded('fuxi');

		expect(form.selectedModelIds).toEqual([]);
		expect(form.otherGridModels.map((model) => model.id)).toEqual(['fuxi']);
	});
});
