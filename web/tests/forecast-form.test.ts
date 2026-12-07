import { fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import { describe, expect, it, vi } from 'vitest';

import type { Blend, ForecastModel } from '../src/lib/api';
import ForecastForm from '../src/lib/components/forecast-setup/ForecastForm.svelte';
import {
	canSubmit,
	forecastRequest,
	runnableModels,
	sharedInitSources,
	unlinkedModels,
	type ForecastFields
} from '../src/lib/components/forecast-setup/forecast-form';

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
	blendId: 'blend-1',
	modelNames: ['aifs_eth'],
	initSource: 'gfs',
	initTime: '',
	maxIssueDates: undefined,
	seasonYear: undefined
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
});

describe('the request a forecast is submitted with', () => {
	it('leaves out the settings left at their defaults', () => {
		expect(forecastRequest({ ...fields, initSource: '' })).toEqual({
			blend_id: 'blend-1',
			forecast_model_ids: ['aifs_eth']
		});
	});

	it('carries the settings that were given, trimmed', () => {
		expect(
			forecastRequest({ ...fields, initTime: ' 2027-05-01T00 ', maxIssueDates: 3 }).params
		).toEqual({ init_time: '2027-05-01T00', init_source: 'gfs', max_issue_dates: 3 });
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
