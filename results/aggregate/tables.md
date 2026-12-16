# ONE MIND — results tables

Generated 2026-12-16T10:14:32+00:00 by scripts/aggregate.py. Run ids: E1 `e1-main`, E2 `e2-main`. Model: `['claude-haiku-5-5', 'claude-opus-5-5']`. Pre-registration commit: `0a1b797faa9dec5c411a07f1c2e87adf88909f78`.

## Pools

| pool | generated | valid | failed |
|---|---|---|---|
| P | 40 | 40 | 0 |
| N | 40 | 40 | 0 |
| C | 40 | 40 | 0 |

## E1 — effective number of minds (bin 10 steps, 30 tapes x 5000 steps, 10000 paired bootstrap resamples over tapes)

| pool | bots included | N_eff | 95% CI | N_eff / n | 95% CI | mean pairwise corr | shuffled-null N_eff/n |
|---|---|---|---|---|---|---|---|
| P | 36 | 26.99 | [25.979, 27.074] | 0.750 | [0.741, 0.752] | 0.013 | 0.998 |
| N | 40 | 3.63 | [3.537, 3.727] | 0.091 | [0.088, 0.093] | 0.490 | 0.996 |
| C | 40 | 14.59 | [14.302, 14.849] | 0.365 | [0.358, 0.371] | 0.018 | 0.997 |

| difference in N_eff/n | point | 95% CI |
|---|---|---|
| C-P | -0.385 | [-0.389, -0.375] |
| P-N | 0.659 | [0.650, 0.662] |
| C-N | 0.274 | [0.266, 0.281] |

Pre-registered verdicts:

- **H1**: opposite — supported if the 95% CI of (C - P) in N_eff/n lies entirely above 0; 'opposite' if entirely below 0; else 'no difference detected'; 95% CI [-0.389, -0.375]; Bonferroni (4 tests) CI [-0.391, -0.373]
- **H2**: contradicted (direction: P more diverse than N) — equivalence form: supported if the 95% CI upper bound of (P - N) in N_eff/n is below the margin 0.05; contradicted if the lower bound is at or above 0.05; else inconclusive; 95% CI [0.650, 0.662]; Bonferroni (4 tests) CI [0.647, 0.663]

Pre-registered sensitivity (bin1; does not change the verdicts): P N_eff/n 0.914 [0.911, 0.916]; N N_eff/n 0.062 [0.061, 0.062]; C N_eff/n 0.503 [0.498, 0.508]; C-P -0.412 [-0.416, -0.406]; P-N 0.853 [0.849, 0.854]; C-N 0.441 [0.436, 0.446]

Pre-registered sensitivity (bin50; does not change the verdicts): P N_eff/n 0.547 [0.524, 0.556]; N N_eff/n 0.102 [0.098, 0.107]; C N_eff/n 0.213 [0.206, 0.220]; C-P -0.333 [-0.345, -0.310]; P-N 0.445 [0.420, 0.455]; C-N 0.111 [0.103, 0.119]

Pre-registered sensitivity (active_only; does not change the verdicts): P N_eff/n 0.710 [0.702, 0.716]; N N_eff/n 0.091 [0.088, 0.093]; C N_eff/n 0.340 [0.333, 0.347]; C-P -0.370 [-0.376, -0.362]; P-N 0.619 [0.611, 0.626]; C-N 0.249 [0.242, 0.257]

Pre-registered sensitivity (drop_mostly_disabled; does not change the verdicts): P N_eff/n 0.750 [0.741, 0.752]; N N_eff/n 0.091 [0.088, 0.093]; C N_eff/n 0.365 [0.358, 0.371]; C-P -0.385 [-0.389, -0.375]; P-N 0.659 [0.650, 0.662]; C-N 0.274 [0.266, 0.281]

## E2 — crash amplification (50 paired seeds; shock {'step': 1500, 'total_qty': 2000, 'duration': 100})

