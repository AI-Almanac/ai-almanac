<script lang="ts">
	import InfoTip from '#lib/components/InfoTip.svelte';
	import type { OnsetRuleParamSpec, OnsetRuleSpec } from '#lib/api/index.js';
	import {
		computeRuleLookahead,
		DEFAULT_ONSET_RULE,
		LEGACY_FLAT_KEYS,
		usesThresholdForRule
	} from '#lib/onset-rules.js';
	import type { BenchmarkSetupForm } from './setup-form.svelte.js';

	interface Props {
		form: BenchmarkSetupForm;
	}

	const { form }: Props = $props();

	const FALLBACK_LEGACY_RULE: OnsetRuleSpec = {
		name: DEFAULT_ONSET_RULE,
		display_name: 'Standard wet spell',
		description:
			'Onset is the first run of wet days whose rain adds up to the onset threshold, optionally cancelled when a dry spell follows soon after.',
		is_default: true,
		uses_threshold: 'required',
		settings: [
			{
				name: 'wet_threshold',
				type: 'float',
				default: 20,
				min: 0,
				max: null,
				unit: 'mm',
				doc: 'Rainfall total threshold used to classify onset.',
				choices: null,
				label: 'Onset threshold',
				short_label: 'onset threshold'
			}
		],
		params: [
			{
				name: 'wet_init',
				type: 'float',
				default: 1.0,
				min: 0,
				max: 50,
				unit: 'mm',
				doc: 'Minimum rain for a wet day',
				choices: null,
				label: 'Rain that counts as a wet day',
				short_label: 'wet day rain'
			},
			{
				name: 'wet_spell',
				type: 'int',
				default: 3,
				min: 1,
				max: 30,
				unit: 'days',
				doc: 'Accumulation window',
				choices: null,
				label: 'Wet spell length',
				short_label: 'wet spell'
			},
			{
				name: 'dry_spell',
				type: 'int',
				default: 7,
				min: 0,
				max: 30,
				unit: 'days',
				doc: 'Dry-run length that vetoes onset',
				choices: null,
				label: 'Dry spell that cancels onset',
				short_label: 'dry spell'
			},
			{
				name: 'dry_extent',
				type: 'int',
				default: 0,
				min: 0,
				max: 90,
				unit: 'days',
				doc: 'Window searched for the dry run (0 = off)',
				choices: null,
				label: 'Days checked for a dry spell',
				short_label: 'dry spell check'
			}
		]
	};

	const availableRules = $derived(
		form.onsetRules.length > 0 ? form.onsetRules : [FALLBACK_LEGACY_RULE]
	);
	const activeRuleName = $derived(form.activeOnsetRuleName);
	const activeRule = $derived(
		availableRules.find((r) => r.name === activeRuleName) ?? availableRules[0]
	);
	const usesThreshold = $derived(usesThresholdForRule(activeRule.name, availableRules));
	const lookahead = $derived(
		computeRuleLookahead(activeRule.name, form.activeOnsetRuleParams, form.parameterDefaults)
	);
	const validationErrors = $derived(form.onsetValidationErrors);
	const threshFileValue = $derived(String(form.sharedAdvancedParams.thresh_file ?? ''));
	const hasThreshFile = $derived(threshFileValue.trim().length > 0);

	function defaultText(spec: OnsetRuleParamSpec): string {
		if (spec.default === null || spec.default === undefined) {
			return spec.type.includes('None') ? 'Per-cell threshold file' : 'Default';
		}
		if (typeof spec.default === 'boolean') return spec.default ? 'Yes' : 'No';
		return spec.unit ? `${spec.default} ${spec.unit}` : String(spec.default);
	}

	function placeholderText(spec: OnsetRuleParamSpec): string {
		if (spec.default === null || spec.default === undefined) {
			return spec.type.includes('None') ? 'Per-cell threshold file' : '';
		}
		return String(spec.default);
	}

	function isSetting(spec: OnsetRuleParamSpec): boolean {
		return activeRule.settings.some((s) => s.name === spec.name);
	}

	function readParamValue(spec: OnsetRuleParamSpec): unknown {
		if (isSetting(spec)) {
			return form.sharedAdvancedParams[spec.name] ?? '';
		}
		const ruleParams = form.sharedAdvancedParams.onset_rule_params;
		if (ruleParams && typeof ruleParams === 'object' && !Array.isArray(ruleParams)) {
			const record = ruleParams as Record<string, unknown>;
			if (spec.name in record && record[spec.name] !== undefined) {
				return record[spec.name] ?? '';
			}
		}
		if (
			activeRule.name === DEFAULT_ONSET_RULE &&
			(LEGACY_FLAT_KEYS as readonly string[]).includes(spec.name)
		) {
			return form.sharedAdvancedParams[spec.name] ?? '';
		}
		return '';
	}

	function readBoolValue(spec: OnsetRuleParamSpec): boolean {
		const current = readParamValue(spec);
		if (typeof current === 'boolean') return current;
		return Boolean(spec.default);
	}

	function handleNumberInput(spec: OnsetRuleParamSpec, raw: string) {
		if (isSetting(spec)) {
			form.setSharedParam(spec.name, raw);
		} else {
			form.setOnsetRuleParam(spec.name, raw);
		}
	}

	function handleBoolChange(spec: OnsetRuleParamSpec, checked: boolean) {
		form.setOnsetRuleParam(spec.name, checked);
	}

	const renderedSpecs = $derived.by(() => {
		const settings = usesThreshold === 'ignored' ? [] : activeRule.settings;
		return [...settings, ...activeRule.params];
	});
