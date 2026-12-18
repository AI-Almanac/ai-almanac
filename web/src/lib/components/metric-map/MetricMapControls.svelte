<script lang="ts">
	import { BASEMAP_STYLES, BOUNDARY_LEVELS, type BasemapStyleId } from './constants';
	import { modelRunLabel, viewModeDescription } from './mapUi';
	import type {
		BoundaryLevel,
		MapViewMode,
		MetricDef,
		MetricWindowAvailability,
		MetricWindowAvailabilityByJob,
		RunDef,
		WindowDef
	} from './types';

	type Props = {
		panelCollapsed: boolean;
		metrics: MetricDef[];
		activeWindows: WindowDef[];
		metricWindowAvailability?: MetricWindowAvailability;
		metricWindowAvailabilityByJob?: MetricWindowAvailabilityByJob;
		activeRuns: RunDef[];
		availableModelRuns: RunDef[];
		selectedMetric: string;
		selectedWindow: string;
		selectedModelJobId: string;
		selectedReferenceJobId: string;
		selectedReferenceWindow: string;
		selectedBasemap: BasemapStyleId;
		/** The basemaps offered; the full catalogue unless a host narrows it. */
		basemapChoices?: readonly { id: BasemapStyleId; label: string }[];
		/** A host's own names for the boundary levels, shown without the level code. */
		boundaryLabels?: Partial<Record<BoundaryLevel, string>>;
		viewMode: MapViewMode;
		visibleBoundaryLevels: Set<BoundaryLevel>;
		boundaryLoading: Set<BoundaryLevel>;
		boundaryErrors: Partial<Record<BoundaryLevel, string>>;
		onTogglePanel: () => void;
		onSelectMetric: (value: string) => void;
		onSelectWindow: (value: string) => void;
		onSelectModel: (value: string) => void;
		onSelectViewMode: (value: MapViewMode) => void;
		onSelectReferenceJob: (value: string) => void;
		onSelectReferenceWindow: (value: string) => void;
		onSelectBasemap: (value: BasemapStyleId) => void;
		onToggleBoundary: (value: BoundaryLevel) => void;
	};

	let {
		panelCollapsed,
		metrics,
		activeWindows,
		metricWindowAvailability,
		metricWindowAvailabilityByJob,
		activeRuns,
		availableModelRuns,
		selectedMetric,
		selectedWindow,
		selectedModelJobId,
		selectedReferenceJobId,
		selectedReferenceWindow,
		selectedBasemap,
		basemapChoices = BASEMAP_STYLES,
		boundaryLabels = {},
		viewMode,
		visibleBoundaryLevels,
		boundaryLoading,
		boundaryErrors,
		onTogglePanel,
		onSelectMetric,
		onSelectWindow,
		onSelectModel,
		onSelectViewMode,
		onSelectReferenceJob,
		onSelectReferenceWindow,
		onSelectBasemap,
		onToggleBoundary
	}: Props = $props();

	function availabilityForJob(jobId: string): MetricWindowAvailability | undefined {
		return metricWindowAvailabilityByJob?.[jobId] ?? metricWindowAvailability;
	}

	const selectableMetrics = $derived(
		metrics.filter((metric) => {
			if (metric.value === 'climatology_onset_doy') return true;
			const availability = availabilityForJob(selectedModelJobId);
			return !availability || availability[metric.value]?.includes(selectedWindow);
		})
	);
	const isClimatologyOnset = $derived(selectedMetric === 'climatology_onset_doy');

	const selectableReferenceWindows = $derived(
		activeWindows.filter((window) => {
			const availability =
				selectedReferenceJobId === 'climatology'
					? metricWindowAvailability
					: availabilityForJob(selectedReferenceJobId);
			return !availability || availability[selectedMetric]?.includes(window.value);
		})
	);
</script>

