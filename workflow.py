"""Workflow agent: confirmation -> retrieval -> decision support -> pharmacist gate -> execution -> audit."""
import json, uuid
from . import decision
from .pms import PMSApi, now

PAYLOAD_KEYS = ["patient_id", "medication", "strength", "sig", "quantity", "refills", "prescriber", "date"]


class ApprovalError(Exception):
    pass


class Workflow:
    def __init__(self, pms: PMSApi):
        self.pms = pms
        self.subs = {}

    def create(self, actor, extraction):
        sid = uuid.uuid4().hex[:10]
        self.subs[sid] = {"id": sid, "status": "extracted", "extraction": extraction, "confirmed": None,
                          "review": None, "decision": None, "txn_id": None, "error": None,
                          "owner": actor, "events": []}
        self._event(sid, "extracted", "Prescription extracted", "Prescription image was read and structured fields were prepared.")
        self.pms.audit(actor, "extraction", sid, {"fields": extraction["fields"], "status": extraction["status"]})
        return sid

    def _event(self, sid, stage, title, detail=""):
        self.subs[sid]["events"].append({"stage": stage, "title": title, "detail": detail, "at": now()})

    def timeline(self, sid):
        s = self.subs[sid]
        events = {event["stage"]: event for event in s["events"]}
        steps = []
        definitions = [
            ("extracted", "Extracted", "Prescription image read"),
            ("confirmed", "Confirmed", "Patient checked the prescription details"),
            ("retrieved", "Retrieved from PMS", "Patient and medication records retrieved"),
            ("flagged", "Flags reviewed", "Decision support evaluated"),
            ("approved", "Pharmacist decision", "A pharmacist records the final decision"),
            ("written_to_pms", "Written to PMS", "Approved prescription transaction recorded"),
        ]
        for stage, title, pending in definitions:
            event = events.get(stage)
            state = "complete" if event else "pending"
            if not event and stage in ("confirmed", "retrieved", "flagged", "approved") and s["status"] in ("failed",):
                state = "blocked"
            steps.append({"stage": stage, "title": title, "detail": event["detail"] if event else pending,
                          "at": event["at"] if event else None, "status": state})
        if s["decision"] and s["decision"].get("choice") != "approve":
            decision = steps[4]
            event = events.get("decision_recorded")
            decision.update({"status": "complete", "at": event["at"] if event else None,
                             "detail": event["detail"] if event else "Pharmacist decision recorded."})
            decision["title"] = {"reject": "Rejected", "clarify": "Clarification requested"}.get(s["decision"]["choice"], "Decision recorded")
        return steps

    def confirm(self, actor, sid, corrected_fields):
        s = self.subs[sid]
        fields = {**s["extraction"]["fields"], **{k: v for k, v in corrected_fields.items() if v not in (None, "")}}
        s["confirmed"] = fields
        # Corrected/confirmed fields are patient-verified: clear low_confidence for them, keep 'missing' honest.
        status = {k: ("ok" if fields.get(k) else "missing") for k in fields}
        s["status"] = status
        self._event(sid, "confirmed", "Prescription confirmed", "Patient-confirmed details were submitted for PMS review.")
        self.pms.audit(actor, "patient_confirmation", sid, {"fields": fields})
        return self._prepare(sid)

    def _prepare(self, sid):
        s = self.subs[sid]
        try:
            f = s["confirmed"]
            patient = self.pms.find_patient(f.get("patient") or "", f.get("patient_dob") or None)
            active = self.pms.active_prescriptions(patient["patient_id"]) if patient else []
            hist = self.pms.dispensing_history(patient["patient_id"], f["medication"]) if patient and f.get("medication") else []
            s["review"] = decision.evaluate(f, s["status"], patient, active, hist)
            if patient:
                s["review"]["evidence"]["prescriptions"] = self.pms.patient_prescriptions(patient["patient_id"])
                s["review"]["evidence"]["all_dispensing_history"] = self.pms.patient_dispensing_history(patient["patient_id"])
            self._event(sid, "retrieved", "PMS records retrieved", f"Found {len(s['review']['evidence'].get('prescriptions', []))} prescription records and {len(s['review']['evidence'].get('all_dispensing_history', []))} dispensing records." if patient else "No matching patient record was found.")
            flags = s["review"]["flags"]
            self._event(sid, "flagged", "Safety review complete", f"{len(flags)} decision support flag(s); recommendation: {s['review']['recommendation']}." if flags else "No decision support flags found; recommendation: approve, subject to pharmacist review.")
            s["status"] = "queued"
            self.pms.audit("agent", "retrieval_and_recommendation", sid,
                           {"recommendation": s["review"]["recommendation"], "flags": [x["code"] for x in s["review"]["flags"]]})
        except Exception as e:  # FR-16: fail safe, no transaction
            s["status"], s["error"] = "failed", str(e)
            self._event(sid, "failed", "PMS review could not complete", str(e))
            self.pms.audit("agent", "failure", sid, {"error": str(e)})
        return s

    def decide(self, actor, role, sid, choice, note=""):
        if role != "pharmacist":
            raise PermissionError("only a pharmacist can decide")
        if choice not in {"approve", "reject", "clarify"}:
            raise ValueError("invalid decision")
        s = self.subs[sid]
        if s["status"] != "queued":
            raise ApprovalError(f"submission not awaiting decision (status={s['status']})")
        s["decision"] = {"choice": choice, "by": actor, "note": note}
        self._event(sid, "approved" if choice == "approve" else "decision_recorded",
                    "Prescription approved" if choice == "approve" else f"Pharmacist decision: {choice}",
                    f"Decision recorded by {actor}.")
        if choice == "approve":
            f = s["confirmed"]
            patient = s["review"]["evidence"]["patient"]
            s["decision"]["approved_payload"] = {**{k: f.get(k) for k in PAYLOAD_KEYS if k != "patient_id"},
                                                 "patient_id": patient["patient_id"]}
        s["status"] = {"approve": "approved", "reject": "rejected", "clarify": "clarification_requested"}[choice]
        self.pms.audit(actor, "pharmacist_decision", sid, s["decision"])
        return s

    def execute(self, sid):
        """Agent execution (FR-13/14): refuses without approval; verifies the PMS record equals the approved payload."""
        s = self.subs[sid]
        if s["status"] != "approved" or not s["decision"] or s["decision"]["choice"] != "approve":
            raise ApprovalError("no pharmacist approval: transaction not submitted")
        payload = s["decision"]["approved_payload"]
        try:
            txn_id = self.pms.submit_transaction(sid, payload)
            rec = self.pms.get_transaction(txn_id)
            if rec["payload"] != json.loads(json.dumps(payload)):
                s["status"], s["error"] = "failed", "payload mismatch"   # fail closed
                self.pms.audit("agent", "execution_mismatch", sid, {"expected": payload, "actual": rec["payload"]})
                return s
            s["status"], s["txn_id"] = "completed", txn_id
            s["pms_after"] = {"transaction": rec, "prescriptions": self.pms.patient_prescriptions(payload["patient_id"]),
                              "dispensing_history": self.pms.patient_dispensing_history(payload["patient_id"])}
            self._event(sid, "written_to_pms", "Written to PMS", f"Transaction {txn_id} created; active prescription record TXN{txn_id} added. No dispensing event was created.")
            self.pms.audit("agent", "pms_transaction", sid, {"txn_id": txn_id, "result": "created"})
        except Exception as e:
            s["status"], s["error"] = "failed", str(e)
            self.pms.audit("agent", "failure", sid, {"error": str(e)})
        return s
