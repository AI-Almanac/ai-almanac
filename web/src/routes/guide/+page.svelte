<script lang="ts">
	import { guideGroups } from '#lib/guide/sections.js';
</script>

<svelte:head>
	<title>User guide | AI Almanac</title>
	<meta
		name="description"
		content="How to bring your own forecasts to the AI Almanac, and reference pages for weather model families, datasets, and architectures."
	/>
</svelte:head>

<main class="guide-home">
	<header>
		<p class="eyebrow">User guide</p>
		<h1>Using the AI Almanac</h1>
		<p class="lede">
			How to prepare and add your own forecasts, plus reference pages on the model families,
			datasets, and architectures used in AI weather forecasting.
		</p>
	</header>

	{#each guideGroups as group (group.title)}
		<section aria-label={group.title}>
			<h2>{group.title}</h2>
			<nav class="directory">
				{#each group.pages as guidePage (guidePage.href)}
					<a href={guidePage.href}>
						<span class="page-name">{guidePage.title}</span>
						<span class="page-description">{guidePage.description}</span>
						{#if guidePage.count !== undefined}
							<span class="page-count">{guidePage.count} entries</span>
						{/if}
					</a>
				{/each}
			</nav>
		</section>
	{/each}
</main>

<style>
	.guide-home {
		display: flex;
		flex-direction: column;
		gap: 1.8rem;
		max-width: 58rem;
		padding-bottom: clamp(1.5rem, 4vw, 2.75rem);
		color: var(--color-text);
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
		max-width: 36rem;
		margin: 0;
		color: var(--color-text-muted);
		font-size: 0.92rem;
		line-height: 1.5;
	}

	h2 {
		margin: 0 0 0.4rem;
		font-size: 0.78rem;
		font-weight: 700;
		letter-spacing: 0.08em;
		text-transform: uppercase;
		color: var(--color-text-dim);
	}

	.directory {
		display: flex;
		flex-direction: column;
		border-top: 0.0625rem solid var(--color-border);
	}

	.directory a {
		display: flex;
		flex-wrap: wrap;
		gap: 0.25rem 0.75rem;
		align-items: baseline;
		border-bottom: 0.0625rem solid var(--color-border);
		color: var(--color-text);
		padding: 0.55rem 0;
		text-decoration: none;
	}

	.directory a:hover .page-name {
		color: var(--color-accent);
	}

	.page-name {
		flex: 0 0 11.5rem;
		font-size: 0.98rem;
		font-weight: 650;
	}

	.page-description {
		flex: 1 1 18rem;
		color: var(--color-text-muted);
		font-size: 0.88rem;
		line-height: 1.4;
	}

	.page-count {
		color: var(--color-text-dim);
		font-family: var(--font-mono);
		font-size: 0.72rem;
		white-space: nowrap;
	}
</style>
