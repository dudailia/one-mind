# Deviations and disclosures

Anything that departs from `PREREGISTRATION.md`, or that a reader should know about the order in which things were done.

## Before the pre-registration lock
- **2026-12-16, engine development (Phase 1/2).** While sanity-checking the open-loop replay and the N_eff code, the
  lead computed pool C's N_eff on a single 3000-step test tape (seed 101): normalized N_eff 0.49 / 0.34 / 0.17 at bin
  sizes 1 / 10 / 50 steps. Pool C had already been committed (commit 7bac260), so its bots could not be tuned on this.
  The pre-registered bin size (10 steps) was chosen after seeing these three numbers; the reason for choosing it is
  statistical (enough bins per bot for an unbiased participation ratio; a 10-step bin absorbs one-step timing noise),
  and the paper reports bin sizes 1 and 50 as sensitivity analyses. No behavior of pools P or N was looked at before the lock.
  From this point on, runner scripts were tested only on throwaway dummy bots until the lock.
