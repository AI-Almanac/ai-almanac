// Client-side error capture for the feedback breadcrumb trail. Errors are
// recorded, never swallowed: SvelteKit still shows its error page and the
// console still logs.

import type { ClientCaughtError, HandleClientError } from '@sveltejs/kit/hooks';
import { addBreadcrumb } from '#lib/breadcrumbs.js';

// Uncaught errors and unhandled rejections outside SvelteKit's load/navigation
// lifecycle (event handlers, timers, fire-and-forget promises).
window.addEventListener('error', (event) => {
	addBreadcrumb('error', `Uncaught: ${event.message}`, {
		source: `${event.filename ?? ''}:${event.lineno ?? ''}`,
		stack: event.error instanceof Error ? event.error.stack : undefined
	});
});

window.addEventListener('unhandledrejection', (event) => {
	const reason = event.reason;
	addBreadcrumb(
		'error',
		`Unhandled rejection: ${reason instanceof Error ? reason.message : String(reason)}`,
		{
			stack: reason instanceof Error ? reason.stack : undefined
		}
	);
});

function caughtMessage(caught: ClientCaughtError): string {
	if (caught.kind !== 'unknown') return caught.error.message;
	return caught.error instanceof Error ? caught.error.message : String(caught.error);
}

// Expected errors (`error(404, ...)`, unknown routes) reach this hook too, so
// the trail shows every error page the user saw. Returning nothing keeps
// SvelteKit's default shape for the nearest +error page.
export const handleError: HandleClientError = (caught) => {
	addBreadcrumb('error', `Navigation error: ${caughtMessage(caught)}`, {
		route: caught.event.route?.id ?? caught.event.url.pathname,
		stack: caught.error instanceof Error ? caught.error.stack : undefined
	});
};
