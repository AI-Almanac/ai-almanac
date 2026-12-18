<script lang="ts">
	import { onMount, tick, untrack } from 'svelte';
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import {
		getCapabilities,
		getJob,
		listAddableJobs,
		refreshForecast,
		startBlankWorkspace,
		type ChatMessage,
		type RunOrigin,
		type WorkspaceArtifact
	} from '#lib/api/index.js';
	import { account } from '#lib/account.svelte.js';
	import ChatPanel from '#lib/components/ChatPanel.svelte';
	import AnalysisFiles from '#lib/components/workspace/AnalysisFiles.svelte';
	import AssistantStrip from '#lib/components/workspace/AssistantStrip.svelte';
	import NewRunMenu from '#lib/components/workspace/NewRunMenu.svelte';
	import PaneResizer from '#lib/components/workspace/PaneResizer.svelte';
	import ProductsList from '#lib/components/workspace/ProductsList.svelte';
	import ProductsQuickSwitcher from '#lib/components/workspace/ProductsQuickSwitcher.svelte';
	import ProductsStrip from '#lib/components/workspace/ProductsStrip.svelte';
	import WorkspacePanel from '#lib/components/workspace/WorkspacePanel.svelte';
	import WorkspaceCanvas from '#lib/components/workspace/WorkspaceCanvas.svelte';
	import WorkspaceSetup from '#lib/components/workspace/WorkspaceSetup.svelte';
	import WorkspaceStart from '#lib/components/workspace/WorkspaceStart.svelte';
	import WorkspaceSwitcher from '#lib/components/workspace/WorkspaceSwitcher.svelte';
	import WorkspaceSummaryStrip from '#lib/components/workspace/WorkspaceSummaryStrip.svelte';
	import ZoneToggle from '#lib/components/workspace/ZoneToggle.svelte';
	import {
		dispatchAction,
		type ActionHandlers,
		type ActionSource,
		type InterfaceAction,
		type WorkspaceTarget
	} from '#lib/interface-actions/actions.js';
	import { analysisHeading, type Analysis } from '#lib/workspace/analyses.js';
	import {
		canvasQuery,
		OVERVIEW,
		parseCanvasView,
		type CanvasView
	} from '#lib/workspace/canvas-view.js';
	import { newRunEntries } from '#lib/workspace/new-run-menu.js';
	import { opened, type OpenPanel, type PanelRequest } from '#lib/workspace/panels.js';
	import {
		allProducts,
		analysisOnStage,
		analysisProducts,
		productGroups,
		productView,
		shownProductKey,
		stageView,
		type Product,
		type ProductKind
	} from '#lib/workspace/products.js';
	import { rememberOpenedWorkspace } from '#lib/workspace/last-opened.js';
	import { jobStatusMap, type Run } from '#lib/workspace/runs.js';
	import { seasonLabel } from '#lib/workspace/season-form.js';
	import { retryPanelForJobs } from '#lib/workspace/setup-start.js';
	import { checkArrivals, fileView, jobsView, targetView } from '#lib/workspace/stage-follow.js';
	import { starterQuestions } from '#lib/workspace/starter-prompts.js';
	import { canUpdateForecast, updateForecastPrompt } from '#lib/workspace/summary.js';
	import { WorkspaceLayout } from '#lib/workspace/workspace-layout.svelte.js';
	import { WorkspaceSession } from '#lib/workspace/workspace-session.svelte.js';
	import { provideScheduling } from '#lib/components/forecast-setup/scheduling-context.js';
	import { assistantLimits, PRODUCTS_LIMITS } from '#lib/workspace/zones.js';

	const id = $derived(page.params.id ?? '');
	const session = $derived(new WorkspaceSession(id));
	const workspace = $derived(session.workspace);
	const summary = $derived(session.summary);
	const layout = new WorkspaceLayout();

	// A request the page puts to the assistant on the user's behalf; the nonce sends it once.
	let prompt = $state<string | null>(null);
	let promptNonce = $state(0);
	let transcript = $state<ChatMessage[]>([]);
	let chatAvailable = $state(false);
	let assistantWorking = $state(false);
	let assistantVisited = $state(false);
	$effect(() => {
		if (layout.assistantOpen && chatAvailable) assistantVisited = true;
	});
	let shellEl = $state<HTMLElement | null>(null);
	let pageEl = $state<HTMLElement | null>(null);
	// What was opened by hand, mirrored in the URL; the overview means nothing was.
	let view = $state<CanvasView>(untrack(() => parseCanvasView(page.url.searchParams)));
	// The newest product to arrive while nothing was opened by hand.
	let followed = $state<CanvasView | null>(null);
	let focusTurnId = $state<string | null>(null);
	let conversation = $state<{ focusComposer: () => void } | null>(null);
	let assistantOpener = $state<{ focus: () => void } | null>(null);
	let productsList = $state<{ focus: () => void } | null>(null);
	let productsStrip = $state<{ focus: () => void } | null>(null);
	// The setup form or run picker open over the stage; the stage stays as it was beneath.
	let stagePanel = $state<OpenPanel | null>(null);

	const newEntries = $derived(newRunEntries(account.canUseForecasting));
	const results = $derived(session.results);
	const headingOf = (analysis: Analysis) =>
		analysisHeading(analysis, transcript, workspace?.analyses ?? []);
	const groups = $derived(productGroups(results, headingOf, session.schedules));
	const hiddenProducts = $derived(analysisProducts(session.hiddenAnalyses, headingOf));
	const products = $derived(allProducts(groups));
	const starterPrompts = $derived(
		starterQuestions({
			hasProducts: products.length > 0,
			seasonName: summary && !summary.season.is_default ? summary.season.name : null
		})
	);
	const shown = $derived(stageView(view, followed, results, products));
	const shownKey = $derived(shownProductKey(shown, results));
	// A file from a hidden analysis can still be opened, e.g. from an old link in the chat.
	const allAnalyses = $derived([...results.analyses, ...session.hiddenAnalyses]);
	const stageAnalysis = $derived(analysisOnStage(shown, { ...results, analyses: allAnalyses }));
	const jobStatuses = $derived(jobStatusMap(workspace?.jobs ?? []));
	const fileTitles = $derived(
		Object.fromEntries((workspace?.artifacts ?? []).map((file) => [file.id, file.title]))
	);

	$effect(() => {
		if (account.loaded && !account.canUseWorkspaces) goto('/');
	});

	$effect(() => {
		if (pageEl) return layout.track(pageEl);
	});

	// Moving from one workspace to another keeps this page mounted, so what it showed
	// for the last one is dropped before the next opens.
	let openedId: string | null = null;
	$effect(() => {
		const current = session;
		untrack(() => {
			if (openedId !== null && openedId !== id) forgetLastWorkspace();
			openedId = id;
		});
		const updates = new AbortController();
		untrack(() => void current.open(updates.signal));
		return () => updates.abort();
	});

	// Remembered under the user it belongs to, so it waits for the account to load.
	$effect(() => {
		if (account.loaded) rememberOpenedWorkspace(localStorage, account.account?.id ?? null, id);
	});

	async function openBlankWorkspace() {
		const blank = await startBlankWorkspace();
		await goto(`/workspace/${blank.id}`);
	}

	async function seasonInForce() {
		return { season: await session.seasonInForce(), year: session.yearInForce() };
	}

	function forgetLastWorkspace() {
		view = parseCanvasView(page.url.searchParams);
		followed = null;
		transcript = [];
		assistantVisited = layout.assistantOpen && chatAvailable;
		assistantWorking = false;
		prompt = null;
		stagePanel = null;
		focusTurnId = null;
		knownProducts = null;
	}

	onMount(() => {
		layout.restore(localStorage, window.innerWidth);
		getCapabilities()
			.then((caps) => (chatAvailable = caps.chat))
			.catch(() => (chatAvailable = false));
	});

	provideScheduling({
		get localForecastUnsupported() {
			return session.localForecastUnsupported;
		},
		get enabled() {
			return session.schedulingEnabled;
		},
		get schedules() {
			return session.schedules;
		},
		get workspaceId() {
			return session.id;
		},
		refresh: () => session.refreshSchedules(),
		onCreated: (schedule) => {
			if (schedule.workspace_id !== session.id) return;
			if (!session.schedules.some((item) => item.id === schedule.id)) {
				session.schedules = [schedule, ...session.schedules];
			}
			navigate({ kind: 'schedule', scheduleId: schedule.id });
		}
	});

	// The stage follows new work until something is opened by hand.
	let knownProducts: Set<string> | null = null;
	$effect(() => {
		if (!workspace) return;
		const check = checkArrivals(knownProducts, products, hiddenProducts);
		knownProducts = check.known;
		if (check.arrived && untrack(() => view.kind === 'overview')) followed = check.arrived;
	});

	function openPanel(request: PanelRequest) {
		stagePanel = opened(request, stagePanel);
	}

	/** Opened or collapsed by hand: the keyboard lands on the control that undoes it. */
	async function toggleProducts(open: boolean, at: ProductKind | null = null) {
		layout.setProductsOpen(open, at);
		await tick();
		(open ? productsList : productsStrip)?.focus();
	}

	/** Opened or closed by hand: typing starts in the composer, and closing returns to what opened it. */
	async function toggleAssistant(open: boolean) {
		layout.setAssistantOpen(open);
		await tick();
		if (open) conversation?.focusComposer();
		else assistantOpener?.focus();
	}

	function transcriptChanged(messages: ChatMessage[]) {
		layout.transcriptGrew(transcript.length, messages.length);
		transcript = messages;
	}

	// Clear first so clicking the same turn again still scrolls to it.
	async function focusTurn(turnId: string) {
		const current = session;
		layout.setAssistantOpen(true);
		focusTurnId = null;
		await tick();
		if (session === current) focusTurnId = turnId;
	}

	function ask(question: string) {
		prompt = question;
		promptNonce += 1;
		layout.setAssistantOpen(true);
	}

	/** The latest forecast, offered for a direct UI refresh whenever forecasting is enabled. */
	const forecastUpdate = $derived.by(() => {
		const forecast = summary?.latest_forecast ?? null;
		if (!account.canUseForecasting || !forecast || !canUpdateForecast(forecast)) return undefined;
		return {
			jobId: forecast.job_id,
			request: async () => {
				const outcome = await refreshForecast(forecast.job_id);
				if (!outcome.up_to_date) await attachRun([outcome.forecast.id], 'started');
				return outcome;
			},
			onAskChanged: chatAvailable ? () => ask(updateForecastPrompt(forecast)) : undefined
		};
	});

	/** Opening something by hand: it is recorded in the URL and the stage stops following. */
	function navigate(next: CanvasView) {
		stagePanel = null;
		view = next;
		followed = null;
		// With the path: an empty query on its own would leave the URL as it was.
		goto(`${page.url.pathname}${canvasQuery(next, page.url.searchParams)}`, {
			replace: true,
			reset: false
		});
	}

	function openProduct(product: Product) {
		const next = productView(product);
		if (next) navigate(next);
	}

	/** Hides an analysis from the list; a stage showing it goes back to its default. */
	async function hideAnalysis(turnId: string) {
		const wasOnStage = stageAnalysis?.turnId === turnId;
		await session.setAnalysisHidden(turnId, true);
		if (!wasOnStage) return;
		if (view.kind === 'overview') followed = null;
		else navigate(OVERVIEW);
	}

	/** Deletes a run; a stage showing it goes back to its default. */
	async function deleteRun(jobIds: string[]) {
		await session.deleteJobs(jobIds);
		if (view.kind === 'overview') followed = null;
		else navigate(OVERVIEW);
	}

	/** Removes a run from this workspace only; the underlying jobs stay in the user's account. */
	async function removeRun(jobIds: string[]) {
		await session.removeJobs(jobIds);
		if (view.kind === 'overview') followed = null;
		else navigate(OVERVIEW);
	}

	/** Reopens setup pre-filled with a failed run's settings so the user can adjust and retry it. */
	async function retryRun(run: Run) {
		const loaded = await Promise.allSettled(run.jobs.map((job) => getJob(job.id)));
		const fullJobs = loaded.flatMap((item) => (item.status === 'fulfilled' ? [item.value] : []));
		if (fullJobs.length === 0) {
			const failed = loaded.find((item) => item.status === 'rejected');
			throw failed ? failed.reason : new Error('Could not load this run’s settings.');
		}
		const request = retryPanelForJobs(fullJobs);
		if (request) openPanel(request);
	}

	/** Deletes this workspace container and returns to the Workspaces switcher route. */
	async function deleteCurrentWorkspace() {
		await session.remove();
		await goto('/workspaces', { replace: true });
	}

	function showJob(jobId: string) {
		const next = jobsView(session.results.runs, [jobId]);
		if (next) navigate(next);
	}

	/** Put runs into the workspace and show the first of them on the stage. */
	async function attachRun(jobIds: string[], origin: RunOrigin) {
		const target = session;
		await target.attach(jobIds, origin);
		if (session !== target) return;
		stagePanel = null;
		if (jobIds.length > 0) showJob(jobIds[0]);
	}

	const addExistingRun = (run: Run) =>
		attachRun(
			run.jobs.map((job) => job.id),
			'added'
		);

	/** The chat may mention something made moments ago, so a miss earns one reload. */
	async function openItem(target: WorkspaceTarget) {
		const found = workspace ? targetView(target, results.runs, workspace.artifacts) : null;
		if (found) return navigate(found);
		const current = session;
		const reloaded = await current.refresh();
		if (session !== current) return;
		const retried = reloaded ? targetView(target, current.results.runs, reloaded.artifacts) : null;
		if (retried) navigate(retried);
	}

	// What this page does when the assistant, or a button in the conversation, asks.
	const actionHandlers: ActionHandlers = {
		open_panel: (action) => openPanel(action),
		show: (action) => void openItem(action.target)
	};

	/** A form the user has open is theirs: the assistant's action waits as its button in the conversation. */
	function takeAction(action: InterfaceAction, source: ActionSource) {
		if (source === 'assistant' && stagePanel) return;
		dispatchAction(action, actionHandlers);
	}
