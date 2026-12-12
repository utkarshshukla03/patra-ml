"""
bio_match.py
-----------------
Semantic bio matching using sentence embeddings (all-MiniLM-L6-v2 via fastembed/ONNX).

fastembed runs the same model as sentence-transformers without PyTorch
(~290MB RAM instead of ~650MB), so it fits small free hosting tiers.

Embedding a bio is the expensive part (~0.1s on 1 CPU, ~1s on 0.1 CPU), so each
bio is embedded ONCE and reused, looked up in this order:
    1. In-memory LRU cache            (fast, lost on restart)
    2. Firestore `bio_embeddings/{uid}` (survives restarts / sleeping instances)
    3. Compute with the model, then save to 1 and 2
A stored embedding is reused only while the bio text is unchanged (sha1 of the text).

Run scripts/backfill_bio_embeddings.py once to pre-compute embeddings for existing users.
"""

from __future__ import annotations

import hashlib
import os
import threading
from collections import OrderedDict
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from production.firebase_service import get_firebase_service
from production.logger import get_logger

logger = get_logger(__name__)

MODEL_NAME = "sentence-transformers/all-MiniLM-L6-v2"
EMBEDDINGS_COLLECTION = "bio_embeddings"
MAX_BIO_CHARS = 1000  # MiniLM truncates long input anyway; keeps hashing/embedding cheap
_MEMORY_CACHE_SIZE = int(os.getenv("BIO_CACHE_SIZE", "20000"))  # ~1.5KB per entry
_FIRESTORE_CHUNK = 100

_model = None
_model_lock = threading.Lock()
_embed_lock = threading.Lock()  # one embedding job at a time; avoids CPU thrash on tiny instances
_cache: "OrderedDict[str, np.ndarray]" = OrderedDict()
_cache_lock = threading.Lock()


# ==========================================================
# MODEL
# ==========================================================
def get_model():
    """Load (once) and return the fastembed TextEmbedding model."""
    global _model
    if _model is None:
        with _model_lock:
            if _model is None:
                from fastembed import TextEmbedding

                # BIO_MODEL_THREADS=1 on small hosts; 0 = use all cores (for local backfill)
                threads = int(os.getenv("BIO_MODEL_THREADS", "1")) or None
                logger.info(f"Loading bio model {MODEL_NAME} (threads={threads or 'all'})")
                _model = TextEmbedding(
                    MODEL_NAME,
                    cache_dir=os.getenv("FASTEMBED_CACHE_PATH"),
                    threads=threads,
                )
                logger.info("Bio model loaded")
    return _model


def warm_up() -> None:
    """Load the model and run one tiny embedding so the first real request is fast."""
    _embed_texts(["warm up"])


# ==========================================================
# HELPERS
# ==========================================================
def _clean_bio(bio) -> str:
    if not isinstance(bio, str):
        return ""
    return " ".join(bio.split())[:MAX_BIO_CHARS]