</script>

<fieldset class="onset-rule-editor">
	<legend>Onset definition</legend>

	<label>
		<span class="label-with-help">
			Onset definition
			<InfoTip
				text="Rule used to detect rainy-season onset in both observations and model forecasts."
			/>
		</span>
		<select
			value={activeRule.name}
			onchange={(e) => form.setOnsetRule((e.target as HTMLSelectElement).value)}
		>
			{#each availableRules as rule (rule.name)}
				<option value={rule.name}>
					{rule.display_name}{rule.is_default ? ' (default)' : ''}
				</option>
			{/each}
		</select>
		{#if activeRule.description}
			<small>{activeRule.description}</small>
		{/if}
	</label>

	{#if lookahead != null}
		<div class="lookahead-chip" class:warn={validationErrors.length > 0}>
			{#if form.forecastWindowDays != null}
				Needs {form.forecastWindowDays + lookahead} forecast days ({form.forecastWindowDays} scored +
				{lookahead} lookahead)
			{:else}
				Lookahead: {lookahead} day{lookahead === 1 ? '' : 's'} after candidate onset
			{/if}
		</div>
	{/if}

	{#if validationErrors.length > 0}
		<div class="rule-errors" role="alert">
			{#each validationErrors as message}
				<p>{message}</p>
			{/each}
		</div>
	{/if}

	{#each renderedSpecs as spec (spec.name)}
		{#if spec.type === 'bool'}
			<label class="checkbox-field">
				<input
					type="checkbox"
					checked={readBoolValue(spec)}
					onchange={(e) => handleBoolChange(spec, (e.target as HTMLInputElement).checked)}
				/>
				<span class="label-with-help">
					{spec.label}
					{#if spec.doc}<InfoTip text={spec.doc} />{/if}
				</span>
			</label>
		{:else}
			<label>
				<span class="label-with-help">
					{spec.label}
					{#if spec.doc}<InfoTip text={spec.doc} />{/if}
				</span>
				<input
					type="number"
					step={spec.type.startsWith('int') ? '1' : 'any'}
					min={spec.min ?? undefined}
					max={spec.max ?? undefined}
					placeholder={placeholderText(spec)}
					value={String(readParamValue(spec) ?? '')}
					oninput={(e) => handleNumberInput(spec, (e.target as HTMLInputElement).value)}
				/>
				<small>
					Default: {defaultText(spec)}{#if spec.type.includes('None')}
						· Leave blank to use the per-cell threshold file{/if}
				</small>
			</label>
		{/if}
	{/each}

	{#if usesThreshold !== 'ignored'}
		<label>
			<span class="label-with-help">
				Onset threshold file
				<InfoTip
					text={usesThreshold === 'optional'
						? 'Optional per-cell threshold file used when the fixed rain total above is left blank.'
						: 'Optional threshold file for onset detection; leave empty to use the standard dataset-derived thresholds.'}
				/>
			</span>
			<input
				placeholder={form.parameterDefaults?.thresh_file || 'Dataset default'}
				value={threshFileValue}
				oninput={(e) => form.setSharedParam('thresh_file', (e.target as HTMLInputElement).value)}
			/>
			<small>
				{#if usesThreshold === 'optional'}
					Optional fallback when rain total is left blank · Default: {form.parameterDefaults
						?.thresh_file || 'Dataset default'}
				{:else}
					Default: {form.parameterDefaults?.thresh_file || 'Dataset default'}
				{/if}
			</small>
		</label>

		{#if hasThreshFile}
			<label>
				<span class="label-with-help">
					Threshold variable name
					<InfoTip
						text="Variable name inside the NetCDF threshold file; leave blank to auto-detect."
					/>
				</span>
				<input
					placeholder="Auto-detect"
					value={String(form.sharedAdvancedParams.thresh_var ?? '')}
					oninput={(e) => form.setSharedParam('thresh_var', (e.target as HTMLInputElement).value)}
				/>
				<small>Leave blank to auto-detect the variable in the threshold file.</small>
			</label>
		{/if}
	{/if}

	<label>
		<span class="label-with-help">
			Earliest onset date
			<InfoTip
				text="Optional earliest calendar date (MM-DD) when onset can be detected each season, e.g. 06-01."
			/>
		</span>
		<input
			placeholder="MM-DD (e.g. 06-01)"
			value={String(form.sharedAdvancedParams.mok ?? '')}
			oninput={(e) => form.setSharedParam('mok', (e.target as HTMLInputElement).value)}
		/>
		<small>Leave blank to search from the start of the evaluation season.</small>
	</label>
</fieldset>

<style>
	.onset-rule-editor {
		display: flex;
		flex-direction: column;
		gap: 0.75rem;
		margin: 0;
		padding: 1rem;
		border: 1px solid var(--color-border-subtle);
		border-radius: 0.5rem;
	}

	legend {
		padding: 0 0.3rem;
		color: var(--color-accent);
		font-size: 0.72rem;
		font-weight: 850;
		letter-spacing: 0.04em;
		text-transform: uppercase;
	}

	label {
		display: flex;
		flex-direction: column;
		gap: 0.35rem;
		color: var(--color-text-muted);
		font-size: 0.82rem;
		font-weight: 750;
	}

	label.checkbox-field {
		flex-direction: row;
		align-items: center;
		gap: 0.45rem;
	}

	.label-with-help {
		display: inline-flex;
		align-items: center;
		gap: 0.3rem;
	}

	input:not([type='checkbox']),
	select {
		width: 100%;
		padding: 0.5rem 0.65rem;
		border: 1px solid var(--color-border);
		border-radius: 0.35rem;
		background: var(--color-bg);
		color: var(--color-text);
		font: inherit;
		font-weight: 500;
	}

	small {
		color: var(--color-text-dim);
		font-size: 0.74rem;
		font-weight: 500;
		line-height: 1.35;
	}

	.lookahead-chip {
		align-self: flex-start;
		padding: 0.22rem 0.55rem;
		border: 1px solid var(--color-accent-border);
		border-radius: 999rem;
		background: var(--color-accent-light);
		color: var(--color-accent);
		font-size: 0.74rem;
		font-weight: 700;
	}

	.lookahead-chip.warn {
		border-color: rgba(180, 83, 9, 0.4);
		background: rgba(217, 119, 6, 0.12);
		color: #92400e;
	}

	.rule-errors {
		display: flex;
		flex-direction: column;
		gap: 0.25rem;
		padding: 0.55rem 0.7rem;
		border: 1px solid rgba(185, 28, 28, 0.3);
		border-radius: 0.4rem;
		background: rgba(220, 38, 38, 0.08);
		color: var(--color-danger);
		font-size: 0.78rem;
		line-height: 1.4;
	}

	.rule-errors p {
		margin: 0;
	}
</style>
