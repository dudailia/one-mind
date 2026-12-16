# Related work

Compiled 2026-12-16 by the `researcher` agent (Phase 0). Every source below was opened this session: the page or PDF was fetched and its content seen. Where only the abstract or landing page was seen, the entry says so. Items I know of but did not open are listed at the end and are not cited.

## 1. LLM trading agents and LLM-written strategies

**[1] Tabasi, Gupta, Vaidya, Rana (2026). "A Thousand Agents, One Opinion: Effective Population Collapse in LLM-based Artificial Markets." SSRN preprint.**
https://doi.org/10.2139/ssrn.7416358 (abstract + introduction opened)
- Relevance: the closest prior work. It defines an effective population N_eff = N/[1+(N−1)ρ] from the mean cross-agent forecast correlation ρ. It measures ρ on 16 prompted LLM agents (one aligned model: N_eff ≈ 2.6 of 16), finds that personas do not raise diversity (ρ 0.255 → 0.341), and finds that markets with lower N_eff show less cross-market volatility dispersion.
- How ONE MIND differs: their LLM issues a forecast at every step. Our LLM writes a strategy program once, and the program then runs deterministically. We measure correlation on executed position changes in a price-time-priority order book, not on forecasts, and we test crash amplification after an identical meta-order. Their N_eff is an equicorrelation formula, and ours is the eigenvalue participation ratio. The two are not interchangeable: at N = 40 and ρ = 0.3, theirs gives ≈ 3.2 and the participation ratio gives ≈ 8.9.

**[2] Ross, So, De Simone, Pozniak, Lo (2026). "Why Better Models Can Create Riskier Systems: Evidence from LLM Agents in Financial Markets." arXiv:2609.04373.**
https://arxiv.org/abs/2609.04373 (abstract + sections 1–2 opened)
- Relevance: frontier LLMs show correlated "non-corrective" trading behaviour, and the correlation rises with capability. A shared misinformation environment turns LLM participation from stabilizing to destabilizing. Their models include Claude Haiku 4.5 and Claude Sonnet 4.6.
- How ONE MIND differs: their LLMs decide every round, prices follow a linear-impact rule (P_t = P_{t−1} + δ·net/N), and populations are homogeneous by model. We hold the model fixed, vary only the persona in the prompt, run the generated code in a limit order book, and compare against a pool of classic strategy designs.

**[3] Apte (2026). "Do LLM Trading Agents Herd? A Market Microstructure Stress Test." 2026 IEEE CIFEr, Tokyo.**
https://ieeexplore.ieee.org/document/11692423 (abstract only)
- Relevance: action concentration across 7 GPT-4o / GPT-4o-mini instances on 18 replayed events. Shared prompts produce more concentration than persona-diversified prompts. The author scopes "herding" as reduced-form action concentration.
- How ONE MIND differs: they measure one-shot buy/sell/hold labels with no market feedback. We measure binned signed position changes of executed code over full simulated sessions, and we measure market-level outcomes.

**[4] Jain (2026). "AlphaAudit: Can an AI write a trading strategy that is real, and can anything tell us in advance?" Preprint, self-published (Trivijaya Quant Research), 8 Aug 2026.**
https://ashwin-aadi.github.io/Trivijaya-Quant-Research/papers/1-alphaaudit.pdf (abstract + key findings opened)
- Relevance: a corpus of LLM-written strategy code run on historical Indian equities. An exploratory finding: candidates from two vendors produced behaviourally identical holdout return series, a duplicate cluster that sat at the median of both arms. This is direct, if small (5 candidates, not pre-registered), evidence of convergence in LLM-written strategies.
- How ONE MIND differs: it is a backtest-validity benchmark and does not study interaction. It flags duplicates by exact return identity. We measure graded similarity (participation ratio) among bots trading against each other in one market.

**[5] Wang, He, Wang (2026). "Silent Implementation Shortfall in LLM-Written Trading Code." SSRN preprint.**
https://doi.org/10.2139/ssrn.7555279 (abstract + introduction opened; conclusion seen in search excerpt)
- Relevance: LLMs that code a *given* strategy often deviate silently from it. The resulting daily implementation errors are nearly uncorrelated across strategies (pairwise 0.003–0.053), so they diversify. This is a counterpoint to the monoculture worry.
- How ONE MIND differs: they fix the strategy and measure translation error. We let the model choose the strategy, and that design layer is where common priors would show up.

