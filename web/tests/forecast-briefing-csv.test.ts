import { describe, it, expect, vi, afterEach } from 'vitest';
import type { BlendForecastData } from '../src/lib/api';
import { DAILY_BINS, WEEKLY_BINS, isoToDay } from '../src/lib/onset';
import {
	buildForecastBriefingCsv,
	downloadForecastCsv,
	forecastBriefingFilename
} from '../src/lib/components/metric-map/forecastBriefingCsv';

function makeData(partial: Pick<BlendForecastData, 'issue_dates' | 'points'>): BlendForecastData {
	return {
		onset_threshold: 20,
		region_id: 'ethiopia',
		region_name: 'Ethiopia',
		onset_definition: null,
		available_views: [{ model: 'weekly_model', resolution: 'weekly' }],
		...partial
	};
}

afterEach(() => {
	vi.restoreAllMocks();
});

describe('buildForecastBriefingCsv', () => {
	it('formats named ADM3 areas sorted case-insensitively and omits delta columns on issue index 0', () => {
		const data = makeData({
			issue_dates: ['2025-05-01'],
			points: [
				{ id: 'Zema', lat: 9.0, lon: 39.0, probs: [[0.1, 0.524, 0.2, 0.1, 0.076]] },
				{ id: 'adama', lat: 8.5, lon: 39.2, probs: [[0, 0, 0, 0, 0]] },
				{ id: 'Bahir Dar', lat: 11.6, lon: 37.4, probs: [[0.05, 0.1, 0.15, 0.2, 0.5]] }
			]
		});

		const csv = buildForecastBriefingCsv({
			data,
			bins: WEEKLY_BINS,
			selectedDate: '2025-05-01',
			selectedBin: 1,
			cellConsensus: [null, null, null]
		});

		const lines = csv.split('\n');
		expect(lines).toEqual([
			'location,issue_date,status,most_likely_window,most_likely_dates,most_likely_prob_pct,week_1_pct,week_2_pct,week_3_pct,week_4_pct,after_4_weeks_pct',
			'adama,2025-05-01,Active,,,,0,0,0,0,0',
			'Bahir Dar,2025-05-01,Active,After 4 weeks,after May 29,50,5,10,15,20,50',
			'Zema,2025-05-01,Active,Week 2,May 9–May 15,52,10,52,20,10,8'
		]);
	});

	it('uses lat,lon columns for grid points sorted north-to-south then west-to-east', () => {
		const data = makeData({
			issue_dates: ['2025-05-01'],
			points: [
				{ id: '8.5_39.5', lat: 8.5, lon: 39.5, probs: [[0.4, 0.3, 0.2, 0.1, 0]] },
				{ id: '10.0_40.0', lat: 10.0, lon: 40.0, probs: [[0.1, 0.6, 0.2, 0.1, 0]] },
				{ id: '10.0_38.0', lat: 10.0, lon: 38.0, probs: [[0.7, 0.1, 0.1, 0.1, 0]] }
			]
		});

		const csv = buildForecastBriefingCsv({
			data,
			bins: WEEKLY_BINS,
			selectedDate: '2025-05-01',
			selectedBin: 0,
			cellConsensus: [null, null, null]
		});

		const lines = csv.split('\n');
		expect(lines[0]).toBe(
			'lat,lon,issue_date,status,most_likely_window,most_likely_dates,most_likely_prob_pct,week_1_pct,week_2_pct,week_3_pct,week_4_pct,after_4_weeks_pct'
		);
		expect(lines.slice(1)).toEqual([
			'10,38,2025-05-01,Active,Week 1,May 2–May 8,70,70,10,10,10,0',
			'10,40,2025-05-01,Active,Week 2,May 9–May 15,60,10,60,20,10,0',
			'8.5,39.5,2025-05-01,Active,Week 1,May 2–May 8,40,40,30,20,10,0'
		]);
	});

	it('generates daily bin columns day_1_pct..day_28_pct and after_4_weeks_pct', () => {
		const dailyRow = Array.from({ length: 29 }, (_, i) => (i === 4 ? 0.34 : 0));
		const data = makeData({
			issue_dates: ['2025-05-01'],
			points: [{ lat: 12.25, lon: 75.5, probs: [dailyRow] }]
		});

		const csv = buildForecastBriefingCsv({
			data,
			bins: DAILY_BINS,
			selectedDate: '2025-05-01',
			selectedBin: 4,
			cellConsensus: [null]
		});

		const [header, row] = csv.split('\n');
		const cols = header.split(',');
		expect(cols.slice(0, 7)).toEqual([
			'lat',
			'lon',
			'issue_date',
			'status',
			'most_likely_window',
			'most_likely_dates',
			'most_likely_prob_pct'
		]);
		expect(cols[7]).toBe('day_1_pct');
		expect(cols[34]).toBe('day_28_pct');
		expect(cols[35]).toBe('after_4_weeks_pct');
		expect(cols).toHaveLength(36);

		const values = row.split(',');
		expect(values.slice(0, 7)).toEqual([
			'12.25',
			'75.5',
			'2025-05-01',
			'Active',
			'Day 5',
			'May 6',
			'34'
		]);
		expect(values[7 + 4]).toBe('34');
		expect(values[7]).toBe('0');
	});

	it('marks passed-onset rows and clears summary, bin, and delta values using original index after sorting', () => {
		const data = makeData({
			issue_dates: ['2025-06-01', '2025-06-08'],
			points: [
				// Original index 0: Zema — active
				{
					id: 'Zema',
					lat: 9.0,
					lon: 39.0,
					probs: [
						[0.1, 0.2, 0.4, 0.2, 0.1],
						[0.3, 0.4, 0.2, 0.05, 0.05]
					]
				},
				// Original index 1: Adama — passed (consensus Jun 1, issue Jun 8 > Jun 1 + 3)
				{
					id: 'Adama',
					lat: 8.5,
					lon: 39.2,
					probs: [
						[0.8, 0.1, 0.05, 0.05, 0],
						[0.9, 0.05, 0.05, 0, 0]
					]
				}
			]
		});

		const csv = buildForecastBriefingCsv({
			data,
			bins: WEEKLY_BINS,
			selectedDate: '2025-06-08',
			selectedBin: 0,
			cellConsensus: [isoToDay('2025-06-20'), isoToDay('2025-06-01')]
		});

		const lines = csv.split('\n');
		expect(lines[0]).toBe(
			'location,issue_date,status,most_likely_window,most_likely_dates,most_likely_prob_pct,week_1_pct,week_2_pct,week_3_pct,week_4_pct,after_4_weeks_pct,week_1_delta_pct,compared_to_issue_date'
		);
		// Adama sorted first, passed -> empty summary, bins, and delta; compared_to_issue_date still present
		expect(lines[1]).toBe('Adama,2025-06-08,Peak onset window passed,,,,,,,,,,2025-06-01');
		// Zema sorted second, active -> Week 1 of Jun 8 (Jun 9..15) matches Week 2 of Jun 1 (0.20), so 0.30 - 0.20 = +10
		expect(lines[2]).toBe(
			'Zema,2025-06-08,Active,Week 2,Jun 16–Jun 22,40,30,40,20,5,5,+10,2025-06-01'
		);
	});

	it('appends signed positive, negative, zero, and blank (unmatched) deltas on issue index > 0', () => {
		const data = makeData({
			issue_dates: ['2025-05-01', '2025-05-08'],
			points: [
				// Week 1 of May 8 (May 9..15) = Week 2 of May 1 (0.22 -> 0.40 => +18)
				{
					id: 'Alpha',
					lat: 9.0,
					lon: 39.0,
					probs: [
						[0.1, 0.22, 0.3, 0.28, 0.1],
						[0.4, 0.3, 0.15, 0.1, 0.05]
					]
				},
				// Week 1 of May 8 = Week 2 of May 1 (0.42 -> 0.30 => -12)
				{
					id: 'Beta',
					lat: 9.1,
					lon: 39.1,
					probs: [
						[0.1, 0.42, 0.2, 0.18, 0.1],
						[0.3, 0.3, 0.2, 0.1, 0.1]
					]
				},
				// Week 1 of May 8 = Week 2 of May 1 (0.25 -> 0.25 => 0)
				{
					id: 'Gamma',
					lat: 9.2,
					lon: 39.2,
					probs: [
						[0.2, 0.25, 0.25, 0.2, 0.1],
						[0.25, 0.25, 0.25, 0.15, 0.1]
					]
				}
			]
		});

		const csv = buildForecastBriefingCsv({
			data,
			bins: WEEKLY_BINS,
			selectedDate: '2025-05-08',
			selectedBin: 0,
			cellConsensus: [null, null, null]
		});

		const rows = csv
			.split('\n')
			.slice(1)
			.map((line) => line.split(','));
		expect(rows[0].slice(-2)).toEqual(['+18', '2025-05-01']);
		expect(rows[1].slice(-2)).toEqual(['-12', '2025-05-01']);
		expect(rows[2].slice(-2)).toEqual(['0', '2025-05-01']);

		// Selected bin 3 (Week 4 of May 8 = May 30..Jun 5) falls outside May 1's 28-day horizon -> delta is null (empty)
		const week4Csv = buildForecastBriefingCsv({
			data,
			bins: WEEKLY_BINS,
			selectedDate: '2025-05-08',
			selectedBin: 3,
			cellConsensus: [null, null, null]
		});
		const week4Lines = week4Csv.split('\n');
		expect(week4Lines[0]).toContain(',week_4_delta_pct,compared_to_issue_date');
		const week4Rows = week4Lines.slice(1).map((line) => line.split(','));
		expect(week4Rows[0].slice(-2)).toEqual(['', '2025-05-01']);
	});

	it('applies RFC 4180 quoting for commas, double quotes, and newlines', () => {
		const data = makeData({
			issue_dates: ['2025-05-01'],
			points: [
				{ id: 'Addis, Zone 1', lat: 9.0, lon: 38.7, probs: [[0.5, 0.5, 0, 0, 0]] },
				{ id: 'Borena "North"', lat: 5.0, lon: 38.3, probs: [[0.5, 0.5, 0, 0, 0]] },
				{ id: 'Line1\nLine2', lat: 7.0, lon: 38.5, probs: [[0.5, 0.5, 0, 0, 0]] }
			]
		});

		const csv = buildForecastBriefingCsv({
			data,
			bins: WEEKLY_BINS,
			selectedDate: '2025-05-01',
			selectedBin: 0,
			cellConsensus: [null, null, null]
		});

		expect(csv).toContain('"Addis, Zone 1",2025-05-01,Active,Week 1,May 2–May 8,50,50,50,0,0,0');
		expect(csv).toContain('"Borena ""North""",2025-05-01,Active,Week 1,May 2–May 8,50,50,50,0,0,0');
		expect(csv).toContain('"Line1\nLine2",2025-05-01,Active,Week 1,May 2–May 8,50,50,50,0,0,0');
	});
});

