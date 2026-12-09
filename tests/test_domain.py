from unittest import TestCase

from app.domain.contracts import DEMOS,POLICY,Q,RECORDS
from app.domain.engine import evaluate
from app.domain.workflow import apply


class PantryPairsTests(TestCase):
    def test_examples(self):
        for q,key in DEMOS:
            self.assertEqual(next(iter(evaluate(q,RECORDS,POLICY,{})["items"]),{}).get("id"),key)

    def test_safety_declaration_missing_is_not_treated_as_empty(self):
        result=evaluate(Q,RECORDS,POLICY,{})
        self.assertEqual(result["excluded"]["unsafe_or_missing_declaration"],1)
        self.assertFalse(any("MUNG" in row["id"] or "PEAS" in row["id"] for row in result["items"]))

    def test_lowest_surplus_rounded_to_available_bag_sizes(self):
        first=evaluate({**Q,"people":3},RECORDS,POLICY,{})["items"][0]
        self.assertEqual([(row["bags"],row["servings"]) for row in first["lots"]],[(1,3),(2,4)])

    def test_diversity_covers_alternate_raw_materials_before_repeating(self):
        order=evaluate({**Q,"avoid":[]},RECORDS,POLICY,{})["items"]
        self.assertEqual([row["id"] for row in order[:2]],["G-RICE+P-LENT","G-MILL+P-PEAS"])

    def test_near_expiry_exact_cutoff(self):
        self.assertTrue(evaluate({**Q,"day":26},RECORDS,POLICY,{})["items"])
        self.assertNotIn("G-RICE+P-LENT",{row["id"] for row in evaluate({**Q,"day":27},RECORDS,POLICY,{})["items"]})

    def test_issue_decrements_both_lots_once(self):
        recipe={"intake":"F-41","request":Q,"pair":"G-RICE+P-LENT"}
        output=apply("issue_pair",recipe,RECORDS,POLICY,{"generation":1})
        rice,lentil,receipt=output["changes"]
        self.assertEqual((rice["stock"],lentil["stock"]),(8,8))
        again=apply("issue_pair",recipe,[*RECORDS,receipt],POLICY,{"generation":2})
        self.assertTrue(again["response"]["already_issued"])

    def test_quarantine_requires_picking_replacement(self):
        update=apply("quarantine_lot",{"id":"G-RICE","cause":"label_recall"},RECORDS,POLICY,{})["changes"][0]
        rows=[update,*RECORDS[1:]]
        self.assertEqual(evaluate(Q,rows,POLICY,{})["items"][0]["id"],"G-MILL+P-LENT")
        with self.assertRaisesRegex(ValueError,"no longer"):
            apply("issue_pair",{"intake":"F-41","request":Q,"pair":"G-RICE+P-LENT"},rows,POLICY,{})
