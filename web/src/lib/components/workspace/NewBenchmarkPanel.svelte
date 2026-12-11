<script lang="ts">
	import { onDestroy } from 'svelte';
	import {
		getDatasets,
		getGuardrailThresholds,
		getJob,
		getOnsetRules,
		getRegions,
		getRompDefaults,
		type Dataset,
		type GuardrailThresholds,
		type OnsetRuleSpec,
		type Region,
		type RompDefaults
	} from '#lib/api/index.js';
	import { failureOf, settled } from '#lib/api/core.js';
	import type { FocusAreaValue } from '#lib/api/jobs.js';
	import type { WorkspaceJob } from '#lib/api/workspaces.js';
	import { BenchmarkStore } from '#lib/benchmarks.svelte.js';
	import BenchmarkForm from '#lib/components/benchmark-setup/BenchmarkForm.svelte';
	import {
		BenchmarkSetupForm,
		type BenchmarkStart
	} from '#lib/components/benchmark-setup/setup-form.svelte.js';
	import type { BenchmarkDraft } from '#lib/interface-actions/actions.js';
	import {
		attachFailure,
		benchmarkStart,
		benchmarkStartNote,
		latestBenchmarkJobIds,
		resolveBenchmarkStart,
		type BenchmarkStartSource
	} from '#lib/workspace/setup-start.js';
	import SetupPanel from './SetupPanel.svelte';

	interface Props {
		/** The workspace's runs; the newest benchmark among them is where the form starts. */
		jobs: WorkspaceJob[];
		/** A setup something supplied; it takes the place of the last benchmark's. */
		draft?: BenchmarkDraft;
		/** Where the workspace works: where a first benchmark here starts. */
		area?: FocusAreaValue | null;
		/** The benchmark's jobs have been submitted; resolves once they are in the workspace. */
		onStarted: (jobIds: string[]) => Promise<void>;
		onCancel: () => void;
	}

	let { jobs, draft, area = null, onStarted, onCancel }: Props = $props();

	const store = new BenchmarkStore();
	const form = new BenchmarkSetupForm(
		() => store,
		(runId) => submitted(runId)
	);
	onDestroy(() => store.stopPolling());

	let regions = $state<Region[]>([]);
	let datasets = $state<Dataset[]>([]);
	let parameterDefaults = $state<RompDefaults | null>(null);
	let guardrails = $state<GuardrailThresholds | null>(null);
	let onsetRules = $state<OnsetRuleSpec[]>([]);
	let startFrom = $state<BenchmarkStart | null>(null);
	let startSource = $state<BenchmarkStartSource | null>(null);
	let dataLoaded = $state(false);
	let loadFailure = $state<string | null>(null);
	let error = $state<string | null>(null);

	const note = $derived(benchmarkStartNote(draft ? 'draft' : startSource));

	/** The last benchmark's setup; a workspace without one, or one that cannot be read, starts blank. */
	async function previousSetup(jobIds: string[]): Promise<BenchmarkStart | null> {
		const previous = await Promise.allSettled(jobIds.map((id) => getJob(id)));
		return benchmarkStart(
			previous.flatMap((job) => (job.status === 'fulfilled' ? [job.value] : []))
		);
	}

	async function loadChoices(jobIds: string[]) {
		const [
			fetchedRegions,
			fetchedDatasets,
			fetchedDefaults,
			fetchedGuardrails,
			fetchedOnsetRules,
			previous
		] = await Promise.allSettled([
			getRegions(),
			getDatasets(),
			getRompDefaults(),
			getGuardrailThresholds(),
			getOnsetRules(),
			previousSetup(jobIds)
		]);
		regions = settled(fetchedRegions, []);
		datasets = settled(fetchedDatasets, []);
		parameterDefaults = settled(fetchedDefaults, null);
		guardrails = settled(fetchedGuardrails, null);
		onsetRules = settled(fetchedOnsetRules, []);
		const resolved = resolveBenchmarkStart({
			draft,
			previous: settled(previous, null),
			area,
			datasets
		});
		startFrom = resolved?.start ?? null;
		startSource = resolved?.source ?? null;
		loadFailure = failureOf(fetchedRegions, fetchedDatasets);
		dataLoaded = true;
	}

	function retry() {
		// The form mounts again only once the retried choices are in, so it starts from them.
		dataLoaded = false;
		startFrom = null;
		startSource = null;
		loadFailure = null;
		void loadChoices(latestBenchmarkJobIds(jobs));
	}

	// Once, for the workspace as it was when the form opened.
	let loading = false;
	$effect(() => {
		if (loading) return;
		loading = true;
		void loadChoices(latestBenchmarkJobIds(jobs));
	});

	async function submitted(runId: string) {
		const started = store.jobs.filter((job) => job.run_id === runId).map((job) => job.id);
		try {
			await onStarted(started);
		} catch {
			error = attachFailure('benchmark');
		}
	}
</script>

<SetupPanel
	title="New benchmark"
	{note}
	{error}
	loading={!dataLoaded}
	{loadFailure}
	onRetry={retry}
	{onCancel}
>
	<BenchmarkForm
		{form}
		{regions}
		{datasets}
		{dataLoaded}
		{parameterDefaults}
		{guardrails}
		{onsetRules}
		{startFrom}
	/>
</SetupPanel>
