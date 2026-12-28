"""Внешний вызов только при явном выборе режима GigaChat."""
import json
import os
import re
from pathlib import Path
from dotenv import load_dotenv
from langchain_core.messages import SystemMessage, HumanMessage
from .contracts import ROOT, ROUTES

PROMPTS = Path(__file__).parent / "prompts"


class GigaModel:
    def __init__(self, client=None):
        if client is None:
            load_dotenv(ROOT / ".env")
            key = os.getenv("GIGACHAT_CREDENTIALS")
            if not key:
                raise RuntimeError("Укажите GIGACHAT_CREDENTIALS в локальном .env")
            from langchain_gigachat import GigaChat
            client = GigaChat(credentials=key, model=os.getenv("GIGACHAT_MODEL", "GigaChat-2"),
                              scope=os.getenv("GIGACHAT_SCOPE", "GIGACHAT_API_PERS"),
                              verify_ssl_certs=True, ca_bundle_file=os.getenv("GIGACHAT_CA_BUNDLE_FILE") or None,
                              temperature=0, timeout=30, max_retries=1)
        self.client = client

    def _invoke(self, prompt, turn, **extra):
        messages = turn.messages()[-9:]
        for message in messages:
            message["text"] = re.sub(r"(?i)\b[cс]-\d{6}\b", "[ID]", message["text"])

        payload = {"messages": messages, "channel": turn.channel, **extra}
        text = (PROMPTS / (prompt + ".txt")).read_text(encoding="utf-8")
        answer = self.client.invoke([SystemMessage(content=text),
                                     HumanMessage(content=json.dumps(payload, ensure_ascii=False))])
        if not isinstance(answer.content, str) or not answer.content.strip():
            raise ValueError("Пустой ответ модели")
        return answer.content.strip()

    def classify(self, turn):
        value = self._invoke("route", turn).strip('"` .').lower()
        if value not in ROUTES:
            raise ValueError("Неподдерживаемое действие")
        return value

    def respond(self, turn, route, docs, facts):
        return self._invoke("answer", turn, route=route, documents=docs, facts=facts)