def _bio_hash(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def _embed_texts(texts: List[str]) -> List[np.ndarray]:
    """Embed texts and return unit-length float32 vectors (dot product == cosine similarity)."""
    if not texts:
        return []
    model = get_model()
    with _embed_lock:
        vectors = list(model.embed(texts, batch_size=32))
    out = []
    for vec in vectors:
        vec = np.asarray(vec, dtype=np.float32)
        norm = float(np.linalg.norm(vec))
        out.append(vec / norm if norm > 0 else vec)
    return out


def _cache_get(key: str) -> Optional[np.ndarray]:
    with _cache_lock:
        vec = _cache.get(key)
        if vec is not None:
            _cache.move_to_end(key)
        return vec


def _cache_put(key: str, vec: np.ndarray) -> None:
    with _cache_lock:
        _cache[key] = vec
        _cache.move_to_end(key)
        while len(_cache) > _MEMORY_CACHE_SIZE:
            _cache.popitem(last=False)


def _firestore_db():
    service = get_firebase_service()
    return service.db if service.is_connected() else None


def _load_stored(uids: List[str]) -> Dict[str, Tuple[str, np.ndarray]]:
    """Read stored embeddings: {uid: (bio_hash, vector)}. Errors are logged, never raised."""
    db = _firestore_db()
    if db is None or not uids:
        return {}
    stored = {}
    try:
        collection = db.collection(EMBEDDINGS_COLLECTION)
        for i in range(0, len(uids), _FIRESTORE_CHUNK):
            refs = [collection.document(uid) for uid in uids[i:i + _FIRESTORE_CHUNK]]
            for snap in db.get_all(refs):
                if not snap.exists:
                    continue
                data = snap.to_dict() or {}
                if data.get("model") != MODEL_NAME or not data.get("embedding"):
                    continue
                stored[snap.id] = (data.get("bio_hash"), np.asarray(data["embedding"], dtype=np.float32))
    except Exception as e:
        logger.warning(f"Could not load stored bio embeddings: {e}")
    return stored


def _save_stored(items: Dict[str, Tuple[str, np.ndarray]]) -> None:
    """Write {uid: (bio_hash, vector)} to Firestore. Errors are logged, never raised."""
    db = _firestore_db()
    if db is None or not items:
        return
    try:
        from firebase_admin import firestore

        collection = db.collection(EMBEDDINGS_COLLECTION)
        entries = list(items.items())
        for i in range(0, len(entries), 400):  # Firestore batch limit is 500
            batch = db.batch()
            for uid, (bio_hash, vec) in entries[i:i + 400]:
                batch.set(collection.document(uid), {
                    "bio_hash": bio_hash,
                    "embedding": [float(x) for x in vec],
                    "model": MODEL_NAME,
                    "updated_at": firestore.SERVER_TIMESTAMP,
                })
            batch.commit()
        logger.info(f"Saved {len(entries)} bio embeddings to Firestore")
    except Exception as e:
        logger.warning(f"Could not save bio embeddings: {e}")


# ==========================================================
# CORE API
# ==========================================================
def get_bio_embeddings(bios_by_uid: Dict[str, str], persist: bool = True) -> Dict[str, np.ndarray]:
    """
    Return {uid: unit embedding} for every uid with a non-empty bio.
    Only bios not found in memory or Firestore are embedded with the model.
    """
    result: Dict[str, np.ndarray] = {}
    missing: Dict[str, Tuple[str, List[str]]] = {}  # bio_hash -> (text, [uids])

    # 1. Memory cache
    for uid, bio in bios_by_uid.items():
        text = _clean_bio(bio)
        if not text:
            continue
        h = _bio_hash(text)
        vec = _cache_get(h)
        if vec is not None:
            result[uid] = vec
        else:
            missing.setdefault(h, (text, []))[1].append(uid)

    if not missing:
        return result

    # 2. Firestore (only valid if the stored hash matches the current bio)
    stored = _load_stored([uid for _, uids in missing.values() for uid in uids])
    for h in list(missing):
        text, uids = missing[h]
        vec = next((s[1] for s in (stored.get(u) for u in uids) if s and s[0] == h), None)
        if vec is not None:
            _cache_put(h, vec)
            for uid in uids:
                result[uid] = vec
            del missing[h]

    # 3. Compute the rest with the model
    if missing:
        hashes = list(missing)
        vectors = _embed_texts([missing[h][0] for h in hashes])
        to_save = {}
        for h, vec in zip(hashes, vectors):
            _cache_put(h, vec)
            for uid in missing[h][1]:
                result[uid] = vec
                to_save[uid] = (h, vec)
        logger.info(f"Embedded {len(hashes)} new/changed bios")
        if persist:
            _save_stored(to_save)

    return result


def bio_similarity_scores(user_id: str, user_bio: str, candidate_bios: Dict[str, str]) -> Dict[str, float]:
    """
    Cosine similarity (clipped to 0..1) between a user's bio and each candidate's bio.
    Returns {} if the user has no bio; candidates without a bio are left out.
    """
    embeddings = get_bio_embeddings({user_id: user_bio, **candidate_bios})
    user_vec = embeddings.get(user_id)
    if user_vec is None:
        return {}
    return {
        uid: max(0.0, float(np.dot(user_vec, embeddings[uid])))
        for uid in candidate_bios
        if uid != user_id and uid in embeddings
    }


def bio_similarity(bio_a: str, bio_b: str) -> float:
    """Cosine similarity between two bio texts (not cached in Firestore)."""
    a, b = _embed_texts([_clean_bio(bio_a) or " ", _clean_bio(bio_b) or " "])
    return float(np.dot(a, b))


def top_similar_bios(users_df: pd.DataFrame, target_user_id: str, top_n: int = 10) -> pd.DataFrame:
    """
    Find top N users whose bios are most similar to the target user's bio.

    Args:
        users_df: DataFrame with columns ['user_id', 'bio'].
    Returns:
        DataFrame with ['user_id', 'bio', 'similarity'].
    """
    if not {"user_id", "bio"}.issubset(users_df.columns):
        raise ValueError("DataFrame must contain 'user_id' and 'bio' columns.")
    if target_user_id not in users_df["user_id"].values:
        raise ValueError(f"User {target_user_id} not found in dataset.")

    bios = dict(zip(users_df["user_id"], users_df["bio"]))
    target_bio = bios.pop(target_user_id)
    scores = bio_similarity_scores(target_user_id, target_bio, bios)

    results = users_df[users_df["user_id"] != target_user_id].copy()
    results["similarity"] = results["user_id"].map(scores).fillna(0.0)
    return results.sort_values("similarity", ascending=False).head(top_n)[["user_id", "bio", "similarity"]]


def top_similar_bios_firebase(target_user_id: str, top_n: int = 10) -> pd.DataFrame:
    """Same as top_similar_bios, using all users from Firebase."""
    try:
        users_df = get_firebase_service().get_all_users()
        if users_df.empty:
            logger.warning("No users found in Firebase")
            return pd.DataFrame()
        if "bio" not in users_df.columns:
            users_df["bio"] = ""
        if "id" in users_df.columns and "user_id" not in users_df.columns:
            users_df = users_df.rename(columns={"id": "user_id"})
        return top_similar_bios(users_df, target_user_id, top_n)
    except Exception as e:
        logger.error(f"Error in Firebase bio matching: {e}")
        return pd.DataFrame()
