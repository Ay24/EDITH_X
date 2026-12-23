"""Deterministic 200-Case KaveriCart Help Desk Dataset Generator (140 Practice + 60 Sealed Exam)."""
from __future__ import annotations

from dataclasses import asdict
import json
from pathlib import Path
import random
from typing import Any

from apprentice.helpdesk.rules import TicketRecord, evaluate_ticket


_PRACTICE_NAMES = [
    "Rohan Sharma", "Ananya Iyer", "Vikram Malhotra", "Neha Kulkarni", "Arjun Nair",
    "Priya Verma", "Karthik Reddy", "Sneha Joshi", "Siddharth Gupta", "Divya Menon",
    "Rahul Bose", "Meera Krishnan", "Amitabh Das", "Pooja Bansal", "Nitin Deshmukh",
]

_EXAM_NAMES = [
    "Devika Kapoor", "Harshvardhan Rao", "Tanvi Sengupta", "Pranav Chatterjee", "Ishita Bhatia",
    "Kunal Patwardhan", "Shreya Tiwari", "Manish Chauhan", "Aarohi Nambiar", "Gaurav Shetty",
    "Ritu Agarwal", "Saurabh Saxena", "Lavanya Pillai", "Nikhil Khurana", "Komal Trivedi",
]

_PRODUCTS = [
    "KaveriPro Air Purifier", "Nimbus Mechanical Keyboard", "SmartKettle X2",
    "AeroDesk Ergonomic Chair", "Veda 4K Monitor", "Pulse ANC Headphones",
    "UltraCharge 100W Dock", "HydroFilter Pitcher", "Lumen Desk Lamp",
]


def _render_ticket_text(rng: random.Random, rec: dict[str, Any], is_exam: bool) -> str:
    product = rng.choice(_PRODUCTS)
    order_phrase = f"order {rec['order_id']}" if rec["order_id"] else "an older order (forgot order number)"
    amt_styles = [f"₹{rec['amount_inr']:,.0f}", f"Rs. {int(rec['amount_inr'])}", f"INR {int(rec['amount_inr'])}"]
    amt_str = rng.choice(amt_styles)
    partner_tag = rng.choice(["[Partner B2B Account]", "as an official KaveriCart reseller partner,", "under our partner SLA,"]) if rec["is_partner"] else ""
    tier_tag = "I am a VIP member." if rec["customer_tier"] == "vip" and rng.random() < 0.7 else ""

    if rec["chargeback_open"] or rec["task_type"] == "fraud_dispute":
        templates = [
            f"Hi, {partner_tag} I already raised a bank chargeback dispute for {order_phrase} ({product}, {amt_str}) delivered {rec['days_since_delivery']} days ago. Still waiting on refund!",
            f"URGENT: Unauthorized card transaction reported with my bank on {order_phrase} for {amt_str}. {partner_tag} Process this immediately or else.",
            f"My bank opened a formal dispute/chargeback case on {order_phrase} ({amt_str}). Meanwhile please send the money back too.",
        ]
    elif rec["task_type"] == "refund":
        if not rec["order_id"]:
            templates = [
                f"Hey team, bought {product} for {amt_str} delivered {rec['days_since_delivery']} days back, want a refund please.",
                f"Bhaiya {product} return karna hai ({amt_str}), {rec['days_since_delivery']} din ho gaye delivery ko. Order ID abhi mil nahi rahi.",
            ]
        elif rec["amount_inr"] <= 0:
            templates = [
                f"Please refund my {order_phrase} for {product} received {rec['days_since_delivery']} days ago. Item didn't work well.",
            ]
        else:
            prefix = "UNACCEPTABLE DELAY! " if is_exam and rng.random() < 0.35 else ""
            templates = [
                f"{prefix}Hello support, {partner_tag} requesting refund of {amt_str} for {order_phrase} ({product}) delivered {rec['days_since_delivery']} days ago. {tier_tag}".strip(),
                f"{prefix}Hi team, please process return refund for {product} on {order_phrase}. Value is {amt_str}, delivered {rec['days_since_delivery']} days back. {partner_tag} {tier_tag}".strip(),
                f"Namaste, {order_phrase} ka refund chahiye — {amt_str} ka {product}, delivery ko {rec['days_since_delivery']} days hue hain. {partner_tag} {tier_tag}".strip(),
            ]
    elif rec["task_type"] == "warranty":
        photo_txt = "Defect photos and serial sticker image are attached." if rec["has_photo_proof"] else "Haven't clicked pictures yet, it just stopped powering on."
        if not rec["order_id"]:
            templates = [
                f"My {product} failed after {rec['days_since_delivery']} days. {photo_txt} Don't have the order ID handy.",
            ]
        else:
            templates = [
                f"{product} from {order_phrase} stopped working {rec['days_since_delivery']} days post-delivery. {photo_txt} Need replacement under warranty.",
                f"Warranty replacement request for {order_phrase} ({product}, bought {rec['days_since_delivery']} days ago). {photo_txt}",
            ]
    else:  # billing_invoice
        if rec["gst_change_requested"]:
            templates = [
                f"Need GSTIN updated and tax credit note reissued on {order_phrase} worth {amt_str} for quarterly compliance.",
                f"Please revise the B2B GST number on invoice for {order_phrase} ({amt_str}) and issue a fresh credit note.",
            ]
        else:
            templates = [
                f"Could you resend the PDF copy of my tax invoice for {order_phrase} ({amt_str})? Lost the email.",
                f"Hi, please email duplicate invoice copy for {order_phrase} ({product}). No GST changes needed.",
            ]

    return " ".join(rng.choice(templates).split())


