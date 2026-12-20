# realityfork: what users said they want

One block per piece of evidence. The quote is verbatim from the URL; `gtm verify` fetches it.
Minimums: 3 X authors, 2 Reddit/HN/forum threads, 2 blogs or newsletters, 1 paper.

### Analysis starts at why, so the investigation is the product
https://x.com/Johnsontaiwo_/status/2017162857234694543
> your analysis doesn't stop at "sales dropped", it starts at why they dropped.
who: @Johnsontaiwo_
date: 2026-01-30
means: The entry point is one anomaly on the board and the output is a ranked answer to why, not another chart.

### Three executable answers need an arbiter
https://x.com/datasuperiority/status/2131916890695934140
> when three perfectly executable queries produce three different answers, who will possess the expertise to determine which one deserves to influence a billion euro decision?
who: @datasuperiority
date: 2026-12-13
means: Each explanation is falsified by its own query and survives or dies on returned rows, so rows arbitrate between competing queries.

### Verification is the scarce skill
https://x.com/derekdguo/status/2132541954575782033
> Execution got cheap. Verification did not.
who: @derekdguo
date: 2026-12-14
means: RealityFork spends its compute on falsification queries and shows the rows behind every rejection.

### The revenue-drop question has no standard workflow
https://www.reddit.com/r/analytics/comments/1y73cmo/
> Why did our revenue drop this month?
who: u/Prudent_Designer_615
date: 2026-11-27
means: Teams answer it differently every time, which leaves room for one repeatable tournament.

### Models put real numbers under the wrong label
https://www.reddit.com/r/analytics/comments/1ydb7f7/
> Models rarely made numbers up. They put real numbers under the wrong label, in sentences as confident as the right ones.
who: u/Ok-Emotion-5586
date: 2026-12-05
means: Verdicts come from rows and predicates, so no sentence a model wrote is ever the evidence.

### One query is not an investigation
https://news.ycombinator.com/item?id=47141207
> AI tools that just translate English to one SQL query and call it done
who: david-rodriguez
date: 2026-02-24
means: Forty independent falsifiers per anomaly replace a single translated query.

### Why-questions eat the reporting week
https://news.ycombinator.com/item?id=48753260
> Answering follow-up questions like "why did revenue drop?" or "how does this compare to last month?"
who: emailcalculator
date: 2026-07-01
means: Seconds-scale races turn a day of follow-ups into one run per anomaly.

### The alert is the start of the work
https://www.arcodash.com/blog/why-did-this-metric-drop/
> An alert that says "revenue is down 30%" is the start of the work. Somebody now has to find out whether it's real, and if it is, where it came from.
who: Refael (arcodash)
date: 2026-10-12
means: Data-quality hypotheses such as duplicates, missing feeds and late loads run in the same race as business causes.

### Metric-change investigation is the daily analyst job
https://data-line.vercel.app/en/metric-drop
> Investigating a metric change is a product analyst's daily work and the most popular type of interview case.
who: Data Line
means: The workflow is standard enough to automate, and the framework steps (check the data, decompose, slice, test hypotheses) map to the 40 hypothesis classes.

### Trial-and-error SQL over the whole warehouse is slow and unreliable
https://e6data.com/blog/ai-powered-root-cause-analysis-causal-attribution-engine
> Without the attribution engine, the agent would need to discover causal relationships from scratch using trial-and-error SQL, which is slow and unreliable.
who: e6data
date: 2026-05-22
means: Parallel, bounded falsification queries replace sequential trial and error while staying read-only on the real warehouse.

### Incomplete query output is not proof of absence
https://arxiv.org/abs/2611.36264
> Execution feedback can mislead text-to-SQL selectors when incomplete query outputs are treated as conclusive evidence.
who: BASIL-W authors
date: 2026-11-26
means: Verdicts never read an empty result as proof, and the abstain guard returns unknown when the needed rows do not exist.

### Plausible diagnosis and supported cause are different things
https://arxiv.org/abs/2612.10222
> Big-data agents must distinguish a plausible diagnosis from a supported cause
who: ByteDance big-data agent authors
date: 2026-12-07
means: The board separates survived, rejected and unknown, and every card opens to its SQL, predicate and returned rows.

### Data benchmarks can be solved without the data
https://arxiv.org/abs/2601.16344
> a substantial portion of tasks in current benchmarks can be solved without using the actual data
who: DSGym authors
date: 2026-01-22
means: The evaluation plants labeled incidents in real data, so a cause cannot be guessed without reading the rows.
