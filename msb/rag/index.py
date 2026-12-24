"""Сборка и проверка локального индекса. Текст ответа всегда берётся из регламентов."""
from functools import lru_cache
from hashlib import file_digest
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

import numpy as np
from rank_bm25 import BM25Okapi
import snowballstemmer

from .documents import checksums, parse, sources
from .embeddings import Berta, DIM, REVISION

VERSION = 1
STOP = set("какие какая каким какое какого какой как можно мне меня нас вам вас где когда что чем "
           "для еще про или есть хочу это если после будет могут уже почему сколько надо вообще "
           "чтобы такой при так надо могу они мне через нужен нужна нужно нужны".split())
stemmer = snowballstemmer.stemmer("russian")


@lru_cache(maxsize=16384)
def stem(word):
    return stemmer.stemWord(word)


def tokens(text):
    text = re.sub(r"(?<=\d) (?=\d{3}\b)", "", text)
    words = re.findall(r"\d+(?:\.\d+)*|[а-яa-z]+", text.lower().replace("ё", "е"))
    return [stem(w) for w in words if w not in STOP and (len(w) > 2 or w == "ип" or w[0].isdigit())]


def lexical(sections):
    return BM25Okapi([tokens(s.heading + " " + s.text) for s in sections])


def digest(path):
    with path.open("rb") as f:
        return file_digest(f, "sha256").hexdigest()


def build(root: Path, folder: Path, encoder=None):
    files = sources(root)
    sections = parse(files)
    encoder = encoder or Berta()
    parts = [{"id": f"{s.ref}:{i}", "ref": s.ref, "text": text}
             for s in sections for i, text in enumerate(encoder.split(s))]
    vectors = encoder.encode([p["text"] for p in parts])
    validate(vectors, len(parts))
    folder.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=folder) as temp:
        dest = Path(temp)
        (dest / "parts.jsonl").write_text("".join(json.dumps(p, ensure_ascii=False) + "\n"
                                                   for p in parts), encoding="utf-8")
        np.save(dest / "vectors.npy", vectors, allow_pickle=False)
        meta = dict(version=VERSION, revision=REVISION, sources=checksums(files), count=len(parts),
                    hashes={n: digest(dest / n) for n in ("parts.jsonl", "vectors.npy")})
        (dest / "manifest.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
        for name in ("parts.jsonl", "vectors.npy", "manifest.json"):
            (dest / name).replace(folder / name)
    return meta


def validate(vectors, count):
    if (not count or vectors.shape != (count, DIM) or not np.isfinite(vectors).all()
            or not np.allclose(np.linalg.norm(vectors, axis=1), 1, atol=1e-4)):
        raise ValueError("Некорректная матрица BERTA")


def load(folder, fingerprints, sections):
    meta = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    if (meta["version"] != VERSION or meta["revision"] != REVISION or
            meta["sources"] != fingerprints):
        raise ValueError("Индекс устарел")
    for name in ("parts.jsonl", "vectors.npy"):
        if digest(folder / name) != meta["hashes"][name]:
            raise ValueError("Повреждён индекс")
    vectors = np.load(folder / "vectors.npy", allow_pickle=False)
    validate(vectors, meta["count"])
    ids = {s.ref: i for i, s in enumerate(sections)}
    with (folder / "parts.jsonl").open(encoding="utf-8") as f:
        rows = [ids[json.loads(line)["ref"]] for line in f]
    if len(rows) != len(vectors) or len(set(rows)) != len(sections):
        raise ValueError("Нарушена привязка фрагментов к векторам")
    return vectors, np.array(rows)
