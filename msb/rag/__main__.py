import argparse
from datetime import datetime
from pathlib import Path

from ..contracts import ROOT
from . import HybridSearch, index
from .embeddings import prepare_model


def main():
    parser = argparse.ArgumentParser(description="Подготовка и оценка поиска по регламентам МСБ")
    parser.add_argument("command", choices=["prepare-model", "build", "evaluate"])
    parser.add_argument("--data-root", type=Path, help="Каталог с documents/ и qa/")
    args = parser.parse_args()
    if args.command == "prepare-model":
        prepare_model()
        print("Веса BERTA проверены.")
        return
    search = HybridSearch(args.data_root)
    if args.command == "build":
        meta = index.build(search.root, search.folder)
        print(f"Индекс собран. Фрагментов — {meta['count']}. Каталог — {search.folder}")
    else:
        from .evaluate import evaluate
        folder = ROOT / "reports" / "rag" / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        summary = evaluate(search, folder)
        print(f"Recall@5 — {summary['recall_at_5']:.2%}. Резервных запросов — {summary['fallback']}. "
              f"Все контрольные фразы найдены в {summary['complete']} из {summary['checked']}.")
        print(folder)
        if not summary["hybrid_target_met"]:
            raise SystemExit(1)


if __name__ == "__main__":
    main()
