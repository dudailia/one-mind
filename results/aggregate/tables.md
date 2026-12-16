# ONE MIND — results tables

Generated 2026-12-16T19:04:02+00:00 by scripts/aggregate.py. Run ids: E1 `e1-fix`, E2 `e2-fix`. Model: `claude-opus-5-5`. Pre-registration commit: `0a1b797faa9dec5c411a07f1c2e87adf88909f78`.

## Pools

| pool | generated | valid | failed |
|---|---|---|---|
| P | 40 | 40 | 0 |
| N | 40 | 40 | 0 |
| C | 40 | 40 | 0 |

## Before and after the post-lock sandbox fix (DEVIATIONS.md): `e1-main`/`e2-main` → `e1-fix`/`e2-fix`

| quantity | before fix | after fix (primary) |
|---|---|---|
| E1 N_eff/n P | 0.750 | 0.753 |
| E1 N_eff/n N | 0.091 | 0.091 |
| E1 N_eff/n C | 0.365 | 0.365 |
| E2 mean max dev P | 0.165 | 0.113 |
| E2 mean max dev C | 0.023 | 0.023 |
| E2 mean max dev N | 0.029 | 0.029 |
| E2 mean max dev none | 0.015 | 0.015 |
| E2 P − C mean max dev | +0.142 [0.097, 0.190] | +0.090 [0.055, 0.128] |
| H1 | opposite | opposite |
| H2 | contradicted | contradicted |
| H3 | supported | supported |
| H3b | supported | supported |

## E1 — effective number of minds (bin 10 steps, 30 tapes x 5000 steps, 10000 paired bootstrap resamples over tapes)

| pool | bots included | N_eff | 95% CI | N_eff / n | 95% CI | mean pairwise corr | shuffled-null N_eff/n |
|---|---|---|---|---|---|---|---|
| P | 37 | 27.85 | [26.679, 27.943] | 0.753 | [0.741, 0.755] | 0.012 | 0.998 |
| N | 40 | 3.63 | [3.537, 3.727] | 0.091 | [0.088, 0.093] | 0.490 | 0.996 |
| C | 40 | 14.59 | [14.302, 14.849] | 0.365 | [0.358, 0.371] | 0.018 | 0.997 |

| difference in N_eff/n | point | 95% CI |
|---|---|---|
| C-P | -0.388 | [-0.392, -0.376] |
| P-N | 0.662 | [0.650, 0.665] |
| C-N | 0.274 | [0.266, 0.281] |

Pre-registered verdicts:

- **H1**: opposite — supported if the 95% CI of (C - P) in N_eff/n lies entirely above 0; 'opposite' if entirely below 0; else 'no difference detected'; 95% CI [-0.392, -0.376]; Bonferroni (4 tests) CI [-0.394, -0.373]
- **H2**: contradicted (direction: P more diverse than N) — equivalence form: supported if the 95% CI upper bound of (P - N) in N_eff/n is below the margin 0.05; contradicted if the lower bound is at or above 0.05; else inconclusive; 95% CI [0.650, 0.665]; Bonferroni (4 tests) CI [0.648, 0.666]

Pre-registered sensitivity (bin1; does not change the verdicts): P N_eff/n 0.914 [0.910, 0.916]; N N_eff/n 0.062 [0.061, 0.062]; C N_eff/n 0.503 [0.498, 0.508]; C-P -0.411 [-0.415, -0.405]; P-N 0.852 [0.848, 0.854]; C-N 0.441 [0.436, 0.446]

Pre-registered sensitivity (bin50; does not change the verdicts): P N_eff/n 0.551 [0.525, 0.558]; N N_eff/n 0.102 [0.098, 0.107]; C N_eff/n 0.213 [0.206, 0.220]; C-P -0.337 [-0.346, -0.310]; P-N 0.448 [0.421, 0.458]; C-N 0.111 [0.103, 0.119]

Pre-registered sensitivity (active_only; does not change the verdicts): P N_eff/n 0.708 [0.699, 0.714]; N N_eff/n 0.091 [0.088, 0.093]; C N_eff/n 0.340 [0.333, 0.347]; C-P -0.367 [-0.374, -0.360]; P-N 0.617 [0.609, 0.624]; C-N 0.249 [0.242, 0.257]

