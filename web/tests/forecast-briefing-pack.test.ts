import { afterEach, describe, expect, it, vi } from 'vitest';
import type { BlendForecastData } from '../src/lib/api';
import { crc32 } from '../src/lib/export/zip';
import { WEEKLY_BINS, isoToDay } from '../src/lib/onset';
import {
	buildBriefingHtml,
	buildBriefingMetadata,
	buildBriefingPackZip,
	buildBriefingSummary,
	downloadBriefingPackZip,
	forecastBriefingPackFilename,
	type BriefingPackArgs
} from '../src/lib/components/metric-map/forecastBriefingPack';
import { buildForecastBriefingCsv } from '../src/lib/components/metric-map/forecastBriefingCsv';

function makeData(
	partial: Pick<BlendForecastData, 'issue_dates' | 'points'> &
		Partial<Omit<BlendForecastData, 'issue_dates' | 'points'>>
): BlendForecastData {
	return {
		onset_threshold: 20,
		region_id: 'ethiopia',
		region_name: 'Ethiopia',
		onset_definition: null,
		available_views: [{ model: 'weekly_model', resolution: 'weekly' }],
		...partial
	};
}

function parseStoreZip(bytes: Uint8Array): Map<string, Uint8Array> {
	const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
	const decoder = new TextDecoder();
	const eocdOffset = bytes.length - 22;
	expect(view.getUint32(eocdOffset, true)).toBe(0x06054b50);
	const count = view.getUint16(eocdOffset + 10, true);
	const centralStart = view.getUint32(eocdOffset + 16, true);

	const files = new Map<string, Uint8Array>();
	let cp = centralStart;
	for (let i = 0; i < count; i++) {
		expect(view.getUint32(cp, true)).toBe(0x02014b50);
		const expectedCrc = view.getUint32(cp + 16, true);
		const size = view.getUint32(cp + 24, true);
		const nameLen = view.getUint16(cp + 28, true);
		const localOffset = view.getUint32(cp + 42, true);
		const name = decoder.decode(bytes.subarray(cp + 46, cp + 46 + nameLen));

		expect(view.getUint32(localOffset, true)).toBe(0x04034b50);
		const localNameLen = view.getUint16(localOffset + 26, true);
		const bodyStart = localOffset + 30 + localNameLen;
		const body = bytes.subarray(bodyStart, bodyStart + size);
		expect(crc32(body)).toBe(expectedCrc);
		files.set(name, body);
		cp += 46 + nameLen;
	}
	return files;
}

afterEach(() => {
	vi.restoreAllMocks();
});

