/** A workspace's season: its dates as month and day, and the server's refusals in plain words. */
import type { SeasonWindow, WorkspaceSettings } from '#lib/api/workspace-settings.js';
import { dayMonth, MONTH_NAMES } from '#lib/format/dates.js';

/** The season a workspace works in, from its start to its end. */
export function seasonLabel(season: SeasonWindow): string {
	return `${season.name} · ${dayMonth(season.starts)} – ${dayMonth(season.ends)}`;
}

/** Whether a season ends before it starts, and so runs into the next year. */
export function crossesNewYear(season: SeasonWindow): boolean {
	return season.ends < season.starts;
}

/** The start year of the season under way on `now`, else of the next to start: the year before while a season that runs into the next year is still going. */
export function seasonStartYearOn(
	season: SeasonWindow | null | undefined,
	now: Date = new Date()
): number {
	const year = now.getUTCFullYear();
	if (!season || !crossesNewYear(season)) return year;
	return now.toISOString().slice(5, 10) <= season.ends ? year - 1 : year;
}

/** `Kiremt 2026`, or `Winter 2026–27` for a season that runs into the next year. */
export function seasonYearLabel(season: SeasonWindow | null, year: number): string {
	if (!season) return String(year);
	if (!crossesNewYear(season)) return `${season.name} ${year}`;
	return `${season.name} ${year}–${String((year + 1) % 100).padStart(2, '0')}`;
}

/** The seasons a forecast can be made for, newest first: this year's and the ten before it, plus the one already chosen if it is older. */
export function seasonYearChoices(currentYear: number, chosen?: number): number[] {
	const recent = Array.from({ length: 11 }, (_, back) => currentYear - back);
	return chosen === undefined || recent.includes(chosen) ? recent : [...recent, chosen];
}

// A season's dates must exist in every year, so February stops at the 28th.
const DAYS_IN_MONTH = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31];

export type MonthDay = { month: number; day: number };

export type SeasonDateField = 'starts' | 'ends';
export type SeasonField = 'name' | SeasonDateField;

export const SEASON_DATE_FIELDS: { field: SeasonDateField; label: string; hint: string }[] = [
	{
		field: 'starts',
		label: 'Starts',
		hint: 'First forecast issue date.'
	},
	{
		field: 'ends',
		label: 'Ends',
		hint: 'Last forecast issue date; each forecast still looks 45 days ahead.'
	}
];

export type SeasonDraft = { name: string } & Record<SeasonDateField, MonthDay>;

export function daysIn(month: number): number[] {
	return Array.from({ length: DAYS_IN_MONTH[month - 1] ?? 31 }, (_, index) => index + 1);
}

/** `05-01` → May 1. */
export function parseMonthDay(value: string): MonthDay {
	const [month, day] = value.split('-').map(Number);
	return { month, day };
}

/** The date moved to another month, its day held to that month's last day: February
 * has no 30th, and the form shows the day it will save. */
export function inMonth({ day }: MonthDay, month: number): MonthDay {
	return { month, day: Math.min(day, daysIn(month).length) };
}

/** May 1 → `05-01`; a day the month does not have becomes its last day. */
export function formatMonthDay({ month, day }: MonthDay): string {
	const held = Math.min(day, DAYS_IN_MONTH[month - 1] ?? 31);
	return `${String(month).padStart(2, '0')}-${String(held).padStart(2, '0')}`;
}

export function seasonDraft(season: SeasonWindow): SeasonDraft {
	return {
		name: season.name,
		starts: parseMonthDay(season.starts),
		ends: parseMonthDay(season.ends)
	};
}

export function seasonFromDraft(draft: SeasonDraft): SeasonWindow {
	return {
		name: draft.name.trim(),
		starts: formatMonthDay(draft.starts),
		ends: formatMonthDay(draft.ends)
	};
}

export type SeasonProblems = {
	fields: Partial<Record<SeasonField, string>>;
	/** A refusal that belongs to no one field. */
	general: string | null;
};

export const NO_PROBLEMS: SeasonProblems = { fields: {}, general: null };

export function hasProblems(problems: SeasonProblems): boolean {
	return problems.general !== null || Object.keys(problems.fields).length > 0;
}

/** What can be told before asking the server. */
export function draftProblems(draft: SeasonDraft): SeasonProblems {
	return draft.name.trim()
		? NO_PROBLEMS
		: { fields: { name: 'Give the season a name.' }, general: null };
}

const SERVER_PREFIX = 'Invalid workspace settings: ';
const SEASON_FIELDS: SeasonField[] = ['name', 'starts', 'ends'];
// The season.s one rule about both dates is reported beside its end.
const ENDS_RULE = /^the season ends/i;

/** `05-01` → `1 May`, wherever a message quotes a date the way it is stored. */
function spokenDates(message: string): string {
	return message.replace(/\b(\d{2})-(\d{2})\b/g, (stored, month, day) => {
		const name = MONTH_NAMES[Number(month) - 1];
		return name ? `${Number(day)} ${name}` : stored;
	});
}

function plainWords(message: string): string {
	if (message.startsWith('must be a calendar date'))
		return 'Choose a date that exists in every year.';
	const spoken = spokenDates(message.trim());
	const sentence = spoken.charAt(0).toUpperCase() + spoken.slice(1);
	return /[.!?]$/.test(sentence) ? sentence : `${sentence}.`;
}

function fieldOf(where: string, message: string): SeasonField | null {
	const named = SEASON_FIELDS.find((field) => where === `season.${field}`);
	if (named) return named;
	return ENDS_RULE.test(message) ? 'ends' : null;
}

/**
 * The server's refusal of a season, split by the field each part is about. It
 * arrives as one line, "Invalid workspace settings: season.name: …; season: …".
 */
export function seasonProblems(detail: string): SeasonProblems {
	if (!detail.startsWith(SERVER_PREFIX)) return { fields: {}, general: detail };
	const problems: SeasonProblems = { fields: {}, general: null };
	for (const part of detail.slice(SERVER_PREFIX.length).split(/; (?=season\b)/)) {
		const [, where = '', message = part] = part.match(/^(season(?:\.\w+)?): (.*)$/s) ?? [];
		const field = fieldOf(where, message);
		const words = plainWords(message);
		if (field) problems.fields[field] ??= words;
		else problems.general = [problems.general, words].filter(Boolean).join(' ');
	}
	return problems;
}

/** The season a workspace works in and the year of it, as its editor starts from. */
export type SeasonInForce = { season: SeasonWindow; year: number };

/** The years a season year may be: the same bounds as a forecast's season year. */
export const SEASON_YEARS = { min: 1900, max: 2200 } as const;

/** Why a season year can't be kept, in plain words; null when it can. */
export function seasonYearProblem(year: number | null): string | null {
	const usable =
		year !== null && Number.isInteger(year) && year >= SEASON_YEARS.min && year <= SEASON_YEARS.max;
	return usable ? null : `Enter a year between ${SEASON_YEARS.min} and ${SEASON_YEARS.max}.`;
}

/** What saving the season editor changes: the season, and the year only when it was changed. */
export type SeasonSave = Pick<WorkspaceSettings, 'season' | 'season_year'>;

/**
 * The change the season editor saves. The year goes with it only when the user changed
 * it, so saving dates never pins a year the workspace had left to the calendar.
 */
export function seasonSave(
	season: SeasonWindow | null,
	opened: number,
	chosen: number
): SeasonSave {
	return chosen === opened ? { season } : { season, season_year: chosen };
}
