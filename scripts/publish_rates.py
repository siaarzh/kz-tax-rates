"""data/mapped-rates.json -> data/rates.csv. The only writer of the dataset.

Nobody hand-confirms a row here any more. What protects the data is not a
human name beside it: it is the citation (`source_url`, `decision_ref`), the
deterministic reading (two independent readers of two different-language
files agreeing, scripts/extract_rates.py), the regime check, and the
cross-check that every published row still matches the mapper's own current
conclusion (tests/test_pipeline.py,
test_published_rows_match_the_currently_mapped_set_exactly). Those are the
guards. This script writes what they have already approved.

Every value is taken from data/mapped-rates.json — never typed. The two
fields that file does not itself carry (`kato_version`, `base_rate`) are
derived from data/kato.csv and scripts/extract_rates.py's own
BASE_RATE_PERCENT table respectively, not retyped here, so this script cannot
silently drift from either source.

Deterministic and sorted, so an unchanged upstream produces a byte-identical
data/rates.csv (checked by tests/test_pipeline.py).
"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from extract_rates import BASE_RATE_PERCENT, BASE_URL
from validate import FIELDS, KATO_CSV, REPO_ROOT

MAPPED_RATES_JSON = REPO_ROOT / "data" / "mapped-rates.json"
EXTRACTED_RATES_JSON = REPO_ROOT / "data" / "extracted-rates.json"
RATES_CSV = REPO_ROOT / "data" / "rates.csv"

MAPPED_OUTCOME = "mapped"

# What `json.dumps(None)` and its neighbours look like once something naively
# stringifies them. A citation this script would otherwise publish as the
# literal text "None" is not a citation — it is a missing one wearing a
# string's clothes, so it is refused here rather than written.
NULL_LIKE = {"none", "null", "nan", ""}

# The most decimal places a published fraction may carry: 0.0001 is a
# hundredth of a percent, finer than any decision states.
FRACTION_PLACES = 4


def fraction_text(rate: float) -> str:
    """A fraction as written into rates.csv: at least two places, more only when needed.

    This was `f"{rate:.2f}"` until 2026-12-12, which is right for every whole
    percent and silently wrong for anything finer: Карабалыкский район's 0.025
    (G26NL00288M) would have been published as 0.03, a rate no decision set.
    A rate that cannot be written exactly in FRACTION_PLACES places is refused,
    never rounded.
    """
    text = f"{rate:.{FRACTION_PLACES}f}".rstrip("0")
    whole, _, places = text.partition(".")
    text = f"{whole}.{places:0<2}"
    if float(text) != rate:
        raise SystemExit(f"rate {rate!r} does not fit {FRACTION_PLACES} decimal places")
    return text


def _required_citation_field(entry: dict[str, Any], field: str) -> str:
    """decision_ref / source_url, refused if null or a stringified null.

    A row without a real citation does not belong in the published dataset —
    the citation is the product. This fails the whole publish loudly rather
    than dropping the row silently, because a silent drop changes the row
    count with nothing to notice it: the same failure mode the mapping and
    validation guards elsewhere in this pipeline are built to avoid.
    """
    value = entry.get(field)
    text = str(value).strip() if value is not None else ""
    if not text or text.strip().lower() in NULL_LIKE:
        raise SystemExit(
            f"kato {entry.get('kato')!r}: {field} is missing (mapped-rates.json holds "
            f"{value!r}) — refusing to publish a row without a real citation"
        )
    return text


def kato_version() -> str:
    """The single edition every row in data/kato.csv is written against.

    Read rather than typed, so a reissued classifier changes this the moment
    data/kato.csv is regenerated, instead of leaving a second, stale copy of
    the same fact sitting in this script.
    """
    with KATO_CSV.open(encoding="utf-8", newline="") as handle:
        versions = {row["kato_version"].strip() for row in csv.DictReader(handle)}
    if len(versions) != 1:
        raise SystemExit(
            f"{KATO_CSV.name} carries {len(versions)} kato_version values, expected exactly "
            f"one: {sorted(versions)}"
        )
    return next(iter(versions))


def kato_names() -> dict[str, tuple[str, str]]:
    """kato -> (name_ru, name_kk), read from the classifier.

    A fallback only: a city of republican significance resolves at the
    oblast level and data/mapped-rates.json does not attach a Kazakh name to
    those rows, so the name is completed from the same spine the code itself
    came from rather than invented.
    """
    with KATO_CSV.open(encoding="utf-8", newline="") as handle:
        return {row["kato"]: (row["name_ru"], row["name_kk"]) for row in csv.DictReader(handle)}


def extraction_method() -> str:
    """How every mapped rate was obtained, read from the extractor's own output."""
    payload = json.loads(EXTRACTED_RATES_JSON.read_text(encoding="utf-8"))
    method = payload.get("extraction_method")
    if not method:
        raise SystemExit(f"{EXTRACTED_RATES_JSON.name} carries no extraction_method")
    return str(method)


