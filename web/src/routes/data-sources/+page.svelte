<script lang="ts">
	import { failureMessage } from '#lib/api/core.js';
	import { onMount } from 'svelte';
	import {
		listDataSources,
		revalidateDataSource,
		deleteDataSource,
		getRegions,
		getForecastModels,
		type DataSource,
		type ForecastModel,
		type Region
	} from '#lib/api/index.js';
	import { goto } from '$app/navigation';
	import DataCatalogPageHeader from '#lib/DataCatalogPageHeader.svelte';
	import SourceForm from '#lib/components/data-sources/SourceForm.svelte';
	import ValidationProblems from '#lib/components/ValidationProblems.svelte';
	import { WEEKDAY_OPTIONS } from '#lib/components/forecast-setup/schedule-helpers.js';
	import { regionName } from '#lib/places.js';
	import {
		describeDataExtent,
		describeSourceCoverage,
		formatDegrees,
		initializationSample
	} from '#lib/source-coverage.js';
	import { groupSources } from './source-groups';
	import { account } from '#lib/account.svelte.js';

	$effect(() => {
		if (account.loaded && !account.canManageData) goto('/');
	});

	let sources = $state<DataSource[]>([]);
	let regions = $state<Region[]>([]);
	let loading = $state(true);
	let error = $state<string | null>(null);
	let editing = $state<DataSource | null>(null);
	// Each save starts a fresh form.
	let saves = $state(0);
	let revalidatingId = $state<string | null>(null);
	// Live forecast models a model archive can be linked to. Empty when live
	// forecasting is unavailable, which hides nothing but the choices.
	let forecastModels = $state<ForecastModel[]>([]);

	async function load() {
		loading = true;
		error = null;
		try {
			[sources, regions] = await Promise.all([listDataSources(), getRegions()]);
		} catch (e) {
			error = failureMessage(e);
		} finally {
			loading = false;
		}
	}

	onMount(() => {
		void load();
		getForecastModels()
			.then((list) => (forecastModels = list))
			.catch(() => {});
	});

	async function onSaved() {
		editing = null;
		saves += 1;
		await load();
	}

	function onEdit(source: DataSource) {
		editing = source;
		window.scrollTo({ top: 0, behavior: 'smooth' });
	}

	async function onRevalidate(source: DataSource) {
		revalidatingId = source.id;
		error = null;
		try {
			const updated = await revalidateDataSource(source.id);
			sources = sources.map((item) => (item.id === updated.id ? updated : item));
		} catch (e) {
			error = failureMessage(e);
		} finally {
			revalidatingId = null;
		}
	}

	async function onDelete(source: DataSource) {
		if (
			!confirm(`Remove "${source.name}" from the catalog? (The files on disk are not deleted.)`)
		) {
			return;
		}
		try {
			await deleteDataSource(source.id);
			sources = sources.filter((s) => s.id !== source.id);
		} catch (e) {
			error = failureMessage(e);
		}
	}

	const obsSources = $derived(sources.filter((s) => s.kind === 'obs'));
	const modelSources = $derived(sources.filter((s) => s.kind === 'model'));

	function liveForecastSummary(source: DataSource): string | null {
		const live = source.live_forecast;
		if (!live) return null;
		if (live.status !== 'ready') return live.detail ?? null;
		const model = forecastModels.find((candidate) => candidate.id === live.model_id);
		return `Live forecasts with ${model?.display_name ?? live.model_id}`;
	}

	function initializationSchedule(source: DataSource): string | null {
		if (source.kind !== 'model') return null;
		const initDays = String(source.metadata.init_days ?? '').trim();
		if (!initDays) return null;
		const days = initDays.split(',').map((value) => Number(value.trim()));
		if (days.some((day) => !Number.isInteger(day) || day < 0 || day > 6)) {
			return `Initialization days: ${initDays}`;
		}
		const sourceLabel =
			source.metadata.init_days_source === 'inferred'
				? initializationSample(source.metadata)
				: source.metadata.init_days_source === 'default'
					? 'default'
					: 'configured';
		const names = days.map((day) => WEEKDAY_OPTIONS[day].label);
		return `Reference weekdays · ${names.join(' and ')} · ${sourceLabel}`;
	}
