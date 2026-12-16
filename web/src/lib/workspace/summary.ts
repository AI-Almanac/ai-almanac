/**
 * The words on the workspace summary strip: each fact as a headline the eye lands
 * on and a quieter detail beneath it, from the server's typed summary.
 */
import type {
	ForecastSummary,
	SeasonSummary,
	SetupSummary,
	WorkspaceSkill
} from '#lib/api/index.js';
import { formatDay } from '#lib/format/dates.js';
import { plural } from '#lib/format/plural.js';
import { modelDisplayName } from '#lib/model-names.js';

export type Fact = { headline: string; detail: string | null };

/** The season's name carries its year, so the start date is said without one. */
function startsFact(name: string, start: string, days: number | null): Fact {
	return {
		headline: `${name} · starts ${formatDay(start, false)}`,
		detail: days === null || days < 1 ? null : `in ${plural(days, 'day')}`
	};
}

/** Where the season stands, in the year the workspace works on: once it has ended it
 * says so, and the year only moves on when the user chooses another. */
export function seasonFact(season: SeasonSummary): Fact {
	const name = season.label;
	if (season.phase === 'upcoming') {
		return startsFact(name, season.first_issue_date, season.days_until_start);
	}
	if (season.phase === 'in_season') {
		return {
			headline: `${name} is under way`,
			detail: `issued through ${formatDay(season.issued_through ?? season.first_issue_date, false)} · last issue date ${formatDay(season.last_issue_date, false)}`
		};
	}
	return { headline: `${name} ended ${formatDay(season.last_issue_date, false)}`, detail: null };
}

/**
 * "Issued 13 May – 31 Jul 2026" once a forecast has finished, "Planned …" for the
 * dates one still to finish (or that failed) set out to cover; null without dates.
 */
export function issuedPhrase(forecast: ForecastSummary): string | null {
	const { first_issue_date: first, last_issue_date: last } = forecast;
	if (!first || !last) return null;
	const verb = forecast.status === 'complete' ? 'Issued' : 'Planned';
	return `${verb} ${formatDay(first, false)} – ${formatDay(last)}`;
}

/** Whether a forecast was blended or is the models' own rainfall, in a word or two. */
export function forecastKind(forecast: ForecastSummary): string {
	return forecast.blended ? 'Blended' : 'Raw models';
}

export function canUpdateForecast(forecast: ForecastSummary | null): boolean {
	return forecast?.status === 'complete' && forecast.blended;
}

/** What the Update button says to the assistant; the approval card guards the cost. */
export function updateForecastPrompt(forecast: ForecastSummary): string {
	const which = forecast.blend_name ? `the ${forecast.blend_name} forecast` : 'the latest forecast';
	return `Update ${which} with any new issue dates, and tell me what changed since the last issue.`;
}

export function skillFact(skill: WorkspaceSkill | null): Fact {
	if (!skill) {
		return { headline: 'Not benchmarked yet', detail: 'Run a benchmark to see skill here' };
	}
	if (skill.kind === 'blend') {
		const heldOut = skill.holdout_years ? ` · ${skill.holdout_years}` : '';
		const score =
			skill.rps_skill != null
				? `RPSS ${skill.rps_skill.toFixed(2)}`
				: `Brier skill ${skill.brier_skill?.toFixed(2) ?? 'unavailable'}`;
		return {
			headline: `Week-level ${score} vs Traditional Climatology`,
			detail: `${skill.name}${heldOut}`
		};
	}
	const climatology =
		skill.climatology_mae_days === null ? '' : ` · climatology ${skill.climatology_mae_days} d`;
	return {
		headline: `${modelDisplayName(skill.model)} · ${skill.mae_days} d onset error`,
		detail: `best model, days ${skill.window.replace('-', '–')}${climatology}`
	};
}

/**
 * Region, observations and models as short chips; whatever is unknown is left out,
 * and so is a region the workspace's area already names.
 */
export function setupChips(setup: SetupSummary, areaWords: string | null = null): string[] {
	const region = setup.region === areaWords ? null : setup.region;
	const observed = setup.observations ? `Observed: ${setup.observations}` : null;
	const models = setup.models.map(modelDisplayName).join(', ');
	return [region, observed, models || null].filter((chip): chip is string => Boolean(chip));
}
