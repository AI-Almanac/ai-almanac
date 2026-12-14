/**
 * Calendar formatting for day-of-year (1–365/366) values using a fixed
 * non-leap reference year so formatting is deterministic across locales.
 */

const SHORT_MONTHS = [
	'Jan',
	'Feb',
	'Mar',
	'Apr',
	'May',
	'Jun',
	'Jul',
	'Aug',
	'Sep',
	'Oct',
	'Nov',
	'Dec'
] as const;

/** Format a 1-based day-of-year (e.g. 152 → "Jun 1") using a non-leap year. */
export function formatDayOfYear(doy: number): string {
	if (!Number.isFinite(doy)) return '—';
	const clamped = Math.min(365, Math.max(1, Math.round(doy)));
	const date = new Date(Date.UTC(2001, 0, clamped));
	return `${SHORT_MONTHS[date.getUTCMonth()]} ${date.getUTCDate()}`;
}
