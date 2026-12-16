# Customer discovery: strategy-monoculture measurement (hypotheses only)

Everything here is a hypothesis to test in interviews. None of it is evidence of demand. The study behind it is a
simulation: bots written by `claude-opus-5-5` in December 2026, traded in our simulator, with no live trading and no
real exchange data.

## What would be sold
A measurement, not a trading signal: given a set of strategies (code, or behavior logs), report how many effectively
independent behaviors they contain (participation ratio of the behavior-correlation matrix), which strategies are hidden
twins, and how a market or book of them responds to a standard shock in simulation. The ONE MIND study is the
proof of method. What it showed that a buyer might care about:
- the same model asked the same plain question wrote near-copies (N_eff 3.6 of 40, open loop);
- code similarity barely predicted behavior similarity, so reviewing code does not find twins;
- a single strategy can dominate a market-level stress metric.

## Who might pay (hypotheses, ranked by how testable they are)
1. **Multi-manager / pod platforms** allocating to many internal teams. Hypothesis: they already measure return
   correlation, but not whether teams' *code* came from the same model and so will fail together out of sample.
2. **Prop firms and retail-algo platforms** (marketplaces of user strategies, copy-trading, strategy competitions).
   Hypothesis: a growing share of submitted strategies is model-written, and duplicates waste capital and allocation
   slots.
3. **Exchanges and market operators**. Hypothesis: they want early warning that participants' algos are converging,
   for market-quality and stress-testing work.
4. **Risk and model-validation teams at banks and asset managers**. Hypothesis: model-risk policy will start to ask
   whether model-generated code was validated for *crowding*, not only for correctness.
5. **Regulators and central-bank research groups**. Hypothesis: they want an open method for the "AI concentration"
   risk that FSB (2024) and the Bank of England (2025) describe. More likely a research collaboration than a customer.

## Ten interview questions
Ask about past behavior, not opinions about a future product.
1. Walk me through the last time two of your strategies or teams lost money at the same time. How did you find out they
   were related?
2. How do you currently measure overlap between strategies before allocating capital? What does it miss?
3. Roughly what share of new strategy code at your firm was drafted with an AI assistant in the last six months? How do
   you know?
4. When a strategy is submitted or reviewed, does anyone record which tools or models helped write it?
5. Have you ever found two strategies that looked different in code but behaved the same? What did it cost?
6. Who owns crowding risk in your organisation, and what report do they look at weekly?
7. What would you do differently on the day you learned that 30% of your book's strategies were one behavior?
8. What data could you share for a pilot: code, fills, positions, or only returns? Under what conditions?
9. What have you paid for risk analytics in the last year, and who signed off?
10. If this measurement existed today, what decision would it change in the next quarter?

## Answers that would kill the idea
- "Return correlation already catches this, early enough to act." If buyers can see overlap in returns before it
  costs them, a behavior-level measure adds little.
- "We never let model-written code near production," backed by a process they actually enforce.
- Nobody can name a past loss caused by hidden strategy overlap, or the losses they name were small.
- Buyers will share only returns, never code or position-level behavior. Then the method reduces to existing
  return-correlation tools.
- The decision-maker for risk analytics has no budget line for it, and it would come out of trading P&L.
- Simulated shock responses are not trusted at all ("show me live data or nothing"). That would confine the product to
  pure diversity measurement.

## Next steps
Run 10 interviews across segments 1–3 before building anything new. Record each answer against the kill criteria
above, and update this file with what was learned, including null results.
