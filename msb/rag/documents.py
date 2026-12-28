"""Разбор открытых пунктов пяти регламентов. Разметка и клиентская БД не читаются."""
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import re

from ..contracts import DATA

FILES = ("01_credit_products.md", "02_application_process.md", "03_early_repayment.md",
         "04_restructuring.md", "05_customer_communication.md")
CODES = dict(zip(("КР", "ЗА", "ДП", "РЕ", "ОБ"), FILES))
HEADER = re.compile(r"^(#{2,4}) ((\d+(?:\.\d+)*|Приложение [А-Я])\. .+)$", re.M)
PRODUCT = re.compile(r"Бизнес-(?:Оборот|Развитие|Старт|Лимит|Перезагрузка)")
REFERENCE = re.compile(
    r"(?:№\s*РП-(?P<before>[А-Я]{2})-\d{3},?\s*)?п\.\s*(?P<number>\d+(?:\.\d+)*)"
    r"(?:\s+документа\s+№\s*РП-(?P<after>[А-Я]{2})-\d{3})?")
# Эти ветви не включаем и в сводки их предков.
PRIVATE = {"01": ("3.6", "4.2", "4.3", "4.4"), "04": ("4.4",)}
INTERNAL = re.compile(r"вес\s*(?:фактора|\d+\s*%)|скоринг.*(?:надбав|п\.п\.|не ниже)|"
                      r"стоп-фактор|критери[ия] скоринг|балл[а-я]* скоринг", re.I)


def data_root(root: Path | None = None) -> Path:
    if root is not None:
        return Path(root)
    nested = DATA / "Проект поддержки кредитования МСБ" / "data"
    return nested if not (DATA / "documents").exists() and nested.is_dir() else DATA


@dataclass(frozen=True)
class Section:
    ref: str
    heading: str
    body: str
    parent: str
    product: str
    links: tuple[str, ...]
    overview: bool = False

    @property
    def text(self):
        return self.heading + "\n" + self.body


def sources(root):
    directory = root / "documents"
    result = {}
    for filename in FILES:
        path = directory / filename
        if sorted(directory.glob(filename[:3] + "*.md")) != [path]:
            raise FileNotFoundError(f"Ожидается один регламент {path}")
        result[filename] = path.read_bytes()
    return result


def checksums(files):
    return {name: sha256(data).hexdigest() for name, data in files.items()}


def public_body(filename, number, raw):
    if any(number == n or number.startswith(n + ".") for n in PRIVATE.get(filename[:2], ())):
        return ""
    return "\n".join(line for line in raw.splitlines()
                     if line.strip() != "---" and not INTERNAL.search(line)).strip()


def links(filename, body):
    for match in REFERENCE.finditer(body):
        code = match["before"] or match["after"]
        target = CODES.get(code) if code else filename
        if target:
            yield target + "#" + match["number"]


def parse(files):
    sections = []
    for filename, data in files.items():
        text = data.decode("utf-8-sig").replace("\r\n", "\n")
        headers = list(HEADER.finditer(text))
        stack, rows, children = {}, {}, {}
        for i, match in enumerate(headers):
            level, title, number = match.groups()
            depth = len(level)
            ref = filename + "#" + number
            if ref in rows:
                raise ValueError(f"Повтор номера {ref}")
            stack = {k: v for k, v in stack.items() if k < depth}
            parent = stack[depth - 1][0] if depth - 1 in stack else ""
            stack[depth] = (ref, title)
            heading = " / ".join(t for _, t in stack.values())
            end = headers[i + 1].start() if i + 1 < len(headers) else len(text)
            body = public_body(filename, number, text[match.end():end])
            rows[ref] = (heading, body, parent)
            children.setdefault(parent, []).append(ref)

        # Родитель получает только очищенные выдержки из непосредственных потомков.
        built = {}
        for ref, (heading, body, parent) in reversed(rows.items()):
            overview = not body
            if overview:
                excerpts = []
                for key in children.get(ref, []):
                    if key in built:
                        child = built[key]
                        excerpt = child.body.split("\n\n")[0] if child.overview else child.body
                        excerpts.append(child.heading.split(" / ")[-1] + "\n" + excerpt)
                body = "\n\n".join(excerpts)
            if body:
                product = PRODUCT.search(heading)
                built[ref] = Section(ref, heading, body, parent,
                                     product[0] if product else "", tuple(dict.fromkeys(links(filename, body))),
                                     overview)
        if not built:
            raise ValueError(f"Нет доступных пунктов в {filename}")
        sections.extend(built[ref] for ref in rows if ref in built)
    return sections
