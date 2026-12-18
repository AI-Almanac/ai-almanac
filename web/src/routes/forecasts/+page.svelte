<script lang="ts">
	import {
		badgeLabel,
		badgeTone,
		isActiveStatus,
		runTime,
		sidebarStatus
	} from '#lib/run-status.js';
	import { downloadJobArtifact } from '#lib/api/jobs.js';
	import { failureMessage } from '#lib/api/core.js';
	import {
		getCapabilities,
		listForecasts,
		listForecastSchedules,
		refreshForecast as refreshForecastRun,
		listBlends,
		getForecastModels,
		getInitSources,
		getJobArtifacts,
		cancelJob,
		deleteJob,
		type Blend,
		type Forecast,
		type ForecastModel,
		type ForecastScheduleOut,
		type InitSource,
		type JobArtifact,
		type JobStatus
	} from '#lib/api/index.js';
	import { pollWhileActive } from '#lib/poll.js';
	import ExampleActions from '#lib/components/ExampleActions.svelte';
	import RunSidebar, { type RunSection } from '#lib/components/RunSidebar.svelte';
	import ForecastMap from '#lib/components/ForecastMap.svelte';
	import { goto } from '$app/navigation';
	import { account } from '#lib/account.svelte.js';
	import { installTour } from '#lib/tour.svelte.js';
	import { takeSetupRequest } from '#lib/setup-request.js';
	import ForecastForm from '#lib/components/forecast-setup/ForecastForm.svelte';
	import EnableAutoUpdates from '#lib/components/forecast-setup/EnableAutoUpdates.svelte';
	import ScheduleCard from '#lib/components/forecast-setup/ScheduleCard.svelte';
	import { provideScheduling } from '#lib/components/forecast-setup/scheduling-context.js';
	import { forecastResultsSteps, forecastSetupSteps } from './tours';

	$effect(() => {
		if (account.loaded && !account.canUseForecasting) goto('/');
	});

	let forecasts = $state<Forecast[]>([]);
	let schedules = $state<ForecastScheduleOut[]>([]);
	let forecastSchedulingEnabled = $state(false);
	let blends = $state<Blend[]>([]);
	let forecastModels = $state<ForecastModel[]>([]);
	let localForecastUnsupported = $state(false);
	let initSources = $state<InitSource[]>([]);
	let selectedId = $state<string | null>(null);
	let creating = $state(false);
	let loaded = $state(false);
	let scheduleNotice = $state<string | null>(null);

	// A forecast's logical identity: same blend + models + init source is "the
	// same forecast," just re-run. An "update" reuses this spec, so weekly
	// refreshes share a key.
	function specKey(f: Forecast): string {
		return `${f.blend_id}::${[...f.forecast_model_ids].sort().join(',')}::${f.init_source ?? 'gfs'}`;
	}

	const newestRun = (runs: Forecast[]): Forecast =>
		runs.reduce((a, b) => (b.created_at > a.created_at ? b : a));

	// The run that stands in for a spec group: an in-flight run (so progress and
	// cancel stay visible), else the most recent successful run (so a failed or
	// canceled update never hides the last good forecast), else the most recent
	// run (surface the error). Older runs stay in `forecasts`, just not listed.
	function representativeRun(runs: Forecast[]): Forecast {
		const active = runs.filter((r) => isActiveStatus(r.status));
		if (active.length) return newestRun(active);
		const complete = runs.filter((r) => r.status === 'complete');
		if (complete.length) return newestRun(complete);
		return newestRun(runs);
	}

	// Collapse each spec to one representative so a season of weekly updates
	// shows one current entry instead of 20+ near-identical rows.
	const latestForecasts = $derived.by(() => {
		const groups = new Map<string, Forecast[]>();
		for (const f of forecasts) {
			const runs = groups.get(specKey(f));
			if (runs) runs.push(f);
			else groups.set(specKey(f), [f]);
		}
		return [...groups.values()]
			.map(representativeRun)
			.sort((a, b) => (a.created_at < b.created_at ? 1 : -1));
	});

	// Resolve the selection to its group's representative, so selecting (or
	// having just run) a now-failed run still shows the last successful data.
	const selected = $derived.by(() => {
		const target = forecasts.find((f) => f.id === selectedId);
		if (!target) return null;
		return latestForecasts.find((f) => specKey(f) === specKey(target)) ?? target;
	});

	// True when a more recent run in the selected group failed/canceled while we
	// fall back to showing an older successful one — so the UI can say so.
	const newerRunFailed = $derived.by(() => {
		if (!selected || selected.status !== 'complete') return false;
		const newest = newestRun(forecasts.filter((f) => specKey(f) === specKey(selected)));
		return newest.id !== selected.id && ['failed', 'canceled'].includes(newest.status);
	});

	installTour(
		'forecast',
		() => forecastResultsSteps(startNew),
		() => !creating && selected?.status === 'complete'
	);
	installTour('forecast-setup', forecastSetupSteps, () => creating);

	/** The user's newest forecast, or an example when they have none of their own. */
	function defaultForecast(newestFirst: Forecast[]): Forecast | undefined {
		return newestFirst.find((f) => !isExample(f)) ?? newestFirst.find(isExample);
	}

	// A forecast run without a blend has no blend id.
	function blendName(blendId: string): string {
		if (!blendId) return 'Unblended model forecast';
		return blends.find((b) => b.id === blendId)?.name || blendId;
	}

	let updating = $state(false);

	const completedBlends = $derived(blends.filter((b) => b.status === 'complete'));

	async function load() {
		const [f, b, m, s, c] = await Promise.allSettled([
			listForecasts(),
			listBlends(),
			getForecastModels(),
			getInitSources(),
			getCapabilities()
		]);
		if (f.status === 'fulfilled') forecasts = f.value;
		if (!selectedId && !creating) selectedId = defaultForecast(latestForecasts)?.id ?? null;
		if (b.status === 'fulfilled') blends = b.value;
		if (m.status === 'fulfilled') forecastModels = m.value;
		if (s.status === 'fulfilled') initSources = s.value;
		if (c.status === 'fulfilled') {
			forecastSchedulingEnabled = Boolean(c.value.forecast_scheduling);
			localForecastUnsupported = Boolean(c.value.local_forecast_unsupported);
		}
		if (forecastSchedulingEnabled) {
			await refreshSchedules();
		}
		loaded = true;
	}

	async function refreshSchedules() {
		if (!forecastSchedulingEnabled) return;
		try {
			schedules = await listForecastSchedules();
		} catch {
			// Leave existing schedules in place on transient error.
		}
	}

	$effect(() => {
		if (!loaded) void load();
	});

	let actionError = $state<string | null>(null);
	// The forecast an update found already current; its notice shows while it stays selected.
	let upToDateId = $state<string | null>(null);

	async function cancelForecast(id: string) {
		actionError = null;
		try {
			const updated = await cancelJob(id);
			patchStatus(id, updated.status as JobStatus);
		} catch (err) {
			actionError = failureMessage(err);
		}
	}

	async function deleteForecast(id: string) {
		const forecast = forecasts.find((f) => f.id === id);
		if (!forecast) return;
		const message = isExample(forecast)
			? 'Remove this forecast from your list? This example stays available to everyone else.'
			: 'Delete this forecast? This permanently removes its outputs and cannot be undone.';
		if (!confirm(message)) return;
		actionError = null;
		try {
			await deleteJob(id);
			forecasts = forecasts.filter((f) => f.id !== id);
			if (selectedId === id) selectedId = null;
		} catch (err) {
			actionError = failureMessage(err);
		}
	}

	function isExample(f: (typeof forecasts)[number]): boolean {
		// Ownership doesn't matter: the server hides (never deletes) an
		// example for every caller, owner and admin included.
		return f.visibility === 'example';
	}

	function toSidebarItem(f: (typeof forecasts)[number]) {
		return {
			id: f.id,
			title: blendName(f.blend_id),
			meta: `${f.forecast_model_ids.length} model${f.forecast_model_ids.length === 1 ? '' : 's'} · ${runTime(f.created_at)}`,
			count: f.forecast_model_ids.length,
			status: sidebarStatus(f.status),
			canDelete: !isActiveStatus(f.status),
			// Deleting a non-owned example only hides it from this account.
			deleteTitle: isExample(f) ? 'Remove example' : undefined
		};
	}

	const sidebarSections = $derived.by<RunSection[]>(() => {
		const mine = latestForecasts.filter((f) => !isExample(f));
		const examples = latestForecasts.filter(isExample);
		const result: RunSection[] = [
			{
				title: 'My Forecasts',
				open: true,
				emptyLabel: loaded ? 'No forecasts yet.' : 'Loading…',
				items: mine.map(toSidebarItem)
			}
		];
		if (examples.length > 0) {
			result.push({
				title: 'Examples',
				items: examples.map(toSidebarItem),
				open: mine.length === 0
			});
		}
		return result;
	});

	// While any forecast is active, re-fetch the list and replace items whose
	// status changed. Bounded by the server's ~5s reconcile cadence, so a 3s
	// poll is as live as the data gets. Returning the stop fn lets $effect tear
	// the timer down on unmount.
	$effect(() =>
		pollWhileActive(
			() =>
				forecasts.some((f) => isActiveStatus(f.status)) ||
				schedules.some((s) => Boolean(s.active_job_id)),
			syncForecastStatuses
		)
	);

	async function syncForecastStatuses() {
		let fresh: Forecast[];
		try {
			fresh = await listForecasts();
		} catch {
			return; // transient — next tick retries
		}
		const byId = new Map(fresh.map((f) => [f.id, f]));
		const existingIds = new Set(forecasts.map((f) => f.id));
		const added = fresh.filter((f) => !existingIds.has(f.id));
		forecasts = [
			...added,
			...forecasts.map((f) => {
				const updated = byId.get(f.id);
				return updated && updated.status !== f.status ? updated : f;
			})
		];
		if (forecastSchedulingEnabled) void refreshSchedules();
	}

	function patchStatus(id: string, status: JobStatus) {
		const idx = forecasts.findIndex((f) => f.id === id);
		if (idx === -1 || forecasts[idx].status === status) return;
		forecasts[idx] = { ...forecasts[idx], status };
	}

	// "?new=1" opens the setup form, as the home page's Get started dialog links.
	let newRequestHandled = false;
	$effect(() => {
		if (newRequestHandled) return;
		newRequestHandled = true;
		if (takeSetupRequest('new')) startNew();
	});

	function startNew() {
		creating = true;
		selectedId = null;
	}

	function selectForecast(id: string) {
		selectedId = id;
		creating = false;
		upToDateId = null;
	}

	function forecastStarted(forecast: Forecast) {
		forecasts = [forecast, ...forecasts];
		creating = false;
		selectedId = forecast.id;
	}

	async function scheduleCreated(schedule: ForecastScheduleOut) {
		schedules = [schedule, ...schedules.filter((s) => s.id !== schedule.id)];
		creating = false;
		scheduleNotice = `Automatic updates scheduled for "${schedule.name}".`;
	}

	async function handleSchedulesChanged() {
		await Promise.all([refreshSchedules(), syncForecastStatuses()]);
	}

	provideScheduling({
		get localForecastUnsupported() {
			return localForecastUnsupported;
		},
		get enabled() {
			return forecastSchedulingEnabled;
		},
		get schedules() {
			return schedules;
		},
		workspaceId: null,
		refresh: handleSchedulesChanged
	});

	// Re-run an existing forecast with its ORIGINAL spec (server-side replay of
	// init source/window/time). The season loop serves cached issue dates and
	// rolls out only the ones that have elapsed since — cheap relative to a cold
	// season (D5). Reusing the original params keeps it on the same trajectory
	// set so the cache actually hits.
	async function updateForecast(force = false) {
		if (!selected || updating) return;
		updating = true;
		actionError = null;
		upToDateId = null;
		try {
			const { forecast, up_to_date } = await refreshForecastRun(selected.id, { force });
			if (up_to_date) {
				upToDateId = forecast.id;
			} else {
				forecasts = [forecast, ...forecasts];
			}
			selectedId = forecast.id;
		} catch (err) {
			actionError = failureMessage(err);
		} finally {
			updating = false;
		}
	}

	// --- Result view: downloadable artifacts ---
	let artifacts = $state<JobArtifact[]>([]);

	const downloadableArtifacts = $derived(
		artifacts.filter(
			(a) => !a.filename.endsWith('manifest.json') && !a.filename.includes('/rasters/')
		)
	);

	$effect(() => {
		const job = selected;
		if (job?.status !== 'complete') {
			artifacts = [];
			return;
		}
		const id = job.id;
		let cancelled = false;
		let attempts = 0;
		const load = async () => {
			if (cancelled) return;
			try {
				const found = await getJobArtifacts(id);
				if (cancelled) return;
				artifacts = found;
				if (found.length === 0 && attempts++ < 6) {
					setTimeout(load, 2000);
				}
			} catch {
				if (!cancelled) artifacts = [];
			}
		};
		artifacts = [];
		void load();
		return () => {
			cancelled = true;
		};
	});
