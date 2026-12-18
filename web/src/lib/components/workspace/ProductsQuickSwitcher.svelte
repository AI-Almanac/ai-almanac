<script lang="ts">
	import type { Snippet } from 'svelte';
	import type { Product, ProductGroup } from '#lib/workspace/products.js';

	interface Props {
		groups: ProductGroup[];
		shownKey?: string | null;
		onOpen: (product: Product) => void;
		newRun?: Snippet<[compact: boolean]>;
	}

	let { groups, shownKey = null, onOpen, newRun }: Props = $props();

	const hasShown = $derived(
		shownKey !== null &&
			groups.some((group) => group.products.some((item) => item.key === shownKey))
	);

	function choose(event: Event & { currentTarget: HTMLSelectElement }) {
		const key = event.currentTarget.value;
		const product = groups.flatMap((group) => group.products).find((item) => item.key === key);
		if (product) onOpen(product);
	}
</script>

<!-- Shown above the stage once the zones stack so switching products never means scrolling past a map. -->
<div class="quick-switcher">
	<select
		class="select"
		aria-label="Switch product"
		value={hasShown ? (shownKey ?? '') : ''}
		onchange={choose}
	>
		{#if !hasShown}
			<option value="" disabled>Switch product…</option>
		{/if}
		{#each groups as group (group.kind)}
			<optgroup label={group.title}>
				{#each group.products as product (product.key)}
					<option value={product.key}>{product.label}</option>
				{/each}
			</optgroup>
		{/each}
	</select>
	{#if newRun}
		<div class="new-wrap">{@render newRun(true)}</div>
	{/if}
</div>

<style>
	.quick-switcher {
		display: none;
		flex: none;
		align-items: center;
		gap: var(--space-2);
		padding-bottom: var(--space-2);
		border-bottom: 1px solid var(--color-border);
	}
	.select {
		flex: 1;
		text-overflow: ellipsis;
		min-width: 0;
		padding: var(--space-1) var(--space-2);
		border: 1px solid var(--color-border);
		border-radius: 0.35rem;
		background: var(--color-surface-raised);
		color: var(--color-text);
		font: inherit;
		font-size: var(--text-size-label);
	}
	.select:focus-visible {
		outline: 0.125rem solid var(--color-accent);
		outline-offset: 0.0625rem;
	}
	.new-wrap {
		flex: none;
	}
	/* Open inward from the right edge of the narrow viewport. */
	.new-wrap :global(.menu) {
		right: 0;
		left: auto;
	}
	@media (max-width: 1050px) {
		.quick-switcher {
			display: flex;
		}
	}
</style>