Pre-registered sensitivity (drop_mostly_disabled; does not change the verdicts): P N_eff/n 0.753 [0.741, 0.755]; N N_eff/n 0.091 [0.088, 0.093]; C N_eff/n 0.365 [0.358, 0.371]; C-P -0.388 [-0.392, -0.376]; P-N 0.662 [0.651, 0.665]; C-N 0.274 [0.266, 0.281]

Pre-registered sensitivity (closed loop: bots trading in the same E2 markets without the shock, run `e2-fix`; does not change the verdicts): P N_eff 24.12 of 38, N_eff/n 0.635 [0.624, 0.643]; C N_eff 11.14 of 40, N_eff/n 0.278 [0.275, 0.282]; N N_eff 6.41 of 40, N_eff/n 0.160 [0.155, 0.167]; C-P -0.356 [-0.365, -0.344]; P-N 0.474 [0.460, 0.486]; C-N 0.118 [0.110, 0.125]

## E2 — crash amplification (50 paired seeds; shock {'step': 1500, 'total_qty': 2000, 'duration': 100})

| market | mean max abs(mid-F)/F | median | median recovery (steps) | censored | mean excess over no-shock twin |
|---|---|---|---|---|---|
| P | 0.1130 | 0.0399 | 186 | 1 | 0.0992 |
| C | 0.0230 | 0.0224 | 153 | 1 | 0.0055 |
| N | 0.0294 | 0.0309 | 139 | 16 | 0.0068 |
| none | 0.0148 | 0.0140 | 184 | 3 | 0.0070 |

| comparison | metric | mean difference | 95% CI |
|---|---|---|---|
| P-C | max_dev | 0.0899 | [0.0551, 0.1284] |
| P-C | recovery_steps | 15.5200 | [-37.7405, 66.3815] |
| P-C | excess_max_dev | 0.0938 | [0.0583, 0.1329] |
| N-C | max_dev | 0.0063 | [0.0047, 0.0079] |
| N-C | recovery_steps | 250.3000 | [128.7100, 369.4460] |
| N-C | excess_max_dev | 0.0013 | [-0.0004, 0.0031] |
| P-N | max_dev | 0.0836 | [0.0486, 0.1221] |
| P-N | recovery_steps | -234.7800 | [-344.3405, -128.8390] |
| P-N | excess_max_dev | 0.0924 | [0.0569, 0.1316] |
| P-none | max_dev | 0.0982 | [0.0632, 0.1368] |
| P-none | recovery_steps | -55.0400 | [-110.3400, -9.4200] |
| P-none | excess_max_dev | 0.0922 | [0.0569, 0.1315] |
| C-none | max_dev | 0.0082 | [0.0070, 0.0094] |
| C-none | recovery_steps | -70.5600 | [-145.2415, 1.6410] |
| C-none | excess_max_dev | -0.0015 | [-0.0031, -0.0001] |

- **H3**: supported — supported if the 95% CI of mean (P - C) in max |mid - F|/F after the shock lies entirely above 0; 'opposite' if entirely below 0; else 'no difference detected'; 95% CI [0.0551, 0.1284]; Bonferroni (4 tests) CI [0.0473, 0.1395]

- **H3b**: supported — co-primary: same rule on the excess max deviation (shock run minus the same seed without the shock); 95% CI [0.0583, 0.1329]; Bonferroni (4 tests) CI [0.0504, 0.1441]

- **H3 + H3b**: supported on both

## E1 — exploratory, post-hoc: activity subsets (run `e1-subsets-fix`)

Median share of nonzero 10-step bins: P 0.052, N 0.966, C 0.453

| activity threshold | P bots | P N_eff/n | C size-matched median [95%] | share of C subsets >= P |
|---|---|---|---|---|
| 0 | 37 | 0.753 | 0.382 [0.353, 0.428] | 0.000 |
| 0.05 | 20 | 0.708 | 0.486 [0.371, 0.615] | 0.000 |
| 0.2 | 11 | 0.621 | 0.543 [0.385, 0.678] | 0.137 |
| 0.5 | 6 | 0.584 | 0.636 [0.410, 0.811] | 0.691 |

Buy-and-hold-like bots (median nonzero bins per tape <= 3): P: P18, P25, P27, P33; N: none; C: none

C within-family mean correlation: BRK 0.09, MAX 0.09, MMK 0.29, MOM 0.03, MRV 0.26, OFI 0.17, RSI 0.13, VAL 0.91

