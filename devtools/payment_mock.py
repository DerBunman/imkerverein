"""Offline development fixture, not a payment provider or an HTTP endpoint."""
import argparse
import hashlib
import json


def simulate(reference: str, amount_cents: int, outcome: str = "paid") -> dict:
    if not reference or not isinstance(amount_cents, int) or amount_cents <= 0:
        raise ValueError("Reference and positive integer EUR cents are required.")
    if outcome not in {"paid", "cancelled", "failed"}:
        raise ValueError("Unsupported mock outcome.")
    key = hashlib.sha256(f"{reference}:{amount_cents}:EUR:{outcome}".encode()).hexdigest()
    return {
        "provider": "mock",
        "reference": reference,
        "amount_cents": amount_cents,
        "currency": "EUR",
        "status": outcome,
        "mock_id": f"mock-{key[:24]}",
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", required=True)
    parser.add_argument("--amount-cents", type=int, required=True)
    parser.add_argument("--outcome", choices=("paid", "cancelled", "failed"), default="paid")
    args = parser.parse_args()
    print(json.dumps(simulate(args.reference, args.amount_cents, args.outcome)))
