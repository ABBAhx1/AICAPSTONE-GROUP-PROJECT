"""
Synthetic medication-prescription image generator.

Creates realistic-looking *fictional training documents* in printed and
handwritten styles, plus image-quality variations for OCR experiments.

All generated pages are visibly marked "SYNTHETIC TRAINING SAMPLE — NOT VALID".
No real patient, prescriber, pharmacy, signature, or prescription is represented.

Usage:
    python scripts/generate_data.py 30
    python scripts/generate_data.py 100 --out-dir data --seed 7

Requires:
    python -m pip install Pillow
"""
import argparse
import json
import math
import os
import random
from datetime import date, timedelta
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont


# Fictional data only. These are training examples, not prescribing instructions.
PATIENTS = [
    ("Jordan", "Sample"), ("Taylor", "Example"), ("Morgan", "Demo"),
    ("Casey", "Fiction"), ("Avery", "Training"), ("Riley", "Mock"),
    ("Jamie", "Placeholder"), ("Alex", "Synthetic"),
]
CLINICS = [
    ("Northside Family Clinic", "100 Example Street", "Toronto, ON M0M 0M0", "(416) 555-0101"),
    ("Maple Training Medical Centre", "25 Demo Avenue", "Milton, ON M0M 0M0", "(905) 555-0132"),
    ("Lakeshore Sample Health", "8 Fictional Road", "Ottawa, ON M0M 0M0", "(613) 555-0174"),
]
PRESCRIBERS = [
    ("Dr. Riley Example", "MD"), ("Dr. Morgan Sample", "MD"),
    ("Dr. Casey Demo", "MD"), ("Dr. Avery Fiction", "MD"),
]
MEDICATIONS = [
    ("Metformin", ["500 mg", "850 mg"], "Take one tablet by mouth twice daily"),
    ("Lisinopril", ["5 mg", "10 mg", "20 mg"], "Take one tablet by mouth once daily"),
    ("Atorvastatin", ["10 mg", "20 mg", "40 mg"], "Take one tablet by mouth once daily"),
    ("Amoxicillin", ["250 mg", "500 mg"], "Take one capsule by mouth three times daily"),
    ("Levothyroxine", ["25 mcg", "50 mcg", "100 mcg"], "Take one tablet by mouth once daily"),
    ("Sertraline", ["25 mg", "50 mg", "100 mg"], "Take one tablet by mouth once daily"),
    ("Salbutamol", ["100 mcg/actuation"], "Inhale two puffs as needed"),
    ("Ibuprofen", ["200 mg", "400 mg"], "Take one tablet by mouth every six hours as needed"),
    ("Pantoprazole", ["20 mg", "40 mg"], "Take one tablet by mouth once daily"),
    ("Amlodipine", ["2.5 mg", "5 mg", "10 mg"], "Take one tablet by mouth once daily"),
]
QUANTITIES = ["14", "20", "28", "30", "60", "90"]
REFILLS = ["0", "0", "1", "2", "3"]
PHARMACIES = [
    "Example Community Pharmacy", "Maple Leaf Training Pharmacy",
    "Northside Sample Pharmacy",
]

# Cross-platform font candidates. Handwritten fonts are optional; the script
# falls back gracefully if none of them are installed.
FONT_CANDIDATES = {
    "printed": [
        r"C:\Windows\Fonts\arial.ttf",
        r"C:\Windows\Fonts\calibri.ttf",
        r"C:\Windows\Fonts\times.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf",
    ],
    "printed_bold": [
        r"C:\Windows\Fonts\arialbd.ttf",
        r"C:\Windows\Fonts\calibrib.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf",
    ],
    "hand": [
        r"C:\Windows\Fonts\segoepr.ttf",   # Segoe Print, when available
        r"C:\Windows\Fonts\comic.ttf",     # Comic Sans, when available
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Oblique.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Italic.ttf",
    ],
}

PAGE_W, PAGE_H = 1000, 1400
INK = (35, 39, 43)