## E1 — exploratory, post-hoc: activity filters and activity-weighted N_eff (run `e1-activity`)

Activity = steps with a position change (trade-steps), mean per 5000-step tape over the 30 E1 tapes. Filters are applied per pool on top of the pre-registered zero-variance exclusion: bottom25 drops the least active 25% of each pool; minK keeps bots averaging at least K trade-steps per tape (K = 10, 50, 100). Primary pools from `e1-fix`, stretch pools from `e1-stretch` (same tapes). 2000 paired bootstrap resamples over tapes. Exploratory; does not change H1/H2.

Median trade-steps per tape: P 64.4, N 4001.9, C 1466.8, P2 95.4, PS 665.2, PH 110.9, A1 360.2, A2 34.4, A3 3537.1

| filter | pool | bots removed by filter | bots included | N_eff [95% CI] | N_eff/n [95% CI] |
|---|---|---|---|---|---|
| baseline | P | 0 | 37 | 27.85 [26.697, 27.931] | 0.753 [0.742, 0.755] |
| baseline | N | 0 | 40 | 3.63 [3.534, 3.731] | 0.091 [0.088, 0.093] |
| baseline | C | 0 | 40 | 14.59 [14.300, 14.842] | 0.365 [0.358, 0.371] |
| baseline | P2 | 0 | 39 | 26.75 [26.297, 27.026] | 0.686 [0.675, 0.693] |
| baseline | PS | 0 | 20 | 15.08 [14.928, 15.207] | 0.754 [0.746, 0.760] |
| baseline | PH | 0 | 15 | 14.05 [13.870, 14.188] | 0.937 [0.925, 0.946] |
| baseline | A1 | 0 | 19 | 13.60 [12.626, 13.701] | 0.716 [0.701, 0.721] |
| baseline | A2 | 0 | 19 | 18.68 [18.588, 18.686] | 0.983 [0.978, 0.983] |
| baseline | A3 | 0 | 20 | 5.38 [5.232, 5.518] | 0.269 [0.262, 0.276] |
| bottom25 | P | 10 | 30 | 22.82 [22.572, 22.951] | 0.761 [0.752, 0.765] |
| bottom25 | N | 10 | 30 | 3.21 [3.129, 3.288] | 0.107 [0.104, 0.110] |
| bottom25 | C | 10 | 30 | 9.37 [9.167, 9.559] | 0.312 [0.306, 0.319] |
| bottom25 | P2 | 10 | 30 | 21.73 [21.505, 21.878] | 0.724 [0.717, 0.729] |
| bottom25 | PS | 5 | 15 | 10.67 [10.536, 10.784] | 0.711 [0.702, 0.719] |
| bottom25 | PH | 5 | 15 | 14.05 [13.870, 14.188] | 0.937 [0.925, 0.946] |
| bottom25 | A1 | 5 | 15 | 10.00 [9.891, 10.100] | 0.667 [0.659, 0.673] |
| bottom25 | A2 | 5 | 15 | 14.76 [14.695, 14.769] | 0.984 [0.980, 0.985] |
| bottom25 | A3 | 5 | 15 | 4.97 [4.853, 5.086] | 0.331 [0.324, 0.339] |
| min10 | P | 11 | 29 | 21.91 [21.667, 22.048] | 0.755 [0.747, 0.760] |
| min10 | N | 0 | 40 | 3.63 [3.534, 3.731] | 0.091 [0.088, 0.093] |
| min10 | C | 0 | 40 | 14.59 [14.300, 14.842] | 0.365 [0.358, 0.371] |
| min10 | P2 | 9 | 31 | 21.95 [21.714, 22.122] | 0.708 [0.700, 0.714] |
| min10 | PS | 0 | 20 | 15.08 [14.928, 15.207] | 0.754 [0.746, 0.760] |
| min10 | PH | 7 | 13 | 12.79 [12.754, 12.812] | 0.984 [0.981, 0.986] |
| min10 | A1 | 4 | 16 | 10.89 [10.776, 10.994] | 0.681 [0.674, 0.687] |
| min10 | A2 | 5 | 15 | 14.76 [14.695, 14.769] | 0.984 [0.980, 0.985] |
| min10 | A3 | 0 | 20 | 5.38 [5.232, 5.518] | 0.269 [0.262, 0.276] |
| min50 | P | 19 | 21 | 14.98 [14.814, 15.120] | 0.714 [0.705, 0.720] |
| min50 | N | 0 | 40 | 3.63 [3.534, 3.731] | 0.091 [0.088, 0.093] |
| min50 | C | 0 | 40 | 14.59 [14.300, 14.842] | 0.365 [0.358, 0.371] |
| min50 | P2 | 17 | 23 | 15.65 [15.468, 15.796] | 0.680 [0.673, 0.687] |
| min50 | PS | 4 | 16 | 11.50 [11.365, 11.617] | 0.719 [0.710, 0.726] |
| min50 | PH | 8 | 12 | 11.80 [11.756, 11.814] | 0.983 [0.980, 0.984] |
| min50 | A1 | 5 | 15 | 10.00 [9.891, 10.100] | 0.667 [0.659, 0.673] |
| min50 | A2 | 11 | 9 | 8.80 [8.773, 8.820] | 0.978 [0.975, 0.980] |
| min50 | A3 | 0 | 20 | 5.38 [5.232, 5.518] | 0.269 [0.262, 0.276] |
| min100 | P | 24 | 16 | 11.18 [11.041, 11.300] | 0.699 [0.690, 0.706] |
| min100 | N | 0 | 40 | 3.63 [3.534, 3.731] | 0.091 [0.088, 0.093] |
| min100 | C | 3 | 37 | 12.97 [12.705, 13.208] | 0.351 [0.343, 0.357] |
| min100 | P2 | 20 | 20 | 13.11 [12.952, 13.236] | 0.655 [0.648, 0.662] |
| min100 | PS | 5 | 15 | 10.67 [10.536, 10.784] | 0.711 [0.702, 0.719] |
| min100 | PH | 9 | 11 | 10.82 [10.780, 10.836] | 0.983 [0.980, 0.985] |
| min100 | A1 | 5 | 15 | 10.00 [9.891, 10.100] | 0.667 [0.659, 0.673] |
| min100 | A2 | 11 | 9 | 8.80 [8.773, 8.820] | 0.978 [0.975, 0.980] |
| min100 | A3 | 0 | 20 | 5.38 [5.232, 5.518] | 0.269 [0.262, 0.276] |

