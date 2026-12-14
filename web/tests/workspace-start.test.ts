// @vitest-environment jsdom
import { fireEvent, render, screen } from '@testing-library/svelte';
import { describe, expect, it, vi } from 'vitest';

import WorkspaceStart from '../src/lib/components/workspace/WorkspaceStart.svelte';
import { newRunEntries } from '../src/lib/workspace/new-run-menu';

const startingPointNames = () =>
	screen.getAllByRole('button').map((button) => button.textContent?.trim());

describe('WorkspaceStart', () => {
	it('offers a forecast to someone who may forecast, and opens its setup', async () => {
		const onNew = vi.fn();
		render(WorkspaceStart, { entries: newRunEntries(true), onNew, assistantAvailable: false });

		expect(startingPointNames()).toEqual([
			'Run a benchmark',
			'Train a blend',
			'Run a forecast',
			'Add an existing run'
		]);
		await fireEvent.click(screen.getByRole('button', { name: 'Run a forecast' }));
		expect(onNew).toHaveBeenCalledWith('forecast_setup');
	});

	it('leaves the forecast out for someone who may not forecast', () => {
		render(WorkspaceStart, {
			entries: newRunEntries(false),
			onNew: vi.fn(),
			assistantAvailable: false
		});

		expect(screen.queryByRole('button', { name: 'Run a forecast' })).toBeNull();
	});
});