</script>

<svelte:head>
	<title>{workspace?.name ?? 'Workspace'} · AI Almanac</title>
</svelte:head>

{#snippet newRun(compact: boolean)}
	<NewRunMenu entries={newEntries} onChoose={(panel) => openPanel({ panel })} {compact} />
{/snippet}

<div
	class="workspace-page workspace-dense"
	class:under-assistant-bar={chatAvailable}
	bind:this={pageEl}
	style:--page-top="{layout.pageTop}px"
>
	<div class="workspace-main">
		{#if session.error && !workspace}
			<p class="error">{session.error}</p>
		{:else if !workspace}
			<p class="muted">Loading…</p>
		{:else}
			<header class="ws-header">
				<div class="ws-title">
					<WorkspaceSwitcher
						{workspace}
						onDescribe={(change) => session.describe(change)}
						onStartBlank={openBlankWorkspace}
						onDelete={deleteCurrentWorkspace}
					/>
					{#if workspace.settings.season && !summary}
						<span class="muted ws-season">{seasonLabel(workspace.settings.season)}</span>
					{/if}
					{#if workspace.description}
						<p class="muted ws-description" title={workspace.description}>
							{workspace.description}
						</p>
					{/if}
				</div>
				{#if summary}
					<WorkspaceSummaryStrip
						{summary}
						seasonEditor={{
							load: seasonInForce,
							save: (change) => session.saveSettings(change)
						}}
						areaEditor={{
							area: workspace.settings.study_area ?? null,
							save: (study_area) => session.saveSettings({ study_area })
						}}
					/>
				{/if}
			</header>

			<!-- Products, the stage, then the assistant. Together they fill the screen
			     below the header and each scrolls inside itself. -->
			<div
				class="workspace-shell"
				bind:this={shellEl}
				style:--products-width={layout.widths.products}
				style:--assistant-width={layout.widths.assistant}
			>
				{#if products.length > 0 || hiddenProducts.length > 0}
					<aside class="zone products-zone" class:collapsed={!layout.zones.productsOpen}>
						{#if layout.zones.productsOpen}
							<ProductsList
								bind:this={productsList}
								{groups}
								{shownKey}
								selectedScheduleId={shown.kind === 'schedule' ? shown.scheduleId : null}
								openAt={layout.productsOpenAt}
								onOpen={openProduct}
								onOpenSchedule={(schedule) =>
									navigate({ kind: 'schedule', scheduleId: schedule.id })}
								onCollapse={() => toggleProducts(false)}
								onOpenTurn={chatAvailable ? focusTurn : undefined}
								onRenameAnalysis={(turnId, title) => session.renameAnalysis(turnId, title)}
								hiddenAnalyses={hiddenProducts}
								onHideAnalysis={hideAnalysis}
								onUnhideAnalysis={(turnId) => session.setAnalysisHidden(turnId, false)}
								onRefresh={() => {
									session.refresh();
									session.refreshSummary();
									void session.refreshSchedules();
								}}
								{newRun}
							/>
						{:else}
							<ProductsStrip
								bind:this={productsStrip}
								{groups}
								onExpand={(kind) => toggleProducts(true, kind)}
								{newRun}
							/>
						{/if}
					</aside>
					{#if layout.zones.productsOpen}
						<PaneResizer
							bind:size={layout.productsWidth}
							pane="before"
							available={() => shellEl?.clientWidth ?? 0}
							limits={PRODUCTS_LIMITS}
							label="Resize the products list"
							storageKey="workspace.productsWidth"
						/>
					{/if}
				{/if}

				<section class="zone stage">
					<!-- Out of reach of the keyboard while a panel is open over it. -->
					<div class="stage-content" inert={stagePanel !== null}>
						{#if products.length > 0}
							<ProductsQuickSwitcher {groups} {shownKey} onOpen={openProduct} {newRun} />
						{/if}
						{#if products.length === 0 && shown.kind === 'overview'}
							<WorkspaceStart
								entries={newEntries}
								onNew={(panel) => openPanel({ panel })}
								assistantAvailable={chatAvailable}
								onOpenAssistant={() => toggleAssistant(true)}
							>
								{#snippet setup()}
									<WorkspaceSetup
										untitled={workspace.untitled}
										onName={(name) => session.describe({ name })}
										area={workspace.settings.study_area ?? null}
										saveArea={(study_area) => session.saveSettings({ study_area })}
										{summary}
										loadSeason={seasonInForce}
										saveSeason={(change) => session.saveSettings(change)}
									/>
								{/snippet}
							</WorkspaceStart>
						{:else}
							{#if shown.kind === 'file' && stageAnalysis && stageAnalysis.files.length > 1}
								<AnalysisFiles
									analysis={stageAnalysis}
									shownId={shown.artifactId}
									onOpen={(file: WorkspaceArtifact) => navigate(fileView(file))}
								/>
							{/if}
							<WorkspaceCanvas
								{workspace}
								{results}
								hiddenAnalyses={session.hiddenAnalyses}
								view={shown}
								onNavigate={navigate}
								onOpenTurn={chatAvailable ? focusTurn : undefined}
								onRenameFile={(file, title) => session.renameFile(file, title)}
								onDeleteRun={deleteRun}
								onRemoveRun={removeRun}
								onRetryRun={retryRun}
								{forecastUpdate}
							/>
						{/if}
					</div>
					{#if stagePanel}
						<WorkspacePanel
							open={stagePanel}
							jobs={workspace.jobs}
							area={workspace.settings.study_area ?? null}
							season={workspace.settings.season ?? null}
							blendSearchStart={workspace.settings.blend_search_start ?? null}
							referenceOnset={workspace.settings.reference_onset ?? null}
							seasonYear={workspace.settings.season_year ?? null}
							workspacePlace={summary?.setup.region ?? null}
							onStarted={(jobIds) => attachRun(jobIds, 'started')}
							loadAddableJobs={() => listAddableJobs(id)}
							onAddExisting={addExistingRun}
							onClose={() => (stagePanel = null)}
						/>
					{/if}
				</section>

				{#if chatAvailable}
					{#if layout.assistantOpen && layout.form === 'column'}
						<PaneResizer
							bind:size={layout.assistantWidth}
							available={() => shellEl?.clientWidth ?? 0}
							limits={assistantLimits(layout.comparing)}
							label="Resize the assistant"
							storageKey="workspace.sideWidth"
						/>
					{/if}
					<!-- A column beside the stage; on a narrow screen, a bar along the bottom
					     that opens into a sheet. -->
					<aside
						class="zone assistant-zone"
						class:collapsed={!layout.assistantOpen}
						aria-label="Assistant"
					>
						{#if !layout.assistantOpen}
							<AssistantStrip
								bind:this={assistantOpener}
								working={assistantWorking}
								unread={layout.unreadReply}
								onExpand={() => toggleAssistant(true)}
							/>
						{/if}
						<!-- Kept mounted while collapsed so a running turn, the scroll position
						     and a draft all survive. -->
						<div class="assistant-body" hidden={!layout.assistantOpen}>
							<header class="assistant-head">
								<h2>Assistant</h2>
								<ZoneToggle
									label="Collapse the assistant"
									toward={layout.form === 'sheet' ? 'down' : 'right'}
									onclick={() => toggleAssistant(false)}
								/>
							</header>
							{#if layout.assistantOpen || assistantVisited}
								<ChatPanel
									bind:this={conversation}
									visible={layout.assistantOpen}
									onSettingsChange={() => session.refreshSettings()}
									jobs={[]}
									scopeKind="workspace"
									scopeKey={id}
									title={workspace.name}
									emptyMessage="Ask about what is here, run a benchmark or blend, or plot a metric. Everything produced shows up under Products with a record of how it was made."
									placeholder="Ask the assistant… (Enter to send, Shift+Enter for newline)"
									suggestions={starterPrompts}
									{jobStatuses}
									followUps={session.followUps}
									externalPrompt={prompt}
									externalPromptNonce={promptNonce}
									onCancelFollowUp={(followUpId) => session.cancelFollowUp(followUpId)}
									{focusTurnId}
									onOpenItem={openItem}
									onInterfaceAction={takeAction}
									{fileTitles}
									onComparingChange={(value) => (layout.comparing = value)}
									onTranscriptChange={transcriptChanged}
									onWorkingChange={(working) => (assistantWorking = working)}
								/>
							{/if}
						</div>
					</aside>
				{/if}
			</div>
		{/if}
	</div>
</div>

<style>
	/* The page is exactly the screen below the navigation, so nothing but the
	   zones scrolls and the layout never slides under the navigation. */
	.workspace-page {
		align-items: stretch;
		height: calc(100dvh - var(--page-top));
		min-height: 26rem;
		padding: var(--space-3) 0 var(--space-4);
	}
	.workspace-main {
		display: flex;
		flex-direction: column;
		min-height: 0;
	}

	/* The title and the workspace's headline facts share one row, wrapping only
	   when the window is too narrow for both. */
	.ws-header {
		display: flex;
		flex: none;
		flex-wrap: wrap;
		align-items: center;
		gap: var(--space-1) var(--space-4);
		margin-bottom: var(--space-3);
		min-width: 0;
	}
	.ws-title {
		display: flex;
		flex: 0 1 auto;
		align-items: baseline;
		gap: var(--space-3);
		min-width: 0;
	}
	.ws-header > :global(.summary) {
		flex: 0 1 auto;
		min-width: 0;
	}
	.ws-season {
		flex-shrink: 0;
		white-space: nowrap;
	}
	.ws-description {
		flex: 0 1 18rem;
		min-width: 0;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}

	.workspace-shell {
		display: flex;
		flex: 1;
		gap: var(--space-4);
		min-height: 0;
	}
	.zone {
		display: flex;
		flex-direction: column;
		min-width: 0;
		min-height: 0;
		border: 1px solid var(--color-border);
		border-radius: 0.6rem;
		background: var(--color-surface);
	}
	.products-zone {
		flex: none;
		width: var(--products-width);
		max-width: 35%;
	}
	.stage {
		position: relative;
		flex: 1 1 0;
		gap: var(--space-3);
		padding: var(--space-3) var(--space-4);
	}
	.stage-content {
		/* What is inside stacks among itself, so nothing of it shows through a panel opened over it. */
		isolation: isolate;
		display: flex;
		flex: 1;
		flex-direction: column;
		gap: var(--space-3);
		min-width: 0;
		min-height: 0;
	}
	/* A fullscreen map needs to cover the sticky navigation as well as the stage. */
	.stage-content:has(:global(.map-root.fullscreen)) {
		isolation: auto;
	}
	.assistant-zone {
		flex: none;
		width: var(--assistant-width);
		max-width: 60%;
	}
	/* Reserve room for all four maps if both panels were widened on a larger screen.
    Flex can temporarily reduce the panels without changing their saved widths. */
	.workspace-shell:has(.stage :global(.kept-view:not(.away) [data-forecast-comparison])) {
		.stage {
			min-width: min(100%, 24rem);
		}
		.products-zone:not(.collapsed),
		.assistant-zone:not(.collapsed) {
			flex-shrink: 1;
		}
	}
	.assistant-body {
		display: flex;
		flex: 1;
		flex-direction: column;
		min-height: 0;
	}
	.assistant-body[hidden] {
		display: none;
	}
	/* The same place and shape as the products list's heading across the stage. */
	.assistant-head {
		display: flex;
		flex: none;
		align-items: center;
		gap: var(--space-2);
		padding: var(--space-3) var(--space-2) var(--space-2) var(--space-4);
		border-bottom: 1px solid var(--color-border);
	}
	.assistant-head h2 {
		flex: 1;
		margin: 0;
		font-family: var(--font-display);
		font-size: var(--text-size-lead);
	}
	.assistant-body > :global(.chat-panel) {
		flex: 1;
		min-height: 0;
		border: 0;
		border-radius: 0;
		box-shadow: none;
	}
	@media (max-width: 1050px) {
		/* Stacked and scrolling as a page: the stage first, then the products. */
		.workspace-page {
			height: auto;
			min-height: 0;
		}
		.workspace-page.under-assistant-bar {
			--popover-bottom: var(--assistant-bar-height);
			padding-bottom: calc(var(--assistant-bar-height) + var(--space-4));
		}
		.workspace-shell {
			flex: none;
			flex-direction: column;
		}
		.stage {
			order: -1;
			flex: none;
			height: calc(100dvh - var(--nav-height, 0rem) - var(--assistant-bar-height) - 2rem);
			min-height: 28rem;
		}
		/* Fit the stage below the actual workspace header, including any wrapping. */
		.workspace-page:has(.stage :global(.kept-view:not(.away) [data-forecast-comparison])) {
			height: calc(100dvh - var(--page-top));
			.workspace-shell,
			.stage {
				flex: 1;
				min-height: 0;
			}
			.stage {
				height: auto;
			}
			.products-zone,
			& ~ :global(footer.in-workspace) {
				display: none;
			}
			&.under-assistant-bar {
				padding-bottom: calc(
					var(--assistant-bar-height) + var(--space-4) + env(safe-area-inset-bottom, 0rem)
				);
			}
			@media (max-width: 26rem) {
				width: calc(100% - 0.65rem);
			}
			@media (max-width: 48rem), (max-height: 48rem) {
				.stage {
					padding: 0.4rem;
				}
				.stage-content {
					gap: 0.4rem;
				}
				.ws-header > :global(.summary) {
					display: none;
				}
			}
			@media (max-height: 45rem) {
				.ws-header {
					display: none;
				}
			}
			@media (max-height: 39rem) {
				padding-block: 0.2rem;
				&.under-assistant-bar {
					padding-bottom: calc(
						var(--assistant-bar-height) + env(safe-area-inset-bottom, 0rem) + 0.2rem
					);
				}
				.stage {
					padding: 0;
				}
				.stage-content > :global(.quick-switcher) {
					display: none;
				}
			}
		}
		.products-zone {
			width: auto;
			max-width: none;
		}
		.products-zone:not(.collapsed) {
			max-height: 60vh;
		}
		/* The assistant leaves the page: a bar along the bottom of the screen that
		   opens into a sheet over the lower part of it. */
		.assistant-zone {
			position: fixed;
			right: 0;
			bottom: 0;
			left: 0;
			z-index: 40;
			width: auto;
			max-width: none;
			border-width: 1px 0 0;
			border-radius: 0.9rem 0.9rem 0 0;
			box-shadow: 0 -0.5rem 2rem rgba(36, 33, 29, 0.14);
			padding-bottom: env(safe-area-inset-bottom, 0);
			overflow: hidden;
		}
		/* Dynamic viewport units, so an on-screen keyboard or a collapsing address
		   bar never pushes the composer off the screen; never over the navigation. */
		.assistant-zone:not(.collapsed) {
			height: min(70dvh, 100dvh - var(--nav-height, 0rem));
			overscroll-behavior: contain;
		}
	}
	.muted {
		margin: 0;
		color: var(--color-text-muted);
		font-size: var(--text-size-label);
	}
	.error {
		color: var(--color-danger);
	}
</style>
