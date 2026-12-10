import time
from concurrent.futures import ThreadPoolExecutor

from app.domain.contracts import POLICY
from app.errors import BusinessError, Unavailable
from app.jsoncodec import dump
from tests.support import CatalogCase, PUBLISHER, VIEWER, nonempty_example


class HandoverCase(CatalogCase):
    def setUp(self):
        super().setUp()
        self.query, self.item = nonempty_example()

    def expose(self, count, generation, picked=0):
        """Insert exposures (and optional selected events) straight into the store."""
        with self.catalog.store.transaction(write=True) as db:
            for index in range(count):
                impression = f"{generation:02d}-{self.item}-{index:04d}-" + "x" * 8
                db.execute("INSERT INTO impressions(id,actor,generation,ids) VALUES (?,?,?,?)",
                           (impression, VIEWER.name, generation, dump([self.item])))
                if index < picked:
                    db.execute("INSERT INTO responses(impression,item,event) VALUES (?,?,?)",
                               (impression, self.item, "selected"))

    def publish_new(self, old):
        staged = self.edit("stage", {"policy": {**POLICY, "marker": 1}}, "stage-new")
        return self.edit("publish", {"revision": staged["revision"],
                                     "expected_generation": old}, "publish-new")["generation"]

    def test_exact_millionth_gap_survives_rounded_rates(self):
        # Both rates round to 0.000978, but the exact gap is one part per million.
        old = self.seed()
        self.expose(1023, old, picked=1)
        new = self.publish_new(old)
        self.expose(1022, new, picked=1)
        measured = self.catalog.measurements(PUBLISHER, new)
        self.assertEqual(measured["pickup_rate"], 0.000978)
        self.assertEqual(measured["previous"]["pickup_rate"], 0.000978)
        self.assertEqual(measured["delta"]["pickup_rate"], 0.000001)
        stats = self.catalog.handover(PUBLISHER, new)
        self.assertEqual(stats["pickup_rate_delta_ppm"], 1)
        self.assertEqual(stats["signed_delta_ppm"], 1)
        self.assertEqual(stats["leading_generation"], new)

    def test_pending_receipt_holds_the_print_until_settled(self):
        old = self.seed()
        self.expose(4, old)
        new = self.publish_new(old)
        self.expose(4, new, picked=1)
        pending = self.catalog.add_receipt(VIEWER, {"generation": old, "state": "pending",
                                                    "note": "paper slip awaiting check"})
        stats = self.catalog.handover(PUBLISHER, new)
        self.assertEqual(stats["print_advice"]["decision"], "hold")
        self.assertEqual(len(stats["pending_receipts"]), 1)
        self.catalog.settle_receipt(PUBLISHER, {"receipt_id": pending["receipt_id"], "state": "void"})
        stats = self.catalog.handover(PUBLISHER, new)
        self.assertEqual(stats["print_advice"]["decision"], "print")
        self.assertEqual(stats["print_advice"]["print_generation"], new)

    def test_confirming_the_old_receipt_can_flip_the_lead_to_it(self):
        old = self.seed()
        self.expose(1023, old, picked=1)
        new = self.publish_new(old)
        self.expose(1022, new, picked=1)
        pending = self.catalog.add_receipt(VIEWER, {"generation": old, "state": "pending"})
        before = self.catalog.handover(PUBLISHER, new)
        self.assertEqual(before["pickup_rate_delta_ppm"], 1)
        self.assertEqual(before["leading_generation"], new)
        # One unverified receipt on the old version can move the lead to it.
        self.assertEqual(before["print_advice"]["decision"], "hold")
        self.catalog.settle_receipt(PUBLISHER, {"receipt_id": pending["receipt_id"], "state": "confirmed"})
        after = self.catalog.handover(PUBLISHER, new)
        self.assertEqual(after["pickup_rate_delta_ppm"], -977)
        self.assertEqual(after["signed_delta_ppm"], 977)
        self.assertEqual(after["leading_generation"], old)
        self.assertEqual(after["print_advice"]["print_generation"], old)

    def test_late_receipt_stays_with_its_original_version(self):
        old = self.seed()
        self.expose(2, old, picked=1)
        new = self.publish_new(old)
        receipt = self.catalog.add_receipt(VIEWER, {"generation": old, "state": "confirmed",
                                                    "note": "arrived after the shift"})
        self.assertEqual(receipt["generation"], old)
        # A receipt recorded against the old version is still kept there after the
        # newer version goes live; its pickup count never migrates forward.
        self.assertEqual(self.catalog.measurements(PUBLISHER, old)["pickup_count"], 2)
        self.assertEqual(self.catalog.measurements(PUBLISHER, new)["pickup_count"], 0)
        # A receipt for the same impression must stay on the version that captured it.
        with self.catalog.store.transaction() as db:
            impression = db.execute("SELECT id FROM impressions WHERE generation=? LIMIT 1",
                                    (old,)).fetchone()["id"]
        with self.assertRaises(BusinessError):
            self.catalog.add_receipt(VIEWER, {"impression_id": impression, "item_id": self.item,
                                              "generation": new})

    def test_receipt_settlement_is_retried_once(self):
        old = self.seed()
        self.expose(2, old, picked=1)
        new = self.publish_new(old)
        self.expose(2, new, picked=1)
        first = self.catalog.add_receipt(VIEWER, {"generation": old, "state": "pending"})
        second = self.catalog.add_receipt(VIEWER, {"generation": old, "state": "pending"})
        self.assertNotEqual(first["receipt_id"], second["receipt_id"])
        settled = self.catalog.settle_receipt(PUBLISHER, {"receipt_id": first["receipt_id"],
                                                          "state": "confirmed"})
        repeat = self.catalog.settle_receipt(PUBLISHER, {"receipt_id": first["receipt_id"],
                                                         "state": "confirmed"})
        self.assertTrue(settled["changed"])
        self.assertFalse(repeat["changed"])
        updated = self.catalog.handover(PUBLISHER, new)
        self.assertEqual(updated["pickup_rate_delta_ppm"], -500000)
        self.assertEqual(len(updated["pending_receipts"]), 1)

    def test_unknown_generation_is_rejected(self):
        old = self.seed()
        new = self.publish_new(old)
        with self.assertRaises(BusinessError):
            self.catalog.add_receipt(VIEWER, {"generation": 99, "state": "confirmed"})

    def test_four_desks_read_both_versions_within_sixty_milliseconds(self):
        old = self.seed()
        self.expose(90, old)
        new = self.publish_new(old)
        self.expose(90, new, picked=1)

        def read(_):
            started = time.perf_counter()
            self.catalog.measurements(PUBLISHER, old)
            stats = self.catalog.handover(PUBLISHER, new)
            return time.perf_counter() - started, stats["pickup_rate_delta_ppm"]

        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(read, range(4)))
        self.assertTrue(all(elapsed < 0.060 for elapsed, _ in results), results)
        self.assertEqual(len({ppm for _, ppm in results}), 1, results)
        self.assertEqual(results[0][1], 11111)

    def test_a_locked_reader_gives_up_within_the_same_window(self):
        # A desk should fail fast instead of hanging behind another writer's lock.
        old = self.seed()
        new = self.publish_new(old)
        import sqlite3
        lock = sqlite3.connect(self.database, isolation_level=None, timeout=4)
        try:
            lock.execute("PRAGMA locking_mode=EXCLUSIVE")
            lock.execute("BEGIN IMMEDIATE")
            lock.execute("INSERT INTO journal(actor,action,details) VALUES ('lock','hold','{}')")
            started = time.perf_counter()
            with self.assertRaises(Unavailable):
                self.catalog.measurements(PUBLISHER, new)
            self.assertLess(time.perf_counter() - started, 0.250)
        finally:
            lock.execute("COMMIT")
            lock.close()

    def test_updated_advice_and_gap_are_visible_on_measurements(self):
        old = self.seed()
        self.expose(4, old)
        new = self.publish_new(old)
        self.expose(4, new, picked=1)
        pending = self.catalog.add_receipt(VIEWER, {"generation": old, "state": "pending"})
        before = self.catalog.measurements(PUBLISHER, new)["handover"]
        self.assertEqual(before["print_advice"]["decision"], "hold")
        self.assertEqual(before["pending_receipts"][0]["id"], pending["receipt_id"])
        self.catalog.settle_receipt(PUBLISHER, {"receipt_id": pending["receipt_id"], "state": "void"})
        after = self.catalog.measurements(PUBLISHER, new)["handover"]
        self.assertEqual(after["print_advice"]["decision"], "print")
        self.assertEqual(after["signed_delta_ppm"], before["signed_delta_ppm"])
