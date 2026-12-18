<script lang="ts">
	import { onMount } from 'svelte';
	import {
		getForecastModels,
		type DataSource,
		type ForecastModel,
		type Region
	} from '#lib/api/index.js';
	import { account } from '#lib/account.svelte.js';
	import CodeBlock from '#lib/components/workspace/CodeBlock.svelte';
	import SourceForm from '#lib/components/data-sources/SourceForm.svelte';
	import { installCommands } from '#lib/guide/install-commands.js';
	import { overlay } from '#lib/workspace/overlay.js';

	type Step = 'choose' | 'register' | 'run-locally';

	interface Props {
		regions: Region[];
		kind: 'obs' | 'model';
		onClose: () => void;
		onAdded: (source: DataSource) => void;
	}

	let { kind, regions, onClose, onAdded }: Props = $props();

	// An install that can browse its own disk reads any folder, so there is nothing to choose.
	let step = $state<Step>(account.canBrowseFs ? 'register' : 'choose');
	let forecastModels = $state<ForecastModel[]>([]);
	let dialog = $state<HTMLElement | null>(null);

	onMount(() => {
		if (kind === 'model') {
			getForecastModels()
				.then((list) => (forecastModels = list))
				.catch(() => {});
		}
	});

	// The button that changed the step is gone, so focus stays in the dialog and Escape still reaches it.
	$effect(() => {
		void step;
		dialog?.focus();
	});

	function added(source: DataSource) {
		onAdded(source);
		onClose();
	}
</script>

<button class="backdrop" type="button" onclick={onClose} aria-label="Close"></button>
<div
	class="dialog"
	role="dialog"
	aria-modal="true"
	aria-labelledby="add-source-title"
	tabindex="-1"
	bind:this={dialog}
	use:overlay={{ onClose }}
>
	<header>
		<h2 id="add-source-title">{kind === 'model' ? 'Add your model' : 'Add observations'}</h2>
		<button class="close" type="button" onclick={onClose} aria-label="Close">×</button>
	</header>

	{#if step === 'choose'}
		<p class="lede">Where are your {kind === 'model' ? 'forecasts' : 'observations'}?</p>
		<div class="choices">
			<button type="button" class="choice" onclick={() => (step = 'register')}>
				<strong>In cloud storage the Almanac can read</strong>
				<span>
					A public gs:// or s3:// folder, or a gs:// folder shared with the Almanac. It reads your
					files where they are.
				</span>
			</button>
			<button type="button" class="choice" onclick={() => (step = 'run-locally')}>
				<strong>Somewhere else, or private</strong>
				<span>In a private bucket, on a university cluster, or on your own computer.</span>
			</button>
		</div>
	{:else if step === 'register'}
		{#if kind === 'model'}
			<p class="lede">
				Files need to follow the
				<a href="/guide/forecast-files" target="_blank" rel="noopener noreferrer">
					forecast file layout
				</a>. The Almanac checks them before adding the model.
			</p>
		{:else}
			<p class="lede">
				Choose a folder of observed rainfall files. The Almanac checks them before adding the
				record.
			</p>
		{/if}
		<SourceForm
			{kind}
			{regions}
			{forecastModels}
			onSaved={added}
			onCancel={account.canBrowseFs ? onClose : () => (step = 'choose')}
		/>
	{:else}
		<p class="lede">
			Run the Almanac on your own computer. Your files stay on your computer, and it reads them from
			any folder it can reach, including cluster and network drives and cloud buckets your own login
			can read.
		</p>
		<CodeBlock code={installCommands} />
		<p>
			Then add your data from the Data page there. The
			<a href="/guide/add-data" target="_blank" rel="noopener noreferrer">user guide</a> walks through
			it.
		</p>
		<div class="actions">
			<button type="button" class="secondary" onclick={() => (step = 'choose')}>Back</button>
		</div>
	{/if}
</div>

<style>
	.backdrop {
		position: fixed;
		inset: 0;
		z-index: 90;
		border: none;
		background: rgba(0, 0, 0, 0.45);
	}

	.dialog {
		position: fixed;
		top: 50%;
		left: 50%;
		z-index: 91;
		display: flex;
		flex-direction: column;
		gap: 1rem;
		width: min(100% - 2rem, 52rem);
		max-height: calc(100% - 4rem);
		overflow-y: auto;
		transform: translate(-50%, -50%);
		border: 1px solid var(--color-border);
		border-radius: 0.8rem;
		background: var(--color-surface);
		padding: 1.25rem 1.5rem;
		color: var(--color-text);
	}

	header {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: 1rem;
	}

	h2 {
		margin: 0;
		font-size: 1.15rem;
	}

	.close {
		border: none;
		background: transparent;
		color: var(--color-text-muted);
		font-size: 1.4rem;
		cursor: pointer;
	}

	p {
		margin: 0;
		line-height: 1.5;
	}

	.lede {
		color: var(--color-text-muted);
	}

	.choices {
		display: flex;
		flex-wrap: wrap;
		gap: 0.8rem;
	}

	.choice {
		display: flex;
		flex: 1 1 16rem;
		flex-direction: column;
		gap: 0.35rem;
		border: 1px solid var(--color-border);
		border-radius: 0.6rem;
		background: var(--color-surface-raised);
		padding: 1rem;
		color: var(--color-text);
		font: inherit;
		text-align: left;
		cursor: pointer;
	}

	.choice:hover {
		border-color: var(--color-accent);
	}

	.choice span {
		color: var(--color-text-muted);
		font-size: 0.88rem;
	}

	.actions {
		display: flex;
		justify-content: flex-end;
	}

	.secondary {
		border: 1px solid var(--color-border);
		border-radius: 0.45rem;
		background: transparent;
		padding: 0.55rem 1.1rem;
		color: var(--color-text);
		font: inherit;
		font-weight: 600;
		cursor: pointer;
	}
</style>
