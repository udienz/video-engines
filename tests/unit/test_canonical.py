from __future__ import annotations

from ve_contracts.canonical import canonical_json, sha256_hex


def test_key_order_and_whitespace_do_not_change_the_checksum() -> None:
    assert canonical_json({"b": 1, "a": [1, 2]}) == b'{"a":[1,2],"b":1}'
    assert sha256_hex({"b": 1, "a": 2}) == sha256_hex({"a": 2, "b": 1})


def test_unicode_is_kept_as_utf8() -> None:
    assert canonical_json({"judul": "Ayat-ayat"}) == b'{"judul":"Ayat-ayat"}'
    assert canonical_json("é") == '"é"'.encode()


def test_different_values_have_different_checksums() -> None:
    assert sha256_hex({"a": 1}) != sha256_hex({"a": 1.5})
    assert len(sha256_hex([])) == 64
