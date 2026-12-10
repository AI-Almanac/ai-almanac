import { failureMessage } from '#lib/api/core.js';

/** A load's outcome: its value, or why it failed in plain words. */
export type Settled<T> = { value: T; error: null } | { value: null; error: string };

/**
 * Runs `load` once `ms` pass without another call, and hands its outcome to
 * `settle` unless cancelled first. Returns the cancel, for an $effect to clean up with.
 */
export function debouncedLoad<T>(
	load: () => Promise<T>,
	settle: (outcome: Settled<T>) => void,
	ms = 250
): () => void {
	let cancelled = false;
	const timer = setTimeout(async () => {
		let outcome: Settled<T>;
		try {
			outcome = { value: await load(), error: null };
		} catch (err) {
			outcome = { value: null, error: failureMessage(err) };
		}
		if (!cancelled) settle(outcome);
	}, ms);
	return () => {
		cancelled = true;
		clearTimeout(timer);
	};
}
