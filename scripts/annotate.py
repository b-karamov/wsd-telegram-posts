#!/usr/bin/env python3
"""Очистить соцсетевые фрагменты и разметить их морфологией Natasha."""

import argparse
import csv
import html
import inspect
import json
import random
import re
import unicodedata
from collections import Counter, namedtuple
from pathlib import Path


if not hasattr(inspect, "getargspec"):
    ArgSpec = namedtuple("ArgSpec", "args varargs keywords defaults")

    def getargspec(func):
        """Вернуть совместимый с pymorphy2 аналог устаревшего inspect.getargspec."""

        spec = inspect.getfullargspec(func)
        return ArgSpec(spec.args, spec.varargs, spec.varkw, spec.defaults)

    inspect.getargspec = getargspec


from natasha import Doc, MorphVocab, NewsEmbedding, NewsMorphTagger, Segmenter


URL_RE = re.compile(r"https?://\S+|www\.\S+")
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
PHONE_RE = re.compile(r"(?:\+?\d[\d\s()\-]{7,}\d)")
MENTION_RE = re.compile(r"(?<!\w)@[\w\d_]{2,}")
SPACE_RE = re.compile(r"\s+")


def clean_text(text: str) -> str:
    """Нормализовать текст перед токенизацией и морфологическим анализом."""

    text = unicodedata.normalize("NFC", text)
    text = html.unescape(text)
    text = re.sub(r"<br\s*/?>", " ", text, flags=re.IGNORECASE)
    text = re.sub(r"</?[^>]+>", " ", text)
    text = URL_RE.sub("<URL>", text)
    text = EMAIL_RE.sub("<EMAIL>", text)
    text = PHONE_RE.sub("<PHONE>", text)
    text = MENTION_RE.sub("<USER>", text)
    text = text.replace("ё", "е").replace("Ё", "Е")
    return SPACE_RE.sub(" ", text).strip()


def feats_to_str(feats: dict[str, str]) -> str:
    """Преобразовать словарь граммем Natasha в строку формата key=value."""

    if not feats:
        return "_"
    return "|".join(f"{key}={value}" for key, value in sorted(feats.items()))


