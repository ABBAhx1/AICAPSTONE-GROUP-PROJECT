"""Rule-based, testable decision support. Produces evidence + flags + a *recommendation only*.
Never authorizes dispensing, diagnoses, or changes doses (Attachment A safety boundary)."""
from datetime import date

ALLERGY_CLASSES = {"penicillin": {"penicillin v", "amoxicillin", "ampicillin"}, "sulfa": {"sulfamethoxazole"}}
EARLY_REFILL_FRACTION = 0.75   # configurable test condition, not clinical guidance
REQUIRED = ["patient", "medication", "strength", "sig", "quantity", "refills", "prescriber", "date"]


def _flag(code, severity, message, evidence=None):
    return {"code": code, "severity": severity, "message": message, "evidence": evidence or {}}


def evaluate(fields, status, patient, active_rx, history, today=None):
    today = today or date.today()
    flags = []
    missing = [k for k in REQUIRED if not fields.get(k)]
    if missing:
        flags.append(_flag("MISSING_REQUIRED", "block", f"Missing: {', '.join(missing)}", {"fields": missing}))
    low = [k for k, v in status.items() if v == "low_confidence"]
    if low:
        flags.append(_flag("LOW_CONFIDENCE", "block", f"Low-confidence fields: {', '.join(low)}", {"fields": low}))
    if patient is None:
        flags.append(_flag("PATIENT_NOT_FOUND", "block", "No matching patient in PMS"))
        return _result(flags, patient, [], history)
    med = (fields.get("medication") or "").lower()
    for allergen in patient["allergies"]:
        if med and med in ALLERGY_CLASSES.get(allergen.lower(), {allergen.lower()}):
            flags.append(_flag("ALLERGY_CONFLICT", "block", f"Patient allergy on file: {allergen}", {"allergy": allergen}))
    match = [r for r in active_rx if r["medication"].lower() == med and
             (not fields.get("strength") or r["strength"].lower() == fields["strength"].lower())]
    if not match:
        flags.append(_flag("NO_ACTIVE_RX", "info", "No matching active prescription (treated as new prescription)"))
    else:
        rx = match[0]
        if rx["refills"] <= 0:
            flags.append(_flag("NO_REFILLS_REMAINING", "block", "No refills remaining; prescriber authorization needed",
                               {"rx_id": rx["rx_id"]}))
        if history:
            last = history[-1]
            elapsed = (today - date.fromisoformat(last["dispense_date"])).days
            if elapsed < EARLY_REFILL_FRACTION * last["days_supply"]:
                flags.append(_flag("EARLY_REFILL", "block", f"Last dispensed {elapsed} days ago (supply {last['days_supply']} days)",
                                   {"rx_id": rx["rx_id"], "days_since": elapsed}))
    return _result(flags, patient, match, history)


def _result(flags, patient, match, history):
    blocking = [f for f in flags if f["severity"] == "block"]
    return {"flags": flags, "recommendation": "clarify" if blocking else "approve",
            "evidence": {"patient": patient, "matching_rx": match, "dispensing_history": history}}
