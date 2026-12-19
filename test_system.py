"""Automated tests mapped to Attachment J. Run: python -m unittest discover -s tests -v"""
import os, unittest
from datetime import date
from app import decision
from app.pms import PMSApi
from app.sig import parse_sig
from app.workflow import Workflow, ApprovalError

TODAY = date(2026, 11, 5)
OK = {k: "ok" for k in ["patient", "medication", "strength", "sig", "quantity", "refills", "prescriber", "date"]}


def fields(**kw):
    base = {"patient": "Jane Test", "medication": "Lisinopril", "strength": "10 mg", "sig": "1 tab PO daily",
            "quantity": "30", "refills": "0", "prescriber": "Dr. Sample", "date": "2026-11-01"}
    return {**base, **kw}


def review(pms, f, status=None):
    p = pms.find_patient(f["patient"])
    act = pms.active_prescriptions(p["patient_id"]) if p else []
    h = pms.dispensing_history(p["patient_id"], f["medication"]) if p else []
    return decision.evaluate(f, status or OK, p, act, h, today=TODAY)


class Retrieval(unittest.TestCase):
    def test_exact_active_records(self):          # P001: 2 active + 1 completed -> exactly 2
        rx = PMSApi().active_prescriptions("P001")
        self.assertEqual([r["rx_id"] for r in rx], ["RX1", "RX2"])

    def test_unknown_patient(self):
        self.assertIsNone(PMSApi().find_patient("Nobody Here"))


class Sig(unittest.TestCase):
    def test_original_preserved_and_structured(self):
        s = parse_sig("1 tab PO BID")
        self.assertEqual(s["original"], "1 tab PO BID")
        self.assertEqual((s["dose"], s["form"], s["route"], s["frequency"]), (1.0, "tablet", "oral", "twice daily"))

    def test_prn(self):
        self.assertTrue(parse_sig("2 puffs INH q4h PRN")["prn"])

    def test_ambiguous_flagged_not_guessed(self):
        s = parse_sig("5 U HS")
        self.assertTrue(s["needs_review"]); self.assertIsNone(s["frequency"])


class DecisionSupport(unittest.TestCase):
    def codes(self, f, status=None, pms=None):
        return {x["code"] for x in review(pms or PMSApi(), f, status)["flags"]}

    def test_no_refills(self):
        self.assertIn("NO_REFILLS_REMAINING", self.codes(fields()))

    def test_early_refill(self):
        f = fields(medication="Metformin", strength="500 mg", sig="1 tab PO BID")
        self.assertIn("EARLY_REFILL", self.codes(f))

    def test_allergy_conflict(self):
        f = fields(patient="Omar Sample", medication="Amoxicillin", strength="500 mg")
        self.assertIn("ALLERGY_CONFLICT", self.codes(f))

    def test_missing_and_low_confidence(self):
        self.assertIn("MISSING_REQUIRED", self.codes(fields(quantity=None)))
        self.assertIn("LOW_CONFIDENCE", self.codes(fields(), {**OK, "sig": "low_confidence"}))

    def test_clean_case_recommends_approve(self):
        f = fields(patient="Lin Demo", medication="Sertraline", strength="50 mg")
        r = review(PMSApi(), f)   # last fill 35 days ago > 22.5-day threshold, refills remain
        self.assertEqual(r["flags"], [])
        self.assertEqual(r["recommendation"], "approve")


class Gate(unittest.TestCase):
    def setUp(self):
        self.pms = PMSApi()
        self.wf = Workflow(self.pms)
        ex = {"fields": fields(patient="Lin Demo", medication="Sertraline", strength="50 mg", refills="5"), "status": OK}
        self.sid = self.wf.create("patient1", ex)
        self.wf.confirm("patient1", self.sid, {})

    def test_cannot_execute_before_approval(self):
        with self.assertRaises(ApprovalError):
            self.wf.execute(self.sid)
        self.assertIsNone(self.pms.get_transaction(1))

    def test_only_pharmacist_decides(self):
        with self.assertRaises(PermissionError):
            self.wf.decide("tech1", "technician", self.sid, "approve")

    def test_reject_blocks_execution(self):
        self.wf.decide("rph1", "pharmacist", self.sid, "reject")
        with self.assertRaises(ApprovalError):
            self.wf.execute(self.sid)

    def test_approved_payload_matches_pms_record(self):
        s = self.wf.decide("rph1", "pharmacist", self.sid, "approve")
        self.wf.execute(self.sid)
        rec = self.pms.get_transaction(s["txn_id"] or 1)
        self.assertEqual(rec["payload"], s["decision"]["approved_payload"])
        self.assertEqual(self.wf.subs[self.sid]["status"], "completed")

    def test_pms_failure_creates_no_transaction(self):
        self.wf.decide("rph1", "pharmacist", self.sid, "approve")
        self.pms.fail_next = True
        s = self.wf.execute(self.sid)
        self.assertEqual(s["status"], "failed")
        self.assertIsNone(self.pms.get_transaction(1))

    def test_failure_during_retrieval_is_safe(self):
        self.pms.fail_next = True
        sid = self.wf.create("p", {"fields": fields(), "status": OK})
        self.assertEqual(self.wf.confirm("p", sid, {})["status"], "failed")

    def test_audit_trail_complete_and_immutable(self):
        self.wf.decide("rph1", "pharmacist", self.sid, "approve"); self.wf.execute(self.sid)
        actions = [a["action"] for a in self.pms.audit_log(self.sid)]
        self.assertEqual(actions, ["extraction", "patient_confirmation", "retrieval_and_recommendation",
                                   "pharmacist_decision", "pms_transaction"])
        import sqlite3
        with self.assertRaises(sqlite3.DatabaseError):
            self.pms.db.execute("DELETE FROM audit")


class EndToEnd(unittest.TestCase):
    def test_image_extraction(self):
        import random, tempfile
        from app.extraction import extract
        from scripts.generate_data import make_label, render
        rng = random.Random(1)
        lab = make_label(rng, "T1"); lab["patient"] = "Jane Test"
        path = os.path.join(tempfile.mkdtemp(), "rx.png")
        render(lab, rng, path)
        r = extract(path)
        self.assertEqual(r["fields"]["medication"].lower(), lab["medication"].lower())
        self.assertEqual(r["sig_structured"]["original"], r["fields"]["sig"])  # SIG preserved verbatim

    def test_unsupported_and_unreadable(self):
        import tempfile
        from app.extraction import extract
        d = tempfile.mkdtemp()
        with open(f"{d}/x.exe", "w") as fh: fh.write("x")
        with self.assertRaises(ValueError): extract(f"{d}/x.exe")
        from PIL import Image
        Image.new("L", (400, 400), 255).save(f"{d}/blank.png")
        with self.assertRaises(ValueError): extract(f"{d}/blank.png")


if __name__ == "__main__":
    unittest.main()
