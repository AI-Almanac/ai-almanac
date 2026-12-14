<script lang="ts">
	import type { ForecastScheduleOut } from '#lib/api/index.js';
	import ScheduleCard from '#lib/components/forecast-setup/ScheduleCard.svelte';
	import type { RunProduct } from '#lib/workspace/products.js';
	import { runHeadline, runView } from '#lib/workspace/runs.js';
	import RunStatusIndicator from './RunStatusIndicator.svelte';

	interface Props {
		product: RunProduct;
		/** The schedule keeping this forecast up to date, shown in place of the plain row. */
		schedule?: ForecastScheduleOut | null;
		onOpen: (product: RunProduct) => void;
		/** Whether the stage is showing this run. */
		selected?: boolean;
		/** Opens the settings of the schedule keeping this forecast up to date. */
		onEditSchedule?: (schedule: ForecastScheduleOut) => void;
	}

	let { product, schedule = null, onOpen, selected = false, onEditSchedule }: Props = $props();

	const view = $derived(runView(product.run));
	const headline = $derived(runHeadline(product.run));
	const openLabel = $derived(
		view ? `Open the ${view.toLowerCase()}: ${product.name}` : product.name
	);
</script>

{#if schedule}
	<li class="scheduled">
		<ScheduleCard
			{schedule}
			compact
			{selected}
			onSelect={() => onOpen(product)}
			onEdit={onEditSchedule ? () => onEditSchedule(schedule) : undefined}
		>
			{#snippet title()}{product.label}{/snippet}
		</ScheduleCard>
	</li>
{:else}
	<li class="run" class:selected>
		<button
			type="button"
			class="open"
			title={openLabel}
			aria-current={selected ? 'true' : undefined}
			onclick={() => onOpen(product)}
		>
			<span class="title">{product.label}</span>
			{#if product.context}<span class="context">{product.context}</span>{/if}
			{#if headline}<span class="headline">{headline}</span>{/if}
		</button>
		<RunStatusIndicator run={product.run} quiet />
	</li>
{/if}

<style>
	.scheduled {
		padding: 0.15rem 0;
	}
	.run {
		display: flex;
		align-items: center;
		gap: var(--space-1);
		padding: var(--space-1) var(--space-2);
		border-radius: 0.3rem;
	}
	.run:hover {
		background: var(--color-surface-muted);
	}
	.selected {
		background: var(--color-accent-light);
	}
	.selected .title,
	.open:hover .title {
		color: var(--color-accent);
	}
	.open {
		display: flex;
		flex: 1;
		flex-direction: column;
		min-width: 0;
		padding: 0;
		border: 0;
		background: none;
		color: var(--color-text);
		font: inherit;
		text-align: left;
		cursor: pointer;
	}
	/* The parts that tell runs apart come first, so two lines keep them in view. */
	.title {
		display: -webkit-box;
		-webkit-box-orient: vertical;
		-webkit-line-clamp: 2;
		line-clamp: 2;
		overflow: hidden;
		overflow-wrap: anywhere;
		font-size: var(--text-size-label);
		font-weight: 500;
	}
	.context,
	.headline {
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
		font-size: var(--text-size-caption);
		color: var(--color-text-muted);
	}
</style>
