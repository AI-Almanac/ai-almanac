<script lang="ts">
	import { createForecastSchedule, failureMessage } from '#lib/api/index.js';
	import { useScheduling } from './scheduling-context';

	interface Props {
		/** The finished forecast whose setup the schedule repeats. */
		sourceForecastId: string;
		/** What to call the schedule; the server names it after the forecast otherwise. */
		name?: string;
	}

	let { sourceForecastId, name }: Props = $props();

	const scheduling = useScheduling();
	let enabling = $state(false);
	let outcome = $state<{ tone: 'info' | 'error'; text: string } | null>(null);

	async function enable() {
		if (enabling) return;
		enabling = true;
		outcome = null;
		try {
			const created = await createForecastSchedule({
				source_forecast_id: sourceForecastId,
				...(name ? { name } : {}),
				...(scheduling.workspaceId ? { workspace_id: scheduling.workspaceId } : {})
			});
			outcome = { tone: 'info', text: `Automatic updates enabled ("${created.name}").` };
			await scheduling.refresh();
		} catch (err) {
			outcome = { tone: 'error', text: failureMessage(err) };
		} finally {
			enabling = false;
		}
	}
</script>

<div class="enable">
	<button type="button" disabled={enabling} onclick={enable}>
		{enabling ? 'Enabling automatic updates…' : 'Enable automatic updates'}
	</button>
	{#if outcome}
		<span class={outcome.tone} role="status">{outcome.text}</span>
	{/if}
</div>

<style>
	.enable {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: var(--space-2);
		font-size: var(--text-size-caption);
	}
	button {
		padding: var(--space-1) var(--space-3);
		border: 1px solid var(--color-accent-border);
		border-radius: 0.35rem;
		background: var(--color-accent-light);
		color: var(--color-accent);
		font: inherit;
		font-weight: 650;
		cursor: pointer;
	}
	button:disabled {
		opacity: 0.55;
		cursor: not-allowed;
	}
	.info {
		color: var(--color-accent);
	}
	.error {
		color: var(--color-danger);
	}
</style>
