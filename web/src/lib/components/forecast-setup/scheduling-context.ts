/**
 * Automatic forecast updates as the surrounding page knows them, shared with the
 * components that show or change schedules instead of being passed down to each.
 */
import { getContext, setContext } from 'svelte';
import type { ForecastScheduleOut } from '#lib/api/forecast-schedules.js';

export interface ForecastScheduling {
	/** Whether the current user can create and manage schedules. */
	readonly enabled: boolean;
	readonly localForecastUnsupported?: boolean;
	readonly schedules: ForecastScheduleOut[];
	/** The workspace new schedules join; null outside a workspace. */
	readonly workspaceId: string | null;
	/** Reads the schedules again after one was created or changed. */
	refresh(): Promise<void>;
	/** Open a newly saved schedule that has no issue to show yet. */
	onCreated?(schedule: ForecastScheduleOut): void;
}

export const LOCAL_FORECAST_WARNING =
	'This computer cannot run live forecasts. Use a Linux machine with a GPU or switch to remote execution.';

export const SCHEDULING_CONTEXT = Symbol('forecast-scheduling');

const UNAVAILABLE: ForecastScheduling = {
	enabled: false,
	schedules: [],
	workspaceId: null,
	refresh: async () => {}
};

export function provideScheduling(scheduling: ForecastScheduling): void {
	setContext(SCHEDULING_CONTEXT, scheduling);
}

/** The page's scheduling, or none when the page does not offer it. */
export function useScheduling(): ForecastScheduling {
	return getContext<ForecastScheduling | undefined>(SCHEDULING_CONTEXT) ?? UNAVAILABLE;
}
