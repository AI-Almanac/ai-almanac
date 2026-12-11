/**
 * What a live forecast is set up from: which of a blend's models can run, and
 * the request the setup form sends.
 */
import type { Blend } from '#lib/api/blends.js';
import type { FocusAreaValue } from '#lib/api/jobs.js';
import type {
	ForecastCheck,
	ForecastCreate,
	ForecastModel,
	ForecastParams
} from '#lib/api/forecasts.js';
import type { SeasonWindow } from '#lib/api/workspace-settings.js';
import { studyAreaWords } from '#lib/workspace/study-area.js';

export type RunnableModel = {
	/** The blend's name for the model: what is submitted, since it keys the blend's formula. */
	name: string;
	/** The live forecast model its data is linked to. */
	model: ForecastModel;
};

/** The blend's models that are linked to a live forecast model, in the blend's order. */
export function runnableModels(
	blend: Blend | null,
	forecastModels: ForecastModel[]
): RunnableModel[] {
	if (!blend) return [];
	const linked = blend.forecast_models ?? {};
	return blend.model_names.flatMap((name) => {
		const model = forecastModels.find((candidate) => candidate.id === linked[name]);
		return model ? [{ name, model }] : [];
	});
}

/**
 * The init sources every chosen model can start from, in the given order. A
 * model that lists none can start from any.
 */
export function sharedInitSources<Source extends { id: string }>(
	models: ForecastModel[],
	sources: Source[]
): Source[] {
	return sources.filter((source) =>
		models.every((model) => !model.init_sources || model.init_sources.includes(source.id))
	);
}

/**
 * The blend's models with no live forecast model. A forecast applies the blend's
 * whole formula, so it cannot run while any are left.
 */
export function unlinkedModels(blend: Blend | null): string[] {
	if (!blend) return [];
	const linked = blend.forecast_models ?? {};
	return blend.model_names.filter((name) => !(name in linked));
}

/** Whether the forecast is scored against a trained blend or runs its models alone. */
export type ForecastBasisKind = 'blend' | 'standalone';

/** Where a forecast from models alone covers: the study area, or the whole world. */
export type ForecastCoverage = 'study_area' | 'global';

/** What a models-only forecast asks to cover. A blended forecast covers its blend's area. */
export type ForecastExtent = NonNullable<ForecastParams['extent']>;

/** A forecast covers the study area when there is one, and the whole world otherwise. */
export function defaultCoverage(area: FocusAreaValue | null): ForecastCoverage {
	return area ? 'study_area' : 'global';
}

/** The areas a models-only forecast can cover: the study area when there is one, and the world. */
export function coverageOptions(
	area: FocusAreaValue | null
): { value: ForecastCoverage; label: string }[] {
	return [
		...(area ? [{ value: 'study_area' as const, label: 'Study area' }] : []),
		{ value: 'global', label: 'Global' }
	];
}

export function coverageNote(coverage: ForecastCoverage, area: FocusAreaValue | null): string {
	return coverage === 'global'
		? 'Covers the whole world. Its maps are larger and take longer to load.'
		: `Covers your study area: ${studyAreaWords(area)}.`;
}

/** The extent a coverage choice asks for; none when it is the study area and there is none. */
export function chosenExtent(
	coverage: ForecastCoverage,
	area: FocusAreaValue | null
): ForecastExtent | null {
	return coverage === 'global' ? 'global' : area;
}

export type ForecastFields = {
	basis: ForecastBasisKind;
	blendId: string;
	/** The blend's names for the members to run. */
	modelNames: string[];
	/** Live forecast model ids, for a forecast run without a blend. */
	standaloneModelIds: string[];
	/** Where a forecast without a blend covers; unused by a blend. */
	extent: ForecastExtent | null;
	initSource: string;
	season: SeasonWindow | null;
	/** Undefined or NaN when the field is empty: this year's season, followed on update. */
	seasonYear: number | undefined;
	/** ISO dates; blank leaves that end to the server: the season's own, or where init data begins. */
	firstIssueDate: string;
	lastIssueDate: string;
};

function entered(value: number | undefined): value is number {
	return value != null && !Number.isNaN(value);
}

export function canSubmit(fields: ForecastFields, blend: Blend | null): boolean {
	if (fields.basis === 'standalone') {
		return fields.standaloneModelIds.length > 0 && fields.extent != null;
	}
	return (
		fields.blendId !== '' && fields.modelNames.length > 0 && unlinkedModels(blend).length === 0
	);
}

/** The request for these fields, leaving out every setting left at its default. */
export function forecastRequest(fields: ForecastFields): ForecastCreate {
	const initSource = fields.initSource.trim();
	const params: ForecastCreate['params'] = {
		...(initSource ? { init_source: initSource } : {}),
		...(fields.firstIssueDate ? { first_issue_date: fields.firstIssueDate } : {}),
		...(fields.lastIssueDate ? { last_issue_date: fields.lastIssueDate } : {}),
		...(fields.basis === 'standalone' && fields.extent ? { extent: fields.extent } : {})
	};
	const basis =
		fields.basis === 'blend'
			? { blend_id: fields.blendId, forecast_model_ids: fields.modelNames }
			: { models: fields.standaloneModelIds };
	return {
		...basis,
		...(fields.season ? { season: fields.season } : {}),
		...(entered(fields.seasonYear) ? { season_year: fields.seasonYear } : {}),
		...(Object.keys(params).length ? { params } : {})
	};
}

export type ModelReadiness = { name: string; ready: boolean; toGenerate: number };

export type CheckSummary = {
	issueDates: number;
	gpuMinutes: number;
	models: ModelReadiness[];
};

/** What a passed check says the forecast will do, with each model by its display name. */
export function checkSummary(check: ForecastCheck, forecastModels: ForecastModel[]): CheckSummary {
	const models = check.models.map((entry) => ({
		name:
			forecastModels.find((model) => model.id === entry.live_model)?.display_name ?? entry.model,
		ready: entry.season_cache_ready === true,
		toGenerate: entry.issue_dates_missing?.length ?? 0
	}));
	return {
		issueDates: Math.max(0, ...check.models.map((entry) => entry.issue_dates_planned ?? 0)),
		gpuMinutes: check.models.reduce(
			(total, entry) => total + (entry.gpu_estimate?.gpu_minutes ?? 0),
			0
		),
		models
	};
}
