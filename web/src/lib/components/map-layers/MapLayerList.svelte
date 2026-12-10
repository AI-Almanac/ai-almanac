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
	const uid = $props.id();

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
					aria-controls="layer-settings-{uid}-{layer.id}"
					onclick={() => onOpen(isOpen ? null : layer.id)}
				>
					<span class="layer-text">
						<span class="layer-label">{layer.label}</span>
						{#if layer.summary}<span class="layer-summary">{layer.summary}</span>{/if}
					</span>
					<span class="chevron" aria-hidden="true">›</span>
				</button>
			</div>
			{#if isOpen}
				<div class="layer-settings" id="layer-settings-{uid}-{layer.id}">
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
		gap: 0.125rem;
		margin: 0;
		padding: 0;
		list-style: none;
	}
	.layer {
		display: flex;
		flex-direction: column;
		border: 1px solid transparent;
		border-radius: 0.5rem;
		transition:
			background 0.12s,
			border-color 0.12s;
	}
	.layer:hover:not(.open) {
		background: var(--color-surface-muted);
	}
	.layer.open {
		border-color: var(--color-border-subtle);
		background: var(--color-surface-raised);
		box-shadow: 0 1px 3px rgba(31, 26, 18, 0.06);
	}
	.layer-row {
		display: flex;
		align-items: center;
		gap: var(--space-2);
		padding: 0.4rem var(--space-2);
	}
	/* A checkbox drawn as a switch, matching its role. */
	.layer-switch {
		position: relative;
		flex: none;
		width: 1.75rem;
		height: 1rem;
		margin: 0;
		border-radius: 999px;
		background: var(--color-border);
		appearance: none;
		cursor: pointer;
		transition: background 0.15s;
	}
	.layer-switch::after {
		content: '';
		position: absolute;
		top: 0.125rem;
		left: 0.125rem;
		width: 0.75rem;
		height: 0.75rem;
		border-radius: 50%;
		background: var(--color-surface-raised);
		box-shadow: 0 1px 2px rgba(31, 26, 18, 0.3);
		transition: transform 0.15s;
	}
	.layer-switch:checked {
		background: var(--color-accent);
	}
	.layer-switch:checked::after {
		transform: translateX(0.75rem);
	}
	/* Forced colors flatten backgrounds, so the track and knob need a border and system colors. */
	@media (forced-colors: active) {
		.layer-switch {
			border: 1px solid CanvasText;
		}
		.layer-switch::after {
			background: CanvasText;
		}
		.layer-switch:checked {
			background: Highlight;
		}
		.layer-switch:checked::after {
			background: HighlightText;
		}
	}
	.layer-switch:focus-visible,
	.layer-name:focus-visible {
		outline: 2px solid var(--color-accent);
		outline-offset: 2px;
	}
	.layer-name {
		display: flex;
		flex: 1;
		align-items: center;
		gap: var(--space-2);
		min-width: 0;
		padding: 0;
		border: none;
		border-radius: 0.25rem;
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
		font-size: var(--text-size-label);
		font-weight: 600;
		line-height: 1.25;
		color: var(--color-text);
	}
	.layer.off .layer-label {
		color: var(--color-text-muted);
	}
	.layer-summary {
		overflow: hidden;
		font-size: var(--text-size-caption);
		color: var(--color-text-muted);
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	.chevron {
		flex: none;
		font-size: 1rem;
		line-height: 1;
		color: var(--color-text-dim);
		transition: transform 0.15s;
	}
	.layer.open .chevron {
		transform: rotate(90deg);
	}
	.layer-settings {
		display: flex;
		flex-direction: column;
		gap: var(--space-3);
		padding: var(--space-1) var(--space-2) var(--space-3);
	}
</style>
