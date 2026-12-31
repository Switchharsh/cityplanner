"""Cached downloader and parsers for the TNTP test networks.

Source: Transportation Networks for Research Core Team,
https://github.com/bstabler/TransportationNetworks (research use, credit the source).
Files are cached in data/raw/tntp (git-ignored) and checked against a SHA-256.
Node numbers are converted from 1-based to 0-based.
"""

from __future__ import annotations

import hashlib
import urllib.request
from pathlib import Path

COMMIT = "d1639b4ef218c17928ba573e806ddf8ba5e7ae6d"
BASE_URL = f"https://raw.githubusercontent.com/bstabler/TransportationNetworks/{COMMIT}"
CACHE = Path(__file__).resolve().parents[2] / "data" / "raw" / "tntp"
SHA256: dict[str, str] = {
    "SiouxFalls/SiouxFalls_net.tntp": (
        "ace99b24cec69c273ff0cf3d6d074110177f0cc0ae24b0c7a9f4f4cb5e27635c"
    ),
    "SiouxFalls/SiouxFalls_trips.tntp": (
        "56f9566857f3f66730fd5c4232258d7ee3ac2931a476526331afd062f4958de7"
    ),
    "SiouxFalls/SiouxFalls_flow.tntp": (
        "5d0b83a22ecc3ce79dabb2b2972162b78c5eda571dcb5b3687429d8397654fee"
    ),
    "Braess-Example/Braess_net.tntp": (
        "4cec6e3cd603604347c4ed3deb0de815e62241147d40932e0e962fbd26d83d01"
    ),
    "Braess-Example/Braess_trips.tntp": (
        "4723c01fa0ffbef3d427ba16519cabe74ece85fca67f2aa3e70446053f625423"
    ),
}

Link = tuple[int, int, float, float, float, float]  # tail, head, capacity, t0, b, power


def fetch(name: str) -> str:
    """Return the text of a TNTP file, downloading it only if not cached."""
    path = CACHE / Path(name).name
    if path.exists():
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() == SHA256[name]:
            return data.decode()
    with urllib.request.urlopen(f"{BASE_URL}/{name}", timeout=60) as response:
        data = response.read()
    digest = hashlib.sha256(data).hexdigest()
    if digest != SHA256[name]:
        raise ValueError(f"checksum mismatch for {name}: {digest}")
    CACHE.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return data.decode()


def _body(text: str) -> str:
    return text.split("<END OF METADATA>", 1)[1]


def links(name: str) -> list[Link]:
    result: list[Link] = []
    for line in _body(fetch(name)).splitlines():
        fields = line.replace(";", " ").split()
        if not fields or fields[0].startswith("~"):
            continue
        tail, head = int(fields[0]) - 1, int(fields[1]) - 1
        capacity, t0, b, power = (float(fields[i]) for i in (2, 4, 5, 6))
        result.append((tail, head, capacity, t0, b, power))
    return result


def trips(name: str) -> dict[tuple[int, int], float]:
    """Return positive demand between different zones, keyed by (origin, destination)."""
    result: dict[tuple[int, int], float] = {}
    for block in _body(fetch(name)).split("Origin")[1:]:
        first, _, rest = block.strip().partition("\n")
        origin = int(first) - 1
        for entry in rest.split(";"):
            if not entry.strip():
                continue
            dest_text, value_text = entry.split(":")
            dest, value = int(dest_text) - 1, float(value_text)
            if value > 0 and dest != origin:
                result[origin, dest] = value
    return result


def flows(name: str) -> dict[tuple[int, int], float]:
    """Return published best-known link flows, keyed by (tail, head)."""
    result: dict[tuple[int, int], float] = {}
    for line in fetch(name).splitlines()[1:]:
        fields = line.split()
        if fields:
            result[int(fields[0]) - 1, int(fields[1]) - 1] = float(fields[2])
    return result