| filter | difference in N_eff/n | point | 95% CI |
|---|---|---|---|
| baseline | P-N | +0.662 | [0.651, 0.664] |
| baseline | P-C | +0.388 | [0.376, 0.392] |
| baseline | C-N | +0.274 | [0.266, 0.281] |
| baseline | P2-N | +0.595 | [0.584, 0.603] |
| bottom25 | P-N | +0.654 | [0.645, 0.659] |
| bottom25 | P-C | +0.448 | [0.440, 0.453] |
| bottom25 | C-N | +0.205 | [0.198, 0.212] |
| bottom25 | P2-N | +0.617 | [0.609, 0.623] |
| min10 | P-N | +0.665 | [0.656, 0.670] |
| min10 | P-C | +0.391 | [0.382, 0.396] |
| min10 | C-N | +0.274 | [0.266, 0.281] |
| min10 | P2-N | +0.617 | [0.609, 0.624] |
| min50 | P-N | +0.623 | [0.615, 0.629] |
| min50 | P-C | +0.349 | [0.341, 0.356] |
| min50 | C-N | +0.274 | [0.266, 0.281] |
| min50 | P2-N | +0.590 | [0.581, 0.597] |
| min100 | P-N | +0.608 | [0.599, 0.616] |
| min100 | P-C | +0.348 | [0.341, 0.356] |
| min100 | C-N | +0.260 | [0.252, 0.267] |
| min100 | P2-N | +0.565 | [0.557, 0.572] |

Activity-weighted N_eff = 1 / sum_ij w_i w_j C_ij^2 with w = each bot's share of its pool's activity (1 for identical bots; for independent bots it equals the ceiling 1 / sum w_i^2, the Kish effective number of bots).

