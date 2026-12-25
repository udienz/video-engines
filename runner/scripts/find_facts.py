#!/usr/bin/env python3
"""Look facts up in one step:

python3 scripts/find_facts.py "Bun upas" "en:Lapse rate" https://www.bmkg.go.id/... --find "minus,90 persen"

A name is searched on Wikipedia, so it need not be a page title: in the language of the task, then in
English ("en:" in front goes straight to English). An https address is read as it is. Give every name
and address of the script at once. Prints the title, address and opening of each page, and the text
around each --find word. The full text stays in .studio/facts/: a repeated name is not fetched
again, and --find without a name searches everything found so far.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
import urllib.error
import urllib.parse
from html.parser import HTMLParser
from pathlib import Path

import footage_providers as fp

OPENING = 600
AROUND = (160, 260)
PER_WORD = 2
MAX_PAGE_BYTES = 4 * 1024 * 1024
WAITS = (5, 15)  # seconds, when Wikipedia says 429 or 503
SKIPPED = {"script", "style", "noscript", "svg", "nav", "header", "footer", "template"}
BLOCKS = {"p", "br", "div", "li", "tr", "h1", "h2", "h3", "h4", "section", "article", "title"}


class _Text(HTMLParser):
    """The readable text of a web page."""

    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.title = ""
        self.skip: list[str] = []
        self.in_title = False

    def handle_starttag(self, tag: str, attrs: object) -> None:
        if tag in SKIPPED:
            self.skip.append(tag)
        self.in_title = tag == "title"
        if tag in BLOCKS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in self.skip:  # an element left open inside it ends with it
            del self.skip[self.skip.index(tag) :]
        self.in_title = False

    def handle_data(self, data: str) -> None:
        if self.skip:
            return
        if self.in_title:
            self.title += data
        else:
            self.parts.append(data)


def web_page(url: str) -> dict[str, str]:
    data, mime = fp.download(url, MAX_PAGE_BYTES, timeout=30, sleep=lambda _: None)
    if mime not in ("text/html", "application/xhtml+xml", "text/plain"):
        raise ValueError(f"cannot read {mime}")
    raw = data.decode("utf-8", "replace")
    if mime == "text/plain":
        return {"title": url, "url": url, "text": raw}
    page = _Text()
    page.feed(raw)
    return {"title": " ".join(page.title.split()) or url, "url": url, "text": "".join(page.parts)}


def ask(url: str) -> dict:
    for wait in WAITS:
        try:
            return dict(fp.fetch_json(url))
        except urllib.error.HTTPError as exc:
            if exc.code not in fp.RETRY_STATUS:
                raise
            time.sleep(wait)
    return dict(fp.fetch_json(url))


def wikipedia(name: str, languages: list[str]) -> dict[str, str]:
    if match := re.match(r"([a-z]{2}):\s*(.+)", name):
        languages, name = [match[1]], match[2]
    exact = {"titles": name, "redirects": 1}
    search = {"generator": "search", "gsrsearch": name, "gsrlimit": 1}
    for language in languages:
        for wanted in (exact, search):
            query = {
                **wanted,
                "action": "query",
                "prop": "extracts|info",
                "explaintext": 1,
                "inprop": "url",
                "format": "json",
                "formatversion": 2,
            }
            found = ask(
                f"https://{language}.wikipedia.org/w/api.php?{urllib.parse.urlencode(query)}"
            )
            for page in found.get("query", {}).get("pages", []):
                if page.get("extract"):
                    return {
                        "title": page["title"],
                        "url": page["fullurl"],
                        "text": page["extract"],
                    }
    raise ValueError("no page found; try other words")


def lookup(name: str, folder: Path, languages: list[str]) -> dict[str, str]:
    """One page, from .studio/facts when this name was looked up before."""
    kept = folder / f"{hashlib.sha256(name.casefold().encode()).hexdigest()[:16]}.json"
    if kept.is_file():
        return dict(json.loads(kept.read_text(encoding="utf-8")))
    page = web_page(name) if name.startswith("https://") else wikipedia(name, languages)
    lines = (" ".join(line.split()) for line in page["text"].splitlines())
    page["text"] = "\n".join(line for line in lines if line)
    folder.mkdir(parents=True, exist_ok=True)
    kept.write_text(json.dumps(page, ensure_ascii=False), encoding="utf-8")
    return page


def passages(text: str, words: list[str]) -> tuple[list[str], list[str]]:
    """The text around each word, once, and the words that do not occur."""
    plain = text.replace("−", "-")  # one character for one: positions stay those of the text
    shown: list[tuple[int, int]] = []
    missing = []
    for word in words:
        wanted = re.escape(word.replace("−", "-"))
        if word[0].isdigit():  # 6.5 is not in 56.5, and -6 is not in -67
            wanted = rf"(?<![\d.,]){wanted}"
        if word[-1].isdigit():
            wanted = rf"{wanted}(?!\d)"
        starts = [m.start() for m in re.finditer(wanted, plain, re.IGNORECASE)]
        if not starts:
            missing.append(word)
        added = 0
        for start in starts:
            if added == PER_WORD:
                break
            if any(low <= start and start + len(word) <= high for low, high in shown):
                continue
            shown.append((max(0, start - AROUND[0]), start + AROUND[1]))
            added += 1
    return [" ".join(text[low:high].split()) for low, high in sorted(shown)], missing


def show(page: dict[str, str], words: list[str], opening: bool) -> None:
    print(f"== {page['title']} | {page['url']} | {len(page['text'])} characters")
    if opening:
        print(" ".join(page["text"][:OPENING].split()))
    found, missing = passages(page["text"], words)
    for passage in found:
        print(f"- …{passage}…")
    if missing:
        print(f"not on this page: {', '.join(missing)}")


def main(argv: list[str] | None = None, root: Path | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("names", nargs="*", help="names to search, or https addresses")
    parser.add_argument("--find", default="", help="words to show in context, separated by commas")
    args = parser.parse_args(argv)
    words = [word.strip() for word in args.find.split(",") if word.strip()]
    if not args.names and not words:
        parser.print_help()
        return 0
    studio = (root or Path(__file__).resolve().parents[1]) / ".studio"
    try:
        language = str(json.loads((studio / "task.json").read_text(encoding="utf-8"))["language"])
    except (OSError, ValueError, KeyError):
        language = "id"
    languages = list(dict.fromkeys([language[:2].lower(), "en"]))
    if not args.names:
        kept = [
            json.loads(path.read_text(encoding="utf-8"))
            for path in sorted((studio / "facts").glob("*.json"))
        ]
        pages = list({page["url"]: page for page in kept}.values())
        for page in pages:
            if passages(page["text"], words)[0]:
                show(page, words, opening=False)
        nowhere = [w for w in words if all(passages(p["text"], [w])[1] for p in pages)]
        if nowhere:
            print(f"not on any page found so far: {', '.join(nowhere)}")
        return 0
    seen: set[str] = set()
    for name in args.names:
        try:
            page = lookup(name, studio / "facts", languages)
        except (OSError, ValueError, KeyError) as exc:  # one page that fails never stops the others
            print(f"== {name}: {exc}")
            continue
        if page["url"] in seen:
            print(f"== {name}: the same page, {page['title']}")
            continue
        seen.add(page["url"])
        show(page, words, opening=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
