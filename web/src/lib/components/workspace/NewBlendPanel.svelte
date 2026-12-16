<script lang="ts">
	import {
		getCapabilities,
		getGuardrailThresholds,
		getJob,
		listDataSources,
		type Blend,
		type BlendRunSpec,
		type DataSource,
		type Job
	} from '#lib/api/index.js';
	import { failureOf, settled } from '#lib/api/core.js';
	import type { FocusAreaValue } from '#lib/api/jobs.js';
	import type { WorkspaceJob } from '#lib/api/workspaces.js';
	import BlendForm from '#lib/components/blend-setup/BlendForm.svelte';
	import type { BlendDraft } from '#lib/interface-actions/actions.js';
	import {
		attachFailure,
		blendStartNote,
		latestBenchmarkJobIds,
		latestBlendJobId,
		resolveBlendStart
	} from '#lib/workspace/setup-start.js';
	import SetupPanel from './SetupPanel.svelte';

	interface Props {
		/** The workspace's runs; the newest blend or benchmark among them seeds the form. */
		jobs?: WorkspaceJob[];
		/** A setup something supplied, to fill the form in with. */
		draft?: BlendDraft;
		/** Where the workspace works: where a blend with no setup of its own starts. */
		area?: FocusAreaValue | null;
		/** Where a new blend here searches for onset when it names no date, as the workspace settings give it. */
		blendSearchStart?: string | null;
		blendIssueEnd?: string | null;
		/** Earliest eligible onset for a new blend. */
		referenceOnset?: string | null;
		/** The blend has been submitted; resolves once it is in the workspace. */
		onStarted: (jobIds: string[]) => Promise<void>;
		onCancel: () => void;
	}

	let {
		jobs = [],
		draft,
		area = null,
		blendSearchStart = null,
		blendIssueEnd = null,
		referenceOnset = null,
		onStarted,
		onCancel
	}: Props = $props();

	let obsSources = $state<DataSource[]>([]);
	let modelSources = $state<DataSource[]>([]);
	let dayLevelAvailable = $state(false);
	let minTrainingYears = $state<number | undefined>(undefined);
	let startFrom = $state<BlendRunSpec | null>(null);
	let loadedNote = $state<string | null>(null);
	let loaded = $state(false);
	let loadFailure = $state<string | null>(null);
	let error = $state<string | null>(null);

	const note = $derived(draft ? blendStartNote('draft') : loadedNote);

	function ready(sources: DataSource[]): DataSource[] {
		return sources.filter((source) => source.status === 'ready');
	}

	async function previousRuns(
		workspaceJobs: WorkspaceJob[]
	): Promise<{ blend: Job | null; benchmark: Job[] }> {
		if (draft) return { blend: null, benchmark: [] };
		const blendId = latestBlendJobId(workspaceJobs);
		if (blendId) {
			try {
				return { blend: await getJob(blendId), benchmark: [] };
			} catch {
				// Fall back to the workspace's newest benchmark if the blend job cannot be read.
			}
		}
		const benchmarkIds = latestBenchmarkJobIds(workspaceJobs);
		const fetched = await Promise.allSettled(benchmarkIds.map((id) => getJob(id)));
		return {
			blend: null,
			benchmark: fetched.flatMap((entry) => (entry.status === 'fulfilled' ? [entry.value] : []))
		};
	}

	async function loadChoices(workspaceJobs: WorkspaceJob[]) {
		const [obs, models, capabilities, guardrails, previous] = await Promise.allSettled([
			listDataSources('obs'),
			listDataSources('model'),
			getCapabilities(),
			getGuardrailThresholds(),
			previousRuns(workspaceJobs)
		]);
		obsSources = ready(settled(obs, []));
		modelSources = ready(settled(models, []));
		dayLevelAvailable = settled(capabilities, null)?.day_level_blend ?? false;
		minTrainingYears = settled(guardrails, null)?.min_training_years;
		const past = settled(previous, { blend: null, benchmark: [] });
		const resolved = resolveBlendStart({
			draft,
			previousBlend: past.blend,
			previousBenchmark: past.benchmark,
			obsSources,
			modelSources,
			area,
			blendSearchStart,
			blendIssueEnd,
			referenceOnset
		});
		startFrom = resolved?.spec ?? null;
		loadedNote = resolved?.note ?? null;
		loadFailure = failureOf(obs, models);
		loaded = true;
	}

	function retry() {
		loaded = false;
		startFrom = null;
		loadedNote = null;
		loadFailure = null;
		void loadChoices(jobs);
	}

	let loading = false;
	$effect(() => {
		if (loading) return;
		loading = true;
		void loadChoices(jobs);
	});

	async function submitted(blend: Blend) {
		try {
			await onStarted([blend.id]);
		} catch {
			error = attachFailure('blend');
		}
	}
</script>

<!-- The form waits for the choices: a setup names its observations and models among them. -->
<SetupPanel
	title="New blend"
	{note}
	{error}
	loading={!loaded}
	{loadFailure}
	onRetry={retry}
	{onCancel}
>
	<BlendForm
		{obsSources}
		{modelSources}
		{dayLevelAvailable}
		{minTrainingYears}
		{startFrom}
		onSubmitted={submitted}
		{onCancel}
	/>
</SetupPanel>
