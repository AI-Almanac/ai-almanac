/**
 * How a raw forecast's rainfall is described on the map: its colours, the
 * calendar days a lead step covers, and how amounts read.
 */
import { dayToIso, fmtDate, isoToDay } from '$lib/onset';

/** Dry to wet, light to dark blue. */
export const RAINFALL_STOPS = ['#f7fbff', '#c6dbef', '#6baed6', '#2171b5', '#08306b'];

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