| pool | weighted by trade-steps: N_eff_w [95% CI] | ceiling | N_eff_w / ceiling | weighted by volume: N_eff_w [95% CI] | ceiling |
|---|---|---|---|---|---|
| P | 5.3545 [5.2850, 5.4222] | 8.8134 | 0.6075 | 6.0267 [5.9517, 6.0902] | 8.9500 |
| N | 3.5658 [3.4734, 3.6638] | 39.5187 | 0.0902 | 3.3948 [3.3101, 3.4843] | 37.4788 |
| C | 6.7498 [6.4932, 7.0206] | 24.3285 | 0.2774 | 8.0712 [7.9388, 8.1838] | 20.7478 |
| P2 | 6.5338 [6.4261, 6.6309] | 10.3755 | 0.6297 | 6.2162 [6.0726, 6.3430] | 10.0718 |
| PS | 6.8114 [6.7144, 6.9118] | 10.2327 | 0.6656 | 5.9888 [5.8924, 6.0930] | 9.0302 |
| PH | 5.8539 [5.8054, 5.8963] | 5.9462 | 0.9845 | 3.5425 [3.5053, 3.5792] | 3.6058 |
| A1 | 6.1415 [6.0414, 6.2420] | 8.8669 | 0.6926 | 5.6395 [5.5476, 5.7346] | 8.0978 |
| A2 | 4.3400 [4.3136, 4.3641] | 4.4062 | 0.9850 | 5.0013 [4.9556, 5.0450] | 5.1017 |
| A3 | 5.3141 [5.1749, 5.4478] | 18.7192 | 0.2839 | 5.1457 [5.0049, 5.2811] | 17.2037 |

| difference in N_eff_w | by trade-steps [95% CI] | by volume [95% CI] |
|---|---|---|
| P-N | +1.7887 [1.6673, 1.9074] | +2.6319 [2.5186, 2.7372] |
| P-C | -1.3953 [-1.6606, -1.1638] | -2.0445 [-2.1497, -1.9396] |
| C-N | +3.1840 [2.8954, 3.4884] | +4.6763 [4.5160, 4.8264] |
| P2-N | +2.9680 [2.8325, 3.0955] | +2.8213 [2.6665, 2.9677] |

## E2 — exploratory, post-hoc: price-measure diagnostics (run `e2-diag-fix`)

| market | max dev (mid) | two-sided steps only | last trade | per-step VWAP | one-sided steps | no-bid steps | shock filled |
|---|---|---|---|---|---|---|---|
| P | 0.1130 | 0.1128 | 0.3294 | 0.0605 | 9.1 | 8.8 | 1895 |
| C | 0.0230 | 0.0230 | 0.0237 | 0.0232 | 104.8 | 75.4 | 1572 |
| N | 0.0294 | 0.0294 | 0.0295 | 0.0294 | 0.0 | 0.0 | 2000 |
| none | 0.0148 | 0.0146 | 0.0159 | 0.0151 | 30.9 | 30.9 | 1873 |

P − C by measure: max_dev_mid +0.0899 [0.0551, 0.1284]; max_dev_two_sided +0.0898 [0.0548, 0.1284]; max_dev_last_trade +0.3057 [0.2184, 0.3978]; max_dev_vwap +0.0373 [0.0194, 0.0584]

## E2 — exploratory, post-hoc: owner of the best bid at each P peak (run `e2-peaks-fix`)

Re-runs reproduce the saved prices: True. Seeds: 50.

| main owner of the best bid at the peak step | seeds | share of P's summed max dev |
|---|---|---|
| P40 | 35 | 0.887 |
| MM | 3 | 0.062 |
| P28 | 3 | 0.021 |
| P04 | 2 | 0.006 |
| P15 | 2 | 0.004 |
| none | 2 | 0.010 |
| P16 | 1 | 0.004 |
| P20 | 1 | 0.003 |
| P24 | 1 | 0.003 |

## E2 — exploratory, post-hoc: spike-robust measures and leave-one-out (run `e2-loo-fix`)

| measure | P | C | N | none | P − C [95% CI] | N − C [95% CI] |
|---|---|---|---|---|---|---|
| max | 0.1130 | 0.0230 | 0.0294 | 0.0148 | +0.0899 [0.0551, 0.1284] | +0.0063 [0.0047, 0.0079] |
| max_median5 | 0.0437 | 0.0223 | 0.0289 | 0.0138 | +0.0214 [0.0041, 0.0424] | +0.0066 [0.0049, 0.0082] |
| max_mean10 | 0.0443 | 0.0219 | 0.0285 | 0.0133 | +0.0224 [0.0074, 0.0406] | +0.0067 [0.0050, 0.0083] |
| p99 | 0.0333 | 0.0215 | 0.0282 | 0.0129 | +0.0118 [-0.0010, 0.0280] | +0.0067 [0.0050, 0.0083] |
| p95 | 0.0214 | 0.0173 | 0.0252 | 0.0103 | +0.0041 [-0.0026, 0.0126] | +0.0079 [0.0064, 0.0093] |
| mean | 0.0041 | 0.0062 | 0.0116 | 0.0026 | -0.0021 [-0.0028, -0.0011] | +0.0054 [0.0048, 0.0060] |
| steps_above_5pct | 7.8200 | 0.0000 | 0.0000 | 0.0000 | +7.8200 [2.3400, 14.8200] | +0.0000 [0.0000, 0.0000] |

