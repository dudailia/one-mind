# Sensitivity (exploratory, post-hoc; run `sensitivity-twin`)

Not pre-registered. Does not change any primary verdict. In this simulator; bots written by claude-opus-5-5 in December 2026.

## E1 across tape regimes (10 tapes each, seeds 1000–1009)

| regime | overrides | P N_eff/n | N N_eff/n | C N_eff/n | C − P [95% CI] | P − N [95% CI] |
|---|---|---|---|---|---|---|
| base | — | 0.739 | 0.087 | 0.366 | -0.373 [-0.378, -0.350] | +0.652 [+0.628, +0.657] |
| calm | sigma=0.0001, jump_rate=0.0 | 0.697 | 0.095 | 0.341 | -0.356 [-0.364, -0.327] | +0.603 [+0.570, +0.609] |
| high_vol | sigma=0.0009 | 0.797 | 0.096 | 0.332 | -0.465 [-0.478, -0.440] | +0.701 [+0.683, +0.704] |
| trending | drift=3e-05 | 0.772 | 0.093 | 0.436 | -0.337 [-0.344, -0.309] | +0.680 [+0.657, +0.681] |
| jumpy | jump_rate=0.005, jump_sd=0.02 | 0.792 | 0.093 | 0.371 | -0.421 [-0.433, -0.397] | +0.699 [+0.676, +0.707] |

## E2 across market size × shock size (20 seeds each, seeds 5000–5019)

Mean over seeds of the max |mid−F|/F in the 1000-step window. `P-noP40` = P without bot P40.

| market | shock | P | P-noP40 | C | N | none | P − C [95% CI] | P-noP40 − C [95% CI] |
|---|---|---|---|---|---|---|---|---|
| small | 1000 | 0.642 | 0.023 | 0.023 | 0.027 | 0.014 | +0.619 [+0.096, +1.581] | -0.000 [-0.004, +0.004] |
| small | 2000 | 0.496 | 0.042 | 0.025 | 0.031 | 0.017 | +0.471 [+0.418, +0.521] | +0.016 [+0.009, +0.025] |
| small | 4000 | 0.450 | 0.053 | 0.026 | 0.035 | 0.018 | +0.424 [+0.374, +0.476] | +0.027 [+0.010, +0.046] |
| base | 1000 | 0.045 | 0.013 | 0.019 | 0.026 | 0.009 | +0.026 [-0.006, +0.073] | -0.006 [-0.008, -0.004] |
| base | 2000 | 0.093 | 0.023 | 0.023 | 0.030 | 0.015 | +0.071 [+0.027, +0.121] | +0.000 [-0.005, +0.005] |
| base | 4000 | 0.511 | 0.037 | 0.027 | 0.034 | 0.020 | +0.484 [+0.451, +0.513] | +0.010 [+0.005, +0.016] |
| large | 1000 | 0.008 | 0.008 | 0.010 | 0.015 | 0.008 | -0.002 [-0.003, -0.001] | -0.002 [-0.003, -0.001] |
| large | 2000 | 0.009 | 0.011 | 0.012 | 0.020 | 0.009 | -0.002 [-0.004, -0.001] | -0.001 [-0.003, +0.002] |
| large | 4000 | 0.026 | 0.020 | 0.022 | 0.033 | 0.018 | +0.005 [-0.001, +0.011] | -0.002 [-0.005, +0.001] |

Median over seeds of the max, and seeds above 0.5: runaway (before the shock or in the same seed's no-shock twin) / after the shock only. Threshold 0.5 as in the mixer, chosen after the first mixer grid.

| market | shock | P median; runaway / shock-only | P-noP40 median; runaway / shock-only | C median; runaway / shock-only | N median; runaway / shock-only | none median; runaway / shock-only |
|---|---|---|---|---|---|---|
| small | 1000 | 0.089; 5 / 1 | 0.018; 0 / 0 | 0.024; 0 / 0 | 0.028; 0 / 0 | 0.014; 0 / 0 |
| small | 2000 | 0.527; 5 / 9 | 0.039; 0 / 0 | 0.026; 0 / 0 | 0.030; 0 / 0 | 0.017; 0 / 0 |
| small | 4000 | 0.428; 5 / 5 | 0.029; 0 / 0 | 0.026; 0 / 0 | 0.034; 0 / 0 | 0.018; 0 / 0 |
| base | 1000 | 0.012; 0 / 0 | 0.013; 0 / 0 | 0.018; 0 / 0 | 0.027; 0 / 0 | 0.007; 0 / 0 |
| base | 2000 | 0.042; 0 / 0 | 0.019; 0 / 0 | 0.022; 0 / 0 | 0.031; 0 / 0 | 0.014; 0 / 0 |
| base | 4000 | 0.519; 0 / 13 | 0.031; 0 / 0 | 0.027; 0 / 0 | 0.033; 0 / 0 | 0.020; 0 / 0 |
| large | 1000 | 0.006; 0 / 0 | 0.006; 0 / 0 | 0.009; 0 / 0 | 0.021; 0 / 0 | 0.006; 0 / 0 |
| large | 2000 | 0.008; 0 / 0 | 0.012; 0 / 0 | 0.011; 0 / 0 | 0.023; 0 / 0 | 0.007; 0 / 0 |
| large | 4000 | 0.022; 0 / 0 | 0.019; 0 / 0 | 0.021; 0 / 0 | 0.033; 0 / 0 | 0.018; 0 / 0 |

Market overrides: small: {'zi_rate': 4.0, 'mm_size': 10}; base: default; large: {'zi_rate': 16.0, 'mm_size': 40}