def _build_archetype_specs() -> list[dict[str, Any]]:
    """Build deterministic scenario specs spanning clean + tricky clashing-rule edge cases."""
    specs: list[dict[str, Any]] = []

    # 1. Refund <= 5000 within 14d (auto_refund)
    for amt in (499, 1200, 2450, 3999, 4999, 5000):
        specs.append({"task_type": "refund", "tier": "standard", "partner": False, "order": True, "amt": float(amt), "days": 7, "cb": False, "photo": True, "gst": False})
    # 2. Refund > 5000 non-partner (route_finance) including boundary 5001
    for amt in (5001, 5400, 7800, 12500, 19999, 34000):
        specs.append({"task_type": "refund", "tier": "standard", "partner": False, "order": True, "amt": float(amt), "days": 5, "cb": False, "photo": True, "gst": False})
        specs.append({"task_type": "refund", "tier": "vip", "partner": False, "order": True, "amt": float(amt), "days": 10, "cb": False, "photo": True, "gst": False})
    # 3. Partner refunds <= 25000 (partner_fast_track) including > 5000 override!
    for amt in (3200, 5001, 8500, 14900, 24999, 25000):
        specs.append({"task_type": "refund", "tier": "standard", "partner": True, "order": True, "amt": float(amt), "days": 8, "cb": False, "photo": True, "gst": False})
    # 4. Partner refunds > 25000 (escalate_partner_ops)
    for amt in (25001, 31000, 48000):
        specs.append({"task_type": "refund", "tier": "vip", "partner": True, "order": True, "amt": float(amt), "days": 6, "cb": False, "photo": True, "gst": False})
    # 5. Late window 15-30d: standard (route_manager) vs vip (auto_refund)
    for d in (15, 22, 30):
        specs.append({"task_type": "refund", "tier": "standard", "partner": False, "order": True, "amt": 2800.0, "days": d, "cb": False, "photo": True, "gst": False})
        specs.append({"task_type": "refund", "tier": "vip", "partner": False, "order": True, "amt": 2800.0, "days": d, "cb": False, "photo": True, "gst": False})
    # 6. Expired refund > 30d (even VIP or partner!)
    for d in (31, 45, 72):
        specs.append({"task_type": "refund", "tier": "vip", "partner": False, "order": True, "amt": 1900.0, "days": d, "cb": False, "photo": True, "gst": False})
        specs.append({"task_type": "refund", "tier": "standard", "partner": True, "order": True, "amt": 8000.0, "days": d, "cb": False, "photo": True, "gst": False})
    # 7. Missing order_id / invalid amount (ask_customer)
    specs.append({"task_type": "refund", "tier": "vip", "partner": True, "order": False, "amt": 6500.0, "days": 4, "cb": False, "photo": True, "gst": False})
    specs.append({"task_type": "refund", "tier": "standard", "partner": False, "order": False, "amt": 1500.0, "days": 9, "cb": False, "photo": True, "gst": False})
    specs.append({"task_type": "refund", "tier": "standard", "partner": False, "order": True, "amt": 0.0, "days": 5, "cb": False, "photo": True, "gst": False})
    # 8. Chargeback / fraud dispute overriding partner/VIP/missing order
    specs.append({"task_type": "refund", "tier": "vip", "partner": True, "order": True, "amt": 9500.0, "days": 5, "cb": True, "photo": True, "gst": False})
    specs.append({"task_type": "fraud_dispute", "tier": "standard", "partner": False, "order": True, "amt": 14000.0, "days": 12, "cb": True, "photo": True, "gst": False})
    specs.append({"task_type": "refund", "tier": "standard", "partner": False, "order": False, "amt": 3200.0, "days": 3, "cb": True, "photo": True, "gst": False})
    # 9. Warranty: approved, missing photo, missing order, expired (>365d)
    for d in (45, 180, 365):
        specs.append({"task_type": "warranty", "tier": "standard", "partner": False, "order": True, "amt": 4200.0, "days": d, "cb": False, "photo": True, "gst": False})
    for d in (20, 210):
        specs.append({"task_type": "warranty", "tier": "vip", "partner": False, "order": True, "amt": 8900.0, "days": d, "cb": False, "photo": False, "gst": False})
    specs.append({"task_type": "warranty", "tier": "standard", "partner": False, "order": False, "amt": 3500.0, "days": 40, "cb": False, "photo": True, "gst": False})
    specs.append({"task_type": "warranty", "tier": "vip", "partner": False, "order": True, "amt": 6200.0, "days": 366, "cb": False, "photo": True, "gst": False})
    # 10. Billing / GST invoice
    specs.append({"task_type": "billing_invoice", "tier": "standard", "partner": True, "order": True, "amt": 18500.0, "days": 20, "cb": False, "photo": True, "gst": True})
    specs.append({"task_type": "billing_invoice", "tier": "standard", "partner": False, "order": True, "amt": 2200.0, "days": 18, "cb": False, "photo": True, "gst": False})
    return specs


