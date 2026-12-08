import { fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { Blend, ForecastCheck, ForecastModel } from '../src/lib/api';
import { checkForecast } from '../src/lib/api/forecasts';
import ForecastForm from '../src/lib/components/forecast-setup/ForecastForm.svelte';
import {
	canSubmit,
	checkSummary,
	forecastRequest,
	runnableModels,
	sharedInitSources,
	unlinkedModels,
	type ForecastFields
} from '../src/lib/components/forecast-setup/forecast-form';

vi.mock('../src/lib/api/forecasts', async (importOriginal) => ({
	...(await importOriginal<typeof import('../src/lib/api/forecasts')>()),
	checkForecast: vi.fn()
}));

const blend = {
	id: 'blend-1',
	name: 'Kiremt blend',
	status: 'complete',
	model_names: ['aifs_eth', 'fuxi_eth'],
	forecast_models: { aifs_eth: 'aifs' }
} as unknown as Blend;

const models = [
	{ id: 'aifs', display_name: 'AIFS' },
	{ id: 'fuxi', display_name: 'FuXi' }
] as unknown as ForecastModel[];

const fields: ForecastFields = {
	basis: 'blend',
	blendId: 'blend-1',
	modelNames: ['aifs_eth'],
	standaloneModelIds: [],
	initSource: 'gfs',
	season: null,
	seasonYear: undefined,
	firstIssueDate: '',
	lastIssueDate: ''
};

describe('the models a forecast can run', () => {
	it('are the blend’s models that are linked to a live forecast model', () => {
		expect(runnableModels(blend, models)).toEqual([{ name: 'aifs_eth', model: models[0] }]);
		expect(unlinkedModels(blend)).toEqual(['fuxi_eth']);
	});

	it('are none before a blend is chosen', () => {
		expect(runnableModels(null, models)).toEqual([]);
		expect(unlinkedModels(null)).toEqual([]);
	});
});

describe('whether a forecast can be submitted', () => {
	const linked = { ...blend, forecast_models: { aifs_eth: 'aifs', fuxi_eth: 'fuxi' } } as Blend;

	it('needs a blend, a model, and every model of the blend linked', () => {
		expect(canSubmit(fields, linked)).toBe(true);
		expect(canSubmit(fields, blend)).toBe(false);
		expect(canSubmit({ ...fields, modelNames: [] }, linked)).toBe(false);
		expect(canSubmit({ ...fields, blendId: '' }, null)).toBe(false);
	});

	it('needs only a model when it runs without a blend', () => {
		const standalone = { ...fields, basis: 'standalone' as const, blendId: '' };
		expect(canSubmit({ ...standalone, standaloneModelIds: ['aifs'] }, null)).toBe(true);
		expect(canSubmit(standalone, null)).toBe(false);
	});
});

describe('the request a forecast is submitted with', () => {
	it('leaves out the settings left at their defaults', () => {
		expect(forecastRequest({ ...fields, initSource: '' })).toEqual({
			blend_id: 'blend-1',
			forecast_model_ids: ['aifs_eth']
		});
	});

	it('carries the issue dates that were given', () => {
		expect(
			forecastRequest({ ...fields, firstIssueDate: '2026-05-13', lastIssueDate: '2026-06-30' })
				.params
		).toEqual({
			init_source: 'gfs',
			first_issue_date: '2026-05-13',
			last_issue_date: '2026-06-30'
		});
	});

	it('runs models on their own when no blend is used', () => {
		expect(
			forecastRequest({ ...fields, basis: 'standalone', standaloneModelIds: ['aifs'] })
		).toEqual({ models: ['aifs'], params: { init_source: 'gfs' } });
	});

	it('runs over the workspace season when there is one', () => {
		const season = {
			name: 'Kiremt',
			onset_search_start: '06-01',
			reference_onset: '06-15',
			last_issue_date: '09-30'
		};
		expect(forecastRequest({ ...fields, season }).season).toEqual(season);
	});

	it('names a season year only when one was chosen, to forecast an ended season again', () => {
		expect(forecastRequest({ ...fields, seasonYear: 2026 }).season_year).toBe(2026);
		expect(forecastRequest({ ...fields, seasonYear: NaN })).not.toHaveProperty('season_year');
	});
});

describe('ForecastForm unlinked archive link', () => {
	it('links directly to data source settings in a new tab when a blend member is not linked yet', () => {
		render(ForecastForm, {
			blends: [blend],
			forecastModels: models,
			initSources: [{ id: 'gfs', display_name: 'GFS (NOAA)' }],
			startBlendId: blend.id,
			onSubmitted: vi.fn(),
			onCancel: vi.fn()
		});

		const link = screen.getByRole('link', { name: 'data source settings' });
		expect(link.getAttribute('href')).toBe('/data-sources');
		expect(link.getAttribute('target')).toBe('_blank');
		expect(link.getAttribute('rel')).toBe('noopener noreferrer');
		expect(screen.queryByRole('button', { name: 'Refresh models' })).toBeNull();
	});

	it('offers a Refresh models button when onRefresh is provided and disables it while busy', async () => {
		let finishRefresh!: () => void;
		const onRefresh = vi.fn(
			() =>
				new Promise<void>((resolve) => {
					finishRefresh = resolve;
				})
		);

		render(ForecastForm, {
			blends: [blend],
			forecastModels: models,
			initSources: [{ id: 'gfs', display_name: 'GFS (NOAA)' }],
			startBlendId: blend.id,
			onSubmitted: vi.fn(),
			onCancel: vi.fn(),
			onRefresh
		});

		const button = screen.getByRole('button', { name: 'Refresh models' }) as HTMLButtonElement;
		expect(button.disabled).toBe(false);

		await fireEvent.click(button);

		expect(onRefresh).toHaveBeenCalledTimes(1);
		expect(button.disabled).toBe(true);
		expect(button.textContent?.trim()).toBe('Refreshing…');

		finishRefresh();

		await waitFor(() => expect(button.disabled).toBe(false));
		expect(button.textContent?.trim()).toBe('Refresh models');
	});
});

describe('starting data', () => {
	const gfs = { id: 'gfs', display_name: 'GFS (NOAA)' };
	const ifs = { id: 'ifs', display_name: 'IFS (ECMWF)' };
	const ifsOnly = { id: 'aifs', display_name: 'AIFS', init_sources: ['ifs'] } as ForecastModel;
	const anySource = { id: 'fuxi', display_name: 'FuXi' } as ForecastModel;

	it('offers only the sources every chosen model can start from', () => {
		expect(sharedInitSources([ifsOnly, anySource], [gfs, ifs])).toEqual([ifs]);
		expect(sharedInitSources([anySource], [gfs, ifs])).toEqual([gfs, ifs]);
	});

	it('moves a blend whose model needs IFS off the GFS default', async () => {
		const linkedBlend = {
			...blend,
			forecast_models: { aifs_eth: 'aifs', fuxi_eth: 'fuxi' }
		} as unknown as Blend;
		render(ForecastForm, {
			blends: [linkedBlend],
			forecastModels: [ifsOnly, anySource],
			initSources: [gfs, ifs],
			startBlendId: linkedBlend.id,
			startModelNames: ['aifs_eth'],
			onSubmitted: vi.fn(),
			onCancel: vi.fn()
		});

		const gfsOption = screen.getByRole('option', { name: 'GFS (NOAA)' }) as HTMLOptionElement;
		await waitFor(() => expect(gfsOption.disabled).toBe(true));
		expect(
			(screen.getByRole('option', { name: 'IFS (ECMWF)' }) as HTMLOptionElement).selected
		).toBe(true);
	});
});

describe('what a passed check says', () => {
	it('counts issue dates and GPU time, naming each model as people know it', () => {
		const check = {
			can_run: true,
			models: [
				{
					model: 'aifs_v2',
					live_model: 'aifs',
					season_cache_ready: false,
					issue_dates_planned: 12,
					issue_dates_missing: ['2026-07-01', '2026-07-02'],
					gpu_estimate: { issue_dates: 2, containers: 1, gpu_minutes: 8, wall_minutes: 8 }
				},
				{
					model: 'fuxi_eth',
					live_model: 'fuxi',
					season_cache_ready: true,
					issue_dates_planned: 12,
					issue_dates_missing: [],
					gpu_estimate: { issue_dates: 0, containers: 0, gpu_minutes: 0, wall_minutes: 0 }
				}
			]
		} as unknown as ForecastCheck;

		expect(checkSummary(check, models)).toEqual({
			issueDates: 12,
			gpuMinutes: 8,
			models: [
				{ name: 'AIFS', ready: false, toGenerate: 2 },
				{ name: 'FuXi', ready: true, toGenerate: 0 }
			]
		});
	});
});

describe('ForecastForm season', () => {
	beforeEach(() => vi.mocked(checkForecast).mockReset());

	const ifs = { id: 'ifs', display_name: 'IFS (ECMWF)' };
	const aifs2 = { id: 'aifs2', display_name: 'AIFS2', init_sources: ['ifs'] } as ForecastModel;
	const aifsBlend = {
		...blend,
		model_names: ['aifs_v2'],
		forecast_models: { aifs_v2: 'aifs2' }
	} as unknown as Blend;
	const season = {
		year: 2026,
		phase: 'ended',
		first_issue_date: '2026-05-01',
		last_issue_date: '2026-07-31',
		summary: 'Re-forecast of Rainy season 2026, which ran from 1 May 2026 to 31 July 2026.'
	};

	function renderForm(startSeasonYear: number | null = 2026) {
		return render(ForecastForm, {
			blends: [aifsBlend],
			forecastModels: [aifs2],
			initSources: [ifs],
			startBlendId: aifsBlend.id,
			startModelNames: ['aifs_v2'],
			startSeasonYear,
			onSubmitted: vi.fn(),
			onCancel: vi.fn()
		});
	}

	it('forecasts the workspace’s season year and shows where the models’ init data starts it', async () => {
		vi.mocked(checkForecast).mockResolvedValue({
			season,
			models: [],
			can_run: true,
			starts_for_init_data: { model: 'AIFS2', date: '2026-05-13' }
		} as unknown as ForecastCheck);

		renderForm();

		expect((screen.getByLabelText(/^Season year/) as HTMLInputElement).value).toBe('2026');
		await waitFor(() =>
			expect((screen.getByLabelText('From') as HTMLInputElement).value).toBe('2026-05-13')
		);
		expect(screen.getByText(/AIFS2 has IFS \(ECMWF\) data from/)).toBeTruthy();
		expect(vi.mocked(checkForecast)).toHaveBeenCalledOnce();
		expect(vi.mocked(checkForecast)).toHaveBeenCalledWith(
			expect.objectContaining({ season_year: 2026, params: { init_source: 'ifs' } })
		);
	});

	it('leaves the season year to the server when the workspace has none', async () => {
		vi.mocked(checkForecast).mockResolvedValue({
			season,
			models: [],
			can_run: true
		} as unknown as ForecastCheck);

		renderForm(null);

		await waitFor(() => expect(vi.mocked(checkForecast)).toHaveBeenCalled());
		expect(vi.mocked(checkForecast).mock.lastCall?.[0]).not.toHaveProperty('season_year');
	});

	it('shows why a forecast can’t run and holds it back', async () => {
		vi.mocked(checkForecast).mockResolvedValue({
			season,
			models: [],
			can_run: false,
			reason: 'Rainy season 2027 has not started.'
		} as unknown as ForecastCheck);

		renderForm();

		expect(await screen.findByRole('alert')).toHaveProperty(
			'textContent',
			'Rainy season 2027 has not started.'
		);
		expect(
			(screen.getByRole('button', { name: 'Run forecast' }) as HTMLButtonElement).disabled
		).toBe(true);
	});
});
