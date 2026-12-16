// Site-wide constants that are not results. Nothing here is a number from the study.

/**
 * Deploy origin of the site, without a trailing slash (for example "https://example.vercel.app").
 * TODO-LEAD: set this once the deploy URL exists. It makes og:image / og:url absolute at build time
 * (vite.config.ts), which LinkedIn and X need to show the share image. While it is empty, the build
 * keeps the relative og.png and prints a warning. Do not guess a URL.
 */
export const SITE_ORIGIN = '';
