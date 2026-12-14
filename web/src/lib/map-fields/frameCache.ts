/**
 * Keeps recently read frames in memory up to a byte budget. A global grid's frames
 * are tens of megabytes each, so a count of frames says little about memory; the
 * least recently used frames go first once the budget is spent.
 */

export type FrameCache<T> = {
	/** The cached value for a key, or the one `load` starts reading. */
	get(key: string, load: () => Promise<T>): Promise<T>;
};

/** A frame read or being read; `bytes` is unknown until it has loaded. */
type Entry<T> = { promise: Promise<T>; bytes?: number };

export function frameCache<T>(budgetBytes: number, bytesOf: (value: T) => number): FrameCache<T> {
	// Map order is recency order: a hit moves its key to the end.
	const entries = new Map<string, Entry<T>>();
	let total = 0;

	function forget(key: string): void {
		total -= entries.get(key)?.bytes ?? 0;
		entries.delete(key);
	}

	function markUsed(key: string, entry: Entry<T>): void {
		entries.delete(key);
		entries.set(key, entry);
	}

	// Frames still loading have no size yet and are never evicted.
	function evictBeyondBudget(keep: string): void {
		for (const [key, entry] of entries) {
			if (total <= budgetBytes) return;
			if (key !== keep && entry.bytes !== undefined) forget(key);
		}
	}

	function settle(key: string, entry: Entry<T>, value: T): void {
		if (entries.get(key) !== entry) return;
		entry.bytes = bytesOf(value);
		total += entry.bytes;
		evictBeyondBudget(key);
	}

	return {
		get(key, load) {
			const cached = entries.get(key);
			if (cached) {
				markUsed(key, cached);
				return cached.promise;
			}
			const entry: Entry<T> = { promise: load() };
			entries.set(key, entry);
			entry.promise.then(
				(value) => settle(key, entry, value),
				() => {
					if (entries.get(key) === entry) forget(key);
				}
			);
			return entry.promise;
		}
	};
}
