import { almanacSections } from '#lib/almanac/catalog.js';

export type GuidePage = {
	title: string;
	description: string;
	href: string;
	count?: number;
};

export type GuideGroup = {
	title: string;
	pages: GuidePage[];
};

export const GUIDE_ROOT = '/guide';

export const guideGroups: GuideGroup[] = [
	{
		title: 'Bring your own forecasts',
		pages: [
			{
				title: 'Structure your files',
				description: 'How forecast and observation files need to be laid out to be scored.',
				href: `${GUIDE_ROOT}/forecast-files`
			},
			{
				title: 'Add your data',
				description: 'Where your files can live, how to register them, and how to fix errors.',
				href: `${GUIDE_ROOT}/add-data`
			}
		]
	},
	{
		title: 'Reference',
		pages: almanacSections.map(({ title, description, href, count }) => ({
			title,
			description,
			href,
			count
		}))
	}
];

/** Whether `href` is the guide page being shown, or the section it belongs to. */
export function isCurrentGuidePage(pathname: string, href: string): boolean {
	const path = pathname.replace(/\/+$/, '');
	return path === href || path.startsWith(`${href}/`);
}

/** Where an old Almanac address lives now that the reference pages are part of the guide. */
export function guidePathForAlmanac(rest: string): string {
	const trimmed = rest.replace(/^\/+|\/+$/g, '');
	return trimmed ? `${GUIDE_ROOT}/${trimmed}` : GUIDE_ROOT;
}