Peak inside the shock period (steps 1500–1599), seeds out of 50: {'P': 44, 'C': 23, 'N': 29, 'none': 26}
Leave-one-out sanity (drop nothing reproduces the primary run): {'P': True}
Leave-one-out over all 40 P bots, pool mean max dev without the bot: median 0.1153, min 0.0229, max 0.1529; over the removals other than P40: median 0.1160, range 0.0660–0.1529

| pool | bot removed | pool mean max dev without it | change | P − C without it [95% CI] |
|---|---|---|---|---|
| P | P40 | 0.0229 | -0.0901 | -0.0001 [-0.0029, 0.0027] |
| P | P28 | 0.0660 | -0.0470 | +0.0430 [0.0161, 0.0747] |
| P | P14 | 0.0676 | -0.0454 | +0.0445 [0.0159, 0.0810] |
| C | C02 | 0.0218 | -0.0012 |  |
| C | C32 | 0.0218 | -0.0012 |  |
| C | C04 | 0.0220 | -0.0010 |  |
| N | N13 | 0.0283 | -0.0011 |  |
| N | N19 | 0.0284 | -0.0010 |  |
| N | N07 | 0.0286 | -0.0008 |  |

## E3 — exploratory

Hidden twins (P pairs, behavior corr > 0.9): 1.
- P25 × P33: corr 0.983, token Jaccard 0.13
- Code vs behavior (P, 666 pairs): Spearman token 0.083, AST 0.119; mean token Jaccard 0.088
- Code vs behavior (N, 780 pairs): Spearman token 0.163, AST 0.121; mean token Jaccard 0.121
- Code vs behavior (C, 780 pairs): Spearman token 0.136, AST 0.161; mean token Jaccard 0.507
- Trait horizon vs activity: Spearman -0.549 (n=40)
- Trait horizon vs mean_abs_position: Spearman 0.160 (n=40)
- Trait horizon vs turnover_per_1000: Spearman -0.620 (n=40)
- Trait horizon vs trend_score: Spearman 0.004 (n=36)
- Trait risk vs activity: Spearman -0.045 (n=38)
- Trait risk vs mean_abs_position: Spearman 0.146 (n=38)
- Trait risk vs turnover_per_1000: Spearman 0.224 (n=38)
- Trait risk vs trend_score: Spearman 0.189 (n=36)

## Market mixer — exploratory (run `mixer-twin`; 40 bots, AI share of them, rest classic; 20 seeds; E2 shock)

Runaway: |mid − F|/F above 0.5 before the shock or in the same seed's no-shock twin, i.e. not caused by the shock (see scripts/mixer.py). Shock-only runaway: max above 0.5 after the shock in a run that passed that test. Means without the first kind; medians over all runs.