def load_font(style, size):
    candidates = FONT_CANDIDATES.get(style, []) + FONT_CANDIDATES["printed"]
    for candidate in candidates:
        if os.path.exists(candidate):
            try:
                return ImageFont.truetype(candidate, size)
            except OSError:
                pass
    return ImageFont.load_default()


def text(draw, xy, value, font, fill=INK):
    draw.text(xy, str(value), font=font, fill=fill)


def wrapped_lines(draw, value, font, max_width):
    words = str(value).split()
    lines, current = [], ""
    for word in words:
        test = f"{current} {word}".strip()
        if draw.textbbox((0, 0), test, font=font)[2] <= max_width:
            current = test
        else:
            if current:
                lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines


def draw_wrapped(draw, xy, value, font, max_width, line_gap=8, fill=INK):
    x, y = xy
    lines = wrapped_lines(draw, value, font, max_width)
    line_height = font.size + line_gap
    for line in lines:
        text(draw, (x, y), line, font, fill)
        y += line_height
    return y


def make_record(rng, source_index):
    first, last = rng.choice(PATIENTS)
    clinic = rng.choice(CLINICS)
    prescriber, credential = rng.choice(PRESCRIBERS)
    medication, strengths, directions = rng.choice(MEDICATIONS)
    issued = date(2025, 1, 1) + timedelta(days=rng.randint(0, 650))
    return {
        "source_id": f"RX{source_index:04d}",
        "patient_name": f"{first} {last}",
        "patient_dob": (date(1960, 1, 1) + timedelta(days=rng.randint(0, 18000))).isoformat(),
        "clinic_name": clinic[0],
        "clinic_address": clinic[1],
        "clinic_location": clinic[2],
        "clinic_phone": clinic[3],
        "prescriber_name": prescriber,
        "prescriber_credential": credential,
        "medication": medication,
        "strength": rng.choice(strengths),
        "dosage_instructions": directions,
        "quantity": rng.choice(QUANTITIES),
        "refills": rng.choice(REFILLS),
        "date_issued": issued.isoformat(),
        "pharmacy": rng.choice(PHARMACIES),
    }


def paper_background(rng):
    # Slightly warm paper with subtle, low-amplitude scan texture.
    base = rng.randint(247, 253)
    img = Image.new("RGB", (PAGE_W, PAGE_H), (base, base - 1, base - 4))
    px = img.load()
    for _ in range(18000):
        x, y = rng.randrange(PAGE_W), rng.randrange(PAGE_H)
        delta = rng.choice([-3, -2, -1, 1, 2])
        r, g, b = px[x, y]
        px[x, y] = (max(0, min(255, r + delta)),
                    max(0, min(255, g + delta)),
                    max(0, min(255, b + delta)))
    return img


def draw_watermark(draw, font):
    # Repeated, prominent marking prevents synthetic pages being mistaken
    # for real prescriptions.
    label = "SYNTHETIC TRAINING SAMPLE - NOT VALID"
    for y in (650, 1240):
        text(draw, (105, y), label, font, fill=(190, 190, 190))


def draw_signature(draw, rng, x, y, scale=1.0):
    # Abstract generated pen strokes, not a real person's signature.
    for _ in range(4):
        points = []
        for i in range(18):
            px = x + int(i * 7 * scale)
            py = y + int((math.sin(i * 0.8 + rng.random()) * 12
                          + rng.randint(-4, 4)) * scale)
            points.append((px, py))
        draw.line(points, fill=(45, 55, 75), width=max(1, int(2 * scale)))