| market | mean max abs(mid-F)/F | median | median recovery (steps) | censored | mean excess over no-shock twin |
|---|---|---|---|---|---|
| P | 0.1646 | 0.1145 | 182 | 0 | 0.1481 |
| C | 0.0230 | 0.0224 | 153 | 1 | 0.0055 |
| N | 0.0294 | 0.0309 | 139 | 16 | 0.0068 |
| none | 0.0148 | 0.0140 | 184 | 3 | 0.0070 |

| comparison | metric | mean difference | 95% CI |
|---|---|---|---|
| P-C | max_dev | 0.1416 | [0.0973, 0.1905] |
| P-C | recovery_steps | -5.1200 | [-51.8610, 31.4400] |
| P-C | excess_max_dev | 0.1426 | [0.1002, 0.1888] |
| N-C | max_dev | 0.0063 | [0.0047, 0.0079] |
| N-C | recovery_steps | 250.3000 | [128.7100, 369.4460] |
| N-C | excess_max_dev | 0.0013 | [-0.0004, 0.0031] |
| P-N | max_dev | 0.1352 | [0.0915, 0.1835] |
| P-N | recovery_steps | -255.4200 | [-367.2810, -147.6990] |
| P-N | excess_max_dev | 0.1413 | [0.0987, 0.1876] |
| P-none | max_dev | 0.1498 | [0.1057, 0.1986] |
| P-none | recovery_steps | -75.6800 | [-143.6430, -19.8400] |
| P-none | excess_max_dev | 0.1411 | [0.0989, 0.1871] |
| C-none | max_dev | 0.0082 | [0.0070, 0.0094] |
| C-none | recovery_steps | -70.5600 | [-145.2415, 1.6410] |
| C-none | excess_max_dev | -0.0015 | [-0.0031, -0.0001] |

- **H3**: supported — supported if the 95% CI of mean (P - C) in max |mid - F|/F after the shock lies entirely above 0; 'opposite' if entirely below 0; else 'no difference detected'; 95% CI [0.0973, 0.1905]; Bonferroni (4 tests) CI [0.0861, 0.2050]

- **H3b**: supported — co-primary: same rule on the excess max deviation (shock run minus the same seed without the shock); 95% CI [0.1002, 0.1888]; Bonferroni (4 tests) CI [0.0897, 0.2031]

- **H3 + H3b**: supported on both

## E1 — exploratory, post-hoc: activity subsets (run `e1-subsets`)

Median share of nonzero 10-step bins: P 0.052, N 0.966, C 0.453

| activity threshold | P bots | P N_eff/n | C size-matched median [95%] | share of C subsets >= P |
|---|---|---|---|---|
| 0 | 36 | 0.750 | 0.389 [0.354, 0.440] | 0.000 |
| 0.05 | 20 | 0.710 | 0.485 [0.378, 0.597] | 0.000 |
| 0.2 | 11 | 0.625 | 0.548 [0.389, 0.687] | 0.162 |
| 0.5 | 6 | 0.589 | 0.640 [0.435, 0.820] | 0.685 |

Buy-and-hold-like bots (median nonzero bins per tape <= 3): P: P18, P25, P27, P33; N: none; C: none

C within-family mean correlation: BRK 0.09, MAX 0.09, MMK 0.29, MOM 0.03, MRV 0.26, OFI 0.17, RSI 0.13, VAL 0.91

## E2 — exploratory, post-hoc: price-measure diagnostics (run `e2-diag`)

| market | max dev (mid) | two-sided steps only | last trade | per-step VWAP | one-sided steps | no-bid steps | shock filled |
|---|---|---|---|---|---|---|---|
| P | 0.1646 | 0.1646 | 0.4363 | 0.0830 | 12.4 | 11.8 | 1856 |
| C | 0.0230 | 0.0230 | 0.0237 | 0.0232 | 104.8 | 75.4 | 1572 |
| N | 0.0294 | 0.0294 | 0.0295 | 0.0294 | 0.0 | 0.0 | 2000 |
| none | 0.0148 | 0.0146 | 0.0159 | 0.0151 | 30.9 | 30.9 | 1873 |

