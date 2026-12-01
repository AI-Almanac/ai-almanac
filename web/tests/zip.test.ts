import { describe, expect, it } from 'vitest';
import { buildZip, crc32 } from '../src/lib/export/zip';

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

describe('ZIP archive writer', () => {
	it('computes the standard IEEE 802.3 CRC-32 check value', () => {
		expect(crc32(new TextEncoder().encode('123456789'))).toBe(0xcbf43926);
	});

	it('packs text, UTF-8 filenames, and binary blobs with valid headers and CRCs', () => {
		const pngStub = new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]);
		const archive = buildZip(
			[
				{ name: 'forecast.csv', data: 'location,week_1_pct\nKitui,52' },
				{ name: 'map.png', data: pngStub },
				{ name: 'résumé.json', data: '{"ok":true}' }
			],
			new Date('2026-11-26T12:00:00Z')
		);

		const files = parseStoreZip(archive);
		expect([...files.keys()]).toEqual(['forecast.csv', 'map.png', 'résumé.json']);
		expect(new TextDecoder().decode(files.get('forecast.csv'))).toBe(
			'location,week_1_pct\nKitui,52'
		);
		expect([...(files.get('map.png') ?? [])]).toEqual([...pngStub]);
		expect(new TextDecoder().decode(files.get('résumé.json'))).toBe('{"ok":true}');
	});
});
