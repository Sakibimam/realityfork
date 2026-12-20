"""Print the c1 vs c16 headline table from eval/results/frozen/race_frozen.json."""
import json
import statistics as st
import sys

path = sys.argv[1] if len(sys.argv) > 1 else "eval/results/frozen/race_frozen.json"
rows = [r for r in json.load(open(path))["incidents"] if r["expected_outcome"] == "cause"]
by = {}
for r in rows:
    by.setdefault(r["incident_id"], {})[r["arm"]] = r


def f(v):
    return "n/a" if v is None else f"{v:.1f}"


print("| Incident | First correct conclusion c1 (s) | c16 (s) | Total wall c1 (s) | c16 (s) |")
print("| --- | ---: | ---: | ---: | ---: |")
for name, a in by.items():
    k = "time_to_first_sql_supported_correct_conclusion_s"
    print(f"| {name} | {f(a['c1'][k])} | {f(a['c16'][k])} | {f(a['c1']['wall_clock_s'])} | {f(a['c16']['wall_clock_s'])} |")
k = "time_to_first_sql_supported_correct_conclusion_s"
both = [a for a in by.values() if a["c1"][k] is not None and a["c16"][k] is not None]
m = lambda arm, key, src: st.median(a[arm][key] for a in src)
print(f"| Median ({len(both)} incidents where both arms reached a conclusion; wall over all {len(by)}) | {m('c1', k, both):.1f} | {m('c16', k, both):.1f} | {m('c1', 'wall_clock_s', by.values()):.1f} | {m('c16', 'wall_clock_s', by.values()):.1f} |")
for arm in ("c1", "c16"):
    t = sum(a[arm]["tokens"] for a in by.values())
    c = sum(a[arm]["cost_usd"] for a in by.values())
    w = sum(a[arm]["wall_clock_s"] for a in by.values())
    print(f"{arm}: tokens {t}, cost {c:.4f}, wall total {w:.1f}")
print(f"wall speedup median per incident: {st.median(a['c1']['wall_clock_s'] / a['c16']['wall_clock_s'] for a in by.values()):.1f}x")
print(f"first-conclusion speedup median: {st.median(a['c1'][k] / a['c16'][k] for a in both):.1f}x")
