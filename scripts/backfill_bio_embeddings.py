"""
One-time (and safe to re-run) backfill of bio embeddings for all existing users.

Computes embeddings for every user whose bio has no up-to-date entry in the
Firestore `bio_embeddings` collection, so the server (Render free = 0.1 CPU)
rarely has to compute them itself. Users already up to date are skipped.

Run on your own machine (uses all CPU cores), with Docker:
    docker build -t patra-ml .
    docker run --rm -e BIO_MODEL_THREADS=0 \
        -e FIREBASE_SERVICE_ACCOUNT_JSON="$(cat firebase-service-account.json)" \
        patra-ml python scripts/backfill_bio_embeddings.py

or in a local virtualenv with requirements.txt installed:
    BIO_MODEL_THREADS=0 python scripts/backfill_bio_embeddings.py --key firebase-service-account.json
"""

import argparse
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)  # config_loader reads production/settings.yaml relative to the project root
sys.path.insert(0, ROOT)
os.environ.setdefault("BIO_MODEL_THREADS", "0")  # all cores

from production.bio_match import get_bio_embeddings  # noqa: E402
from production.firebase_service import get_firebase_service, initialize_firebase_service  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description="Backfill bio embeddings into Firestore")
    parser.add_argument("--key", help="Path to Firebase service-account JSON "
                                      "(or set FIREBASE_SERVICE_ACCOUNT_JSON)")
    parser.add_argument("--chunk", type=int, default=200, help="Users per batch")
    args = parser.parse_args()

    if not initialize_firebase_service(args.key):
        sys.exit("Could not connect to Firebase - check the key / FIREBASE_SERVICE_ACCOUNT_JSON")

    db = get_firebase_service().db
    bios = {}
    for doc in db.collection("users").stream():
        data = doc.to_dict() or {}
        uid = data.get("uid") or doc.id  # the recommender identifies users by the 'uid' field
        bio = data.get("bio")
        if isinstance(bio, str) and bio.strip():
            bios[uid] = bio
    print(f"{len(bios)} users have a bio")

    uids = list(bios)
    start = time.time()
    for i in range(0, len(uids), args.chunk):
        chunk = {uid: bios[uid] for uid in uids[i:i + args.chunk]}
        get_bio_embeddings(chunk, persist=True)
        print(f"  {min(i + args.chunk, len(uids))}/{len(uids)} done ({time.time() - start:.0f}s)")
    print("Backfill complete")


if __name__ == "__main__":
    main()
