<script module lang="ts">
	export type LayerRow = {
		id: string;
		label: string;
		/** What the layer shows now, e.g. "By window · Week-level blend". */
		summary?: string;
		visible: boolean;
	};
</script>

<script lang="ts">
	/**
	 * A map's layers, each switched on or off on its own; one at a time opens to
	 * show its settings, which the map supplies.
	 */
	import type { Snippet } from 'svelte';

	type Props = {
		layers: LayerRow[];
		/** The layer whose settings are open. */
		open: string | null;
		onToggle: (id: string, visible: boolean) => void;
		onOpen: (id: string | null) => void;
		settings: Snippet<[string]>;
	};

	let { layers, open, onToggle, onOpen, settings }: Props = $props();

	function toggle(layer: LayerRow, visible: boolean) {
		onToggle(layer.id, visible);
		// Switching a layer on opens it, so its settings are at hand.
		if (visible) onOpen(layer.id);
	}
</script>

<ul class="layer-list" aria-label="Map layers">
	{#each layers as layer (layer.id)}
		{@const isOpen = open === layer.id}
		<li class="layer" class:open={isOpen} class:off={!layer.visible}>
			<div class="layer-row">
				<input
					type="checkbox"
					role="switch"
					class="layer-switch"
					checked={layer.visible}
					aria-label="Show {layer.label}"
					onchange={(e) => toggle(layer, e.currentTarget.checked)}
				/>
				<button
					type="button"
					class="layer-name"
					aria-expanded={isOpen}
					aria-controls="layer-settings-{layer.id}"
					onclick={() => onOpen(isOpen ? null : layer.id)}
				>
					<span class="layer-text">
						<span class="layer-label">{layer.label}</span>
						{#if layer.summary}<span class="layer-summary">{layer.summary}</span>{/if}
					</span>
					<span class="chevron" aria-hidden="true">{isOpen ? '▾' : '▸'}</span>
				</button>
			</div>
			{#if isOpen}
				<div class="layer-settings" id="layer-settings-{layer.id}">
					{@render settings(layer.id)}
				</div>
			{/if}
		</li>
	{/each}
</ul>

<style>
	.layer-list {
		display: flex;
		flex-direction: column;
		gap: 0.35rem;
		margin: 0;
		padding: 0;
		list-style: none;
	}
	.layer {
		display: flex;
		flex-direction: column;
		border: 1px solid var(--color-border);
		border-radius: 0.4rem;
		background: var(--color-surface);
	}
	.layer.open {
		border-color: var(--color-accent-border);
	}
	.layer-row {
		display: flex;
		align-items: center;
		gap: 0.45rem;
		padding: 0.35rem 0.45rem;
	}
	.layer-switch {
		flex: none;
		margin: 0;
		accent-color: var(--color-accent);
		cursor: pointer;
	}
	.layer-name {
		display: flex;
		flex: 1;
		align-items: center;
		gap: 0.4rem;
		min-width: 0;
		padding: 0;
		border: none;
		background: none;
		color: inherit;
		font: inherit;
		text-align: left;
		cursor: pointer;
	}
	.layer-text {
		display: flex;
		flex: 1;
		flex-direction: column;
		min-width: 0;
	}
	.layer-label {
		font-size: 0.76rem;
		font-weight: 700;
	}
	.layer.off .layer-label {
		color: var(--color-text-muted);
	}
	.layer-summary {
		overflow: hidden;
		font-size: 0.66rem;
		color: var(--color-text-muted);
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	.chevron {
		flex: none;
		font-size: 0.7rem;
		color: var(--color-text-muted);
	}
	.layer-settings {
		display: flex;
		flex-direction: column;
		gap: 0.7rem;
		padding: 0.5rem 0.55rem 0.6rem;
		border-top: 1px solid var(--color-border);
	}
</style>