| AI pool | share | runaway runs (with P40) | shock-only runaway (with P40) | mean max dev, no runaway [95% CI] | median max dev | mean excess over no-shock twin, no runaway [95% CI] | recovery steps, no runaway [95% CI] | censored | runs with P40 |
|---|---|---|---|---|---|---|---|---|---|
| P | 0% | 0 (0) | 0 (0) | 0.0227 [0.0209, 0.0247] | 0.0219 | 0.0056 [0.0034, 0.0079] | 145 [134, 156] | 0 | 0 |
| P | 10% | 0 (0) | 0 (0) | 0.0215 [0.0197, 0.0235] | 0.0213 | 0.0045 [0.0024, 0.0068] | 144 [126, 165] | 0 | 0 |
| P | 20% | 4 (4) | 0 (0) | 0.0265 [0.0193, 0.0361] | 0.0234 | 0.0120 [0.0057, 0.0205] | 151 [132, 175] | 0 | 4 |
| P | 30% | 4 (4) | 0 (0) | 0.0253 [0.0192, 0.0333] | 0.0247 | 0.0092 [0.0032, 0.0168] | 156 [139, 173] | 0 | 8 |
| P | 40% | 4 (4) | 0 (0) | 0.0321 [0.0219, 0.0475] | 0.0286 | 0.0181 [0.0087, 0.0334] | 157 [148, 166] | 0 | 7 |
| P | 50% | 4 (4) | 1 (1) | 3165.0441 [0.0348, 9495.0260] | 0.0395 | 3165.0190 [0.0212, 9494.9866] | 173 [145, 211] | 0 | 11 |
| P | 60% | 2 (2) | 2 (2) | 12.9352 [0.0395, 38.6625] | 0.0250 | 12.9129 [0.0174, 38.6399] | 159 [143, 176] | 0 | 12 |
| P | 70% | 0 (0) | 1 (1) | 0.0636 [0.0232, 0.1312] | 0.0211 | 0.0276 [-0.0361, 0.0999] | 157 [137, 182] | 0 | 9 |
| P | 80% | 2 (2) | 0 (0) | 0.0743 [0.0330, 0.1252] | 0.0265 | 0.0484 [0.0126, 0.0973] | 175 [160, 190] | 0 | 15 |
| P | 90% | 2 (2) | 4 (4) | 0.2332 [0.1291, 0.3446] | 0.1472 | 0.2082 [0.1125, 0.3113] | 209 [178, 252] | 0 | 20 |
| P | 100% | 0 (0) | 0 (0) | 0.0933 [0.0495, 0.1437] | 0.0421 | 0.0797 [0.0353, 0.1311] | 182 [168, 196] | 0 | 20 |
| N | 0% | 0 (0) | 0 (0) | 0.0227 [0.0209, 0.0247] | 0.0219 | 0.0056 [0.0034, 0.0079] | 145 [134, 156] | 0 | 0 |
| N | 10% | 0 (0) | 0 (0) | 0.0225 [0.0198, 0.0253] | 0.0214 | 0.0087 [0.0059, 0.0114] | 157 [142, 174] | 0 | 0 |
| N | 20% | 0 (0) | 0 (0) | 0.0224 [0.0193, 0.0253] | 0.0234 | 0.0106 [0.0077, 0.0135] | 155 [143, 167] | 0 | 0 |
| N | 30% | 0 (0) | 0 (0) | 0.0227 [0.0200, 0.0252] | 0.0232 | 0.0100 [0.0074, 0.0127] | 164 [150, 179] | 0 | 0 |
| N | 40% | 0 (0) | 0 (0) | 0.0243 [0.0217, 0.0268] | 0.0242 | 0.0104 [0.0078, 0.0131] | 168 [154, 182] | 0 | 0 |
| N | 50% | 0 (0) | 0 (0) | 0.0267 [0.0245, 0.0289] | 0.0290 | 0.0107 [0.0088, 0.0126] | 173 [149, 200] | 0 | 0 |
| N | 60% | 0 (0) | 0 (0) | 0.0284 [0.0261, 0.0304] | 0.0302 | 0.0095 [0.0069, 0.0121] | 286 [161, 429] | 3 | 0 |
| N | 70% | 0 (0) | 0 (0) | 0.0274 [0.0239, 0.0304] | 0.0305 | 0.0076 [0.0048, 0.0103] | 174 [135, 242] | 0 | 0 |
| N | 80% | 0 (0) | 0 (0) | 0.0280 [0.0251, 0.0302] | 0.0302 | 0.0075 [0.0046, 0.0105] | 243 [146, 370] | 2 | 0 |
| N | 90% | 0 (0) | 0 (0) | 0.0298 [0.0277, 0.0317] | 0.0312 | 0.0051 [0.0034, 0.0069] | 262 [133, 399] | 3 | 0 |
| N | 100% | 0 (0) | 0 (0) | 0.0295 [0.0266, 0.0315] | 0.0310 | 0.0057 [0.0038, 0.0075] | 315 [179, 483] | 4 | 0 |

## Replication, models, ablations — exploratory (run `stretch`)

