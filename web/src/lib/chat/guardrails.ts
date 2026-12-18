import type { ChatMessage, GuardrailNotice } from '#lib/api/index.js';

/**
 * Each page draft has one current validation. Workspace proposals are independent,
 * so later proposals cannot clear an earlier run's warnings.
 */
export function currentGuardrails(
	turns: ChatMessage[],
	workspace = false
): Map<string, GuardrailNotice[]> {
	const latest = new Map<string, { turnId: string; notice: GuardrailNotice }>();
	for (const turn of turns) {
		for (const notice of turn.guardrails ?? []) {
			const key = workspace
				? `${turn.id}:${notice.tool_call_id ?? notice.config_kind}`
				: (notice.config_kind ?? 'config');
			latest.set(key, { turnId: turn.id, notice });
		}
	}
	const byTurn = new Map<string, GuardrailNotice[]>();
	for (const { turnId, notice } of latest.values()) {
		if (!notice.errors.length && !notice.warnings.length) continue;
		byTurn.set(turnId, [...(byTurn.get(turnId) ?? []), notice]);
	}
	return byTurn;
}
