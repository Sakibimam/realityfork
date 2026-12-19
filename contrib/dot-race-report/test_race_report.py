import unittest
from race_report import report

def row(cid, expected="cause", t=2, cost=0.01, abstained=False):
    return dict(incident_id=cid,expected_outcome=expected,wall_clock_s=5,
        timing=dict(true_cause_survived=t is not None, time_to_first_true_cause_survivor_s=t,
                    false_survivors=0,abstained=abstained),total_tokens=10,cost_usd=cost)

def pack(a,b):
    return dict(method="fixed_time_race",model="fixture",budget_s=5,
        sequential={"incidents":a},tournament={"incidents":b})

class Tests(unittest.TestCase):
    def test_pairs_and_labels(self):
        d=report(pack([row("a"),row("b","abstain",None)], [row("b","abstain",None,abstained=True),row("a",t=3)]))
        self.assertEqual(d["faster_among_both_found"],{"sequential":1,"tournament":0})
        self.assertEqual(d["totals"]["tournament"]["abstained"],1)
    def test_late_and_missing_cost(self):
        d=report(pack([row("a",t=None,cost=None)],[row("a",t=8)]))
        self.assertEqual(d["pairs"][0]["tournament"]["outcome"],"late_survival")
        self.assertIsNone(d["totals"]["sequential"]["cost_usd"])
        self.assertEqual(d["both_found_in_budget"],0)
    def test_missing_or_duplicate(self):
        for a,b in [([row("a")],[row("b")]),([row("a"),row("a")],[row("a")])]:
            with self.assertRaises(ValueError): report(pack(a,b))
    def test_expected_disagrees(self):
        with self.assertRaises(ValueError): report(pack([row("a")],[row("a","abstain",None)]))
    def test_reject_standalone(self):
        with self.assertRaises(ValueError): report({"method":"sequential"})

if __name__ == "__main__":
    unittest.main()
