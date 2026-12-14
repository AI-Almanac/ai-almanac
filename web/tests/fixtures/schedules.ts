import type { ForecastScheduleOut } from '../../src/lib/api';

export function makeSchedule(overrides: Partial<ForecastScheduleOut> = {}): ForecastScheduleOut {
	return {
		id: 'sched-1',
		user_id: 'user-1',
		workspace_id: 'ws-1',
		name: 'Kiremt 2026 — Ethiopia Blend',
		status: 'active',
		source_forecast_id: null,
		blend_id: 'blend-1',
		model_source_ids: null,
		init_source: 'gfs',
		cadence_kind: 'blend',
		cadence_weekdays: [0, 3],
		cadence_description: 'Follows blend cadence (Mon & Thu), 45-day rollout',
		lead_day: 45,
		season_year: 2026,
		start_date: '2026-05-01',
		end_date: '2026-07-31',
		params: {},
		next_issue_date: '2026-05-14',
		next_due_at: '2026-05-14T04:00:00Z',
		active_job_id: null,
		last_job_id: 'job-123',
		last_run_issue_date: '2026-05-11',
		last_checked_at: null,
		waiting_since: null,
		waiting_reason: null,
		last_error: null,
		consecutive_failures: 0,
		created_at: '2026-05-01T00:00:00Z',
		updated_at: '2026-05-11T05:00:00Z',
		...overrides
	};
}
