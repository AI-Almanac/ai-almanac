<script lang="ts">
	import type { ForecastScheduleOut } from '$lib/api';
	import ScheduleList from '$lib/components/forecast-setup/ScheduleList.svelte';
	import {
		findProducts,
		type AnalysisProduct,
		type Product,
		type ProductGroup,
		type ProductKind
	} from '$lib/workspace/products';
	import type { Snippet } from 'svelte';
	import AnalysisEntry from './AnalysisEntry.svelte';
	import HiddenAnalyses from './HiddenAnalyses.svelte';
	import RunRow from './RunRow.svelte';
	import ProductKindIcon from './ProductKindIcon.svelte';
	import ZoneToggle from './ZoneToggle.svelte';

	interface Props {
		groups: ProductGroup[];
		/** Workspace-scoped automatic forecast schedules, when scheduling is enabled. */
		schedules?: ForecastScheduleOut[];
		forecastSchedulingEnabled?: boolean;
		/** The product the stage is showing, highlighted in the list. */
		shownKey?: string | null;
		/** The schedule the stage is showing, highlighted in the list. */
		selectedScheduleId?: string | null;
		/** The kind to bring into view when the list opens. */
		openAt?: ProductKind | null;
		onOpen: (product: Product) => void;
		onOpenSchedule?: (schedule: ForecastScheduleOut) => void;
		onCollapse: () => void;
		onOpenTurn?: (turnId: string) => void;
		onRenameAnalysis?: (turnId: string, title: string | null) => Promise<void>;
		/** The analyses the user hid, listed apart at the bottom so they can be shown again. */
		hiddenAnalyses?: AnalysisProduct[];
		onHideAnalysis?: (turnId: string) => Promise<void>;
		onUnhideAnalysis?: (turnId: string) => Promise<void>;
		onRefresh?: () => void;
		onSchedulesChanged?: () => void | Promise<void>;
		onOpenJob?: (jobId: string) => void;
		/** The "New" menu, given whether to draw it small; left out when there is nothing to offer. */
		newRun?: Snippet<[compact: boolean]>;
	}

	let {
		groups,
		schedules = [],
		forecastSchedulingEnabled = false,
		shownKey = null,
		selectedScheduleId = null,
		openAt = null,
		onOpen,
		onOpenSchedule,
		onCollapse,
		onOpenTurn,
		onRenameAnalysis,
		hiddenAnalyses = [],
		onHideAnalysis,
		onUnhideAnalysis,
		onRefresh,
		onSchedulesChanged,
		onOpenJob,
		newRun
	}: Props = $props();

	let query = $state('');
	const found = $derived(findProducts(groups, query));

	function scheduleMatchesProduct(schedule: ForecastScheduleOut, product: Product): boolean {
		if (product.kind !== 'forecast') return false;
		const jobIds = new Set(product.run.jobs.map((j) => j.id));
		return Boolean(
			(schedule.last_job_id && jobIds.has(schedule.last_job_id)) ||
			(schedule.source_forecast_id && jobIds.has(schedule.source_forecast_id))
		);
	}

	const scheduleByProductKey = $derived.by(() => {
		const map = new Map<string, ForecastScheduleOut>();
		for (const group of groups) {
			if (group.kind !== 'forecast') continue;
			for (const product of group.products) {
				const match = schedules.find((s) => scheduleMatchesProduct(s, product));
				if (match) map.set(product.key, match);
			}
		}
		return map;
	});

	const attachedScheduleIds = $derived(
		new Set([...scheduleByProductKey.values()].map((s) => s.id))
	);

	const unattachedSchedules = $derived.by(() => {
		const q = query.trim().toLowerCase();
		return schedules.filter(
			(s) => !attachedScheduleIds.has(s.id) && (!q || s.name.toLowerCase().includes(q))
		);
	});

	const hasForecastGroup = $derived(found.some((g) => g.kind === 'forecast'));

	// Scrolls the list itself: scrollIntoView would move the page too once the zones stack.
	function bringIntoView(section: HTMLElement, wanted: boolean) {
		const list = section.parentElement;
		if (wanted && list) list.scrollTop = section.offsetTop - list.offsetTop;
	}

	let collapse = $state<{ focus: () => void } | null>(null);

	/** For a host that opens the list and hands the keyboard to it. */
	export function focus() {
		collapse?.focus();
	}
</script>

