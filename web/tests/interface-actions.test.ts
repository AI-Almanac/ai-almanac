import { describe, expect, it } from 'vitest';

import {
	actionFromToolCall,
	actionFromToolResult,
	parseAction
} from '../src/lib/interface-actions/actions';

describe('reading an action the assistant sent', () => {
	it.each(['benchmark_setup', 'blend_setup'])(
		'keeps the country, a box and a deliberate clear in %s',
		(panel) => {
			const draftOf = (focus_area: unknown) =>
				parseAction({ kind: 'open_panel', panel, draft: { focus_area } });
			for (const focus_area of [
				{ level: 'adm1', units: ['Amhara'], iso: 'ETH' },
				{ level: 'adm0', units: ['Kenya'], iso: 'KEN' },
				{ lat_min: 0, lat_max: 1, lon_min: 2, lon_max: 3 },
				null
			])
				expect(draftOf(focus_area)).toMatchObject({ draft: { focus_area } });
			expect(draftOf({ level: 'adm3', units: ['Unknown'] })).toMatchObject({
				draft: { model_ids: [] }
			});
		}
	);
	it('takes a setup panel with the fields that were filled in, and nothing else', () => {
		const action = parseAction({
			kind: 'open_panel',
			panel: 'blend_setup',
			draft: {
				name: 'Kiremt blend',
				model_ids: ['aifs', 7, 'fuxi'],
				training_years: '',
				threshold_mm: 'twenty',
				focus_area: { level: 'adm2', units: ['Awi'] },
				onclick: 'alert(1)'
			}
		});

		expect(action).toEqual({
			kind: 'open_panel',
			panel: 'blend_setup',
			draft: {
				name: 'Kiremt blend',
				model_ids: ['aifs', 'fuxi'],
				focus_area: { level: 'adm2', units: ['Awi'] }
			}
		});
	});

	it('takes an area given as a box only when all four edges are numbers', () => {
		const box = { lat_min: 9, lat_max: 13, lon_min: 36, lon_max: 40 };
		const draftOf = (focus_area: unknown) =>
			parseAction({ kind: 'open_panel', panel: 'benchmark_setup', draft: { focus_area } });

		expect(draftOf(box)).toMatchObject({ draft: { focus_area: box } });
		expect(draftOf({ ...box, lon_max: 'east' })).toMatchObject({ draft: { model_ids: [] } });
		expect(draftOf({ ...box, lon_max: 'east' })?.kind === 'open_panel').toBe(true);
	});

	it('takes a run or a file to show', () => {
		expect(parseAction({ kind: 'show', target: { kind: 'run', job_ids: ['j1', 'j2'] } })).toEqual({
			kind: 'show',
			target: { kind: 'run', jobIds: ['j1', 'j2'] }
		});
		expect(parseAction({ kind: 'show', target: { kind: 'file', artifact_id: 'a1' } })).toEqual({
			kind: 'show',
			target: { kind: 'artifact', ref: 'a1' }
		});
	});

	it('is nothing for a kind, a panel or a target this interface does not know', () => {
		expect(parseAction({ kind: 'navigate', url: 'https://example.com' })).toBeNull();
		expect(parseAction({ kind: 'open_panel', panel: 'admin', draft: {} })).toBeNull();
		expect(parseAction({ kind: 'show', target: { kind: 'run', job_ids: [] } })).toBeNull();
		expect(parseAction('open_panel')).toBeNull();
		expect(parseAction(null)).toBeNull();
	});

	it('finds the action in a tool result, and none in a result that is an error', () => {
		const result = {
			interface_action: { kind: 'open_panel', panel: 'forecast_setup', draft: { blend_id: 'b1' } },
			offered: 'The form is offered.'
		};

		expect(actionFromToolResult(result)).toEqual({
			kind: 'open_panel',
			panel: 'forecast_setup',
			draft: { blend_id: 'b1', models: [] }
		});
		expect(actionFromToolResult({ error: 'No model x.' })).toBeNull();
		expect(actionFromToolResult(undefined)).toBeNull();
	});
});

describe('which tool results are actions', () => {
	const result = { interface_action: { kind: 'show', target: { kind: 'run', job_ids: ['j1'] } } };

	it('reads one from the tools that offer actions', () => {
		expect(actionFromToolCall({ name: 'show', result })).not.toBeNull();
	});

	it('reads none from any other tool, whatever its result holds', () => {
		expect(actionFromToolCall({ name: 'run_code', result })).toBeNull();
		expect(actionFromToolCall({ name: 'fetch', result })).toBeNull();
	});
});
