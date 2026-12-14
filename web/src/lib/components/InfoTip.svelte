<script lang="ts">
	let { text }: { text: string } = $props();

	let triggerEl = $state<HTMLSpanElement | null>(null);
	let popupEl = $state<HTMLSpanElement | null>(null);
	let open = $state(false);
	let pos = $state<{ left: number; top: number; below: boolean } | null>(null);

	function show() {
		open = true;
		if (!triggerEl || typeof window === 'undefined') {
			pos = null;
			return;
		}
		const rect = triggerEl.getBoundingClientRect();
		const maxTipW = Math.min(240, window.innerWidth - 16);
		const centerX = rect.left + rect.width / 2;
		const left = Math.min(
			Math.max(8, centerX - maxTipW / 2),
			Math.max(8, window.innerWidth - maxTipW - 8)
		);
		const below = rect.top < 110;
		pos = { left, top: below ? rect.bottom + 6 : rect.top - 6, below };
	}

	function hide() {
		open = false;
		pos = null;
	}

	$effect(() => {
		if (!open || !popupEl) return;
		if (typeof popupEl.showPopover === 'function') {
			try {
				popupEl.showPopover();
			} catch {
				// Ignore if already open or unsupported in test environments.
			}
		}
		return () => {
			if (popupEl && typeof popupEl.hidePopover === 'function') {
				try {
					popupEl.hidePopover();
				} catch {
					// Ignore if already closed.
				}
			}
		};
	});
</script>

<!-- Not a <button>: inside a <label> it would become the labelled control and
     steal the label from the input. A focusable span keeps keyboard access. -->
<!-- svelte-ignore a11y_no_noninteractive_tabindex -->
<span
	bind:this={triggerEl}
	class="info-tip"
	role="note"
	tabindex="0"
	aria-label={text}
	data-tip={text}
	onmouseenter={show}
	onmouseleave={hide}
	onfocus={show}
	onblur={hide}
>
	i
</span>

{#if open}
	<span
		bind:this={popupEl}
		popover="manual"
		class="info-tip-popup"
		class:below={pos?.below === true}
		style={pos ? `left: ${pos.left}px; top: ${pos.top}px;` : undefined}
		role="tooltip"
	>
		{text}
	</span>
{/if}

<style>
	.info-tip {
		position: relative;
		display: inline-flex;
		align-items: center;
		justify-content: center;
		width: 1.1em;
		height: 1.1em;
		flex-shrink: 0;
		border: 1px solid var(--color-border);
		border-radius: 50%;
		font-family: Georgia, 'Times New Roman', serif;
		font-size: 0.75rem;
		font-style: italic;
		font-weight: 700;
		line-height: 1;
		color: var(--color-text-muted);
		cursor: help;
		vertical-align: middle;
		transition:
			color 0.12s,
			border-color 0.12s;
	}
	.info-tip:hover,
	.info-tip:focus-visible {
		color: var(--color-accent);
		border-color: var(--color-accent);
		outline: none;
	}
	.info-tip-popup {
		position: fixed;
		inset: auto;
		margin: 0;
		z-index: 1200;
		transform: translateY(-100%);
		width: max-content;
		max-width: min(15rem, calc(100vw - 1rem));
		padding: 0.45rem 0.65rem;
		background: var(--color-surface-raised);
		border: 1px solid var(--color-border);
		border-radius: 0.35rem;
		box-shadow: 0 0.35rem 1rem rgba(0, 0, 0, 0.18);
		font-family: var(--font-body, inherit);
		font-size: 0.74rem;
		font-style: normal;
		font-weight: 400;
		line-height: 1.45;
		color: var(--color-text);
		text-align: left;
		white-space: normal;
		pointer-events: none;
	}
	.info-tip-popup.below {
		transform: none;
	}
</style>
