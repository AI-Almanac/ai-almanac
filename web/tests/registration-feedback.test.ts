// @vitest-environment jsdom
import { render, screen } from '@testing-library/svelte';
import { describe, expect, it } from 'vitest';

import OtherGridModels from '../src/lib/components/benchmark-setup/OtherGridModels.svelte';
import ValidationProblems from '../src/lib/components/ValidationProblems.svelte';

describe('models left out of a benchmark for their grid', () => {
	it('names each one with its grid, and the observations grid', () => {
		render(OtherGridModels, {
			props: {
				models: [{ id: 'gc', display_name: 'GraphCast', grid_step_deg: 0.25 }],
				observationStep: 1
			}
		});

		const note = screen.getByText(/Not offered on this grid/).closest('p');
		expect(note?.textContent).toContain('GraphCast (0.25°)');
		expect(note?.textContent).toContain('on a 1° grid');
	});

	it('says nothing when every model is on the observations grid', () => {
		const { container } = render(OtherGridModels, { props: { models: [], observationStep: 1 } });

		expect(container.textContent?.trim()).toBe('');
	});
});

describe('problems found while validating a source', () => {
	it('lists each problem when there are several', () => {
		render(ValidationProblems, { props: { problems: ['Bad units.', 'No lead time.'] } });

		expect(screen.getAllByRole('listitem').map((item) => item.textContent)).toEqual([
			'Bad units.',
			'No lead time.'
		]);
	});
});