## 2. Algorithmic herding and crowding

**[6] Khandani, Lo (2007). "What Happened to the Quants in August 2007?" Working paper (MIT / SSRN 1015987).**
https://www.mit.edu/~alo/Papers/august07.pdf (abstract + front matter opened)
- Relevance: the reference case for crowding. The hypothesis is that the forced unwind of one large quant equity market-neutral book hit similar portfolios through stop-loss and de-leveraging rules. This is the mechanism behind our H3 (an identical exogenous sell meta-order).
- How ONE MIND differs: their evidence is indirect and observational, using real hedge-fund data and a proxy strategy. Ours is a controlled simulation in which the crowd's composition is the treatment. We make no claim about real markets.

## 3. Model monoculture as systemic risk

**[7] Kleinberg, Raghavan (2021). "Algorithmic Monoculture and Social Welfare." PNAS 118(22); arXiv:2101.05853.**
https://arxiv.org/abs/2101.05853 (abstract opened)
- Relevance: when many decision-makers share one algorithm, collective decision quality can fall even if the algorithm is individually more accurate, and even without a shock. This is the theoretical motivation for asking whether shared authorship matters.
- How ONE MIND differs: their framework is a stylized model of ranking or selection. We measure monoculture empirically in executed trading behaviour.

**[8] Bommasani, Creel, Kumar, Jurafsky, Liang (2022). "Picking on the Same Person: Does Algorithmic Monoculture lead to Outcome Homogenization?" NeurIPS 2022; arXiv:2211.13972.**
https://arxiv.org/abs/2211.13972 (abstract opened)
- Relevance: shared training data reliably homogenizes outcomes across decision-makers. Whether a shared foundation model does so depends on how it is adapted. That suggests prompt-level adaptation (personas) may or may not break homogeneity, which our persona vs neutral pools test.
- How ONE MIND differs: their setting is fairness classification benchmarks. Ours is a trading market where correlated errors interact through price.

**[9] Financial Stability Board (2024). "The Financial Stability Implications of Artificial Intelligence." 14 Nov 2024.**
https://www.fsb.org/uploads/P14112024.pdf (report opened; section 4.2.2 read via excerpt)
- Relevance: section 4.2.2 ("Market correlations") argues that common pre-trained LLMs and training data can produce correlated outputs, amplify volatility and liquidity crunches, and raise flash-crash probability "if they are widely used to develop investment strategies". That is our exact use case.
- How ONE MIND differs: the report is a regulatory assessment with no measurement. We give one simulated, quantified test of the claim.

**[10] Bank of England, Financial Policy Committee (2025). "Financial Stability in Focus: Artificial intelligence in the financial system." April 2025.**
https://www.bankofengland.co.uk/-/media/boe/files/financial-stability-in-focus/2025/financial-stability-in-focus-artificial-intelligence-in-the-financial-system (opened)
- Relevance: it names "the potential for AI-based participants to take increasingly correlated positions", driven by a small number of vendor models, as a key systemic consideration that could worsen fire sales. It also notes IMF outreach ranked herding as the top generative-AI risk in capital markets.
- How ONE MIND differs: same as [9]. We operationalize "correlated positions" as a measured participation ratio and "fire sale" as a fixed meta-order shock.

**[11] IMF (2024). Global Financial Stability Report, October 2024, Chapter 3: "Advances in Artificial Intelligence: Implications for Capital Market Activities" (chapter summary).**
https://www.imf.org/-/media/files/publications/gfsr/2024/october/english/ch3sum.pdf.md (chapter summary only)
- Relevance: it warns that AI trading strategies may "all respond to a shock in a similar manner", raising speed and volatility under stress, and it recommends recalibrating circuit breakers.
- How ONE MIND differs: the chapter is policy analysis. We run a deterministic simulation of that scenario.

## 4. Agent-based market simulators

**[12] Byrd, Hybinette, Balch (2019). "ABIDES: Towards High-Fidelity Market Simulation for AI Research." arXiv:1904.12066.**
https://arxiv.org/abs/1904.12066 (abstract opened)
- Relevance: the standard open discrete-event limit-order-book simulator for AI trading research, with NASDAQ-style messaging and latency modelling.
- How ONE MIND differs: we use our own, smaller engine with integer ticks, price-time priority and byte-identical determinism, because the experiment needs a strict sandbox for untrusted generated code and exact reproducibility rather than latency fidelity.