describe('forecastBriefingFilename', () => {
	it('slugifies the area name and includes date and resolution', () => {
		expect(forecastBriefingFilename('Oromia, Ethiopia', '2025-05-15', 'weekly')).toBe(
			'oromia-ethiopia-forecast-2025-05-15-weekly.csv'
		);
		expect(forecastBriefingFilename('São Paulo / South', '2025-06-01', 'daily')).toBe(
			'sao-paulo-south-forecast-2025-06-01-daily.csv'
		);
	});

	it('falls back to "onset" when area is null, undefined, or has no alphanumerics', () => {
		expect(forecastBriefingFilename(null, '2025-05-15', 'weekly')).toBe(
			'onset-forecast-2025-05-15-weekly.csv'
		);
		expect(forecastBriefingFilename(undefined, '2025-05-15', 'daily')).toBe(
			'onset-forecast-2025-05-15-daily.csv'
		);
		expect(forecastBriefingFilename('  ---  ', '2025-05-15', 'weekly')).toBe(
			'onset-forecast-2025-05-15-weekly.csv'
		);
	});
});

describe('downloadForecastCsv', () => {
	it('creates a UTF-8 CSV blob, triggers an anchor download, and defers URL revocation', () => {
		vi.useFakeTimers();
		try {
			const createObjectURL = vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:mock-csv');
			const revokeObjectURL = vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {});
			const click = vi.fn();
			const fakeLink = { href: '', download: '', click } as unknown as HTMLAnchorElement;
			vi.spyOn(document, 'createElement').mockReturnValue(fakeLink);

			downloadForecastCsv('ethiopia-forecast-2025-05-15-weekly.csv', 'a,b\n1,2');

			expect(createObjectURL).toHaveBeenCalledTimes(1);
			const blob = createObjectURL.mock.calls[0][0] as Blob;
			expect(blob).toBeInstanceOf(Blob);
			expect(blob.type).toBe('text/csv;charset=utf-8');
			expect(fakeLink.href).toBe('blob:mock-csv');
			expect(fakeLink.download).toBe('ethiopia-forecast-2025-05-15-weekly.csv');
			expect(click).toHaveBeenCalledTimes(1);
			expect(revokeObjectURL).not.toHaveBeenCalled();

			vi.advanceTimersByTime(60_000);
			expect(revokeObjectURL).toHaveBeenCalledWith('blob:mock-csv');
		} finally {
			vi.useRealTimers();
		}
	});
});