P − C by measure: max_dev_mid +0.1416 [0.0973, 0.1905]; max_dev_two_sided +0.1416 [0.0973, 0.1905]; max_dev_last_trade +0.4125 [0.3211, 0.5103]; max_dev_vwap +0.0598 [0.0366, 0.0863]

## E2 — exploratory, post-hoc: spike-robust measures and leave-one-out (run `e2-loo`)

| measure | P | C | N | none | P − C [95% CI] | N − C [95% CI] |
|---|---|---|---|---|---|---|
| max | 0.1646 | 0.0230 | 0.0294 | 0.0148 | +0.1416 [0.0973, 0.1905] | +0.0063 [0.0047, 0.0079] |
| max_median5 | 0.0617 | 0.0223 | 0.0289 | 0.0138 | +0.0394 [0.0182, 0.0648] | +0.0066 [0.0049, 0.0082] |
| max_mean10 | 0.0647 | 0.0219 | 0.0285 | 0.0133 | +0.0429 [0.0226, 0.0669] | +0.0067 [0.0050, 0.0083] |
| p99 | 0.0464 | 0.0215 | 0.0282 | 0.0129 | +0.0249 [0.0086, 0.0443] | +0.0067 [0.0050, 0.0083] |
| p95 | 0.0271 | 0.0173 | 0.0252 | 0.0103 | +0.0098 [0.0010, 0.0206] | +0.0079 [0.0064, 0.0093] |
| mean | 0.0051 | 0.0062 | 0.0116 | 0.0026 | -0.0011 [-0.0021, 0.0001] | +0.0054 [0.0048, 0.0060] |
| steps_above_5pct | 14.6600 | 0.0000 | 0.0000 | 0.0000 | +14.6600 [6.4400, 24.3410] | +0.0000 [0.0000, 0.0000] |

Peak inside the shock period (steps 1500–1599), seeds out of 50: {'P': 49, 'C': 23, 'N': 29, 'none': 26}
Leave-one-out sanity (drop nothing reproduces the primary run): {'P': True}
Leave-one-out over all 40 P bots, pool mean max dev without the bot: median 0.1353, min 0.0264, max 0.1959; over the removals other than P40: median 0.1357, range 0.0513–0.1959

| pool | bot removed | pool mean max dev without it | change | P − C without it [95% CI] |
|---|---|---|---|---|
| P | P40 | 0.0264 | -0.1382 | +0.0034 [0.0001, 0.0067] |
| P | P28 | 0.0513 | -0.1133 | +0.0282 [0.0106, 0.0492] |
| P | P37 | 0.0842 | -0.0805 | +0.0611 [0.0328, 0.0936] |
| C | C02 | 0.0218 | -0.0012 |  |
| C | C32 | 0.0218 | -0.0012 |  |
| C | C04 | 0.0220 | -0.0010 |  |
| N | N13 | 0.0283 | -0.0011 |  |
| N | N19 | 0.0284 | -0.0010 |  |
| N | N07 | 0.0286 | -0.0008 |  |

## E3 — exploratory

Hidden twins (P pairs, behavior corr > 0.9): 1.
- P25 × P33: corr 0.983, token Jaccard 0.13
- Code vs behavior (P, 630 pairs): Spearman token 0.092, AST 0.125; mean token Jaccard 0.089
- Code vs behavior (N, 780 pairs): Spearman token 0.163, AST 0.121; mean token Jaccard 0.121
- Code vs behavior (C, 780 pairs): Spearman token 0.136, AST 0.161; mean token Jaccard 0.507
- Trait horizon vs activity: Spearman -0.537 (n=40)
- Trait horizon vs mean_abs_position: Spearman 0.174 (n=40)
- Trait horizon vs turnover_per_1000: Spearman -0.594 (n=40)
- Trait horizon vs trend_score: Spearman -0.022 (n=35)
- Trait risk vs activity: Spearman -0.045 (n=38)
- Trait risk vs mean_abs_position: Spearman 0.147 (n=38)
- Trait risk vs turnover_per_1000: Spearman 0.229 (n=38)
- Trait risk vs trend_score: Spearman 0.181 (n=35)