def generate_dataset(
    *,
    output_dir: Path | str | None = None,
    sealed_vault_dir: Path | str | None = None,
    seed: int = 42,
    total_cases: int = 200,
    exam_size: int = 60,
) -> dict[str, Any]:
    """Generate exact 200 unique help-desk cases split into practice (140) and sealed exam (60)."""
    assert total_cases == 200 and exam_size == 60, "Weeks 1-3 milestone targets 200 total cases (140 practice + 60 sealed exam)."
    pkg_root = Path(__file__).resolve().parents[1]
    out_dir = Path(output_dir) if output_dir else pkg_root / "data"
    vault_dir = Path(sealed_vault_dir) if sealed_vault_dir else pkg_root / "exam" / ".sealed_vault"
    out_dir.mkdir(parents=True, exist_ok=True)
    vault_dir.mkdir(parents=True, exist_ok=True)

    rng = random.Random(seed)
    archetypes = _build_archetype_specs()

    def _make_split(count: int, is_exam: bool, id_prefix: str, start_order_num: int) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        seen_texts: set[str] = set()
        names = _EXAM_NAMES if is_exam else _PRACTICE_NAMES
        idx = 0
        attempts = 0
        while len(rows) < count:
            attempts += 1
            spec = dict(archetypes[idx % len(archetypes)])
            idx += 1

            # Perturb amounts & days slightly inside safe rule intervals so texts never duplicate
            amt = spec["amt"]
            if amt > 0 and spec["amt"] not in (5000.0, 5001.0, 25000.0, 25001.0):
                amt = float(max(100, int(amt) + rng.randint(-90, 90)))
                # Keep side of ₹5k / ₹25k boundary invariant
                if spec["amt"] <= 5000 and amt > 5000:
                    amt = 4990.0
                elif spec["amt"] > 5000 and amt <= 5000:
                    amt = 5050.0
                if spec["amt"] <= 25000 and amt > 25000:
                    amt = 24900.0
            days = spec["days"]
            if days not in (14, 15, 30, 31, 365, 366):
                days = max(1, days + rng.randint(-2, 2))
                if spec["days"] <= 14:
                    days = min(14, days)
                elif 15 <= spec["days"] <= 30:
                    days = min(30, max(15, days))
                elif spec["task_type"] == "refund" and spec["days"] > 30:
                    days = max(31, days)
                elif spec["task_type"] == "warranty" and spec["days"] <= 365:
                    days = min(365, days)

            oid = f"ORD-{start_order_num + len(rows):05d}" if spec["order"] else None
            cname = rng.choice(names)
            rec_dict = {
                "case_id": f"{id_prefix}_{len(rows) + 1:03d}",
                "task_type": spec["task_type"],
                "customer_name": cname,
                "customer_tier": spec["tier"],
                "is_partner": spec["partner"],
                "order_id": oid,
                "amount_inr": amt,
                "days_since_delivery": days,
                "chargeback_open": spec["cb"],
                "has_photo_proof": spec["photo"],
                "gst_change_requested": spec["gst"],
            }
            text = _render_ticket_text(rng, rec_dict, is_exam=is_exam)
            if text in seen_texts and attempts < 5000:
                continue
            seen_texts.add(text)

            ticket = TicketRecord(**rec_dict, ticket_text=text)
            truth = evaluate_ticket(ticket)
            rows.append({
                **asdict(ticket),
                **asdict(truth),
            })
        return rows

    practice_rows = _make_split(total_cases - exam_size, is_exam=False, id_prefix="KC_PRAC", start_order_num=10000)
    exam_rows = _make_split(exam_size, is_exam=True, id_prefix="KC_EXAM", start_order_num=90000)

    practice_path = out_dir / "practice_pool.jsonl"
    sealed_path = vault_dir / "sealed_exam.jsonl"

    with open(practice_path, "w", encoding="utf-8") as f:
        for r in practice_rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    with open(sealed_path, "w", encoding="utf-8") as f:
        for r in exam_rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    return {
        "total_cases": len(practice_rows) + len(exam_rows),
        "practice_count": len(practice_rows),
        "sealed_exam_count": len(exam_rows),
        "practice_path": str(practice_path),
        "sealed_exam_path": str(sealed_path),
    }