def kazakh_urls() -> dict[str, str]:
    """document_id -> the Kazakh-language PDF that document was confirmed from.

    Read from data/extracted-rates.json rather than mapped-rates.json, because
    that is where scripts/extract_rates.py wrote it down the moment it fetched
    the file — the same file the Kazakh reading that helped confirm the rate
    was taken from. A rate is only confirmed when two readings from two
    different files agree (SPEC.md §6.2), and empirically every one of the 166
    confirmed rows in the current extracted-rates.json carries a real
    kazakh_pdf_url — so a row missing one here is a broken assumption worth
    stopping the publish for, not something to paper over with an empty field.
    """
    payload = json.loads(EXTRACTED_RATES_JSON.read_text(encoding="utf-8"))
    urls: dict[str, str] = {}
    for entry in payload.get("rows", []):
        document_id = entry.get("document_id")
        url = entry.get("kazakh_pdf_url")
        if document_id and url:
            urls[str(document_id)] = str(url)
    return urls


def _required_kazakh_url(entry: dict[str, Any], urls: dict[str, str]) -> str:
    """The Kazakh act page, refused if the row never confirmed with a Kazakh file.

    The PDF URL itself stopped resolving on the canonical host on 2026-09-12;
    the act page is the durable citation. The PDF is still what gates the row.
    """
    document_id = str(entry.get("document_id") or "")
    url = urls.get(document_id, "")
    if not url or url.strip().lower() in NULL_LIKE:
        raise SystemExit(
            f"kato {entry.get('kato')!r} (document {document_id!r}): no kazakh_pdf_url in "
            f"{EXTRACTED_RATES_JSON.name} — refusing to publish a row with no Kazakh citation"
        )
    return f"{BASE_URL}/kaz/docs/{document_id}"


def open_ended_documents() -> set[str]:
    """Document ids whose text sets a rate with no end, read by `extract_rates.states_an_end`.

    A row whose extraction carries no `open_ended` field is not open-ended: a
    reading that is missing never carries a rate into another year.
    """
    payload = json.loads(EXTRACTED_RATES_JSON.read_text(encoding="utf-8"))
    return {
        str(entry["document_id"])
        for entry in payload.get("rows", [])
        if entry.get("open_ended") is True
    }


def _row(
    entry: dict[str, Any],
    year: int,
    names: dict[str, tuple[str, str]],
    version: str,
    method: str,
    kazakh: dict[str, str],
) -> dict[str, str]:
    kato = str(entry["kato"])
    base_percent = BASE_RATE_PERCENT.get(year)
    if base_percent is None:
        raise SystemExit(
            f"no statutory base rate on record for {year} (extract_rates.BASE_RATE_PERCENT)"
        )

    fallback_ru, fallback_kk = names.get(kato, ("", ""))
    name_ru = entry.get("name_ru") or fallback_ru
    name_kk = entry.get("name_kk") or fallback_kk
    if not name_ru or not name_kk:
        raise SystemExit(f"{kato}: no name available from mapped-rates.json or {KATO_CSV.name}")

    return {
        "kato": kato,
        "kato_version": version,
        "name_ru": name_ru,
        "name_kk": name_kk,
        "rate": fraction_text(float(entry["rate"])),
        "base_rate": fraction_text(base_percent / 100),
        "valid_from": f"{year}-01-01",
        "valid_to": f"{year}-12-31",
        "decision_ref": _required_citation_field(entry, "decision_ref"),
        "source_url": _required_citation_field(entry, "source_url"),
        "kazakh_source_url": _required_kazakh_url(entry, kazakh),
        "extraction_method": method,
    }


def rows_from_mapped() -> list[dict[str, str]]:
    mapped_payload = json.loads(MAPPED_RATES_JSON.read_text(encoding="utf-8"))
    names = kato_names()
    version = kato_version()
    method = extraction_method()
    kazakh = kazakh_urls()
    open_ended = open_ended_documents()

    mapped = [entry for entry in mapped_payload["rows"] if entry.get("outcome") == MAPPED_OUTCOME]
    rows = [_row(entry, int(entry["year"]), names, version, method, kazakh) for entry in mapped]

    # A decision with no end stays in force into the next year, unless a
    # decision for that year and district exists, and never into a year with
    # no statutory base on record. See
    # .claude/decisions/rates/a-decision-with-no-end-date-also-shows-as-next-years-rate.md
    stated = {(str(entry["kato"]), int(entry["year"])) for entry in mapped}
    for entry in mapped:
        following = int(entry["year"]) + 1
        if (
            str(entry["document_id"]) in open_ended
            and (str(entry["kato"]), following) not in stated
            and following in BASE_RATE_PERCENT
        ):
            rows.append(_row(entry, following, names, version, method, kazakh))

    # Sorted on the primary key (SPEC.md §4), so a rerun with nothing changed
    # upstream writes the same bytes.
    rows.sort(key=lambda row: (row["kato"], row["kato_version"], row["valid_from"]))
    return rows


def write(rows: list[dict[str, str]], path: Path = RATES_CSV) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)


def main() -> int:
    rows: list[dict[str, Any]] = rows_from_mapped()
    write(rows)
    print(f"wrote {len(rows)} rows to {RATES_CSV.relative_to(REPO_ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
