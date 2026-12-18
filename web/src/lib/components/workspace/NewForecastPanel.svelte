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
	} from '#lib/api/index.js';
	import type { FocusAreaValue } from '#lib/api/jobs.js';
	import type { SeasonWindow } from '#lib/api/workspace-settings.js';
	import { failureOf, settled } from '#lib/api/core.js';
	import type { WorkspaceJob } from '#lib/api/workspaces.js';
	import { useScheduling } from '#lib/components/forecast-setup/scheduling-context.js';
	import ForecastForm from '#lib/components/forecast-setup/ForecastForm.svelte';
	import type { ForecastDraft } from '#lib/interface-actions/actions.js';
	import { attachFailure, latestBlendId } from '#lib/workspace/setup-start.js';
	import SetupPanel from './SetupPanel.svelte';

	interface Props {
		/** The workspace's runs; the form opens on the newest finished blend among them. */
		jobs: WorkspaceJob[];
		/** A setup something supplied; its blend takes the place of the workspace's newest. */
		draft?: ForecastDraft;
		/** Where the workspace works; a forecast from models alone covers it by default. */
		area?: FocusAreaValue | null;
		/** The workspace season, which a new schedule's dates start from. */
		seasonWindow?: SeasonWindow | null;
		/** The workspace's season year, which the forecast's season year starts from. */
		seasonYear?: number | null;
		/** The forecast has been submitted; resolves once it is in the workspace. */
		onStarted: (jobIds: string[]) => Promise<void>;
		onCancel: () => void;
	}

	let {
		jobs,
		draft,
		area = null,
		seasonWindow = null,
		seasonYear = null,
		onStarted,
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

	async function started(jobId: string) {
		try {
			await onStarted([jobId]);
		} catch {
			error = attachFailure('forecast');
		}
	}

	const scheduling = useScheduling();
	const submitted = (forecast: Forecast) => started(forecast.id);

	/** A schedule whose first issue date is ready starts on creation; show that run. */
	async function scheduleCreated(schedule: ForecastScheduleOut) {
		if (schedule.active_job_id) await started(schedule.active_job_id);
		else if (scheduling.onCreated) scheduling.onCreated(schedule);
		else onCancel();
	}
</script>

<SetupPanel title="New forecast" {error} loading={!loaded} {loadFailure} onRetry={retry} {onCancel}>
	<ForecastForm
		{blends}
		{forecastModels}
		{initSources}
		{startBlendId}
		startModelNames={draft?.models}
		defaultSeasonWindow={seasonWindow}
		startSeasonYear={seasonYear}
		{area}
		onSubmitted={submitted}
		onScheduleCreated={scheduleCreated}
		onRefresh={refreshChoices}
		{onCancel}
	/>
</SetupPanel>
