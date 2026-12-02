"""Measure both correction paths from the same staged sample receipt."""

import argparse
import os
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter

from fastapi.testclient import TestClient

OIL = "SKU-OIL-1L-CTN"
CORRECTION = "Ruko, 4 nahi, 2 damaged hain. Ye 1-litre oil ka count hai."


def checked(response):
    response.raise_for_status()
    return response.json()


def prepare(client):
    receipt = checked(client.post("/api/sessions", json={"po_id": "PO-2026-8860"}))
    path = f"/api/sessions/{receipt['id']}"
    checked(client.post(f"{path}/invoice", data={"use_demo": "true"}))
    checked(
        client.patch(
            f"{path}/invoice/verify",
            json={
                "actor": "Benchmark",
                "fields": {"lot_number": "LOT-SH-26B"},
            },
        )
    )
    checked(client.post(f"{path}/damage-photo", data={"use_demo": "true"}))
    for transcript in (
        "48 cartons aaye, usme 4 damaged hain",
        "Tea pura aaya",
        "500ml oil pura aaya",
    ):
        receipt = checked(
            client.post(f"{path}/voice-turn", data={"transcript": transcript})
        )["session"]
    count_keys = ("sku", "accepted", "damaged", "short")
    data = receipt["data"]
    request = {
        "actor": "Benchmark",
        "count_revision": data["count_revision"],
        "counts": [
            {key: row[key] for key in count_keys} for row in data["proposals"].values()
        ],
    }
    checked(client.post(f"{path}/stage-voice-confirmation", json=request))
    return path, request


def run_trial(client, spoken):
    path, request = prepare(client)
    started = perf_counter()
    if spoken:
        data = checked(
            client.post(f"{path}/voice-turn", data={"transcript": CORRECTION})
        )["session"]["data"]
        for row in request["counts"]:
            for key in ("accepted", "damaged", "short"):
                row[key] = data["proposals"][row["sku"]][key]
        request["count_revision"] = data["count_revision"]
        checked(client.post(f"{path}/stage-voice-confirmation", json=request))
        result = checked(
            client.post(f"{path}/voice-turn", data={"transcript": "Haan, confirm karo"})
        )["session"]
        condition = data["voice_correction"]["before_claim"] == "13300.00"
    else:
        oil = next(row for row in request["counts"] if row["sku"] == OIL)
        oil.update(accepted=46, damaged=2)
        result = checked(client.post(f"{path}/confirm-breakdown", json=request))
        condition = True
    elapsed = (perf_counter() - started) * 1000
    match = result["data"]["reconciliation"]
    actual = {
        row["sku"]: (row["accepted"], row["damaged"], row["short"])
        for row in match["lines"]
    }
    expected = {
        OIL: ("46", "2", "2"),
        "SKU-TEA-250G-CTN": ("30", "0", "0"),
        "SKU-OIL-500ML-CTN": ("40", "0", "0"),
    }
    if not condition or actual != expected or match["total"] != "9700.00":
        raise RuntimeError(f"Benchmark output mismatch: {actual}, INR {match['total']}")
    return elapsed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trials", type=int, default=5)
    args = parser.parse_args()
    if not 1 <= args.trials <= 50:
        parser.error("--trials must be between 1 and 50")
    with TemporaryDirectory(prefix="vaanisetu-benchmark-") as folder:
        os.environ.update(
            DATABASE_URL="sqlite:///" + (Path(folder) / "bench.db").as_posix(),
            ENABLE_SAMPLE_DATA="true",
            GEMINI_API_KEY="",
            GOOGLE_GENAI_USE_VERTEXAI="false",
            OPERATIONS_ACCESS_KEY="",
        )
        from backend.database import engine
        from backend.main import app

        try:
            with TestClient(app) as client:
                runs = {False: [], True: []}
                for index in range(args.trials):
                    order = (False, True) if index % 2 == 0 else (True, False)
                    for spoken in order:
                        runs[spoken].append(run_trial(client, spoken))
        finally:
            engine.dispose()
    print("Local automated comparison after the wrong breakdown is staged")
    print(
        f"Manual count edit: {args.trials}/{args.trials} matched, 2 count-field edits, median {median(runs[False]):.1f} ms"
    )
    print(
        f"Hinglish transcript replay: {args.trials}/{args.trials} matched, 0 count-field edits, median {median(runs[True]):.1f} ms"
    )
    print(
        "Both paths produced INR 9700.00 and 46 accepted / 2 quarantined / 2 short for 1L oil."
    )
    print(
        "Times cover local API execution only. Human task time and microphone latency require a live rehearsal."
    )


if __name__ == "__main__":
    main()
