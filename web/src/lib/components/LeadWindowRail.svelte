<script lang="ts">
	/**
	 * Connected timeline rail for switching the active verification lead window.
	 *
	 * Synchronizes the portrait table's numeric columns, sparkline active markers,
	 * and the Reliability diagram. Renders nothing when only one window exists.
	 */
	import { windowLabel } from '#lib/metric-metadata.js';

	type Props = {
		windows: string[];
		activeWindow: string;
		onSelect: (window: string) => void;
	};

	let { windows, activeWindow, onSelect }: Props = $props();

	let buttonRefs = $state<(HTMLButtonElement | null)[]>([]);

	function handleKeydown(event: KeyboardEvent, index: number) {
		let nextIndex: number | null = null;
		if (event.key === 'ArrowRight') {
			nextIndex = (index + 1) % windows.length;
		} else if (event.key === 'ArrowLeft') {
			nextIndex = (index - 1 + windows.length) % windows.length;
		} else if (event.key === 'Home') {
			nextIndex = 0;
		} else if (event.key === 'End') {
			nextIndex = windows.length - 1;
		}
		if (nextIndex === null) return;
		event.preventDefault();
		onSelect(windows[nextIndex]);
		buttonRefs[nextIndex]?.focus();
	}
</script>

{#if windows.length > 1}
	<div class="rail-bar" role="group" aria-label="Lead window">
		<span class="rail-label">Lead window</span>
		<div class="rail-track">
			{#each windows as win, index (win)}
				{#if index > 0}
					<span class="rail-connector" aria-hidden="true"></span>
				{/if}
				<button
					bind:this={buttonRefs[index]}
					type="button"
					class="rail-node"
					class:active={win === activeWindow}
					aria-pressed={win === activeWindow}
					onclick={() => onSelect(win)}
					onkeydown={(event) => handleKeydown(event, index)}
				>
					<span class="node-dot" aria-hidden="true"></span>
					<span class="node-text">{windowLabel(win)}</span>
				</button>
			{/each}
		</div>
	</div>
{/if}

<style>
	.rail-bar {
		display: flex;
		align-items: center;
		flex-wrap: wrap;
		gap: 0.5rem 0.75rem;
		padding: 0.45rem 0.7rem;
		border: 1px solid var(--color-border-subtle);
		border-radius: 0.55rem;
		background: var(--color-surface);
	}

	.rail-label {
		font-size: 0.66rem;
		font-weight: 700;
		text-transform: uppercase;
		letter-spacing: 0.08em;
		color: var(--color-text-dim);
		flex: none;
	}

	.rail-track {
		display: inline-flex;
		align-items: center;
		flex-wrap: wrap;
		gap: 0;
	}

	.rail-connector {
		width: 1.1rem;
		height: 2px;
		background: var(--color-border);
		flex: none;
	}

	.rail-node {
		display: inline-flex;
		align-items: center;
		gap: 0.35rem;
		padding: 0.24rem 0.65rem;
		border: 1px solid var(--color-border);
		border-radius: 999rem;
		background: var(--color-surface-muted);
		color: var(--color-text-muted);
		font-size: 0.74rem;
		font-weight: 600;
		line-height: 1.25;
		cursor: pointer;
		transition:
			background-color 0.14s ease,
			border-color 0.14s ease,
			color 0.14s ease;
	}

	.rail-node:hover {
		border-color: var(--color-accent-border);
		color: var(--color-text);
	}

	.rail-node:focus-visible {
		outline: 2px solid var(--color-accent);
		outline-offset: 2px;
	}

	.rail-node.active {
		border-color: var(--color-accent);
		background: var(--color-accent-light);
		color: var(--color-accent);
		font-weight: 700;
	}

	.node-dot {
		width: 0.42rem;
		height: 0.42rem;
		border-radius: 50%;
		border: 1.5px solid var(--color-text-dim);
		background: var(--color-surface);
		flex: none;
		transition:
			background-color 0.14s ease,
			border-color 0.14s ease;
	}

	.rail-node.active .node-dot {
		border-color: var(--color-accent);
		background: var(--color-accent);
	}
</style>
