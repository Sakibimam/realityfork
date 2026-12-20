# realityfork: design

What the user sees and does, screen by screen, and the visual system it uses.

## The core loop

The analyst picks a detected anomaly from the queue and presses Run tournament. Hypotheses stream in, each compiles to SQL, and cards move across four lanes as predicates resolve. The analyst opens a card to read the SQL, the predicate and the returned rows behind its verdict.

## Screens

- Anomaly queue: detected anomalies with dimension tabs and a same-weekday z-ladder.
- Race board: four lanes, In flight, Survived, Rejected and Unknown, with cards moving as each predicate resolves.
- Hypothesis card: the claim, its model latency and its current verdict.
- Evidence drawer: the hypothesis, each query's predicate, SQL and returned rows.
- Header: a live clock, a token counter and a cost meter.
- Phone layout: the board as a single scrolling column for a quick check away from a desk.

## States (empty, loading, error, success)

- Empty: the queue lists detected anomalies and the board waits for a run.
- Loading: hypotheses stream into In flight as they are generated, compiled and executed.
- Error: a query that fails or times out leaves its hypothesis in Unknown with the failure in the drawer.
- Success: Survived holds the causes the data could not kill, Rejected holds the rest with their rows, and Unknown holds what the data cannot decide.

## Visual system

A dark incident console: monospace for SQL and rows, one colour per lane, cards that move rather than fade so a verdict is seen arriving, and a drawer that always shows the raw rows next to the claim.