</script>

<svelte:head><title>Forecasts · AI Almanac</title></svelte:head>

<div class="workspace-page" class:is-setup={creating}>
	{#if !creating}
		<RunSidebar
			newLabel="New forecast"
			selectedId={selected?.id ?? null}
			sections={sidebarSections}
			onNew={startNew}
			onSelect={selectForecast}
			onDelete={deleteForecast}
			deleteTitle="Delete forecast"
		/>
	{/if}

	<div class="workspace-main">
		{#if creating}
			<section class="card form">
				<h1>Run a live forecast</h1>
				<ForecastForm
					blends={completedBlends}
					{forecastModels}
					{initSources}
					onSubmitted={forecastStarted}
					onScheduleCreated={scheduleCreated}
					onCancel={() => (creating = false)}
				/>
			</section>
		{:else if selected}
			<section class="card detail">
				<header class="detail-header">
					<div class="detail-id">
						<p class="eyebrow">Forecast</p>
						<h1 class="forecast-id" title={blendName(selected.blend_id)}>
							{blendName(selected.blend_id)}
						</h1>
						<p class="detail-meta">
							{#if selected.forecast_model_ids.length}
								<span>{selected.forecast_model_ids.join(', ')}</span>
								<span class="dot" aria-hidden="true">·</span>
							{/if}
							<span>Submitted {runTime(selected.created_at)}</span>
							{#if selected.completed_at}
								<span class="dot" aria-hidden="true">·</span>
								<span>Completed {runTime(selected.completed_at)}</span>
							{/if}
						</p>
					</div>
					<div class="detail-actions">
						<ExampleActions
							promoteId={selected.status === 'complete' ? selected.id : null}
							demoteIds={[selected.id]}
							isExample={selected.visibility === 'example'}
							onChanged={load}
						/>
						<span class="status-badge {badgeTone(selected.status)}">
							{badgeLabel(selected.status)}
						</span>
						{#if isActiveStatus(selected.status)}
							<button
								type="button"
								class="ghost"
								disabled={selected.status === 'canceling'}
								onclick={() => cancelForecast(selected!.id)}
							>
								{selected.status === 'canceling' ? 'Canceling…' : 'Cancel'}
							</button>
						{/if}
						{#if selected.status === 'complete'}
							{#if forecastSchedulingEnabled}
								{#key selected.id}
									<EnableAutoUpdates
										sourceForecastId={selected.id}
										name={blendName(selected.blend_id)}
									/>
								{/key}
							{/if}
							<button
								type="button"
								class="primary"
								disabled={updating}
								onclick={() => updateForecast()}
							>
								{updating ? 'Checking…' : 'Update forecast'}
							</button>
						{:else if selected.status === 'failed' || selected.status === 'canceled'}
							<button
								type="button"
								class="primary"
								disabled={updating}
								onclick={() => updateForecast()}
							>
								{updating ? 'Retrying…' : 'Retry'}
							</button>
						{/if}
					</div>
				</header>

				{#if actionError}
					<p class="error">{actionError}</p>
				{/if}

				{#if scheduleNotice}
					<p class="schedule-notice" role="status">{scheduleNotice}</p>
				{/if}

				{#if upToDateId === selected.id}
					<div class="up-to-date">
						<p class="notice muted">
							Already up to date — no new forecast data is available since this forecast ran.
						</p>
						<button
							type="button"
							class="ghost"
							disabled={updating}
							onclick={() => updateForecast(true)}
						>
							Run anyway
						</button>
					</div>
				{/if}

				{#if newerRunFailed}
					<p class="notice muted">
						The most recent update didn’t finish — showing the last successful forecast. Update
						again to retry.
					</p>
				{/if}

				{#if isActiveStatus(selected.status)}
					<div class="running-state">
						<div class="spinner"></div>
						<div>
							<strong>Running live inference</strong>
							<p class="muted">Blended onset probabilities will appear here.</p>
						</div>
					</div>
				{/if}

				{#if selected.status === 'failed' && selected.error}
					<pre class="error-block">{selected.error}</pre>
				{/if}

				{#if selected.status === 'complete'}
					<div class="map-section">
						<div class="map-host">
							<!-- Keyed so switching forecasts remounts the map: its data,
							     selected date, and open cell inspector all load only on
							     mount, so without a fresh instance a switch leaves stale
							     data on screen. -->
							{#key selected.id}
								<ForecastMap
									jobId={selected.id}
									blended={selected.blended}
									regionId={selected.region_id ?? null}
								/>
							{/key}
						</div>
					</div>

					<div class="artifacts" data-tour="forecast-outputs">
						<h2>Outputs</h2>
						{#if downloadableArtifacts.length === 0}
							<p class="muted">No downloadable outputs found.</p>
						{:else}
							<ul>
								{#each downloadableArtifacts as artifact (artifact.id)}
									<li>
										<button
											type="button"
											class="artifact"
											onclick={() => downloadJobArtifact(artifact)}
										>
											<span class="artifact-name">{artifact.filename}</span>
											<span class="muted">{(artifact.size_bytes / 1024).toFixed(0)} KB</span>
										</button>
									</li>
								{/each}
							</ul>
						{/if}
					</div>
				{/if}
			</section>
		{:else}
			<div class="card empty-state">
				<p class="empty-title">No forecast selected</p>
				<p class="muted">
					Pick a forecast from the list, or run a new one against a completed blend.
				</p>
			</div>
		{/if}

		{#if !creating && forecastSchedulingEnabled}
			<section class="card schedules-card" aria-label="Scheduled forecasts">
				<header class="schedules-header">
					<div>
						<p class="eyebrow">Automation</p>
						<h2>Scheduled forecasts</h2>
					</div>
					<button type="button" class="ghost" onclick={handleSchedulesChanged}>Refresh</button>
				</header>
				{#each schedules as schedule (schedule.id)}
					<ScheduleCard {schedule} onOpenJob={selectForecast} />
				{:else}
					<p class="muted">No scheduled forecasts yet.</p>
				{/each}
			</section>
		{/if}
	</div>
</div>

<style>
	.card {
		border: 1px solid var(--color-border);
		border-radius: 0.5rem;
		background: var(--color-surface);
		box-shadow: var(--shadow-soft);
		padding: clamp(1rem, 2vw, 1.5rem);
	}

	.status-badge {
		border-radius: 999rem;
		padding: 0.18rem 0.45rem;
		font-size: 0.68rem;
		font-weight: 800;
		text-transform: uppercase;
		letter-spacing: 0.04em;
		color: var(--color-text-muted);
		background: var(--color-surface-muted);
		white-space: nowrap;
	}

	.status-badge.complete {
		background: var(--color-status-complete-bg);
		color: var(--color-status-complete);
	}
	.status-badge.failed {
		background: var(--color-status-failed-bg);
		color: var(--color-status-failed);
	}
	.status-badge.running {
		background: var(--color-status-running-bg);
		color: var(--color-status-running);
	}

	h1 {
		font-family: var(--font-display);
		font-size: clamp(1.6rem, 3vw, 2.4rem);
		margin: 0;
		color: var(--color-text);
	}

	.eyebrow {
		font-size: 0.78rem;
		font-weight: 750;
		letter-spacing: 0.04em;
		color: var(--color-accent);
		margin: 0 0 0.2rem;
		text-transform: uppercase;
	}

	.muted {
		color: var(--color-text-muted);
		font-size: 0.9rem;
	}

	.form {
		display: flex;
		flex-direction: column;
		gap: 1rem;
	}

	button.primary,
	button.ghost {
		border-radius: 0.4rem;
		padding: 0.55rem 0.9rem;
		font-weight: 750;
		cursor: pointer;
		border: 1px solid var(--color-border);
	}

	button.ghost:disabled {
		opacity: 0.55;
		cursor: not-allowed;
	}

	button.primary {
		background: var(--color-accent);
		border-color: var(--color-accent);
		color: white;
	}

	button.primary:disabled {
		opacity: 0.55;
		cursor: not-allowed;
	}

	button.ghost {
		background: var(--color-surface);
		color: var(--color-text);
	}

	.detail {
		display: flex;
		flex-direction: column;
		gap: 1.25rem;
	}

	.detail-header {
		display: flex;
		justify-content: space-between;
		align-items: flex-start;
		gap: 1rem;
		flex-wrap: wrap;
	}

	.detail-actions {
		display: flex;
		align-items: center;
		gap: 0.6rem;
	}

	.detail-id {
		min-width: 0;
		flex: 1;
	}

	h1.forecast-id {
		font-size: clamp(1.15rem, 2vw, 1.5rem);
		white-space: nowrap;
		overflow: hidden;
		text-overflow: ellipsis;
		max-width: 100%;
	}

	.detail-meta {
		display: flex;
		flex-wrap: wrap;
		align-items: baseline;
		gap: 0.4rem;
		margin: 0.35rem 0 0;
		font-size: 0.82rem;
		color: var(--color-text-muted);
	}

	.detail-meta .dot {
		color: var(--color-text-dim);
	}

	.running-state {
		display: flex;
		align-items: flex-start;
		gap: 0.75rem;
		padding: 1rem;
		border: 1px solid var(--color-border);
		border-radius: 0.5rem;
		background: var(--color-bg);
	}

	.running-state strong,
	.running-state p {
		margin: 0;
	}

	@keyframes spin {
		to {
			transform: rotate(360deg);
		}
	}

	.spinner {
		width: 1.1rem;
		height: 1.1rem;
		border: 2px solid var(--color-border-subtle);
		border-top-color: var(--color-accent);
		border-radius: 50%;
		animation: spin 0.8s linear infinite;
		flex-shrink: 0;
	}

	.map-section {
		display: flex;
		flex-direction: column;
		gap: 0.6rem;
	}

	/* Never taller than the screen below the nav, so the map's timeline stays in view. */
	.map-host {
		position: relative;
		width: 100%;
		aspect-ratio: 16 / 9;
		max-height: calc(100svh - var(--nav-height, 0rem) - 1rem);
		border: 1px solid rgba(36, 33, 29, 0.22);
		border-radius: 0.5rem;
		overflow: hidden;
		box-shadow: var(--shadow-soft);
	}

	.artifacts ul {
		list-style: none;
		margin: 0.5rem 0 0;
		padding: 0;
		display: flex;
		flex-direction: column;
		gap: 0.4rem;
	}

	.artifact {
		display: flex;
		justify-content: space-between;
		align-items: center;
		gap: 1rem;
		width: 100%;
		padding: 0.6rem 0.75rem;
		border: 1px solid var(--color-border);
		border-radius: 0.45rem;
		background: var(--color-bg);
		cursor: pointer;
		text-align: left;
	}

	.artifact:hover {
		border-color: var(--color-accent-border);
	}

	.artifact-name {
		font-weight: 650;
		color: var(--color-text);
		font-family: var(--font-mono);
		font-size: 0.85rem;
	}

	.error,
	.error-block {
		color: var(--color-danger);
		font-size: 0.85rem;
	}

	.notice {
		font-size: 0.85rem;
	}

	.up-to-date {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 0.75rem;
	}

	.up-to-date .notice {
		margin: 0;
	}

	.error-block {
		white-space: pre-wrap;
		word-break: break-word;
		font-family: var(--font-mono);
		background: var(--color-danger-bg);
		border: 1px solid var(--color-danger-border);
		border-radius: 0.45rem;
		padding: 0.75rem;
		margin: 0;
	}

	.empty-state {
		padding: clamp(2rem, 8vw, 5rem);
	}

	.empty-title {
		font-weight: 600;
		color: var(--color-text-muted);
		margin: 0 0 0.5rem;
	}

	.schedules-card {
		display: flex;
		flex-direction: column;
		gap: var(--space-3);
		margin-top: var(--space-5);
	}

	.schedules-header {
		display: flex;
		justify-content: space-between;
		align-items: center;
		gap: var(--space-3);
		flex-wrap: wrap;
	}

	.schedules-header h2 {
		margin: 0;
		font-family: var(--font-display);
		font-size: var(--text-size-title);
		color: var(--color-text);
	}

	.schedule-notice {
		margin: 0;
		padding: var(--space-2) var(--space-3);
		border-radius: 0.4rem;
		border: 1px solid var(--color-accent-border);
		background: var(--color-accent-light);
		color: var(--color-accent);
		font-size: var(--text-size-body);
	}

	@media (max-width: 1050px) {
		.workspace-page {
			flex-direction: column;
		}
	}
</style>