<nav class="products" aria-label="Products">
	<header class="head">
		<h2>Products</h2>
		{#if onRefresh}<button type="button" class="link" onclick={onRefresh}>Refresh</button>{/if}
		<ZoneToggle
			bind:this={collapse}
			label="Collapse the products list"
			toward="left"
			onclick={onCollapse}
		/>
	</header>
	{#if newRun}<div class="new">{@render newRun(false)}</div>{/if}
	<input
		class="find"
		type="search"
		placeholder="Find a product"
		aria-label="Find a product"
		bind:value={query}
	/>

	<div class="groups">
		{#if found.length === 0 && unattachedSchedules.length === 0 && query.trim()}
			<p class="none">No product has “{query.trim()}” in its name.</p>
		{/if}
		{#each found as group (group.kind)}
			{@const pendingHere = group.kind === 'forecast' ? unattachedSchedules : []}
			<section class="group" use:bringIntoView={group.kind === openAt}>
				<h3>
					<ProductKindIcon kind={group.kind} />
					{group.title}
					<span class="count">{group.products.length + pendingHere.length}</span>
				</h3>
				<ul class="list">
					{#each group.products as product (product.key)}
						{#if product.kind === 'analysis'}
							<AnalysisEntry
								{product}
								selected={product.key === shownKey}
								onOpen={(analysis: AnalysisProduct) => onOpen(analysis)}
								{onOpenTurn}
								onRename={onRenameAnalysis}
								onHide={onHideAnalysis}
							/>
						{:else}
							<RunRow
								{product}
								schedule={scheduleByProductKey.get(product.key) ?? null}
								selected={product.key === shownKey}
								{onOpen}
								{onSchedulesChanged}
							/>
						{/if}
					{/each}
				</ul>
				{#if pendingHere.length > 0}
					<div class="pending-schedules">
						<ScheduleList
							schedules={pendingHere}
							compact
							{selectedScheduleId}
							onChanged={onSchedulesChanged}
							{onOpenJob}
							onSelectSchedule={onOpenSchedule}
						/>
					</div>
				{/if}
			</section>
		{/each}
		{#if !hasForecastGroup && unattachedSchedules.length > 0}
			<section class="group" use:bringIntoView={openAt === 'forecast'}>
				<h3>
					<ProductKindIcon kind="forecast" />
					Forecasts
					<span class="count">{unattachedSchedules.length}</span>
				</h3>
				<div class="pending-schedules">
					<ScheduleList
						schedules={unattachedSchedules}
						compact
						{selectedScheduleId}
						onChanged={onSchedulesChanged}
						{onOpenJob}
						onSelectSchedule={onOpenSchedule}
					/>
				</div>
			</section>
		{/if}
		{#if hiddenAnalyses.length > 0 && onUnhideAnalysis}
			<HiddenAnalyses analyses={hiddenAnalyses} onUnhide={onUnhideAnalysis} />
		{/if}
	</div>
</nav>

<style>
	.products {
		display: flex;
		flex: 1;
		flex-direction: column;
		gap: var(--space-2);
		min-width: 0;
		min-height: 0;
		padding: var(--space-3) var(--space-2);
	}
	.head {
		display: flex;
		align-items: center;
		gap: var(--space-2);
		padding-left: var(--space-2);
	}
	.head h2 {
		flex: 1;
		margin: 0;
		font-family: var(--font-display);
		font-size: var(--text-size-lead);
	}
	.new {
		display: flex;
		padding-left: var(--space-2);
	}
	.link {
		padding: 0;
		border: 0;
		background: none;
		color: var(--color-accent);
		font: inherit;
		font-size: var(--text-size-caption);
		cursor: pointer;
	}
	.find {
		padding: var(--space-1) var(--space-2);
		border: 1px solid var(--color-border);
		border-radius: 0.35rem;
		background: var(--color-surface-raised);
		color: var(--color-text);
		font-size: var(--text-size-label);
	}
	.groups {
		display: flex;
		flex: 1;
		flex-direction: column;
		gap: var(--space-4);
		min-height: 0;
		overflow-y: auto;
		overscroll-behavior: contain;
	}
	.group {
		display: flex;
		flex-direction: column;
		gap: var(--space-1);
	}
	h3 {
		display: flex;
		align-items: center;
		gap: var(--space-1);
		margin: 0;
		padding: 0 var(--space-2) var(--space-1);
		border-bottom: 1px solid var(--color-border);
		font-size: var(--text-size-caption);
		font-weight: 600;
		letter-spacing: 0.05em;
		text-transform: uppercase;
		color: var(--color-text-muted);
	}
	.count {
		font-weight: 400;
		letter-spacing: 0;
		color: var(--color-text-dim);
	}
	.list {
		display: flex;
		flex-direction: column;
		margin: 0;
		padding: 0;
		list-style: none;
	}
	.none {
		margin: 0;
		padding: var(--space-2);
		color: var(--color-text-muted);
		font-size: var(--text-size-label);
	}
	.pending-schedules {
		padding: var(--space-1) 0 0;
	}
</style>
