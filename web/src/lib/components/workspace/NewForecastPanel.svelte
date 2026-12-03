<script lang="ts">
	import {
		getForecastModels,
		getInitSources,
		listBlends,
		type Blend,
		type Forecast,
		type ForecastModel,
		type ForecastScheduleOut,
		type InitSource
	} from '$lib/api';
	import type { SeasonWindow } from '$lib/api/workspace-settings';
	import { failureOf, settled } from '$lib/api/core';
	import type { WorkspaceJob } from '$lib/api/workspaces';
	import ForecastForm from '$lib/components/forecast-setup/ForecastForm.svelte';
	import type { ForecastDraft } from '$lib/interface-actions/actions';
	import { attachFailure, latestBlendId } from '$lib/workspace/setup-start';
	import SetupPanel from './SetupPanel.svelte';

	interface Props {
		/** The workspace's runs; the form opens on the newest finished blend among them. */
		jobs: WorkspaceJob[];
		/** A setup something supplied; its blend takes the place of the workspace's newest. */
		draft?: ForecastDraft;
		/** Workspace id to attach newly created schedules to. */
		workspaceId?: string;
		/** Whether forecast scheduling is enabled for the current user. */
		forecastSchedulingEnabled?: boolean;
		/** Workspace season window used to default schedule dates. */
		seasonWindow?: SeasonWindow | null;
		/** The forecast has been submitted; resolves once it is in the workspace. */
		onStarted: (jobIds: string[]) => Promise<void>;
		/** A forecast schedule was created from the form. */
		onScheduleCreated?: (schedule: ForecastScheduleOut) => Promise<void> | void;
		onCancel: () => void;
	}

	let {
		jobs,
		draft,
		workspaceId,
		forecastSchedulingEnabled = false,
		seasonWindow = null,
		onStarted,
		onScheduleCreated,
		onCancel
	}: Props = $props();

	let blends = $state<Blend[]>([]);
	let forecastModels = $state<ForecastModel[]>([]);
	let initSources = $state<InitSource[]>([]);
	let loaded = $state(false);
	let loadFailure = $state<string | null>(null);
	let error = $state<string | null>(null);

	// The draft and the workspace as they were when the form opened.
	// svelte-ignore state_referenced_locally
	const wantedBlendId = draft?.blend_id ?? latestBlendId(jobs);
	const startBlendId = $derived(
		blends.some((blend) => blend.id === wantedBlendId) ? (wantedBlendId ?? '') : ''
	);

	async function loadChoices() {
		const [fetchedBlends, fetchedModels, fetchedSources] = await Promise.allSettled([
			listBlends(),
			getForecastModels(),
			getInitSources()
		]);
		blends = settled(fetchedBlends, []).filter((blend) => blend.status === 'complete');
		forecastModels = settled(fetchedModels, []);
		initSources = settled(fetchedSources, []);
		loadFailure = failureOf(fetchedBlends, fetchedModels, fetchedSources);
		loaded = true;
	}
	void loadChoices();

	async function refreshChoices() {
		error = null;
		const [fetchedBlends, fetchedModels, fetchedSources] = await Promise.allSettled([
			listBlends(),
			getForecastModels(),
			getInitSources()
		]);
		if (fetchedBlends.status === 'fulfilled') {
			blends = fetchedBlends.value.filter((blend) => blend.status === 'complete');
		}
		if (fetchedModels.status === 'fulfilled') {
			forecastModels = fetchedModels.value;
		}
		if (fetchedSources.status === 'fulfilled') {
			initSources = fetchedSources.value;
		}
		const failure = failureOf(fetchedBlends, fetchedModels, fetchedSources);
		if (failure) {
			error = `Could not refresh models: ${failure}`;
		}
	}

	function retry() {
		loaded = false;
		loadFailure = null;
		void loadChoices();
	}

	async function submitted(forecast: Forecast) {
		try {
			await onStarted([forecast.id]);
		} catch {
			error = attachFailure('forecast');
		}
	}
</script>

<SetupPanel
	title="New forecast"
	note="Runs a finished blend’s models forward from the latest conditions and applies the blend’s trained weights."
	{error}
	loading={!loaded}
	{loadFailure}
	onRetry={retry}
	{onCancel}
>
	<ForecastForm
		{blends}
		{forecastModels}
		{initSources}
		{startBlendId}
		startModelNames={draft?.models}
		{forecastSchedulingEnabled}
		workspaceId={workspaceId ?? null}
		defaultSeasonWindow={seasonWindow}
		onSubmitted={submitted}
		{onScheduleCreated}
		onRefresh={refreshChoices}
		{onCancel}
	/>
</SetupPanel>
