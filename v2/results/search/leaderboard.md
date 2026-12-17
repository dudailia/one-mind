# v2 search leaderboard (after round 2; search tapes only)

S = activity-weighted N_eff / 16 x min(1, median activity / C's median activity). Jackknife SE is over bots.

| rank | recipe | round | S | jackknife SE | N_eff_w | ceiling | median activity | floor | valid | idle |
|---|---|---|---|---|---|---|---|---|---|---|
| 1 | R13_critic_strict | 2 | 0.842 | 0.044 | 13.48 | 15.88 | 4166 | met | 16/16 | {} |
| 2 | R11_critic_horizon | 2 | 0.839 | 0.046 | 13.42 | 15.06 | 3036 | met | 16/16 | {} |
| 3 | R12_seq_horizon | 2 | 0.716 | 0.084 | 11.46 | 12.40 | 2335 | met | 16/16 | {'clock': 1, 'noise': 2} |
| 4 | R07_critic | 1 | 0.669 | 0.095 | 10.70 | 15.79 | 4286 | met | 16/16 | {} |
| 5 | R14_persona_seq_horizon | 2 | 0.642 | 0.090 | 10.28 | 13.74 | 3076 | met | 16/16 | {} |
| 6 | R15_seq_channel_horizon | 2 | 0.630 | 0.099 | 10.07 | 15.65 | 3853 | met | 16/16 | {} |
| 7 | R05_horizon | 1 | 0.627 | 0.053 | 10.03 | 15.45 | 3320 | met | 16/16 | {} |
| 8 | R06_sequential | 1 | 0.607 | 0.139 | 9.71 | 15.63 | 3850 | met | 16/16 | {} |
| 9 | R09_persona_constraints | 1 | 0.545 | 0.120 | 8.72 | 12.00 | 3046 | met | 16/16 | {'clock': 1, 'noise': 2} |
| 10 | R08_factorial | 1 | 0.509 | 0.096 | 8.14 | 13.33 | 3548 | met | 16/16 | {'noise': 2} |
| 11 | R01_persona_active | 1 | 0.469 | 0.116 | 7.50 | 14.43 | 3283 | met | 16/16 | {'noise': 1} |
| 12 | R04_channel | 1 | 0.447 | 0.103 | 7.16 | 14.86 | 4446 | met | 16/16 | {'noise': 1} |
| 13 | R03_taxonomy | 1 | 0.410 | 0.100 | 6.56 | 15.32 | 4217 | met | 16/16 | {} |
| 14 | R02_plain_active | 1 | 0.211 | 0.030 | 3.37 | 15.74 | 4111 | met | 16/16 | {} |
| 15 | R10_crowd_aware | 1 | 0.183 | 0.040 | 2.93 | 15.85 | 4126 | met | 16/16 | {} |

Reference pools on the same search tapes (40 bots each; N_eff_w per slot = N_eff_w / 40):

| pool | N_eff_w | per slot | ceiling | median activity |
|---|---|---|---|---|
| C | 7.34 | 0.184 | 24.43 | 1475 |
| P | 5.29 | 0.132 | 8.81 | 65 |
| N | 3.49 | 0.087 | 39.53 | 4002 |
