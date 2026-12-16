// Client-side checks for the blend form's onset-definition fields. Mirrors
// `onset_param_errors` in server/services/job_submission.py so the form can
// refuse before the server does; the server remains the authority.

// Workflow defaults, used as placeholders. Mirror `build_lat_lon_intermediates_bundle`
// in modal/blending_app.py.
export const ONSET_DEFAULTS = {
	threshold_mm: 20,
	cutoff_month_day: '05-01',
	issue_end_month_day: '07-31',
	ref_onset_month_day: '06-01'
} as const;

export type OnsetParamsInput = {
	thresholdMm: string;
	cutoffMonthDay: string;
	issueEndMonthDay: string;
	refOnsetMonthDay: string;
};

export type OnsetParams = {
	threshold_mm?: number;
	cutoff_month_day?: string;
	issue_end_month_day?: string;
	ref_onset_month_day?: string;
};

// A calendar MM-DD that exists every year. Feb 29 is refused because each
// season builds a date from it, which fails in non-leap years.
export function isMonthDay(value: string): boolean {
	const m = value.match(/^(\d{2})-(\d{2})$/);
	if (!m) return false;
	const d = new Date(Date.UTC(2001, +m[1] - 1, +m[2]));
	return d.getUTCMonth() === +m[1] - 1 && d.getUTCDate() === +m[2];
}

export function issueDates(input: OnsetParamsInput) {
	const first = input.cutoffMonthDay.trim() || ONSET_DEFAULTS.cutoff_month_day;
	const last = input.issueEndMonthDay.trim() || ONSET_DEFAULTS.issue_end_month_day;
	const defaultOnset =
		first > ONSET_DEFAULTS.ref_onset_month_day ? first : ONSET_DEFAULTS.ref_onset_month_day;
	return { first, last, defaultOnset, onset: input.refOnsetMonthDay.trim() || defaultOnset };
}
export function onsetParamsError(input: OnsetParamsInput): string | null {
	const threshold = input.thresholdMm.trim();
	const { first, last, onset } = issueDates(input);

	if (threshold) {
		const n = Number(threshold);
		if (!Number.isFinite(n) || n <= 0)
			return 'Onset rainfall threshold must be a positive number of mm.';
	}
	if (!isMonthDay(first)) return 'First issue date must use MM-DD, e.g. 05-01.';
	if (!isMonthDay(last)) return 'Last issue date must use MM-DD, e.g. 07-31.';
	if (!isMonthDay(onset)) return 'Earliest onset date must use MM-DD, e.g. 06-01.';
	if (last === first) return 'The last issue date must be later than the first issue date.';
	if (last < first)
		return `Last issue date ${last} is before the first issue date ${first}. Choose dates within one calendar year.`;
	if (onset < first) return `Earliest onset date ${onset} is before the first issue date ${first}.`;
	return null;
}

// Only fields the user actually filled in; blanks fall back to the workflow defaults.
export function onsetParamsBody(input: OnsetParamsInput): OnsetParams {
	const out: OnsetParams = {};
	const threshold = input.thresholdMm.trim();
	const cutoff = input.cutoffMonthDay.trim();
	const refOnset = input.refOnsetMonthDay.trim();
	if (threshold) out.threshold_mm = Number(threshold);
	if (cutoff) out.cutoff_month_day = cutoff;
	if (input.issueEndMonthDay.trim()) out.issue_end_month_day = input.issueEndMonthDay.trim();
	if (refOnset) out.ref_onset_month_day = refOnset;
	return out;
}