describe('buildBriefingSummary', () => {
	it('computes active/passed counts, window distribution, and top 5 shifts ordered by magnitude', () => {
		const data = makeData({
			issue_dates: ['2025-05-01', '2025-05-08'],
			points: [
				// 0: Passed location — must be excluded from active, distribution, and topShifts
				{
					id: 'PassedZone',
					lat: 8.0,
					lon: 38.0,
					probs: [
						[0.1, 0.1, 0.3, 0.3, 0.2],
						[0.95, 0.05, 0, 0, 0]
					]
				},
				// 1: Zero probabilities — active, excluded from distribution, delta -0.10
				{
					id: 'Quiet',
					lat: 8.1,
					lon: 38.1,
					probs: [
						[0.1, 0.1, 0.3, 0.3, 0.2],
						[0, 0, 0, 0, 0]
					]
				},
				// 2: Week 1 peak, Week 1 delta = 0.55 - 0.15 = +0.40
				{
					id: 'Alpha',
					lat: 9.0,
					lon: 39.0,
					probs: [
						[0.1, 0.15, 0.35, 0.2, 0.2],
						[0.55, 0.2, 0.1, 0.1, 0.05]
					]
				},
				// 3: Week 2 peak, Week 1 delta = 0.10 - 0.45 = -0.35
				{
					id: 'Beta',
					lat: 9.1,
					lon: 39.1,
					probs: [
						[0.1, 0.45, 0.25, 0.1, 0.1],
						[0.1, 0.5, 0.2, 0.1, 0.1]
					]
				},
				// 4: Week 1 peak, Week 1 delta = 0.45 - 0.20 = +0.25
				{
					id: 'Gamma',
					lat: 9.2,
					lon: 39.2,
					probs: [
						[0.1, 0.2, 0.3, 0.2, 0.2],
						[0.45, 0.25, 0.15, 0.1, 0.05]
					]
				},
				// 5: Week 2 peak, Week 1 delta = 0.22 - 0.40 = -0.18
				{
					id: 'Delta',
					lat: 9.3,
					lon: 39.3,
					probs: [
						[0.1, 0.4, 0.2, 0.2, 0.1],
						[0.22, 0.48, 0.15, 0.1, 0.05]
					]
				},
				// 6: After 4 weeks peak, Week 1 delta = 0.20 - 0.08 = +0.12
				{
					id: 'Epsilon',
					lat: 9.4,
					lon: 39.4,
					probs: [
						[0.1, 0.08, 0.12, 0.2, 0.5],
						[0.2, 0.1, 0.1, 0.1, 0.5]
					]
				},
				// 7: Zero-rounded delta (0.204 - 0.20 = +0.004 -> rounds to 0%) — excluded from topShifts
				{
					id: 'TinyShift',
					lat: 9.5,
					lon: 39.5,
					probs: [
						[0.1, 0.2, 0.3, 0.2, 0.2],
						[0.204, 0.4, 0.2, 0.1, 0.096]
					]
				}
			]
		});

		const summary = buildBriefingSummary({
			data,
			bins: WEEKLY_BINS,
			selectedDate: '2025-05-08',
			selectedBin: 0,
			cellConsensus: [
				isoToDay('2025-05-01'), // Passed (May 8 > May 1 + 3)
				null,
				isoToDay('2025-05-20'),
				null,
				null,
				null,
				null,
				null
			]
		});

		expect(summary.totalLocations).toBe(8);
		expect(summary.passedLocations).toBe(1);
		expect(summary.activeLocations).toBe(7);
		expect(summary.prevDate).toBe('2025-05-01');

		expect(summary.windowDistribution).toEqual([
			{ label: 'Week 1', dates: 'May 9–May 15', count: 2 },
			{ label: 'Week 2', dates: 'May 16–May 22', count: 3 },
			{ label: 'After 4 weeks', dates: 'after Jun 5', count: 1 }
		]);

		// Top 5 shifts by |delta|: Alpha (+40%), Beta (-35%), Gamma (+25%), Delta (-18%), Epsilon (+12%).
		// Quiet (-10%) is 6th and dropped; TinyShift (+0.4%) and PassedZone are excluded.
		expect(summary.topShifts.map((s) => s.location)).toEqual([
			'Alpha',
			'Beta',
			'Gamma',
			'Delta',
			'Epsilon'
		]);
		expect(summary.topShifts[0]).toEqual({
			location: 'Alpha',
			current: 0.55,
			previous: 0.15,
			delta: expect.closeTo(0.4, 6)
		});
		expect(summary.topShifts[1].delta).toBeCloseTo(-0.35, 6);
	});

	it('returns empty topShifts for "After 4 weeks" bin or when on the first issue date', () => {
		const data = makeData({
			issue_dates: ['2025-05-01', '2025-05-08'],
			points: [
				{
					id: 'Alpha',
					lat: 9.0,
					lon: 39.0,
					probs: [
						[0.1, 0.2, 0.2, 0.2, 0.3],
						[0.5, 0.1, 0.1, 0.1, 0.2]
					]
				}
			]
		});

		const laterSummary = buildBriefingSummary({
			data,
			bins: WEEKLY_BINS,
			selectedDate: '2025-05-08',
			selectedBin: WEEKLY_BINS.laterIndex,
			cellConsensus: [null]
		});
		expect(laterSummary.prevDate).toBe('2025-05-01');
		expect(laterSummary.topShifts).toEqual([]);

		const firstDateSummary = buildBriefingSummary({
			data,
			bins: WEEKLY_BINS,
			selectedDate: '2025-05-01',
			selectedBin: 0,
			cellConsensus: [null]
		});
		expect(firstDateSummary.prevDate).toBeNull();
		expect(firstDateSummary.topShifts).toEqual([]);
	});

	it('formats grid coordinates as "lat, lon" when points do not use named areas', () => {
		const data = makeData({
			issue_dates: ['2025-05-01', '2025-05-08'],
			points: [
				{
					id: '9.5_39.25',
					lat: 9.5,
					lon: 39.25,
					probs: [
						[0.1, 0.2, 0.3, 0.2, 0.2],
						[0.5, 0.2, 0.1, 0.1, 0.1]
					]
				}
			]
		});

		const summary = buildBriefingSummary({
			data,
			bins: WEEKLY_BINS,
			selectedDate: '2025-05-08',
			selectedBin: 0,
			cellConsensus: [null]
		});

		expect(summary.topShifts).toEqual([
			{
				location: '9.50, 39.25',
				current: 0.5,
				previous: 0.2,
				delta: expect.closeTo(0.3, 6)
			}
		]);
	});
});

