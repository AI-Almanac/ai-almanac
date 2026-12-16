// @vitest-environment jsdom
import { fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import { beforeEach, expect, it, vi } from 'vitest';
import type { BenchmarkStore } from '../src/lib/benchmarks.svelte';
import type { CellCoverage } from '../src/lib/api/jobs';
import { previewBenchmarkCoverage } from '../src/lib/api/jobs';
import BenchmarkForm from '../src/lib/components/benchmark-setup/BenchmarkForm.svelte';
import { BenchmarkSetupForm } from '../src/lib/components/benchmark-setup/setup-form.svelte';

vi.mock('../src/lib/api/jobs', async (original) => ({
	...(await original<typeof import('../src/lib/api/jobs')>()),
	previewBenchmarkCoverage: vi.fn()
}));
vi.mock('../src/lib/components/FocusAreaMap.svelte', () => ({ default: () => {} }));

const check = vi.mocked(previewBenchmarkCoverage);
const full = { cells: 3, by_area: { East: 1, West: 2 } };
const partial = { cells: 2, by_area: { East: 0, West: 2 } };
beforeEach(() => check.mockReset());

function openPlan() {
	const form = new BenchmarkSetupForm(() => ({}) as BenchmarkStore, vi.fn());
	form.selectedDatasetId = 'rain';
	form.selectedModelIds = ['aifs'];
	form.sharedAdvancedParams = { focus_area: { level: 'adm2', units: ['East', 'West'] } };
	render(BenchmarkForm, {
		form,
		regions: [],
		datasets: [],
		dataLoaded: true,
		parameterDefaults: null,
		guardrails: null
	});
	const run = screen.getByRole('button', { name: 'Run benchmark' }) as HTMLButtonElement;
	return { form, run };
}

it('enables Run only after all requested places have coverage', async () => {
	const pending = Promise.withResolvers<CellCoverage>();
	check.mockReturnValueOnce(pending.promise);
	const { run } = openPlan();
	await screen.findByText('Checking area');
	expect(run.disabled).toBe(true);
	await waitFor(() => expect(check).toHaveBeenCalledOnce());
	pending.resolve(full);
	await waitFor(() => expect(run.disabled).toBe(false));
});

it('rechecks the reduced selection before enabling Run', async () => {
	check.mockResolvedValueOnce(partial).mockResolvedValueOnce({ cells: 2, by_area: { West: 2 } });
	const { run } = openPlan();
	const reduce = await screen.findByRole('button', { name: /Use West only/i });
	expect(run.disabled).toBe(true);
	await fireEvent.click(reduce);
	expect(run.disabled).toBe(true);
	await waitFor(() => expect(run.disabled).toBe(false));
	expect(check).toHaveBeenLastCalledWith(
		expect.objectContaining({ focus_area: { level: 'adm2', units: ['West'] } })
	);
});

it('lets a forecaster retry the same plan after a failed check', async () => {
	check.mockRejectedValueOnce(new Error('Storage unavailable')).mockResolvedValueOnce(full);
	const { run } = openPlan();
	expect((await screen.findByRole('alert')).textContent).toContain('Storage unavailable');
	expect(run.disabled).toBe(true);
	await fireEvent.click(screen.getByRole('button', { name: 'Check again' }));
	await waitFor(() => expect(run.disabled).toBe(false));
	expect(check).toHaveBeenCalledTimes(2);
	expect(check.mock.calls[1]).toEqual(check.mock.calls[0]);
});

it('ignores a late success for a previous model', async () => {
	const old = Promise.withResolvers<CellCoverage>();
	check.mockReturnValueOnce(old.promise).mockResolvedValueOnce(partial);
	const { form, run } = openPlan();
	await waitFor(() => expect(check).toHaveBeenCalledOnce());
	form.selectedModelIds = ['fuxi'];
	await screen.findByText('Review area');
	old.resolve(full);
	await old.promise;
	await new Promise<void>((resolve) => queueMicrotask(resolve));
	expect(check.mock.calls[1][0].model_ids).toEqual(['fuxi']);
	expect(run.disabled).toBe(true);
	expect(screen.getByText('Review area')).toBeTruthy();
});

it('rechecks a smaller selection after the reference takes it over the limit', async () => {
	const message = 'Choose at most 32 models for an area check, including the reference model.';
	check.mockRejectedValueOnce(new Error(message)).mockResolvedValueOnce(full);
	const { form, run } = openPlan();
	form.selectedModelIds = Array.from({ length: 32 }, (_, i) => 'model-' + i);
	form.setSharedParam('ref_model_source_id', 'reference');
	expect((await screen.findByRole('alert')).textContent).toContain(message);
	expect(run.disabled).toBe(true);
	expect(check.mock.calls[0][0].model_ids).toEqual([...form.selectedModelIds, 'reference']);
	form.selectedModelIds = form.selectedModelIds.slice(1);
	await waitFor(() => expect(run.disabled).toBe(false));
	expect(check.mock.calls[1][0].model_ids).toHaveLength(32);
});
