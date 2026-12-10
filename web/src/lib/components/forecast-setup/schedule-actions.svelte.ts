/**
 * The actions a schedule card offers (update now, pause or resume, delete),
 * with the busy flag and the outcome message they share.
 */
import {
	deleteForecastSchedule,
	failureMessage,
	runForecastScheduleNow,
	updateForecastSchedule,
	type ForecastScheduleOut
} from '#lib/api/index.js';

export type ScheduleFeedback = { tone: 'info' | 'warn' | 'error'; message: string };

export type ScheduleActionsOptions = {
	/** Called after an action succeeds, e.g. to read the schedules again. */
	onChanged?: () => void | Promise<void>;
	/** Asks the user to confirm a deletion. */
	confirm?: (question: string) => boolean;
};

const askUser = (question: string) => typeof confirm !== 'function' || confirm(question);

export function deleteQuestion(schedule: Pick<ForecastScheduleOut, 'name'>): string {
	return `Delete schedule "${schedule.name}"? Existing forecast runs will be kept, and no further automatic updates will run.`;
}

export class ScheduleActions {
	busy = $state(false);
	feedback = $state<ScheduleFeedback | null>(null);

	readonly #schedule: () => ForecastScheduleOut;
	readonly #onChanged: () => void | Promise<void>;
	readonly #confirm: (question: string) => boolean;

	constructor(schedule: () => ForecastScheduleOut, options: ScheduleActionsOptions = {}) {
		this.#schedule = schedule;
		this.#onChanged = options.onChanged ?? (() => {});
		this.#confirm = options.confirm ?? askUser;
	}

	/** Starts a forecast update for the next issue date; `force` skips the init-data check. */
	runNow(force = false): Promise<boolean> {
		const { id, active_job_id } = this.#schedule();
		if (active_job_id) return Promise.resolve(false);
		return this.#perform('warn', async () => {
			await runForecastScheduleNow(id, force);
			return 'Forecast update started.';
		});
	}

	togglePause(): Promise<boolean> {
		const { id, status } = this.#schedule();
		return this.#perform('error', async () => {
			await updateForecastSchedule(id, { status: status === 'paused' ? 'active' : 'paused' });
			return null;
		});
	}

	/** Resolves true once the schedule is gone; false when the user changed their mind or it failed. */
	remove(): Promise<boolean> {
		const schedule = this.#schedule();
		if (this.busy || !this.#confirm(deleteQuestion(schedule))) return Promise.resolve(false);
		return this.#perform('error', async () => {
			await deleteForecastSchedule(schedule.id);
			return null;
		});
	}

	async #perform(
		failureTone: ScheduleFeedback['tone'],
		action: () => Promise<string | null>
	): Promise<boolean> {
		if (this.busy) return false;
		this.busy = true;
		this.feedback = null;
		try {
			const message = await action();
			if (message) this.feedback = { tone: 'info', message };
			await this.#onChanged();
			return true;
		} catch (err) {
			this.feedback = { tone: failureTone, message: failureMessage(err) };
			return false;
		} finally {
			this.busy = false;
		}
	}
}