describe('buildBriefingHtml', () => {
	it('escapes HTML special characters in title, subtitle, and location names to prevent XSS', () => {
		const data = makeData({
			issue_dates: ['2025-05-01', '2025-05-08'],
			points: [
				{
					id: 'Oromia <script>alert("xss")</script> & \'East\'',
					lat: 9.0,
					lon: 39.0,
					probs: [
						[0.1, 0.2, 0.3, 0.2, 0.2],
						[0.6, 0.15, 0.1, 0.1, 0.05]
					]
				}
			]
		});

		const html = buildBriefingHtml({
			data,
			bins: WEEKLY_BINS,
			selectedDate: '2025-05-08',
			selectedBin: 0,
			cellConsensus: [null],
			title: '<script>evil()</script> & "Onset"',
			subtitle: "Region 'A' > <img src=x onerror=alert(1)>",
			area: 'Ethiopia',
			resolution: 'weekly',
			blendModel: 'weekly_model',
			colorMode: 'window',
			exportedAt: new Date('2025-05-08T12:30:00Z')
		});

		expect(html.startsWith('<!doctype html>')).toBe(true);
		expect(html).toContain('@media print');
		expect(html).toContain('src="map.png"');
		expect(html).toContain('forecast.csv');
		expect(html).toContain('bulletin.html');
		expect(html).not.toContain('<script>');
		expect(html).not.toContain('<img src=x');
		expect(html).toContain('&lt;script&gt;evil()&lt;/script&gt; &amp; &quot;Onset&quot;');
		expect(html).toContain('Region &#39;A&#39; &gt; &lt;img src=x onerror=alert(1)&gt;');
		expect(html).toContain(
			'Oromia &lt;script&gt;alert(&quot;xss&quot;)&lt;/script&gt; &amp; &#39;East&#39;'
		);
	});

	it('truncates active location preview at 40 rows and omits onset threshold when null', () => {
		const points = Array.from({ length: 45 }, (_, i) => ({
			id: `District ${String(i + 1).padStart(2, '0')}`,
			lat: 8 + i * 0.1,
			lon: 38,
			probs: [[0.5, 0.2, 0.1, 0.1, 0.1]]
		}));
		const data = makeData({
			onset_threshold: null,
			issue_dates: ['2025-05-01'],
			points
		});

		const html = buildBriefingHtml({
			data,
			bins: WEEKLY_BINS,
			selectedDate: '2025-05-01',
			selectedBin: 0,
			cellConsensus: points.map(() => null),
			title: 'Ethiopia Onset',
			subtitle: 'Weekly forecast',
			area: 'Ethiopia',
			resolution: 'weekly',
			blendModel: 'weekly_model',
			colorMode: 'window',
			exportedAt: new Date('2025-05-01T08:00:00Z')
		});

		expect(html).not.toContain('Onset threshold');
		expect(html).toContain('Showing first 40 of 45 active locations');
		expect(html).toContain('District 40');
		expect(html).not.toContain('District 41');
	});
});

