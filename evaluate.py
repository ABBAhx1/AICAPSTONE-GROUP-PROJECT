
"""Per-field evaluation of extraction (NFR-09) + error analysis by image condition.

Compares iteration 1 (raw OCR) with iteration 2 (OpenCV preprocessing).
Uses the actual field names in data/labels.json.
"""

import json
import sys
from collections import defaultdict

from sklearn.metrics import precision_recall_fscore_support
from app.extraction import FIELDS, ocr_text, parse_fields


norm = lambda v: " ".join(str(v or "").lower().split())

# Maps extraction field names to labels.json field names.
LABEL_MAP = {
    "patient": "patient_name",
    "medication": "medication",
    "strength": "strength",
    "sig": "dosage_instructions",
    "quantity": "quantity",
    "refills": "refills",
    "prescriber": "prescriber_name",
    "date": "date_issued",
}


def run(rows, preprocess_image):
    per_field = {k: ([], []) for k in FIELDS}
    errors = defaultdict(lambda: defaultdict(int))

    for r in rows:
        try:
            f = parse_fields(ocr_text(r["image"], preprocess_image))
        except Exception as e:
            print(f"Extraction error for {r.get('image')}: {e}")
            f = dict.fromkeys(FIELDS)

        for k in FIELDS:
            truth_key = LABEL_MAP.get(k, k)

            if truth_key not in r:
                raise KeyError(
                    f"Missing label field '{truth_key}' "
                    f"for extraction field '{k}'"
                )

            ok = norm(f.get(k)) == norm(r[truth_key])

            per_field[k][0].append(1)
            per_field[k][1].append(1 if ok else 0)

            if not ok:
                errors[r.get("condition", "unknown")][k] += 1

    out = {}

    for k, (yt, yp) in per_field.items():
        p, rc, f1, _ = precision_recall_fscore_support(
            yt, yp, average="binary", zero_division=0
        )

        out[k] = {
            "precision": round(p, 3),
            "recall": round(rc, 3),
            "f1": round(f1, 3),
            "accuracy": round(sum(yp) / len(yp), 3) if yp else 0,
        }

    return out, {c: dict(v) for c, v in errors.items()}


def main(labels="data/labels.json", split="test"):
    with open(labels, encoding="utf-8") as file:
        rows = [
            r for r in json.load(file)
            if r["split"] == split
        ]

    report = {}

    for name, prep in [
        ("iteration_1_raw_ocr", False),
        ("iteration_2_opencv_preprocess", True),
    ]:
        metrics, errors = run(rows, prep)

        report[name] = {
            "per_field": metrics,
            "errors_by_condition": errors,
        }

        print(f"\n== {name} ({len(rows)} unseen {split} images) ==")

        for k, m in metrics.items():
            print(f"{k:15s} acc={m['accuracy']:.2f}")

    with open("data/evaluation.json", "w", encoding="utf-8") as file:
        json.dump(report, file, indent=2)

    print("\nEvaluation saved to data/evaluation.json")


if __name__ == "__main__":
    main(*sys.argv[1:])
