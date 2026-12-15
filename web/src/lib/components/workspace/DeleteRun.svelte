<script lang="ts">
	import { failureMessage } from '#lib/api/index.js';
	import { cancellableJobIds, deletableJobIds } from '#lib/workspace/run-lifecycle.js';
	import { RUN_KIND_LABEL, runKind, type Run } from '#lib/workspace/runs.js';

	interface Props {
		run: Run;
		onDelete?: (jobIds: string[]) => Promise<void>;
		onRemoveFromWorkspace?: (jobIds: string[]) => Promise<void>;
	}

	let { run, onDelete, onRemoveFromWorkspace }: Props = $props();

	let mode = $state<'idle' | 'confirm-remove' | 'removing' | 'confirm-delete' | 'deleting'>('idle');
	let actionError = $state<string | null>(null);

	const jobIds = $derived(deletableJobIds(run));
	const canDelete = $derived(Boolean(onDelete) && jobIds.length > 0);
	const canRemove = $derived(Boolean(onRemoveFromWorkspace) && cancellableJobIds(run).length === 0);
	const kind = $derived(
		run.jobs[0]?.schedule_id ? 'latest rollout' : RUN_KIND_LABEL[runKind(run)].toLowerCase()
	);

	async function removeRun() {
		if (!onRemoveFromWorkspace) return;
		mode = 'removing';
		actionError = null;
		try {
			await onRemoveFromWorkspace(run.jobs.map((j) => j.id));
		} catch (e) {
			actionError = `This ${kind} could not be removed from this workspace: ${failureMessage(e)}`;
		} finally {
			mode = 'idle';
		}
	}

	async function deleteRun() {
		if (!onDelete) return;
		mode = 'deleting';
		actionError = null;
		try {
			await onDelete(jobIds);
		} catch (e) {
			actionError = `This ${kind} could not be deleted: ${failureMessage(e)}`;
		} finally {
			mode = 'idle';
		}
	}
</script>

{#if canRemove || canDelete}
	<div class="delete-run">
		{#if mode === 'deleting'}
			<p class="note" role="status">Deleting…</p>
		{:else if mode === 'removing'}
			<p class="note" role="status">Removing…</p>
		{:else if mode === 'confirm-delete'}
			<p class="note">
				Delete this {kind} and its files? It goes from every workspace, not only this one.
			</p>
			<button type="button" class="danger" onclick={deleteRun}>Yes, delete</button>
			<button type="button" onclick={() => (mode = 'idle')}>Keep it</button>
		{:else if mode === 'confirm-remove'}
			<p class="note">
				Remove this {kind} from this workspace? The run itself stays in your account.
			</p>
			<button type="button" onclick={removeRun}>Yes, remove</button>
			<button type="button" onclick={() => (mode = 'idle')}>Keep it</button>
		{:else}
			{#if canRemove}
				<button type="button" onclick={() => (mode = 'confirm-remove')}>
					{run.jobs[0]?.schedule_id
						? 'Remove latest rollout from workspace'
						: 'Remove from workspace'}
				</button>
			{/if}
			{#if canDelete}
				<button type="button" onclick={() => (mode = 'confirm-delete')}>Delete {kind}</button>
			{/if}
		{/if}
		{#if actionError}<p class="error" role="alert">{actionError}</p>{/if}
	</div>
{/if}

<style>
	.delete-run {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		justify-content: flex-end;
		gap: var(--space-2);
		font-size: var(--text-size-label);
	}
	.note {
		margin: 0;
		color: var(--color-text-muted);
	}
	button {
		padding: var(--space-1) var(--space-3);
		border: 1px solid var(--color-border);
		border-radius: 0.3rem;
		background: var(--color-surface);
		color: var(--color-text);
		font: inherit;
		cursor: pointer;
	}
	button:hover {
		background: var(--color-surface-muted);
	}
	button.danger {
		border-color: var(--color-danger);
		color: var(--color-danger);
	}
	.error {
		flex: 1 1 100%;
		margin: 0;
		color: var(--color-danger);
		text-align: right;
	}
</style>