describe('buildBriefingMetadata & buildBriefingPackZip', () => {
	it('builds a valid ZIP containing bulletin.html, map.png, forecast.csv, and metadata.json with exact round-trip', () => {
		const pngBytes = new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 0x00, 0x01]);
		const exportedAt = new Date('2025-05-08T14:15:00.000Z');
		const data = makeData({
			issue_dates: ['2025-05-01', '2025-05-08'],
			points: [
				{
					id: 'Adama',
					lat: 8.5,
					lon: 39.2,
					probs: [
						[0.1, 0.25, 0.3, 0.2, 0.15],
						[0.45, 0.25, 0.15, 0.1, 0.05]
					]
				},
				{
					id: 'Jimma',
					lat: 7.7,
					lon: 36.8,
					probs: [
						[0.8, 0.1, 0.05, 0.05, 0],
						[0.9, 0.05, 0.05, 0, 0]
					]
				}
			]
		});

		const args: BriefingPackArgs = {
			data,
			bins: WEEKLY_BINS,
			selectedDate: '2025-05-08',
			selectedBin: 0,
			cellConsensus: [isoToDay('2025-05-20'), isoToDay('2025-05-01')],
			title: 'Ethiopia rainy season onset',
			subtitle: 'Issued May 8, 2025',
			area: 'Ethiopia',
			resolution: 'weekly',
			blendModel: 'weekly_model',
			colorMode: 'window',
			mapPngBytes: pngBytes,
			exportedAt
		};

		const zipBytes = buildBriefingPackZip(args);
		const files = parseStoreZip(zipBytes);
		const decoder = new TextDecoder();

		expect([...files.keys()]).toEqual([
			'bulletin.html',
			'map.png',
			'forecast.csv',
			'metadata.json'
		]);

		expect([...(files.get('map.png') ?? [])]).toEqual([...pngBytes]);

		const expectedCsv = buildForecastBriefingCsv({
			data: args.data,
			bins: args.bins,
			selectedDate: args.selectedDate,
			selectedBin: args.selectedBin,
			cellConsensus: args.cellConsensus
		});
		expect(decoder.decode(files.get('forecast.csv'))).toBe(expectedCsv);

		const expectedHtml = buildBriefingHtml(args);
		expect(decoder.decode(files.get('bulletin.html'))).toBe(expectedHtml);

		const parsedMeta = JSON.parse(decoder.decode(files.get('metadata.json')));
		expect(parsedMeta).toEqual(buildBriefingMetadata(args));
		expect(parsedMeta).toEqual({
			area: 'Ethiopia',
			title: 'Ethiopia rainy season onset',
			subtitle: 'Issued May 8, 2025',
			issue_date: '2025-05-08',
			compared_to_issue_date: '2025-05-01',
			resolution: 'weekly',
			blend_model: 'weekly_model',
			color_mode: 'window',
			selected_window: 'Week 1',
			onset_threshold_mm: 20,
			total_locations: 2,
			active_locations: 1,
			passed_locations: 1,
			exported_at: '2025-05-08T14:15:00.000Z',
			files: ['bulletin.html', 'map.png', 'forecast.csv', 'metadata.json']
		});
	});
});

describe('forecastBriefingPackFilename', () => {
	it('slugifies area names and falls back to "onset"', () => {
		expect(forecastBriefingPackFilename('Oromia, Ethiopia', '2025-05-15', 'weekly')).toBe(
			'oromia-ethiopia-briefing-pack-2025-05-15-weekly.zip'
		);
		expect(forecastBriefingPackFilename('São Paulo / South', '2025-06-01', 'daily')).toBe(
			'sao-paulo-south-briefing-pack-2025-06-01-daily.zip'
		);
		expect(forecastBriefingPackFilename(null, '2025-05-15', 'weekly')).toBe(
			'onset-briefing-pack-2025-05-15-weekly.zip'
		);
		expect(forecastBriefingPackFilename(undefined, '2025-05-15', 'daily')).toBe(
			'onset-briefing-pack-2025-05-15-daily.zip'
		);
		expect(forecastBriefingPackFilename('  ---  ', '2025-05-15', 'weekly')).toBe(
			'onset-briefing-pack-2025-05-15-weekly.zip'
		);
	});
});

describe('downloadBriefingPackZip', () => {
	it('creates a ZIP blob, triggers an anchor download, and defers URL revocation', () => {
		vi.useFakeTimers();
		try {
			const createObjectURL = vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:mock-zip');
			const revokeObjectURL = vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {});
			const click = vi.fn();
			const fakeLink = { href: '', download: '', click } as unknown as HTMLAnchorElement;
			vi.spyOn(document, 'createElement').mockReturnValue(fakeLink);

			downloadBriefingPackZip(
				'ethiopia-briefing-pack-2025-05-15-weekly.zip',
				new Uint8Array([0x50, 0x4b, 0x05, 0x06])
			);

			expect(createObjectURL).toHaveBeenCalledTimes(1);
			const blob = createObjectURL.mock.calls[0][0] as Blob;
			expect(blob).toBeInstanceOf(Blob);
			expect(blob.type).toBe('application/zip');
			expect(fakeLink.href).toBe('blob:mock-zip');
			expect(fakeLink.download).toBe('ethiopia-briefing-pack-2025-05-15-weekly.zip');
			expect(click).toHaveBeenCalledTimes(1);
			expect(revokeObjectURL).not.toHaveBeenCalled();

			vi.advanceTimersByTime(60_000);
			expect(revokeObjectURL).toHaveBeenCalledWith('blob:mock-zip');
		} finally {
			vi.useRealTimers();
		}
	});
});
