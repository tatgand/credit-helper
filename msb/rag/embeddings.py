"""Локальная BERTA. Только prepare_model обращается к сети."""
from functools import cache, cached_property
from hashlib import file_digest
from pathlib import Path
import subprocess
import sys

import numpy as np

from ..contracts import DATA

MODEL = "sergeyzh/BERTA"
REVISION = "18a3e4e88a4a771ee3aa7443d8e6d640bc157ba5"
WEIGHTS_SHA = "96bfcb9b24d99f7501528b8d122610ad25f0f87f212e5debb3fb5afe87aa8888"
MODEL_PATH = DATA / "models" / "BERTA" / REVISION
DIM = 768
LIMIT = 512
DOCUMENT = "search_document: "
QUERY = "search_query: "


@cache
def torch_available():
    # На macOS отказ в выделении исполняемой памяти может завершить импорт
    # PyTorch через SIGABRT. Проверяем его вне процесса графа один раз.
    if sys.platform != "darwin" or "torch" in sys.modules:
        return True
    probe = subprocess.run([sys.executable, "-c", "import torch"], timeout=45,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return probe.returncode == 0


def prepare_model(path=MODEL_PATH):
    files = ("modules.json", "config.json", "config_sentence_transformers.json",
             "sentence_bert_config.json", "1_Pooling/config.json", "vocab.txt",
             "special_tokens_map.json", "tokenizer.json", "tokenizer_config.json",
             "model.safetensors")
    weights = path / "model.safetensors"
    if not all((path / name).is_file() for name in files):
        from huggingface_hub import snapshot_download
        snapshot_download(MODEL, revision=REVISION, local_dir=path, allow_patterns=list(files))
    with weights.open("rb") as f:
        if file_digest(f, "sha256").hexdigest() != WEIGHTS_SHA:
            raise ValueError(f"Повреждены веса BERTA. Переместите {weights} и повторите подготовку.")


class Berta:
    def __init__(self, path: Path = MODEL_PATH):
        self.path = path

    @cached_property
    def model(self):
        if not (self.path / "model.safetensors").is_file():
            raise FileNotFoundError("Подготовьте модель BERTA")
        if not torch_available():
            raise ImportError("Не удалось загрузить PyTorch")
        from sentence_transformers import SentenceTransformer
        return SentenceTransformer(str(self.path), device="cpu", local_files_only=True)

    def split(self, section):
        tok = self.model.tokenizer
        prefix = DOCUMENT + section.heading + "\n"
        if len(tok.encode(prefix)) >= LIMIT:
            raise ValueError("Слишком длинный заголовок")
        # Переносим шапку таблицы на каждую часть. Не отрезаем конец строки.
        lines = section.body.splitlines()
        header = []
        current = []
        for i, line in enumerate(lines):
            if not line.startswith("|"):
                header = []
            elif i + 1 < len(lines) and lines[i + 1].startswith("|---"):
                header = [line, lines[i + 1]]
                # Не разделять шапку и разметку столбцов.
                continue
            if header and line == header[1]:
                continue
            if len(tok.encode(prefix + "\n".join(current + [line]), verbose=False)) <= LIMIT and (
                    not header or header[0] in current):
                current.append(line)
                continue
            if current:
                yield prefix + "\n".join(current)
            current = header.copy()
            if len(tok.encode(prefix + "\n".join(current + [line]), verbose=False)) <= LIMIT:
                current.append(line)
                continue
            # Одна строка длиннее контекста. Оригинал целиком остаётся в Section.
            lead = prefix + ("\n".join(header) + "\n" if header else "")
            budget = LIMIT - len(tok.encode(lead))
            if budget <= 0:
                raise ValueError("Слишком длинная шапка таблицы")
            ids = tok.encode(line, add_special_tokens=False)
            for start in range(0, len(ids), budget):
                yield lead + tok.decode(ids[start:start + budget])
            current = []
        if current:
            yield prefix + "\n".join(current)

    def encode(self, texts):
        # Отключаем подсказку по умолчанию модели, префиксы уже добавлены.
        if any(len(self.model.tokenizer.encode(t)) > LIMIT for t in texts):
            raise ValueError("Превышен лимит входа BERTA")
        return self.model.encode(texts, prompt="", normalize_embeddings=True,
                                 convert_to_numpy=True, show_progress_bar=False, batch_size=8)

    def query(self, text):
        tok = self.model.tokenizer
        if len(tok.encode(QUERY + text, verbose=False)) > LIMIT:
            keep = LIMIT - len(tok.encode(QUERY))
            text = tok.decode(tok.encode(text, add_special_tokens=False)[-keep:])
        return self.encode([QUERY + text])[0]
