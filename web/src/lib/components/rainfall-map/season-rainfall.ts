/**
 * How a raw forecast's rainfall is described on the map: its colours, the
 * calendar days a lead step covers, and how amounts read.
 */
import { colourBands } from '$lib/map-fields/colourBands';
import { dayToIso, fmtDate, isoToDay } from '$lib/onset';

/** Light to heavy: green-blue through deep blue, then purple and magenta for extremes. */
const RAINFALL_COLOURS = [
	'#c7e9b4',
	'#7fcdbb',
	'#41b6c4',
	'#1d91c0',
	'#225ea8',
	'#253494',
	'#6a3d9a',
	'#ae017e',
	'#e7298a'
];

/** Fixed classes, in mm per day and mm per week, at the amounts forecasters talk in. */
export const RAINFALL_BANDS = {
	day: colourBands([1, 2, 5, 10, 15, 20, 30, 50, 75], RAINFALL_COLOURS),
	week: colourBands([5, 10, 25, 50, 75, 100, 150, 200, 300], RAINFALL_COLOURS)
} as const;

const DAYS_PER_WEEK = 7;

/** `Jun 2–Jun 8`: the days lead week `week` covers (week 1 = issue + 1..7). */
export function weekDates(issueIso: string, week: number): string {
	const issue = isoToDay(issueIso);
	const first = issue + DAYS_PER_WEEK * (week - 1) + 1;
	return `${fmtDate(dayToIso(first))}–${fmtDate(dayToIso(first + DAYS_PER_WEEK - 1))}`;
}

/** `Jun 5`: the day lead day `day` falls on (day d = issue + d). */
export function leadDayDate(issueIso: string, day: number): string {
	return fmtDate(dayToIso(isoToDay(issueIso) + day));
}

/** Rainfall to the precision the map stores it: tenths of a millimetre below 10 mm,
 * whole millimetres above, where its square-root encoding steps about 1 mm. */
export function formatRainfall(mm: number): string {
	return mm < 10 ? `${mm.toFixed(1)} mm` : `${Math.round(mm)} mm`;
}

/** A hovered value; rainfall at the encoding's cap is stored as the cap, so it
 * reads as "at least" rather than as an exact amount. */
export function rainfallReading(mm: number, cap: number): string {
	return mm >= cap ? `≥ ${formatRainfall(cap)}` : formatRainfall(mm);
}
