import { describe, expect, it } from 'vitest';

import { technicalDetails } from '../src/lib/chat/technical-details';
import { call } from './fixtures/chat';

describe('technical details of a step', () => {
	it('names the tool and what it was passed', () => {
		const details = technicalDetails(
			call('plot_map', { input: { artifact: 'spatial_metrics_aifs_1-15', variable: 'mean_mae' } })
		);

		expect(details.tool).toBe('plot_map');
		expect(JSON.parse(details.arguments ?? '')).toEqual({
			artifact: 'spatial_metrics_aifs_1-15',
			variable: 'mean_mae'
		});
		expect(details.code).toBeNull();
	});

	it('keeps code apart from the other arguments', () => {
		const details = technicalDetails(
			call('run_code', { input: { code: 'def compute(inputs): ...', inputs: ['rain'] } })
		);

		expect(details.code).toBe('def compute(inputs): ...');
		expect(JSON.parse(details.arguments ?? '')).toEqual({ inputs: ['rain'] });
	});

	it('never shows an internal id among the arguments', () => {
		const details = technicalDetails(
			call('plot_map', {
				input: {
					job_id: 'job-1',
					run_ids: ['run-1'],
					workspace_id: 'ws-1',
					artifact_id: 'a-1',
					id: 'x',
					source: '0b9f4c1e-8a3d-4f6b-9c2e-7d5a1b3c4e6f',
					variable: 'mean_mae',
					options: { session_id: 's-1', levels: [1, 2] },
					files: ['0b9f4c1e-8a3d-4f6b-9c2e-7d5a1b3c4e6f', 'rain.nc']
				}
			})
		);

		expect(JSON.parse(details.arguments ?? '')).toEqual({
			variable: 'mean_mae',
			options: { levels: [1, 2] },
			files: ['rain.nc']
		});
	});

	it('has nothing to show when every argument was an id', () => {
		expect(
			technicalDetails(call('get_job_metrics', { input: { job_id: 'job-1' } })).arguments
		).toBeNull();
	});

	it('has no arguments to show for a call that took none', () => {
		expect(technicalDetails(call('list_regions')).arguments).toBeNull();
	});
});
