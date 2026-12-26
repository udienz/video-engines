"""Whether a model is the object a need names, judged by words alone.

A shared word is not enough: a wall clock is not a pocket watch, and "jam dinding" is not "jam
saku". The rules compare whole object names. Synonyms and other languages come from the caller, who
passes every name the object is known by (``demand_search.names_of``).
"""

from __future__ import annotations

import re
from collections.abc import Iterable

_WORD = re.compile(r"[a-z0-9]+")
_CLAUSE = re.compile(r"[,;:()\[\]/]| - ")
# What follows these words describes the object, or names something beside it.


def _set(words: str) -> frozenset[str]:
    return frozenset(words.split())


_LINKS = _set(
    "with of in on at for from showing by under above near inside and as over behind beside "
    "dengan di dari pada untuk yang dan milik sebagai dalam atas bawah"
)
_ARTICLES = _set("a an the one single sebuah seekor satu buah")
# Adjectives that change how an object looks, never which object it is.
_LOOKS = _set(
    "old antique vintage classic modern small large big tiny detailed realistic simple empty "
    "antik tua kuno klasik kecil besar mini detail realistis kosong lama baru "
    "red blue green yellow black white brown golden silver grey gray "
    "merah biru hijau kuning hitam putih cokelat coklat emas perak abu"
)
# A toy car is not a car: these words make a name another object.
_NOT_REAL = _set(
    "toy miniature broken fake drawing statue figurine part parts mainan rusak patung bagian"
)
_IRREGULAR = {
    "knives": "knife", "leaves": "leaf", "wolves": "wolf", "shelves": "shelf", "feet": "foot",
    "teeth": "tooth", "geese": "goose", "mice": "mouse", "men": "man", "women": "woman",
    "children": "child", "people": "person",
}  # fmt: skip


def singular(word: str) -> str:
    """An English plural brought back to one object; other words stay as they are."""
    if word in _IRREGULAR:
        return _IRREGULAR[word]
    if len(word) < 4 or word.endswith(("ss", "us", "is", "as", "os")):
        return word
    if word.endswith("ies"):
        return word[:-3] + "y"
    if word.endswith(("ches", "shes", "sses", "xes", "zes")):
        return word[:-2]
    return word[:-1] if word.endswith("s") else word


def _words(value: str) -> list[str]:
    found: list[str] = []
    for word in _WORD.findall(value.casefold()):
        if found and word == found[-1]:
            continue  # the Indonesian plural "buku-buku"
        found.append(singular(word))
    return found


def subject(phrase: str) -> tuple[str, ...]:
    """The words that name the object of a phrase, without what is said about it."""
    words = _words(_CLAUSE.split(phrase.strip(), maxsplit=1)[0])
    while words and words[0] in _ARTICLES | _LOOKS and len(words) > 1:
        words.pop(0)
    for index, word in enumerate(words):
        if index and word in _LINKS:
            words = words[:index]
            break
    while len(words) > 1 and words[-1] in _LOOKS:
        words.pop()
    return tuple(words)


def _name(value: str) -> tuple[str, ...]:
    """A catalog name without its variant number ("Wall Clock 01")."""
    return tuple(word for word in subject(value) if not word.isdigit())


def _is(wanted: tuple[str, ...], name: tuple[str, ...], tag: bool) -> bool:
    if not wanted or not name or (len(name) == 1 and len(name[0]) < 3):
        return False
    if name == wanted:
        return True
    if (set(name) ^ set(wanted)) & _NOT_REAL:
        return False
    if len(name) > 1 and wanted[-len(name) :] == name:
        return True  # "brass alarm clock" is an alarm clock
    if tag:
        return False  # one shared tag says what an object is like, not which object it is
    if name[-1] != wanted[-1]:
        return False
    # "microscope" may be drawn by an "Antique Brass Microscope", and a "brass pocket watch" by a
    # model that is only called "Watch"-- but a wall clock never by an alarm clock.
    return set(wanted) <= set(name) or set(name) <= set(wanted)


def same_object(wanted: Iterable[str], name: str, tags: Iterable[str] = ()) -> bool:
    """Whether the model called ``name`` is one of the objects ``wanted`` names."""
    phrases = [phrase for phrase in map(subject, wanted) if phrase]
    known_tags = [_name(tag) for tag in tags]
    bare = _name(name)
    if len(bare) == 1:
        # A model only called "Can" says in its tags which can it is: a "soda can" waters nothing.
        kinds = [set(tag) for tag in known_tags if len(tag) > 1 and tag[-1] == bare[0]]
        if kinds:
            phrases = [p for p in phrases if len(p) == 1 or any(kind <= set(p) for kind in kinds)]
    offered = [(bare, False), *((tag, True) for tag in known_tags)]
    return any(_is(phrase, known, tag) for phrase in phrases for known, tag in offered)