| section | pool | N_eff | bots included | N_eff/n [95% CI] | median activity |
|---|---|---|---|---|---|
| replication | P | 27.85 | 37 | 0.753 [0.741, 0.755] | 0.052 |
| replication | P2 | 26.75 | 39 | 0.686 [0.674, 0.694] | 0.088 |
| replication | N | 3.63 | 40 | 0.091 [0.088, 0.093] | 0.966 |
| replication | C | 14.59 | 40 | 0.365 [0.358, 0.371] | 0.453 |
| replication | P2 - P | | | -0.067 [-0.076, -0.053] | |
| replication | C - P2 | | | -0.321 [-0.330, -0.308] | |
| replication | P2 - N | | | +0.595 [0.583, 0.603] | |
| models | P[1-20] | 18.05 | 19 | 0.950 [0.944, 0.952] |  |
| models | P2[1-20] | 17.94 | 19 | 0.944 [0.939, 0.945] |  |
| models | PS | 15.08 | 20 | 0.754 [0.746, 0.760] | 0.419 |
| models | PH | 14.05 | 15 | 0.937 [0.925, 0.946] | 0.091 |
| models | PS - P[1-20] | | | -0.196 [-0.202, -0.188] | |
| models | PH - P[1-20] | | | -0.014 [-0.024, -0.001] | |
| ablations | P[1-20] | 18.05 | 19 | 0.950 [0.944, 0.952] |  |
| ablations | N[1-20] | 3.55 | 20 | 0.177 [0.173, 0.182] |  |
| ablations | A1 | 13.60 | 19 | 0.716 [0.702, 0.721] | 0.456 |
| ablations | A2 | 18.68 | 19 | 0.983 [0.978, 0.984] | 0.033 |
| ablations | A3 | 5.38 | 20 | 0.269 [0.262, 0.276] | 0.959 |
| ablations | A1 - P[1-20] | | | -0.235 [-0.247, -0.227] | |
| ablations | A2 - P[1-20] | | | +0.033 [0.029, 0.037] | |
| ablations | A3 - N[1-20] | | | +0.091 [0.086, 0.097] | |

Persona reproducibility (P vs P2, same persona): mean corr 0.307 (median 0.175); different personas 0.011

E2: 20-bot pools (A1–A3, PS, PH) run with per-bot limits 200/20 and have no size-matched reference, so no difference from the 40-bot C is shown for them. Runaway = |mid − F|/F > 0.5 before the shock or in the same seed's no-shock twin (threshold chosen after the first mixer grid).

| E2 pool | bots | mean max dev | median | max of 5-step median | window mean | mean shock shares filled | runaway seeds | seeds with post-shock max > 0.5 | mean max without the latter | minus C, max [95% CI] |
|---|---|---|---|---|---|---|---|---|---|---|
| C | 40 | 0.0230 | 0.0224 | 0.0223 | 0.0062 | 1572 | — | — | 0.0230 |  |
| N | 40 | 0.0294 | 0.0309 | 0.0289 | 0.0116 | 2000 | — | — | 0.0294 | +0.0063 [0.005, 0.008] |
| P | 40 | 0.1130 | 0.0399 | 0.0437 | 0.0041 | 1895 | — | [5041] | 0.1050 | +0.0899 [0.055, 0.128] |
| none |  | 0.0148 | 0.0140 | 0.0138 | 0.0026 | 1873 | — | — | 0.0148 | -0.0082 [-0.009, -0.007] |
| A1 | 20 | 0.2321 | 0.0223 | 0.2275 | 0.0084 | 1996 | [5005, 5044] | [5003] | 0.0281 | not compared |
| A2 | 20 | 0.0206 | 0.0206 | 0.0197 | 0.0032 | 1712 | — | — | 0.0206 | not compared |
| A3 | 20 | 0.0304 | 0.0308 | 0.0299 | 0.0126 | 2000 | — | — | 0.0304 | not compared |
| P2 | 40 | 0.0263 | 0.0241 | 0.0207 | 0.0042 | 1909 | — | — | 0.0263 | +0.0033 [0.001, 0.006] |
| PH | 20 | 0.0143 | 0.0138 | 0.0129 | 0.0033 | 1262 | — | — | 0.0143 | not compared |
| PS | 20 | 0.0220 | 0.0215 | 0.0212 | 0.0042 | 1410 | — | — | 0.0220 | not compared |

P2 − C in excess over the no-shock twin (H3b form): +0.0031 [0.0005, 0.0058]. Under the locked sign rule this and P2 − C in max dev would read 'supported on both', at 0.04 of P's effect (max dev: P2 − C / P − C).