</script>

<svelte:head>
	<title>Data Sources · AI Almanac</title>
</svelte:head>

<main class="wrap">
	<DataCatalogPageHeader
		eyebrow="Catalog entries"
		title="Data sources"
		description="Register the storage locations that hold your observation datasets and model forecast outputs — a folder on this computer, or a gs:// or s3:// folder that is public or readable by the Almanac. Each entry is a pointer — the app reads the files but never modifies them."
	/>
	<p class="guide-link">
		New to adding data? Read how to <a href="/guide/forecast-files">structure your files</a> and
		<a href="/guide/add-data">add them</a>.
	</p>

	{#if error}
		<div class="banner err">{error}</div>
	{/if}

	<section>
		<h2>{editing ? 'Edit source' : 'Add a source'}</h2>
		{#key `${editing?.id ?? 'new'}-${saves}`}
			<SourceForm
				{editing}
				{regions}
				{forecastModels}
				{onSaved}
				onCancel={editing ? () => (editing = null) : undefined}
			/>
		{/key}
	</section>

	<section>
		<h2>Observation datasets <span class="count">({obsSources.length})</span></h2>
		{#if loading}
			<p class="muted">Loading…</p>
		{:else if obsSources.length === 0}
			<p class="muted">
				No obs datasets registered. Add one above to make it available to the benchmark UI.
			</p>
		{:else}
			{@render sourceGroups(obsSources)}
		{/if}
	</section>

	<section>
		<h2>Model forecast directories <span class="count">({modelSources.length})</span></h2>
		{#if loading}
			<p class="muted">Loading…</p>
		{:else if modelSources.length === 0}
			<p class="muted">
				No model directories registered. Add one above to enable it in benchmark submissions.
			</p>
		{:else}
			{@render sourceGroups(modelSources)}
		{/if}
	</section>
</main>

{#snippet sourceGroups(list: DataSource[])}
	{#each groupSources(list, (id) => regionName(regions, id) ?? id) as group (group.region)}
		<details class="region-group" open>
			<summary>
				{group.region ? regionName(regions, group.region) : 'No region'}
				<span class="count">({group.size})</span>
			</summary>
			<div class="grid-groups">
				{#each group.grids as grid (grid.step)}
					<div class="grid-group">
						<h3>
							{grid.step == null ? 'Grid not detected' : `${formatDegrees(grid.step)} grid`}
							<span class="count">({grid.sources.length})</span>
						</h3>
						<ul class="sources">
							{#each grid.sources as src (src.id)}
								{@render sourceRow(src)}
							{/each}
						</ul>
					</div>
				{/each}
			</div>
		</details>
	{/each}
{/snippet}

{#snippet sourceRow(src: DataSource)}
	<li class="source" class:missing={src.status === 'invalid'}>
		<div class="meta">
			<div class="name">
				{src.name}
				<span class:warn={src.status === 'invalid'} class="tag">{src.status}</span>
				<span class="tag">{src.visibility === 'shared' ? 'shared' : 'private'}</span>
			</div>
			<code class="path">{src.path}</code>
			{#if describeSourceCoverage(src)}
				<p class="coverage">{describeSourceCoverage(src)}</p>
			{/if}
			{#if describeDataExtent(src.metadata)}
				<p class="coverage">{describeDataExtent(src.metadata)}</p>
			{/if}
			{#if initializationSchedule(src)}
				<p class="coverage">{initializationSchedule(src)}</p>
			{/if}
			{#if liveForecastSummary(src)}
				<p class="coverage">{liveForecastSummary(src)}</p>
			{/if}
			<ValidationProblems problems={src.validation_problems} />
		</div>
		{#if account.isAdmin || src.is_owner}
			<div class="source-actions">
				<button class="rm" onclick={() => onEdit(src)}>Edit</button>
				<button class="rm" disabled={revalidatingId === src.id} onclick={() => onRevalidate(src)}>
					{revalidatingId === src.id ? 'Checking…' : 'Revalidate'}
				</button>
				<button class="rm" onclick={() => onDelete(src)} aria-label="Remove">Remove</button>
			</div>
		{/if}
	</li>
{/snippet}

<style>
	.guide-link {
		margin: 0 0 1.25rem;
		color: var(--color-text-muted);
		font-size: 0.88rem;
	}

	.wrap {
		width: min(100% - 2rem, 68rem);
		margin: 2.75rem auto 5rem;
		display: flex;
		flex-direction: column;
		gap: 2.75rem;
	}
	.banner.err {
		padding: 0.75rem 1rem;
		border-radius: 0.5rem;
		background: color-mix(in oklab, var(--color-danger, #c33) 12%, transparent);
		color: var(--color-danger, #c33);
		border: 1px solid color-mix(in oklab, var(--color-danger, #c33) 30%, transparent);
	}
	section {
		display: flex;
		flex-direction: column;
		gap: 1rem;
	}
	section h2 {
		margin: 0;
		font-size: 1.15rem;
	}
	.count {
		color: var(--color-text-muted);
		font-weight: 400;
		font-size: 0.95rem;
	}
	button {
		padding: 0.55rem 1.1rem;
		border-radius: 0.45rem;
		border: 1px solid var(--color-border);
		background: var(--color-text);
		color: var(--color-bg);
		font: inherit;
		font-weight: 600;
		cursor: pointer;
	}
	button:disabled {
		opacity: 0.5;
		cursor: not-allowed;
	}
	.region-group summary {
		cursor: pointer;
		font-weight: 650;
		padding: 0.35rem 0;
	}
	.grid-groups {
		display: flex;
		flex-direction: column;
		gap: 1rem;
		padding: 0.5rem 0 1rem 1rem;
		border-left: 2px solid var(--color-border-subtle);
	}
	.grid-group {
		display: flex;
		flex-direction: column;
		gap: 0.5rem;
	}
	.grid-group h3 {
		margin: 0;
		font-size: 0.78rem;
		font-weight: 750;
		letter-spacing: 0.04em;
		text-transform: uppercase;
		color: var(--color-text-muted);
	}
	.sources {
		list-style: none;
		padding: 0;
		margin: 0;
		display: flex;
		flex-direction: column;
		gap: 0.5rem;
	}
	.source {
		display: flex;
		gap: 1rem;
		align-items: center;
		justify-content: space-between;
		padding: 0.8rem 1rem;
		border: 1px solid var(--color-border);
		border-radius: 0.55rem;
		background: var(--color-surface-raised);
	}
	.source.missing {
		border-color: color-mix(in oklab, var(--color-danger, #c33) 35%, var(--color-border));
		background: color-mix(in oklab, var(--color-danger, #c33) 4%, var(--color-surface-raised));
	}
	.meta {
		display: flex;
		flex-direction: column;
		gap: 0.25rem;
		min-width: 0;
		flex: 1;
	}
	.name {
		font-weight: 600;
		display: flex;
		align-items: center;
		gap: 0.5rem;
		flex-wrap: wrap;
	}
	.tag {
		font-size: 0.75rem;
		padding: 0.15rem 0.5rem;
		border-radius: 999px;
		background: var(--color-surface);
		color: var(--color-text-muted);
		font-weight: 400;
	}
	.tag.warn {
		background: color-mix(in oklab, var(--color-danger, #c33) 18%, transparent);
		color: var(--color-danger, #c33);
	}
	.path {
		font-size: 0.85rem;
		color: var(--color-text-muted);
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	.rm {
		background: transparent;
		color: var(--color-text-muted);
		border-color: var(--color-border);
		font-weight: 500;
	}
	.source-actions {
		display: flex;
		gap: 0.4rem;
		flex-wrap: wrap;
		justify-content: flex-end;
	}
	.coverage {
		margin: 0;
		color: var(--color-text-muted);
		font-size: 0.82rem;
	}
	.muted {
		color: var(--color-text-muted);
	}
</style>