def render_printed(record, rng):
    img = paper_background(rng)
    d = ImageDraw.Draw(img)
    regular = load_font("printed", 27)
    small = load_font("printed", 21)
    bold = load_font("printed_bold", 31)
    title = load_font("printed_bold", 39)

    template = rng.randrange(3)
    if template == 0:
        text(d, (70, 55), record["clinic_name"], title)
        text(d, (70, 108), record["clinic_address"], small)
        text(d, (70, 142), record["clinic_location"], small)
        text(d, (70, 176), f"Phone: {record['clinic_phone']}", small)
        d.line((70, 220, 930, 220), fill=(80, 85, 90), width=3)
        text(d, (70, 255), "MEDICATION PRESCRIPTION", bold)
    elif template == 1:
        d.rectangle((55, 45, 945, 220), outline=(90, 95, 100), width=3)
        text(d, (85, 68), record["clinic_name"], title)
        text(d, (85, 125), record["clinic_address"], small)
        text(d, (85, 158), f"{record['clinic_location']}  |  {record['clinic_phone']}", small)
        text(d, (70, 260), "PRESCRIPTION", bold)
    else:
        text(d, (70, 60), "Rx", title)
        text(d, (170, 70), record["clinic_name"], bold)
        text(d, (170, 112), record["clinic_address"], small)
        text(d, (170, 145), f"{record['clinic_location']}  |  {record['clinic_phone']}", small)
        d.line((70, 205, 930, 205), fill=(100, 100, 100), width=2)
        text(d, (70, 240), "PRESCRIPTION ORDER", bold)

    y = 330 if template != 1 else 330
    text(d, (75, y), f"Patient: {record['patient_name']}", regular)
    text(d, (75, y + 48), f"Date of birth: {record['patient_dob']}", small)
    text(d, (650, y + 48), f"Issued: {record['date_issued']}", small)
    d.line((70, y + 100, 930, y + 100), fill=(160, 160, 160), width=2)

    text(d, (80, y + 135), "Rx", title)
    text(d, (160, y + 145), f"{record['medication']} {record['strength']}", bold)
    d.line((155, y + 190, 920, y + 190), fill=(190, 190, 190), width=1)

    text(d, (90, y + 230), "Directions:", small)
    draw_wrapped(d, (235, y + 225), record["dosage_instructions"], regular, 650)
    text(d, (90, y + 325), f"Quantity: {record['quantity']}", regular)
    text(d, (430, y + 325), f"Refills: {record['refills']}", regular)
    text(d, (90, y + 390), f"Send to: {record['pharmacy']}", small)

    d.line((90, y + 590, 490, y + 590), fill=(70, 70, 70), width=2)
    draw_signature(d, rng, 105, y + 555, 1.0)
    text(d, (90, y + 610), f"{record['prescriber_name']}, {record['prescriber_credential']}", small)
    text(d, (90, y + 645), "Prescriber signature (synthetic)", small)

    draw_watermark(d, load_font("printed_bold", 30))
    text(d, (70, 1330), "FICTIONAL DATA FOR SOFTWARE TESTING ONLY", small, fill=(145, 40, 40))
    return img


def render_handwritten(record, rng):
    img = paper_background(rng)
    d = ImageDraw.Draw(img)
    hand = load_font("hand", 31)
    hand_large = load_font("hand", 37)
    printed = load_font("printed", 21)

    # Handwritten style is simulated with a slanted font, irregular baselines,
    # and pen-like strokes. The document remains clearly marked synthetic.
    text(d, (75, 65), record["clinic_name"], load_font("printed_bold", 34))
    text(d, (75, 112), record["clinic_address"], printed)
    text(d, (75, 145), f"{record['clinic_location']}  |  {record['clinic_phone']}", printed)
    d.line((70, 200, 930, 200), fill=(120, 120, 120), width=2)

    entries = [
        ("Patient:", record["patient_name"]),
        ("DOB:", record["patient_dob"]),
        ("Date:", record["date_issued"]),
    ]
    y = 255
    for label, value in entries:
        text(d, (85, y), label, printed)
        text(d, (245, y + rng.randint(-3, 4)), value, hand)
        y += 58

    text(d, (85, 470), "Rx", hand_large)
    text(d, (165, 480 + rng.randint(-4, 4)),
         f"{record['medication']} {record['strength']}", hand_large)
    d.line((155, 535, 900, 535), fill=(150, 150, 150), width=1)

    text(d, (90, 585), "Sig:", hand)
    draw_wrapped(d, (190, 580), record["dosage_instructions"], hand, 700, line_gap=13)
    text(d, (90, 750), f"Qty: {record['quantity']}", hand)
    text(d, (410, 750), f"Refills: {record['refills']}", hand)
    text(d, (90, 825), f"Pharmacy: {record['pharmacy']}", hand)

    text(d, (90, 1050), "Prescriber:", printed)
    draw_signature(d, rng, 250, 1035, 1.2)
    text(d, (90, 1110), record["prescriber_name"], hand)
    text(d, (90, 1155), "Synthetic signature mark", printed)

    draw_watermark(d, load_font("printed_bold", 30))
    text(d, (70, 1330), "FICTIONAL DATA FOR SOFTWARE TESTING ONLY", printed, fill=(145, 40, 40))
    return img


