<script lang="ts">
	import { untrack } from 'svelte';
	import type { FocusAreaValue } from '#lib/api/jobs.js';
	import type { SeasonWindow } from '#lib/api/workspace-settings.js';
	import type { WorkspaceJob } from '#lib/api/workspaces.js';
	import { overlay } from '#lib/workspace/overlay.js';
	import { panelTitle, type OpenPanel } from '#lib/workspace/panels.js';
	import type { Run } from '#lib/workspace/runs.js';
	import NewBenchmarkPanel from './NewBenchmarkPanel.svelte';
	import NewBlendPanel from './NewBlendPanel.svelte';
	import NewForecastPanel from './NewForecastPanel.svelte';
	import RunPicker from './RunPicker.svelte';

	interface Props {
		open: OpenPanel;
		/** The workspace's runs, which a setup form starts from. */
		jobs: WorkspaceJob[];
		/** Where the workspace works; a new run with nothing else to start from starts there. */
		area?: FocusAreaValue | null;
		/** The workspace's season; seeds a new forecast's season and schedule dates. */
		season?: SeasonWindow | null;
		/** Where a new blend here searches for onset when it names no date. */
		blendSearchStart?: string | null;
		/** Earliest eligible onset for a new blend. */
		referenceOnset?: string | null;
		/** The year of the season the workspace works on; unset, the current year. */
		seasonYear?: number | null;
		/** The workspace's region or country name, so the run picker can flag runs from elsewhere. */
		workspacePlace?: string | null;
		/** Runs were started from a panel; resolves once they are in the workspace. */
		onStarted: (jobIds: string[]) => Promise<void>;
		loadAddableJobs: () => Promise<WorkspaceJob[]>;
		onAddExisting: (run: Run) => Promise<void>;
		onClose: () => void;
	}

	let {
		open,
		jobs,
		area = null,
		season = null,
		blendSearchStart = null,
		referenceOnset = null,
		seasonYear = null,
		workspacePlace = null,
		onStarted,
		loadAddableJobs,
		onAddExisting,
		onClose
	}: Props = $props();

	const request = $derived(open.request);
	const defaults = $derived({ area, season, seasonYear, blendSearchStart, referenceOnset });
	// Changes elsewhere must not silently replace a form someone is editing.
	let applied = $derived.by(() => {
		void open.opening;
		return untrack(() => defaults);
	});
	const changed = $derived(JSON.stringify(applied) !== JSON.stringify(defaults));
</script>

<!-- One named panel over the stage. Opening a panel again, or with another draft, shows it afresh. -->
{#key open.opening}
	<div class="panel" role="dialog" aria-label={panelTitle(request.panel)} use:overlay={{ onClose }}>
		{#if changed && request.panel !== 'add_existing_run'}
			<p role="status">
				Workspace defaults changed. Your form still has its original settings.
				<button type="button" onclick={() => (applied = defaults)}>
					Reset form with new defaults
				</button>
			</p>
		{/if}
		{#key applied}
			{#if request.panel === 'benchmark_setup'}
				<NewBenchmarkPanel
					{jobs}
					area={applied.area}
					draft={request.draft}
					{onStarted}
					onCancel={onClose}
				/>
			{:else if request.panel === 'blend_setup'}
				<NewBlendPanel
					{jobs}
					area={applied.area}
					blendSearchStart={applied.blendSearchStart}
					blendIssueEnd={applied.blendSearchStart ? applied.season?.ends : null}
					referenceOnset={applied.referenceOnset}
					draft={request.draft}
					{onStarted}
					onCancel={onClose}
				/>
			{:else if request.panel === 'forecast_setup'}
				<NewForecastPanel
					{jobs}
					area={applied.area}
					draft={request.draft}
					seasonWindow={applied.season}
					seasonYear={applied.seasonYear}
					{onStarted}
					onCancel={onClose}
				/>
			{:else}
				<RunPicker load={loadAddableJobs} {workspacePlace} onAdd={onAddExisting} {onClose} />
			{/if}
		{/key}
	</div>
{/key}

<style>
	.panel:focus {
		outline: none;
	}
	.panel {
		position: absolute;
		inset: 0;
		z-index: 5;
		display: flex;
		flex-direction: column;
		padding: var(--space-4);
		border-radius: inherit;
		background: var(--color-surface);
		overflow-y: auto;
		overscroll-behavior: contain;
	}
</style>
