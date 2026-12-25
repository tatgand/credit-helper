import argparse
from datetime import datetime
import json
import re
from uuid import uuid4

from .contracts import ROOT, Turn, now
from .graph import build_graph
from .adapters import SQLiteBank
from .rag import HybridSearch
from .handoff import Journal
from .evaluate import evaluate


def main():
    parser = argparse.ArgumentParser(description="Учебный помощник по кредитованию малого бизнеса")
    parser.add_argument("command", choices=["demo", "chat", "routing", "all"], nargs="?", default="demo")
    parser.add_argument("--giga", action="store_true", help="Явно включить вызовы GigaChat")
    parser.add_argument("--client", help="Тестовый профиль из синтетической БД для chat")
    parser.add_argument("--run", default=datetime.now().strftime("%Y%m%d-%H%M%S-%f"))
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", args.run):
        parser.error("Допустимы только буквы латиницы, цифры, дефис и подчёркивание")
    if args.resume and args.command not in {"all","routing"}:
        parser.error("--resume применяется только к пакетной проверке")
    model = None
    if args.giga:
        from .giga import GigaModel
        try:
            model = GigaModel()
        except RuntimeError as err:
            parser.error(str(err))
    mode = "giga" if model else "offline"
    folder = ROOT / "runs" / mode / args.command / args.run
    print("Учебный режим. Передача происходит в локальную очередь.", mode, folder.relative_to(ROOT))
    graph = build_graph(HybridSearch(), SQLiteBank(), Journal(folder / "journal.sqlite"), model)
    if args.command in {"all", "routing"}:
        evaluate(graph, args.command, folder, args.resume)
        return
    if args.command == "demo":
        samples = [Turn("Счёт открыт четыре месяца. Подходит ли он для Бизнес-Старт?"),
                   Turn("Какой статус у моей заявки?", "chat_intern", "C-000002"),
                   Turn("Соедините со специалистом, пожалуйста.", "chat_intern", "C-000002",
                        (("client", "Не вижу решения по заявке."), ("assistant", "Заявка на рассмотрении."))),
                   Turn("Хочу подать заявку на кредит для бизнеса."),
                   Turn("Вы человек или бот?")]
        for turn in samples:
            s = graph.invoke({"turn": turn})
            print("\nКлиент:", turn.question, "\nПомощник:", s["answer"])
            print("Путь:", s["route"], s["trace"])
            print("Источники:", [p["ref"] for p in s.get("docs", [])])
            if s.get("ticket"):
                print("Экран оператора:", json.dumps(s["ticket"], ensure_ascii=False, indent=2))
        return
    session, started, history = uuid4().hex, now(), []
    print("Введите вопрос. Для выхода нажмите Enter на пустой строке.")
    while True:
        try:
            q = input("Вы: ").strip()
        except EOFError:
            break
        if not q:
            break
        turn = Turn(q, "chat_intern" if args.client else "chat_site", args.client, tuple(history), session, started)
        s = graph.invoke({"turn": turn})
        print("Помощник:", s["answer"])
        if s.get("ticket") and s["ticket"]["destination"] != "monitoring":
            break
        history.extend([("client", q), ("assistant", s["answer"])])


if __name__ == "__main__":
    main()
