// @vitest-environment jsdom
import { fireEvent, render, screen } from '@testing-library/svelte';
import { describe, expect, it, vi } from 'vitest';

import { SCHEDULING_CONTEXT } from '../src/lib/components/forecast-setup/scheduling-context';
import ScheduleDetail from '../src/lib/components/workspace/ScheduleDetail.svelte';
import * as api from '../src/lib/api';
import { makeSchedule } from './fixtures/schedules';
import ScheduleCard from '../src/lib/components/forecast-setup/ScheduleCard.svelte';
import ScheduleForecastFields from '../src/lib/components/forecast-setup/ScheduleForecastFields.svelte';
import {
	buildScheduleUpdate,
	registeredModelsOf,
	scheduleSettingsOf
} from '../src/lib/components/forecast-setup/schedule-helpers';
import type { DataSource } from '../src/lib/api/data-sources';
import type { ForecastModel } from '../src/lib/api';

const model = (id: string, display_name: string, init_sources: string[] | null = null) =>
	({ id, display_name, init_sources }) as ForecastModel;

const FORECAST_MODELS = [model('aifs2', 'AIFS2', ['ifs']), model('fuxi', 'FuXi')];
const INIT_SOURCES = [
	{ id: 'gfs', display_name: 'GFS (NOAA)' },
	{ id: 'ifs', display_name: 'IFS (ECMWF)' }
];

function renderFields(props: Partial<Parameters<typeof render>[1]> = {}) {
	return render(ScheduleForecastFields, {
		props: {
			modelIds: ['fuxi'],
			initSource: 'gfs',
			coverage: 'global',
			forecastModels: FORECAST_MODELS,
			initSources: INIT_SOURCES,
			area: null,
			isBlend: false,
			...props
		}
	});
}

describe('ScheduleForecastFields', () => {
	it('moves to a source every chosen model can start from', async () => {
		renderFields();
		const source = screen.getByRole('combobox') as HTMLSelectElement;
		expect(source.value).toBe('gfs');

		await fireEvent.click(screen.getByRole('checkbox', { name: 'AIFS2' }));

		expect(source.value).toBe('ifs');
	});

	it('keeps a registered archive among the chosen models', () => {
		renderFields({
			modelIds: ['src-1'],
			registeredModels: [{ id: 'src-1', name: 'FuXi archive', modelId: 'fuxi' }]
		});
		expect(
			(screen.getByRole('checkbox', { name: 'FuXi archive' }) as HTMLInputElement).checked
		).toBe(true);
		expect(screen.queryByText('Select at least one model.')).toBeNull();
	});

	it('says a schedule without an area covers each archive’s own', () => {
		renderFields({ coverage: null });
		expect(screen.queryByText(/each model archive’s own area/)).not.toBeNull();
	});
});

describe('schedule editing helpers', () => {
	it('names the schedule models the live list does not have', () => {
		const archive = {
			id: 'src-1',
			name: 'FuXi archive',
			metadata: { forecast_model_id: 'fuxi' }
		} as unknown as DataSource;
		expect(registeredModelsOf(['fuxi', 'src-1', 'src-2'], FORECAST_MODELS, [archive])).toEqual([
			{ id: 'src-1', name: 'FuXi archive', modelId: 'fuxi' },
			{ id: 'src-2', name: 'Registered model', modelId: null }
		]);
	});

	it('leaves a schedule without an area alone until an area is chosen', () => {
		const schedule = makeSchedule({ blend_id: null, model_source_ids: ['fuxi'], params: {} });
		const area = { lat_min: 42, lat_max: 49, lon_min: -117, lon_max: -111 };
		const settings = scheduleSettingsOf(schedule);
		expect(settings.coverage).toBeNull();

		expect(buildScheduleUpdate(settings, schedule, area)).not.toHaveProperty('extent');
		expect(
			buildScheduleUpdate({ ...settings, coverage: 'study_area' }, schedule, area).extent
		).toEqual(area);
	});
});

it('keeps the source picker hidden until the trained blend can be read', async () => {
	vi.spyOn(api, 'getForecastModels').mockResolvedValue(FORECAST_MODELS);
	vi.spyOn(api, 'getInitSources').mockResolvedValue(INIT_SOURCES as api.InitSource[]);
	vi.spyOn(api, 'getBlend')
		.mockRejectedValueOnce(new Error('Offline'))
		.mockResolvedValue({
			id: 'blend-1',
			name: 'Kiremt blend',
			status: 'complete',
			created_at: '2026-02-25T00:00:00Z',
			model_names: ['aifs'],
			forecast_models: { aifs: 'aifs2' }
		});
	try {
		render(ScheduleDetail, {
			context: new Map([[SCHEDULING_CONTEXT, { enabled: true, schedules: [], refresh: vi.fn() }]]),
			props: { schedule: makeSchedule() }
		});
		const retry = await screen.findByRole('button', { name: 'Retry' });
		expect(screen.queryByRole('option', { name: 'GFS (NOAA)' })).toBeNull();
		await fireEvent.click(retry);
		expect(await screen.findByText('Kiremt blend')).toBeTruthy();
		expect(api.getBlend).toHaveBeenCalledWith('blend-1');
		expect((screen.getByRole('option', { name: 'GFS (NOAA)' }) as HTMLOptionElement).disabled).toBe(
			true
		);
		expect(
			(screen.getByRole('option', { name: 'IFS (ECMWF)' }) as HTMLOptionElement).disabled
		).toBe(false);
	} finally {
		vi.restoreAllMocks();
	}
});

describe('ScheduleCard', () => {
	it('keeps the last error visible while checking why the next forecast is waiting', async () => {
		const last_error = 'The previous forecast could not finish.';
		const waiting_reason = 'Waiting for the latest weather observations.';
		render(ScheduleCard, {
			props: { schedule: makeSchedule({ last_error, waiting_reason }), compact: true }
		});

		const error = screen.getByRole('alert');
		expect(error.textContent).toContain(last_error);
		await fireEvent.click(screen.getByText('Waiting for weather data'));
		expect(screen.getByText(waiting_reason).closest('details')?.open).toBe(true);
		expect(error.textContent).toContain(last_error);
	});

	it('keeps known live model names visible outside the editor without showing unknown archive keys', async () => {
		const card = render(ScheduleCard, {
			props: { schedule: makeSchedule({ blend_id: null, model_source_ids: ['aifs', 'fuxi'] }) }
		});
		expect(screen.getByText('AIFS, FuXi')).toBeTruthy();
		await card.rerender({
			schedule: makeSchedule({ blend_id: null, model_source_ids: ['source-key'] })
		});
		expect(screen.queryByText(/source-key/)).toBeNull();
		expect(screen.getByText('1 model')).toBeTruthy();
	});

	it('shows the UTC due time and model names instead of archive identifiers', () => {
		render(ScheduleCard, {
			props: {
				schedule: makeSchedule({ blend_id: null, model_source_ids: ['source-key'] }),
				modelNames: ['FuXi']
			}
		});
		expect(screen.getByText('FuXi')).toBeTruthy();
		expect(screen.getByText(/04:00 UTC/)).toBeTruthy();
		expect(screen.queryByText(/source-key/)).toBeNull();
	});

	it('offers the schedule settings beside the run it opens', async () => {
		const onEdit = vi.fn();
		const onSelect = vi.fn();
		render(ScheduleCard, { props: { schedule: makeSchedule(), compact: true, onSelect, onEdit } });

		await fireEvent.click(screen.getByRole('button', { name: 'Edit' }));

		expect(onEdit).toHaveBeenCalledOnce();
		expect(onSelect).not.toHaveBeenCalled();
	});
});
