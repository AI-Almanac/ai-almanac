import adapter from '@sveltejs/adapter-static';
import tailwindcss from '@tailwindcss/vite';
import { sveltekit } from '@sveltejs/kit/vite';
import { defineConfig } from 'vitest/config';

export default defineConfig({
	plugins: [
		tailwindcss(),
		sveltekit({
			adapter: adapter({
				// Single-page-app mode: every route loads `index.html`, then
				// client-side routing takes over. Required because the FastAPI
				// backend serves the built bundle from any URL.
				fallback: 'index.html',
				pages: 'build',
				assets: 'build',
				precompress: false,
				strict: true
			})
		})
	],
	resolve: {
		conditions: ['browser']
	},
	server: {
		host: true,
		allowedHosts: ['ai-almanac.org', 'localhost']
	},
	preview: {
		port: 5173
	},
	test: {
		environment: 'node',
		setupFiles: ['./tests/setup.ts'],
		include: ['tests/**/*.test.ts']
	}
});
