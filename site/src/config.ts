// Site-wide constants that are not results. Nothing here is a number from the study.

/**
 * Deploy origin of the site, without a trailing slash (for example "https://example.vercel.app").
 * It makes og:image / og:url absolute at build time (vite.config.ts), which LinkedIn and X need to show
 * the share image. If it is emptied, the build keeps the relative og.png and prints a warning.
 */
export const SITE_ORIGIN = 'https://one-mind-lac.vercel.app';
