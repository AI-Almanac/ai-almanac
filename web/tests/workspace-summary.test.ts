import { describe, expect, it } from 'vitest';

import type { ForecastSummary, SeasonSummary, WorkspaceSummary } from '../src/lib/api';
import {
	canUpdateForecast,
	seasonFact,
	setupChips,
	skillFact,
	updateForecastPrompt
} from '../src/lib/workspace/summary';
import { formatDay } from '../src/lib/format/dates';

const season: SeasonSummary = {
	name: 'Kiremt',
	year: 2026,
	label: 'Kiremt 2026',
	phase: 'in_season',
	first_issue_date: '2026-05-01',
	starts_label: 'starts 1 May',
	last_issue_date: '2026-07-31',
	issued_through: '2026-07-09',
	days_until_start: null,
	is_default: false
};

const forecast: ForecastSummary = {
	kind: 'forecast',
	job_id: 'fc-1',
	status: 'complete',
	blended: true,
	blend_name: 'AIFS-FuXi Ethiopia Blend',
	first_issue_date: '2026-05-04',
	last_issue_date: '2026-07-09',
	issue_dates: 20,
	created_at: '2026-07-09T12:00:00Z'
};

const summary = {
	season,
	setup: { region: 'Ethiopia', observations: 'CHIRPS Ethiopia', models: ['aifs', 'fuxi'] },
	latest_forecast: forecast,
	skill: {
		kind: 'blend',
		job_id: 'blend-1',
		name: 'AIFS-FuXi Ethiopia Blend',
		rps_skill: 0.1152,
		brier_skill: 0.0486,
		holdout_years: '2019–2024'
	}
} satisfies WorkspaceSummary;

describe('summary words', () => {
	it('reads dates from the text so the day never shifts with the time zone', () => {
		expect(formatDay('2026-07-09')).toBe('9 Jul 2026');
		expect(formatDay('2026-05-01', false)).toBe('1 May');
	});

	it('says where the season stands in each phase', () => {
		expect(seasonFact(season).headline).toBe('Kiremt 2026 is under way');
		expect(seasonFact(season).detail).toBe('issued through 9 Jul · last issue date 31 Jul');
		expect(
			seasonFact({
				...season,
				year: 2027,
				label: 'Kiremt 2027',
				phase: 'upcoming',
				first_issue_date: '2027-05-01',
				days_until_start: 173
			})
		).toEqual({ headline: 'Kiremt 2027 · starts 1 May', detail: 'in 173 days' });
	});

	it('names the season that ended rather than moving on to the next one', () => {
		const ended: SeasonSummary = { ...season, phase: 'ended' };

		expect(seasonFact(ended)).toEqual({
			headline: 'Kiremt 2026 ended 31 Jul',
			detail: null
		});
	});

	it('only offers updates for finished blended forecasts', () => {
		expect(canUpdateForecast(forecast)).toBe(true);
		expect(canUpdateForecast({ ...forecast, blended: false })).toBe(false);
		expect(canUpdateForecast({ ...forecast, status: 'running' })).toBe(false);
		expect(updateForecastPrompt(forecast)).toContain('AIFS-FuXi Ethiopia Blend');
	});

	it('leads the skill fact with the number, for a blend or a benchmark', () => {
		expect(skillFact(summary.skill)).toEqual({
			headline: 'Week-level RPSS 0.12 vs Traditional Climatology',
			detail: 'AIFS-FuXi Ethiopia Blend · 2019–2024'
		});
		expect(
			skillFact({
				kind: 'benchmark',
				job_id: 'job-1',
				model: 'aifs',
				mae_days: 6.4,
				climatology_mae_days: 11.9,
				window: '1-15'
			})
		).toEqual({
			headline: 'AIFS · 6.4 d onset error',
			detail: 'best model, days 1–15 · climatology 11.9 d'
		});
		expect(skillFact(null).headline).toBe('Not benchmarked yet');
	});

	it.each([
		{ brier_skill: 0.1, score: '0.10' },
		{ brier_skill: null, score: 'unavailable' }
	])('falls back to Brier skill $score when RPSS is missing', ({ brier_skill, score }) => {
		const fact = skillFact({ ...summary.skill, rps_skill: null, brier_skill });
		expect(fact.headline).toBe(`Week-level Brier skill ${score} vs Traditional Climatology`);
	});

	it('shows the setup as chips with model display names, leaving unknowns out', () => {
		expect(setupChips(summary.setup)).toEqual([
			'Ethiopia',
			'Observed: CHIRPS Ethiopia',
			'AIFS, FuXi'
		]);
		expect(setupChips({ region: null, observations: null, models: [] })).toEqual([]);
	});

	it('leaves the region out of the setup when the area already names it', () => {
		expect(setupChips(summary.setup, 'Ethiopia')).toEqual([
			'Observed: CHIRPS Ethiopia',
			'AIFS, FuXi'
		]);
		expect(setupChips(summary.setup, 'Oromia')[0]).toBe('Ethiopia');
	});
});
