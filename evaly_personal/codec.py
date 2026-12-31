"""Octets sf-canon/v1 et limites communes aux documents hors ligne."""

from datetime import datetime, timezone
from decimal import Decimal
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
import stat

from benchmark.storage import _strict_json, _unique_object

MAX_BYTES = 16 * 1024 * 1024
MAX_CELLS = 10_000
ID = re.compile(r"[a-z0-9][a-z0-9._:-]{0,95}")
SHA = re.compile(r"[a-f0-9]{64}")
DATE = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?Z", re.ASCII)


class Refusal(ValueError):
    """Codes maîtrisés. Ne jamais rendre le contenu reçu dans le message."""


def require(condition, code="invalid"):
    if not condition:
        raise Refusal(code)


def canonical(value):
    return _strict_json(value).encode("utf-8")


def digest(value):
    return sha256(canonical(value)).hexdigest()


def key(producer, batch, case, profile, repetition):
    return digest(["sf-trial-key/v1", producer, batch, case, profile, repetition])


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def utc(value):
    require(type(value) is str and DATE.fullmatch(value), "invalid_date")
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        raise Refusal("invalid_date") from None


def _number(text):
    require(len(text) <= 48, "invalid_number")
    value = float(text)
    require(math.isfinite(value) and abs(value) <= 10**15
            and Decimal(str(value)) == Decimal(text)
            and (not value or abs(value) >= 1e-18), "invalid_number")
    return value


def _integer(text):
    require(len(text) <= 17 and abs(int(text)) <= 2**53 - 1, "invalid_integer")
    return int(text)


def _depth(value, depth=0):
    require(depth <= 32, "invalid_depth")
    if type(value) is dict:
        require(len(value) <= MAX_CELLS, "invalid_size")
        for item in value.values():
            _depth(item, depth + 1)
    elif type(value) is list:
        require(len(value) <= MAX_CELLS, "invalid_size")
        for item in value:
            _depth(item, depth + 1)
    elif type(value) is str:
        require(len(value) <= 65536, "invalid_size")


def decode(raw):
    require(len(raw) <= MAX_BYTES, "invalid_size")
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object,
                           parse_float=_number, parse_int=_integer, parse_constant=_number)
        _depth(value)
        canonical(value)  # vérifie aussi les clés et les substituts UTF-16 isolés
        return value
    except Refusal:
        raise
    except (ValueError, RecursionError, OverflowError):
        raise Refusal("invalid_json") from None


def read_bytes(path: Path):
    """Un descripteur, aucun lien final, pas d’ouverture de chemin contenu dans un document."""
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        before = os.fstat(stream.fileno())
        require(stat.S_ISREG(before.st_mode) and before.st_size <= MAX_BYTES, "invalid_file")
        raw = stream.read(MAX_BYTES + 1)
        after = os.fstat(stream.fileno())
        require(len(raw) == before.st_size == after.st_size
                and before.st_mtime_ns == after.st_mtime_ns, "invalid_file_changed")
        return raw


def read(path):
    return decode(read_bytes(Path(path)))


def fields(value, names, optional=""):
    required = set(names.split())
    require(type(value) is dict and required <= set(value) <= required | set(optional.split()),
            "invalid_fields")


def ident(value):
    require(type(value) is str and ".." not in value and ID.fullmatch(value), "invalid_id")


def fingerprint(value):
    require(type(value) is str and SHA.fullmatch(value), "invalid_sha256")


def count(value, maximum=10**12, minimum=0):
    require(type(value) is int and minimum <= value <= maximum, "invalid_count")


def amount(value, *, signed=False):
    require(type(value) in (float, int) and math.isfinite(value) and abs(value) <= 10**15
            and (signed or value >= 0), "invalid_amount")


def sequence(value, maximum=MAX_CELLS, minimum=0):
    require(type(value) is list and minimum <= len(value) <= maximum, "invalid_array")


def boolean(value):
    require(type(value) is bool, "invalid_boolean")


def one(value, choices):
    require(type(value) is str and value in choices, "invalid_code")


def unique(values):
    require(len(values) == len(set(values)), "invalid_duplicate")


def without(value, *names):
    return {k: v for k, v in value.items() if k not in names}
