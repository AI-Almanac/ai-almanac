<script lang="ts">
	import type { Snippet } from 'svelte';
	import { overlay, placePopover } from '#lib/workspace/overlay.js';

	interface Props {
		/** What the setting is, e.g. "Season"; it names the popover. */
		label: string;
		/** The trigger's tooltip: what pressing it changes. */
		title: string;
		/** Room for a map rather than a short form. */
		wide?: boolean;
		/** Each time the popover opens, so the editor can start afresh. */
		onOpen?: () => void;
		/** The setting as it stands, on the trigger. */
		value: Snippet;
		/** The editor, handed a way to close the popover. */
		children: Snippet<[close: () => void]>;
	}

	let { label, title, wide = false, onOpen, value, children }: Props = $props();

	let open = $state(false);
	let opener = $state<HTMLButtonElement | null>(null);

	function close() {
		open = false;
	}

	function toggle() {
		open = !open;
		if (open) onOpen?.();
	}
</script>

<!-- A workspace setting in the header: the value as it stands, which opens its editor. -->
<span class="setting">
	<button
		bind:this={opener}
		type="button"
		class="trigger"
		aria-haspopup="dialog"
		aria-expanded={open}
		{title}
		onclick={toggle}
	>
		<span class="name">{label}</span>
		<span class="value">{@render value()}</span>
		<svg class="edit" aria-hidden="true" viewBox="0 0 16 16">
			<path d="m2 14 3.5-.75L14 4.75 11.25 2l-8.5 8.5L2 14ZM9.5 3.75l2.75 2.75" />
		</svg>
	</button>
	{#if open}
		<div
			class="popover"
			class:wide
			role="dialog"
			aria-label={label}
			use:placePopover={opener}
			use:overlay={{ onClose: close, opener, closeOnOutsideClick: true }}
		>
			{@render children(close)}
		</div>
	{/if}
</span>

<style>
	.setting {
		display: inline-flex;
		min-width: 0;
	}
	.trigger {
		display: inline-flex;
		align-items: center;
		min-width: 0;
		gap: var(--space-1);
		padding: 0;
		border: 0;
		background: none;
		color: inherit;
		font: inherit;
		cursor: pointer;
	}
	.value {
		min-width: 0;
		text-align: left;
	}
	.name {
		flex: none;
		color: var(--color-text-muted);
		font-size: var(--text-size-caption);
		font-weight: 600;
		letter-spacing: 0.04em;
		text-transform: uppercase;
	}
	.trigger:hover,
	.trigger:focus-visible {
		text-decoration: underline;
	}
	.edit {
		flex: none;
		width: 1em;
		height: 1em;
		fill: none;
		stroke: var(--color-accent);
		stroke-width: 1.5;
		stroke-linejoin: round;
	}
	.popover {
		position: fixed;
		top: 0;
		left: 0;
		z-index: 30;
		display: flex;
		flex-direction: column;
		gap: var(--space-3);
		width: min(22rem, calc(100vw - 2rem));
		overflow-y: auto;
		overscroll-behavior: contain;
		padding: var(--space-4);
		border: 1px solid var(--color-border);
		border-radius: 0.5rem;
		background: var(--color-surface-raised);
		box-shadow: var(--shadow-soft);
		white-space: normal;
	}
	.popover > :global(*) {
		flex-shrink: 0;
	}
	.popover.wide {
		width: min(40rem, calc(100vw - 2rem));
	}
</style>