<div class="layer-panel result-lens" class:collapsed={panelCollapsed} data-tour="map-controls">
	<button
		type="button"
		class="layer-panel-header"
		aria-expanded={!panelCollapsed}
		onclick={onTogglePanel}
	>
		<span class="layer-panel-title">Map controls</span>
		<svg class="panel-toggle" viewBox="0 0 16 16" aria-hidden="true"><path d="m4 6 4 4 4-4" /></svg>
	</button>

	{#if !panelCollapsed}
		<div class="lens-controls">
			<div class="control-row primary-row">
				<label class="control-field">
					<span>Metric</span>
					<select
						value={selectedMetric}
						onchange={(event) => onSelectMetric(event.currentTarget.value)}
					>
						{#each selectableMetrics as metric}
							<option value={metric.value}>{metric.label}</option>
						{/each}
					</select>
				</label>

				<label class="control-field">
					<span>Lead time</span>
					<select
						value={selectedWindow}
						disabled={isClimatologyOnset}
						onchange={(event) => onSelectWindow(event.currentTarget.value)}
					>
						{#each activeWindows as window}
							<option value={window.value}>{window.label}</option>
						{/each}
					</select>
				</label>

				<label class="control-field">
					<span>Model</span>
					<select
						value={selectedModelJobId}
						disabled={isClimatologyOnset}
						onchange={(event) => onSelectModel(event.currentTarget.value)}
					>
						{#each availableModelRuns as run}
							<option value={run.jobId}>{modelRunLabel(run)}</option>
						{/each}
					</select>
				</label>
			</div>

			{#if isClimatologyOnset}
				<p class="lens-note">Typical onset date based on past rainfall observations.</p>
			{:else}
				<div class="control-row mode-row">
					<div class="view-toggle" role="group" aria-label="Map view">
						<button
							type="button"
							aria-pressed={viewMode === 'single'}
							onclick={() => onSelectViewMode('single')}
						>
							Values
						</button>
						<button
							type="button"
							aria-pressed={viewMode === 'baseline'}
							onclick={() => onSelectViewMode('baseline')}
						>
							Skill
						</button>
						<button
							type="button"
							aria-pressed={viewMode === 'difference'}
							onclick={() => onSelectViewMode('difference')}
						>
							Difference
						</button>
						<button
							type="button"
							aria-pressed={viewMode === 'swipe'}
							onclick={() => onSelectViewMode('swipe')}
						>
							Swipe
						</button>
					</div>
					<p class="lens-note">{viewModeDescription(viewMode)}</p>
				</div>

				{#if viewMode === 'difference' || viewMode === 'swipe'}
					<div class="control-row secondary-row">
						<label class="control-field">
							<span>Compare with</span>
							<select
								value={selectedReferenceJobId}
								onchange={(event) => onSelectReferenceJob(event.currentTarget.value)}
							>
								{#if activeRuns.some((run) => run.modelName === 'climatology')}
									<option value="climatology">Traditional Climatology</option>
								{/if}
								{#each availableModelRuns as run}
									<option value={run.jobId}>{modelRunLabel(run)}</option>
								{/each}
							</select>
						</label>
						<label class="control-field">
							<span>Compare lead time</span>
							<select
								value={selectedReferenceWindow}
								onchange={(event) => onSelectReferenceWindow(event.currentTarget.value)}
							>
								{#each selectableReferenceWindows as window}
									<option value={window.value}>{window.label}</option>
								{/each}
							</select>
						</label>
					</div>
				{:else if viewMode === 'baseline'}
					<p class="lens-note">For error metrics, blue means less error and red means more.</p>
				{/if}
			{/if}
		</div>

		<div class="map-context-row">
			<label class="control-field basemap-field">
				<span>Basemap</span>
				<select
					value={selectedBasemap}
					onchange={(event) => onSelectBasemap(event.currentTarget.value as BasemapStyleId)}
				>
					{#each basemapChoices as style}
						<option value={style.id}>{style.label}</option>
					{/each}
				</select>
			</label>

			<details class="boundary-group">
				<summary class="run-header">
					<span class="run-label">Boundaries</span>
					<svg class="panel-toggle" viewBox="0 0 16 16" aria-hidden="true">
						<path d="m4 6 4 4 4-4" />
					</svg>
				</summary>

				<div class="boundary-options">
					{#each Object.entries(BOUNDARY_LEVELS) as [level, def]}
						{@const boundaryLevel = level as BoundaryLevel}
						{@const isVisible = visibleBoundaryLevels.has(boundaryLevel)}
						{@const isLoading = boundaryLoading.has(boundaryLevel)}
						{@const err = boundaryErrors[boundaryLevel]}

						<div class="layer-item" class:visible={isVisible}>
							<button class="layer-row" onclick={() => onToggleBoundary(boundaryLevel)}>
								<span class="layer-checkbox" class:checked={isVisible}>
									{#if isVisible}<span class="checkmark">✓</span>{/if}
								</span>
								<span class="layer-label">{boundaryLabels[boundaryLevel] ?? def.label}</span>
								{#if !boundaryLabels[boundaryLevel]}
									<span class="osm-level-chip">{def.type}</span>
								{/if}
								{#if isLoading}
									<span class="layer-spinner"></span>
								{:else if err}
									<span class="layer-error" title={err}>✕</span>
								{/if}
							</button>
							{#if err}
								<p class="boundary-error">{err}</p>
							{/if}
						</div>
					{/each}
				</div>
			</details>
		</div>
	{/if}
</div>

<style>
	.layer-panel {
		container-type: inline-size;
		position: relative;
		order: 2;
		z-index: 30;
		background: rgba(255, 253, 248, 0.98);
		border-top: 1px solid var(--color-border-subtle);
		width: 100%;
		overflow: hidden;
		max-height: 45%;
		overflow-y: auto;
	}

	:global(.map-root.fullscreen) .layer-panel {
		flex: none;
		max-height: min(36dvh, 18rem);
		overscroll-behavior: contain;
	}
	:global(.map-root.fullscreen) .layer-panel-header {
		position: sticky;
		top: 0;
		z-index: 1;
		background: var(--color-surface-muted);
		padding: 0.42rem 0.65rem;
	}

	:global(.map-root.fullscreen) .lens-controls {
		gap: 0.45rem;
		padding: 0.55rem 0.65rem;
	}

	:global(.map-root.fullscreen) .control-field select {
		font-size: var(--text-size-caption);
		padding: 0.34rem 0.45rem;
	}

	:global(.map-root.fullscreen) .view-toggle button {
		font-size: var(--text-size-caption);
		padding: 0.28rem 0.25rem;
	}

	:global(.map-root.fullscreen) .lens-note {
		font-size: var(--text-size-caption);
	}

	:global(.map-root.fullscreen) .boundary-group {
		margin-bottom: 0;
	}

	:global(body.figure-lightbox-open .map-root) .layer-panel,
	:global(.map-root.fullscreen.obscured-by-lightbox) .layer-panel {
		display: none;
	}

	.lens-controls {
		display: flex;
		flex-direction: column;
		gap: 0.55rem;
		padding: 0.65rem 0.7rem 0.5rem;
		border-top: 1px solid #e1e5ea;
		background: transparent;
	}

	.control-row,
	.map-context-row {
		display: flex;
		flex-wrap: wrap;
		align-items: end;
		gap: 0.55rem 0.65rem;
	}

	.control-row .control-field {
		flex: 1 1 8rem;
	}

	.primary-row .control-field:first-child {
		flex: 1.25 1 11rem;
	}

	.mode-row {
		align-items: center;
	}

	.mode-row .view-toggle {
		flex: 1 1 17rem;
	}

	.mode-row .lens-note {
		flex: 1 1 15rem;
	}

	.map-context-row {
		padding: 0 0.7rem 0.55rem;
	}

	.basemap-field {
		flex: 1 1 9rem;
		max-width: 18rem;
	}

	@container (max-width: 32rem) {
		.primary-row .control-field:first-child {
			flex-basis: 100%;
		}
		.primary-row .control-field {
			flex-basis: 6rem;
		}
		.map-context-row .boundary-group {
			flex: 1 1 8rem;
			width: auto;
		}
		.basemap-field {
			max-width: none;
		}
	}

	@container (max-width: 16.5rem) {
		.mode-row .view-toggle button {
			flex: 1 1 40%;
		}
	}

	.control-field {
		display: flex;
		flex-direction: column;
		gap: 0.25rem;
		min-width: 0;
	}

	.control-field span {
		font-size: var(--text-size-caption);
		font-weight: 700;
		text-transform: uppercase;
		letter-spacing: 0.09em;
		color: #6f6b62;
	}

	.control-field select {
		width: 100%;
		min-width: 0;
		border: 1px solid #d7d0c2;
		border-radius: 0.35rem;
		background: rgba(255, 255, 255, 0.9);
		color: #2d2a25;
		font: inherit;
		font-size: 0.78rem;
		padding: 0.45rem 0.5rem;
	}

	.view-toggle {
		display: flex;
		flex-wrap: wrap;
		align-self: stretch;
		padding: 0.18rem;
		border: 1px solid #d7d0c2;
		border-radius: 0.45rem;
		background: #eee8dd;
	}

	.view-toggle button {
		flex: 1 1 auto;
		border: none;
		border-radius: 0.32rem;
		background: transparent;
		color: #6f6b62;
		font: inherit;
		font-size: var(--text-size-caption);
		font-weight: 700;
		padding: 0.35rem 0.3rem;
		cursor: pointer;
	}

	.view-toggle button + button {
		margin-left: 0.05rem;
	}

	.view-toggle button[aria-pressed='true'] {
		background: white;
		color: var(--color-accent);
		box-shadow: 0 1px 3px rgba(31, 26, 18, 0.12);
	}

	.lens-note {
		margin: 0;
		font-size: var(--text-size-caption);
		line-height: 1.35;
		color: #6f6b62;
		align-self: center;
	}

	.layer-panel-header {
		display: flex;
		align-items: center;
		justify-content: space-between;
		width: 100%;
		padding: 0.42rem 0.7rem 0.34rem;
		border: none;
		background: rgba(246, 242, 234, 0.75);
		cursor: pointer;
		font-family: var(--font-body);
	}

	.layer-panel-header:hover {
		background: rgba(238, 232, 221, 0.82);
	}

	.layer-panel-title {
		font-size: var(--text-size-caption);
		font-weight: 700;
		text-transform: uppercase;
		letter-spacing: 0.1em;
		color: var(--color-text-muted);
		margin: 0;
	}

	.panel-toggle {
		width: 1rem;
		height: 1rem;
		fill: none;
		stroke: var(--color-text-muted);
		stroke-linecap: round;
		stroke-width: 1.5;
	}

	.collapsed .panel-toggle {
		transform: rotate(-90deg);
	}

	.boundary-group {
		margin: 0;
		width: min(13.5rem, 100%);
		background: rgba(246, 248, 250, 0.72);
		border: 1px solid #d8dde5;
		border-radius: 0.4rem;
		overflow: hidden;
	}

	.run-header {
		display: flex;
		align-items: center;
		gap: 0.4rem;
		padding: 0.45rem 0.65rem;
		cursor: pointer;
		list-style: none;
	}

	.run-header::-webkit-details-marker {
		display: none;
	}

	.boundary-group .panel-toggle {
		margin-left: auto;
	}
	.boundary-group:not([open]) .panel-toggle {
		transform: rotate(-90deg);
	}

	.boundary-options {
		border-top: 1px solid #d8dde5;
		padding: 0.25rem 0;
		background: rgba(255, 255, 255, 0.68);
	}

	.run-label {
		font-size: var(--text-size-caption);
		font-weight: 700;
		color: #222;
	}

	.layer-item {
		display: flex;
		flex-direction: column;
	}

	.layer-row {
		display: flex;
		align-items: center;
		gap: 0.45rem;
		width: 100%;
		padding: 0.28rem 0.5rem;
		border: none;
		background: none;
		cursor: pointer;
		font-family: var(--font-body);
		transition: background-color 0.1s;
		box-sizing: border-box;
	}

	.layer-row:hover:not(:disabled) {
		background: rgba(0, 0, 0, 0.04);
	}

	.layer-checkbox {
		width: 0.85rem;
		height: 0.85rem;
		border-radius: 0.2rem;
		border: 1.5px solid #bbb;
		background: white;
		flex-shrink: 0;
		display: flex;
		align-items: center;
		justify-content: center;
		transition:
			background-color 0.1s,
			border-color 0.1s;
	}

	.layer-checkbox.checked {
		background: var(--color-accent, #3b82f6);
		border-color: var(--color-accent, #3b82f6);
	}

	.checkmark {
		font-size: var(--text-size-caption);
		color: white;
		line-height: 1;
		font-weight: 700;
	}

	.layer-label {
		font-size: 0.75rem;
		font-weight: 500;
		color: #333;
		flex: 1;
		text-align: left;
	}

	.layer-item.visible .layer-label {
		font-weight: 600;
		color: #111;
	}

	.layer-spinner {
		width: 0.65rem;
		height: 0.65rem;
		border: 1.5px solid #ddd;
		border-top-color: #888;
		border-radius: 50%;
		animation: spin 0.7s linear infinite;
		flex-shrink: 0;
	}

	@keyframes spin {
		to {
			transform: rotate(360deg);
		}
	}

	.layer-error {
		font-size: var(--text-size-caption);
		color: #c00;
	}

	.osm-level-chip {
		font-size: var(--text-size-caption);
		font-weight: 700;
		line-height: 1;
		color: #596273;
		background: #eef1f4;
		border: 1px solid #d8dde5;
		padding: 0.16rem 0.28rem;
		border-radius: 0.22rem;
		flex-shrink: 0;
	}

	.boundary-error {
		margin: 0;
		padding: 0 0.5rem 0.35rem 1.85rem;
		color: #9b1c1c;
		font-size: var(--text-size-caption);
		line-height: 1.25;
	}
</style>