def degrade(img, rng, condition):
    if condition.get("blur"):
        img = img.filter(ImageFilter.GaussianBlur(condition["blur"]))
    if condition.get("rotate"):
        img = img.rotate(condition["rotate"], resample=Image.Resampling.BICUBIC,
                         expand=False, fillcolor=(247, 246, 242))
    if condition.get("contrast"):
        from PIL import ImageEnhance
        img = ImageEnhance.Contrast(img).enhance(condition["contrast"])
    if condition.get("noise"):
        # Add subtle scan noise without destroying the text.
        px = img.load()
        for _ in range(int(condition["noise"] * PAGE_W * PAGE_H)):
            x, y = rng.randrange(PAGE_W), rng.randrange(PAGE_H)
            delta = rng.choice([-18, -10, 10, 18])
            r, g, b = px[x, y]
            px[x, y] = tuple(max(0, min(255, c + delta)) for c in (r, g, b))
    return img


def main(n_sources=30, out_dir="data", seed=7):
    rng = random.Random(seed)
    out_path = Path(out_dir)
    image_dir = out_path / "images"
    image_dir.mkdir(parents=True, exist_ok=True)

    conditions = [
        ("clean", {}),
        ("light_blur", {"blur": 0.7}),
        ("blur_rotate", {"blur": 1.0, "rotate": 1.5}),
        ("scan_noise", {"noise": 0.012, "contrast": 0.94}),
    ]
    rows = []

    for i in range(n_sources):
        record = make_record(rng, i)
        split = "test" if i % 5 == 4 else "train"

        # Two visual styles per source. Each variant of the same source stays
        # in the same split to prevent train/test leakage.
        styles = [
            ("printed", render_printed(record, rng)),
            ("handwritten", render_handwritten(record, rng)),
        ]
        for style_name, base_img in styles:
            for condition_name, condition in rng.sample(conditions, 3):
                filename = f"{record['source_id']}_{style_name}_{condition_name}.png"
                image = degrade(base_img.copy(), rng, condition)
                image_path = image_dir / filename
                image.save(image_path)
                rows.append({
                    **record,
                    "image": str(image_path).replace("\\", "/"),
                    "appearance": style_name,
                    "condition": condition_name,
                    "split": split,
                })

    labels_path = out_path / "labels.json"
    with labels_path.open("w", encoding="utf-8") as f:
        json.dump(rows, f, indent=2, ensure_ascii=False)

    print(f"Generated {len(rows)} images from {n_sources} fictional source prescriptions.")
    print(f"Images: {image_dir.resolve()}")
    print(f"Labels: {labels_path.resolve()}")
    print("Each source has printed and handwritten variants; all variants share one split.")
    print("All documents are visibly marked as synthetic training samples.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Generate synthetic medication prescription images.")
    parser.add_argument("n_sources", nargs="?", type=int, default=30)
    parser.add_argument("--out-dir", default="data")
    parser.add_argument("--seed", type=int, default=7)
    args = parser.parse_args()
    main(args.n_sources, args.out_dir, args.seed)
