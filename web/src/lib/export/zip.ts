/**
 * Minimal, zero-dependency ZIP archive writer (uncompressed STORE method 0,
 * standard CRC-32, UTF-8 filenames). Produces archives readable by macOS
 * Archive Utility, Windows Explorer, Linux unzip, and Python zipfile.
 */

export type ZipEntry = {
	name: string;
	data: Uint8Array | string;
};

const UTF8_FLAG = 0x0800;
const encoder = new TextEncoder();

const CRC_TABLE = (() => {
	const table = new Uint32Array(256);
	for (let i = 0; i < 256; i++) {
		let c = i;
		for (let k = 0; k < 8; k++) {
			c = (c & 1) !== 0 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
		}
		table[i] = c >>> 0;
	}
	return table;
})();

export function crc32(bytes: Uint8Array): number {
	let crc = 0xffffffff;
	for (let i = 0; i < bytes.length; i++) {
		crc = CRC_TABLE[(crc ^ bytes[i]) & 0xff] ^ (crc >>> 8);
	}
	return (crc ^ 0xffffffff) >>> 0;
}

function dosTimestamp(now: Date): { time: number; date: number } {
	const year = Math.max(1980, Math.min(2107, now.getUTCFullYear()));
	const time =
		((now.getUTCHours() & 0x1f) << 11) |
		((now.getUTCMinutes() & 0x3f) << 5) |
		((now.getUTCSeconds() >> 1) & 0x1f);
	const date =
		(((year - 1980) & 0x7f) << 9) |
		(((now.getUTCMonth() + 1) & 0x0f) << 5) |
		(now.getUTCDate() & 0x1f);
	return { time, date };
}

export function buildZip(entries: ZipEntry[], now = new Date()): Uint8Array {
	const { time, date } = dosTimestamp(now);
	const prepared = entries.map((entry) => {
		const nameBytes = encoder.encode(entry.name);
		const body = typeof entry.data === 'string' ? encoder.encode(entry.data) : entry.data;
		return { nameBytes, body, crc: crc32(body), offset: 0 };
	});

	let offset = 0;
	for (const item of prepared) {
		item.offset = offset;
		offset += 30 + item.nameBytes.length + item.body.length;
	}
	const centralStart = offset;
	let centralSize = 0;
	for (const item of prepared) {
		centralSize += 46 + item.nameBytes.length;
	}

	const out = new Uint8Array(centralStart + centralSize + 22);
	const view = new DataView(out.buffer);

	for (const item of prepared) {
		let p = item.offset;
		view.setUint32(p, 0x04034b50, true);
		view.setUint16(p + 4, 20, true);
		view.setUint16(p + 6, UTF8_FLAG, true);
		view.setUint16(p + 8, 0, true); // STORE
		view.setUint16(p + 10, time, true);
		view.setUint16(p + 12, date, true);
		view.setUint32(p + 14, item.crc, true);
		view.setUint32(p + 18, item.body.length, true);
		view.setUint32(p + 22, item.body.length, true);
		view.setUint16(p + 26, item.nameBytes.length, true);
		view.setUint16(p + 28, 0, true);
		p += 30;
		out.set(item.nameBytes, p);
		p += item.nameBytes.length;
		out.set(item.body, p);
	}

	let cp = centralStart;
	for (const item of prepared) {
		view.setUint32(cp, 0x02014b50, true);
		view.setUint16(cp + 4, 20, true);
		view.setUint16(cp + 6, 20, true);
		view.setUint16(cp + 8, UTF8_FLAG, true);
		view.setUint16(cp + 10, 0, true);
		view.setUint16(cp + 12, time, true);
		view.setUint16(cp + 14, date, true);
		view.setUint32(cp + 16, item.crc, true);
		view.setUint32(cp + 20, item.body.length, true);
		view.setUint32(cp + 24, item.body.length, true);
		view.setUint16(cp + 28, item.nameBytes.length, true);
		view.setUint16(cp + 30, 0, true);
		view.setUint16(cp + 32, 0, true);
		view.setUint16(cp + 34, 0, true);
		view.setUint16(cp + 36, 0, true);
		view.setUint32(cp + 38, 0, true);
		view.setUint32(cp + 42, item.offset, true);
		out.set(item.nameBytes, cp + 46);
		cp += 46 + item.nameBytes.length;
	}

	view.setUint32(cp, 0x06054b50, true);
	view.setUint16(cp + 4, 0, true);
	view.setUint16(cp + 6, 0, true);
	view.setUint16(cp + 8, prepared.length, true);
	view.setUint16(cp + 10, prepared.length, true);
	view.setUint32(cp + 12, centralSize, true);
	view.setUint32(cp + 16, centralStart, true);
	view.setUint16(cp + 20, 0, true);

	return out;
}
