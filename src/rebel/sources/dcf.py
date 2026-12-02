"""Debian Control File (DCF) parser, the format of R ``PACKAGES`` indexes."""

from __future__ import annotations

from collections.abc import Iterator


def parse_dcf(text: str) -> Iterator[dict[str, str]]:
    """Yield one ``{field: value}`` dict per record.

    Records are separated by blank lines; a line starting with whitespace
    continues the value of the previous field.
    """
    record: dict[str, str] = {}
    last_key = None
    for raw in text.splitlines():
        if not raw.strip():
            if record:
                yield record
            record, last_key = {}, None
            continue
        if raw[0] in " \t":
            if last_key is None:
                raise ValueError(f"continuation line without a field: {raw!r}")
            record[last_key] += " " + raw.strip()
            continue
        key, sep, value = raw.partition(":")
        if not sep:
            raise ValueError(f"malformed DCF line: {raw!r}")
        last_key = key.strip()
        record[last_key] = value.strip()
    if record:
        yield record
