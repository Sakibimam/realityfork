# UI research: RealityFork tournament board

Question: how should an on-call data engineer watch 40 competing explanations stream in and die or survive against SQL evidence, under a clock?

## References opened (Brave harness, 2026-12-19)

| Reference | Kind | What was measured / seen | What we take |
| --- | --- | --- | --- |
| Vercel Status (vercel-status.com) | Incident timeline, public | Statuspage: dated entries, each update labelled by state word (Resolved, Update, Monitoring, Identified), calm monochrome rows, green operational pills | Verdict as a stamp word on a timestamped row; incident-log rhythm rather than dashboard cards |
| Grafana Play (play.grafana.org) | Live analytics console, public | body #040608, panel #111217, ink #c9ced4, Inter 14px, control radius 8px, hairline borders | Dark evidence console ground, one-panel-one-border, tabular numbers, quiet chrome |
| Linear (linear.app) | Craft reference | Inter Variable, white on near-black, tight tracking on headings, almost no accent colour | Restraint: one accent per view, status colours only on status |

Screenshots: `docs/img/ui-ref-vercel-status.png`, `docs/img/ui-ref-grafana.png`, `docs/img/ui-ref-linear.png`.

## Recommendation

Build the board as a dark incident console: Grafana's dark ground and hairlines, the Statuspage habit of stating a verdict as a word with a reason, Linear's restraint. One accent (selection / live / focus) and three semantic verdict colours. The signature moment is the race: cards enter in flight with a live status, then fly into Survived, Rejected or Unknown as predicates resolve, with the clock and cost meter always visible. Unknown is a real lane with its own colour and a stated reason, never a fallback.

## What changes from the previous UI

- Light paper dashboard with dot grid and a 272-point chart with colliding axis labels reads templated and noisy.
- New: dark ground, anomaly queue with dimension tabs and a clean z-ladder, one anomaly on trial, and the four-lane race board.
