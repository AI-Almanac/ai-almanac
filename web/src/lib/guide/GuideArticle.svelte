<script lang="ts">
	import type { Snippet } from 'svelte';

	type Props = {
		eyebrow: string;
		title: string;
		lede: string;
		children: Snippet;
	};

	let { eyebrow, title, lede, children }: Props = $props();
</script>

<svelte:head>
	<title>{title} | AI Almanac user guide</title>
	<meta name="description" content={lede} />
</svelte:head>

<main class="guide-article">
	<header>
		<p class="eyebrow">{eyebrow}</p>
		<h1>{title}</h1>
		<p class="lede">{lede}</p>
	</header>
	{@render children()}
</main>

<style>
	.guide-article {
		display: flex;
		flex-direction: column;
		gap: 1.6rem;
		max-width: 50rem;
		padding-bottom: clamp(1.5rem, 4vw, 3rem);
		color: var(--color-text);
		font-size: 0.93rem;
		line-height: 1.6;
	}

	header {
		display: flex;
		flex-direction: column;
		gap: 0.45rem;
	}

	.eyebrow {
		margin: 0;
		color: var(--color-accent);
		font-size: 0.72rem;
		font-weight: 750;
		letter-spacing: 0.1em;
		text-transform: uppercase;
	}

	h1 {
		margin: 0;
		font-family: var(--font-display);
		font-size: clamp(1.5rem, 3.5vw, 1.85rem);
		font-weight: 550;
		line-height: 1.2;
		letter-spacing: -0.025em;
	}

	.lede {
		margin: 0;
		color: var(--color-text-muted);
	}

	.guide-article :global(section) {
		display: flex;
		flex-direction: column;
		gap: 0.6rem;
	}

	.guide-article :global(h2) {
		margin: 0;
		font-size: 1.1rem;
		font-weight: 650;
	}

	.guide-article :global(h3) {
		margin: 0.4rem 0 0;
		font-size: 0.95rem;
		font-weight: 650;
	}

	.guide-article :global(p),
	.guide-article :global(ul),
	.guide-article :global(ol) {
		margin: 0;
	}

	.guide-article :global(ul) {
		list-style: disc;
		padding-left: 1.25rem;
	}

	.guide-article :global(ol) {
		list-style: decimal;
		padding-left: 1.25rem;
	}

	.guide-article :global(li + li) {
		margin-top: 0.3rem;
	}

	.guide-article :global(code) {
		font-family: var(--font-mono);
		font-size: 0.85em;
	}

	.guide-article :global(.table-scroll) {
		overflow-x: auto;
	}

	.guide-article :global(table) {
		width: 100%;
		border-collapse: collapse;
		font-size: 0.87rem;
	}

	.guide-article :global(th),
	.guide-article :global(td) {
		border-bottom: 0.0625rem solid var(--color-border);
		padding: 0.45rem 0.75rem 0.45rem 0;
		text-align: left;
		vertical-align: top;
	}

	.guide-article :global(th) {
		color: var(--color-text-dim);
		font-size: 0.75rem;
		font-weight: 700;
		letter-spacing: 0.05em;
		text-transform: uppercase;
	}

	.guide-article :global(.note) {
		border-left: 0.2rem solid var(--color-accent);
		background: var(--color-surface-muted);
		padding: 0.6rem 0.9rem;
	}
</style>