def read_items(path: Path) -> list[dict[str, str]]:
    """Прочитать CSV с исходными постами и метаданными."""

    with path.open("r", encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def write_cleaned_items(items: list[dict[str, str]], path: Path) -> None:
    """Сохранить исходные строки вместе с очищенным текстом."""

    fieldnames = list(items[0].keys()) + ["text_clean"]
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for item in items:
            writer.writerow({**item, "text_clean": clean_text(item["text_raw"])})


def annotate_items(items: list[dict[str, str]]) -> list[dict[str, str]]:
    """Разметить посты токенами, леммами, POS и граммемами Natasha."""

    segmenter = Segmenter()
    emb = NewsEmbedding()
    morph_tagger = NewsMorphTagger(emb)
    morph_vocab = MorphVocab()

    rows: list[dict[str, str]] = []
    for item in items:
        text = clean_text(item["text_raw"])
        doc = Doc(text)
        doc.segment(segmenter)
        doc.tag_morph(morph_tagger)
        for token in doc.tokens:
            token.lemmatize(morph_vocab)

        sent_index_by_span = {}
        for sent_id, sent in enumerate(doc.sents, start=1):
            for token in sent.tokens:
                sent_index_by_span[(token.start, token.stop)] = sent_id

        per_sent_counter: Counter[int] = Counter()
        for token in doc.tokens:
            sent_id = sent_index_by_span.get((token.start, token.stop), 0)
            per_sent_counter[sent_id] += 1
            rows.append(
                {
                    "doc_id": item["doc_id"],
                    "sent_id": str(sent_id),
                    "token_id": str(per_sent_counter[sent_id]),
                    "token": token.text,
                    "lemma": token.lemma or "_",
                    "pos": token.pos or "_",
                    "feats": feats_to_str(token.feats),
                    "start": str(token.start),
                    "stop": str(token.stop),
                }
            )
    return rows


def write_tokens(rows: list[dict[str, str]], path: Path) -> None:
    """Записать полную токенную разметку в CSV."""

    fieldnames = ["doc_id", "sent_id", "token_id", "token", "lemma", "pos", "feats", "start", "stop"]
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def write_json_sample(rows: list[dict[str, str]], path: Path, limit: int = 20) -> None:
    """Сохранить небольшой JSON-фрагмент разметки для приложения."""

    path.write_text(json.dumps(rows[:limit], ensure_ascii=False, indent=2), encoding="utf-8")


def write_conllu(rows: list[dict[str, str]], path: Path, limit_docs: int = 6) -> None:
    """Сохранить CoNLL-U-подобный фрагмент морфологической разметки."""

    selected_docs = []
    for row in rows:
        if row["doc_id"] not in selected_docs:
            selected_docs.append(row["doc_id"])
        if len(selected_docs) == limit_docs:
            break

    lines: list[str] = []
    current_key: tuple[str, str] | None = None
    for row in rows:
        if row["doc_id"] not in selected_docs:
            continue
        key = (row["doc_id"], row["sent_id"])
        if key != current_key:
            if lines:
                lines.append("")
            lines.append(f"# doc_id = {row['doc_id']}")
            lines.append(f"# sent_id = {row['sent_id']}")
            current_key = key
        lines.append(
            "\t".join(
                [
                    row["token_id"],
                    row["token"],
                    row["lemma"],
                    row["pos"],
                    "_",
                    row["feats"],
                    "_",
                    "_",
                    "_",
                    "_",
                ]
            )
        )
    path.write_text("\n".join(lines).strip() + "\n", encoding="utf-8")


def write_stats(items: list[dict[str, str]], rows: list[dict[str, str]], path: Path) -> None:
    """Посчитать и сохранить статистику корпуса и распределение POS."""

    stats = {
        "documents": len(items),
        "tokens": len(rows),
        "word_like_tokens": sum(1 for row in rows if row["pos"] not in {"PUNCT", "SYM"}),
        "complex_added_documents": sum(1 for item in items if item["is_complex_added"].lower() == "true"),
        "platforms": Counter(item["platform"] for item in items),
        "content_types": Counter(item["content_type"] for item in items),
        "pos_distribution": Counter(row["pos"] for row in rows),
    }
    serializable = {
        key: dict(value) if isinstance(value, Counter) else value
        for key, value in stats.items()
    }
    path.write_text(json.dumps(serializable, ensure_ascii=False, indent=2), encoding="utf-8")


def write_random_sample(rows: list[dict[str, str]], path: Path, seed: int = 42, size: int = 100) -> None:
    """Сохранить воспроизводимую случайную выборку токенов для ручной проверки."""

    sample_size = min(size, len(rows))
    sample = random.Random(seed).sample(rows, sample_size)
    fieldnames = ["doc_id", "sent_id", "token_id", "token", "lemma", "pos", "feats", "start", "stop"]
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(sample)


def main() -> None:
    """Разобрать аргументы командной строки и запустить пайплайн разметки."""

    parser = argparse.ArgumentParser()
    parser.add_argument("--input", type=Path, default=Path("data/raw/items.csv"))
    parser.add_argument("--out-dir", type=Path, default=Path("data/processed"))
    args = parser.parse_args()

    args.out_dir.mkdir(parents=True, exist_ok=True)
    items = read_items(args.input)
    rows = annotate_items(items)
    write_cleaned_items(items, args.out_dir / "cleaned_items.csv")
    write_tokens(rows, args.out_dir / "tokens.csv")
    write_json_sample(rows, args.out_dir / "sample_tokens.json")
    write_conllu(rows, args.out_dir / "sample.conllu")
    write_stats(items, rows, args.out_dir / "dataset_stats.json")
    write_random_sample(rows, args.out_dir / "random_sample_seed42.csv")
    print(f"documents={len(items)} tokens={len(rows)} output={args.out_dir / 'tokens.csv'}")


if __name__ == "__main__":
    main()