**[13] Gode, Sunder (1993). "Allocative Efficiency of Markets with Zero-Intelligence Traders: Market as a Partial Substitute for Individual Rationality." Journal of Political Economy 101(1): 119–137.**
https://econpapers.repec.org/RePEc:ucp:jpolec:v:101:y:1993:i:1:p:119-37 (abstract page only)
- Relevance: the origin of zero-intelligence traders. Budget-constrained random bidders reach near-full allocative efficiency, which justifies ZI agents as structure-neutral background flow.
- How ONE MIND differs: ZI traders are our background liquidity, not our object of study.

**[14] Avellaneda, Stoikov (2008). "High-frequency trading in a limit order book." Quantitative Finance 8(3): 217–224.**
https://math.nyu.edu/~avellane/HighFrequencyTrading.pdf (first two pages opened)
- Relevance: the inventory-aware market-maker model (reservation price from exponential utility with risk aversion γ, then quotes calibrated to fill probability). It is the basis of our background market maker.
- How ONE MIND differs: we use it as fixed infrastructure. Its inventory-driven quote skew is one channel through which a meta-order and correlated bot selling move price.

## 5. Effective dimensionality and crowding measures

**[15] Chun, Canatar, Chung, Lee (2025). "Estimating Dimensionality of Neural Representations from Finite Samples." arXiv:2509.26560.**
https://arxiv.org/abs/2509.26560 (abstract opened; definition of PR seen in search excerpt)
- Relevance: it treats the participation ratio (Σλ)²/Σλ² as a standard soft count of eigenvalues, and it shows the estimate is strongly biased at small sample sizes, with a bias-corrected estimator proposed.
- How ONE MIND differs: their domain is neuroscience. For us the implication is practical: with 40 bots and a finite number of time bins, N_eff must be reported with its sampling uncertainty and checked against a null (for example, 40 independent ZI bots or time-shuffled tapes). The raw value should not be read as exact.

## Novelty statement

Prior work has already measured behavioural homogeneity among LLM trading agents, including an effective-population metric and a finding that personas do not restore diversity [1], capability-linked correlation in a simulated market [2], and duplicate clustering among LLM-written strategies [4]. ONE MIND is therefore not the first to ask whether LLM agents trading together behave as "one mind", and we will cite [1] and [2] as the closest work. Our angle is narrower: we study the strategy-authorship use case, where a model writes a bot's code once in an independent session and the code then trades deterministically, rather than an LLM deciding every tick. We measure homogeneity on executed position changes inside a price-time-priority limit order book, compare persona-prompted, neutral-prompted and classic hand-designed pools on the same tapes, and test crash amplification after an identical exogenous sell meta-order. All of this is pre-registered, with raw unedited generated code released and results limited to bots written by one Claude model in December 2026, in this simulator.

## Not opened / to check (not cited)

- Kritzman, Li, Page, Rigobon (2011), "Principal Components as a Measure of Systemic Risk", Journal of Portfolio Management (absorption ratio). I opened only a landing page that does not state the definition. Verify the eigenvector count and formula against the paper before using it.
- Hansen, Lee (2025/2026), "Financial Stability Implications of Generative AI: Taming the Animal Spirits" (FEDS 2025-090; SSRN 7482799), LLM herding lab experiments. Seen only in search results.
- SysTradeBench (arXiv 2604.04812), which reports 95.4% code similarity across models after iterative repair. Seen only in a search excerpt.
- Qiu, Han (2026), "Representation Homogeneity and Systemic Instability in AI-Dominated Financial Markets", arXiv 2604.22818. Search result only.
- Vaknin, Yellin (2026), "LLMs as Automated Trading Strategy Generators" (ATSG), arXiv 2612.17405. Search result only.
- Lopez-Lira et al. (2025), "Can Large Language Models Trade?", arXiv 2504.10789. Search result only.
- SEC Chair Gensler speeches on AI and financial stability (2023), ESMA reports on AI in markets, and Jonathan Hall (BoE, 2024) on autonomous AI trading. Not opened.
- Pedersen, "When Everyone Is Watching" / crowding measures (e.g. Lou & Polk comomentum). Not opened.
- Farmer, Patelli, Zovko (2005) on zero-intelligence order-book models. Not opened.
