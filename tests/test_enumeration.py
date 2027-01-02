"""The body enumeration, and the classifier that is now the only weak step.

Enumeration uses no word of any title, so it fails differently from the phrase
search. Classification still reads titles, which is why the unclassified pile
is sampled and read rather than described.
"""

from __future__ import annotations

import datetime
import json
import urllib.error
from email.message import Message
from typing import Any

import enumerate_decisions
import pytest
from enumerate_decisions import BODIES, classify_title, enumerate_body, listing_url, parse_listing
from extract_rates import BASE_URL, FETCH_BASE_URL, cite_url, pdf_url
from validate import REPO_ROOT

SHELL_PAGE = '<html><body><div id="root"></div></body></html>'


def test_fetching_goes_to_the_legacy_host_and_citations_do_not() -> None:
    assert listing_url("165", 2025).startswith(FETCH_BASE_URL)
    assert (
        cite_url(f"{FETCH_BASE_URL}/files/pdf/1/x.kaz.pdf") == f"{BASE_URL}/files/pdf/1/x.kaz.pdf"
    )
    assert cite_url(f"{BASE_URL}/rus/docs/X") == f"{BASE_URL}/rus/docs/X"


def test_the_download_redirect_is_resolved_on_the_legacy_host(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    requested: list[str] = []

    class Opener:
        def open(self, request: Any, timeout: int = 0) -> Any:
            requested.append(request.full_url)
            headers = Message()
            headers["Location"] = f"{FETCH_BASE_URL}/files/pdf/1/x.rus.pdf"
            raise urllib.error.HTTPError(request.full_url, 302, "", headers, None)

    monkeypatch.setattr("extract_rates.urllib.request.build_opener", lambda *a: Opener())
    monkeypatch.setattr("extract_rates._throttle", lambda: None)
    assert pdf_url("X") == f"{FETCH_BASE_URL}/files/pdf/1/x.rus.pdf"
    assert requested == [f"{FETCH_BASE_URL}/rus/docs/X/download"]


def test_a_page_without_a_result_count_is_not_a_listing() -> None:
    assert parse_listing(SHELL_PAGE) == ([], None)
    assert parse_listing("<div>Найдено: 0 документов</div>") == ([], 0)


def test_a_non_listing_page_is_recorded_as_a_failure_not_as_emptiness(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(enumerate_decisions, "fetch", lambda url, attempts=3: SHELL_PAGE.encode())
    failures: list[str] = []
    assert enumerate_body("151", 2025, verbose=False, failures=failures) == []
    assert failures and "not a listing" in failures[0]


def test_an_empty_sweep_refuses_to_write(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    monkeypatch.setattr(enumerate_decisions, "sweep", lambda years, bodies, failures: {})
    monkeypatch.setattr(enumerate_decisions, "ENUMERATED", tmp_path / "enumerated.json")
    monkeypatch.setattr("sys.argv", ["enumerate_decisions.py"])
    assert enumerate_decisions.main() == 1
    assert not (tmp_path / "enumerated.json").exists()


def test_the_default_sweep_still_covers_the_first_adoption_year(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Later(datetime.date):
        @classmethod
        def today(cls) -> Later:
            return cls(2030, 1, 2)

    swept: list[int] = []

    def record(years: list[int], bodies: list[str], failures: list[str]) -> dict[str, Any]:
        swept.extend(years)
        return {}

    monkeypatch.setattr(enumerate_decisions, "date", Later)
    monkeypatch.setattr(enumerate_decisions, "sweep", record)
    monkeypatch.setattr("sys.argv", ["enumerate_decisions.py"])
    enumerate_decisions.main()
    assert swept == [2025, 2026, 2027, 2028, 2029, 2030]


def test_every_extracted_decision_is_still_in_the_enumeration() -> None:
    """map_districts.py refuses a row whose document the enumeration lost."""
    data = REPO_ROOT / "data"
    extracted = json.loads((data / "extracted-rates.json").read_text("utf-8"))["rows"]
    listed = json.loads((data / "enumerated-decisions.json").read_text("utf-8"))["documents"]
    assert extracted
    assert {row["document_id"] for row in extracted} <= {entry["document_id"] for entry in listed}


def test_the_listing_url_uses_facets_and_no_search_words() -> None:
    """The whole point: an index that does not depend on how a title is worded."""
    url = listing_url("165", 2025)
    assert "dt=2025-" in url
    assert "kv=%7C1_165" in url
    assert "pagesize=100" in url
    assert "fulltext" not in url


def test_paging_is_only_added_after_the_first_page() -> None:
    assert "page=" not in listing_url("165", 2025)
    assert listing_url("165", 2025, 3).endswith("&page=3")


def test_the_twenty_bodies_cover_every_oblast_and_city() -> None:
    """17 oblasts and 3 cities of republican significance — a bounded list.

    This is what makes "who could have issued a decision" answerable at all.
    A phrase list has no such closure.
    """
    assert len(BODIES) == 20
    assert "Северо-Казахстанская область" in BODIES.values()
    assert "область Абай" in BODIES.values()


def test_the_listing_parser_reads_ids_titles_and_the_reported_total() -> None:
    page = (
        "<div>Найдено: 1 230 документов</div>"
        '<a href="/rus/docs/G25NN00309M">О понижении размера ставки налогов в 2026 году</a>'
    )
    rows, total = parse_listing(page)
    assert total == 1230
    assert rows == [("G25NN00309M", "О понижении размера ставки налогов в 2026 году")]


def test_the_classifier_keeps_every_document_the_phrase_search_found() -> None:
    """A regression fence between the two methods.

    If the enumeration classifier stopped recognising a title the phrase search
    already found, the comparison between methods would quietly become a
    comparison between two different questions.
    """
    documents = json.loads(
        (REPO_ROOT / "data" / "discovered-decisions.json").read_text(encoding="utf-8")
    )["documents"]
    assert documents
    assert all(classify_title(entry["title"]) == "rate-decision" for entry in documents)


def test_a_repeal_is_not_counted_as_a_rate_decision() -> None:
    """Its text quotes the rate of the act it repeals, so reading it would be wrong."""
    title = (
        "О признании утратившим силу решение маслихата "
        '"О понижении размера ставки налогов в 2026 году"'
    )
    assert classify_title(title) == "repeal"


def test_an_ordinary_decision_is_unclassified_rather_than_forced() -> None:
    assert classify_title("О бюджете сельского округа на 2026-2028 годы") == "other"


# Real titles from the 2026-12-12 enumeration, every one filed as "other" by
# the rule that demanded the newest swept year in the title.
NEXT_YEAR_TITLE = (  # G26SH00352M
    "О понижении размера ставки налогов при применении специального налогового режима "
    "на основе упрощенной декларации на 2027 год в Кызылжарском районе"
)
YEARLESS_TITLE = (  # G26ME31232M
    "О понижении размера ставки налога при применении специального налогового режима "
    "на основе упрощенной декларации в Мангистауском районе"
)
AMENDMENT_TITLE = (  # G26NN00011M
    "О внесении изменений в решение Костанайского районного маслихата от 19 ноября 2025 "
    'года № 309 "О понижении размера ставки налогов в 2026 году при применении '
    'специального налогового режима на основе упрощенной декларации"'
)
SNIZHENIE_TITLE = (  # G25UH00373M
    "О снижении ставки налога по специальному налоговому режиму на основе упрощҰнной "
    "декларации в Ордабасинском районе."
)


@pytest.mark.parametrize(
    "title",
    [
        NEXT_YEAR_TITLE,
        YEARLESS_TITLE,
        AMENDMENT_TITLE,
        SNIZHENIE_TITLE,
        "О понижении размера ставки",
    ],
)
def test_a_rate_decision_counts_whatever_year_its_title_names_or_omits(title: str) -> None:
    assert classify_title(title) == "rate-decision"


def test_a_rate_decision_for_an_earlier_year_still_counts() -> None:
    """The year is the extractor's question, read from the text, never the title's."""
    assert classify_title("О понижении размера ставки налогов в 2025 году") == "rate-decision"


def _document(document_id: str, title: str) -> dict[str, Any]:
    return {"document_id": document_id, "title": title, "kind": classify_title(title)}


def test_the_watch_lists_a_rate_decision_no_part_of_the_pipeline_has_seen() -> None:
    documents = {
        "NEW": _document("NEW", NEXT_YEAR_TITLE),
        "EXTRACTED": _document("EXTRACTED", YEARLESS_TITLE),
        "LASTWEEK": _document("LASTWEEK", SNIZHENIE_TITLE),
        "BUDGET": _document("BUDGET", "О бюджете сельского округа на 2026-2028 годы"),
    }
    previous = [
        {"document_id": "LASTWEEK", "title": SNIZHENIE_TITLE, "kind": "rate-decision"},
        {"document_id": "NEW", "title": NEXT_YEAR_TITLE, "kind": "other"},
    ]
    diff = enumerate_decisions.watch_diff(documents, previous, known={"EXTRACTED"})
    assert diff["new_rate_decisions"] == ["NEW"]


def test_the_watch_lists_a_known_decision_whose_title_changed() -> None:
    amended = YEARLESS_TITLE
    documents = {"PARENT": _document("PARENT", amended)}
    previous = [{"document_id": "PARENT", "title": NEXT_YEAR_TITLE, "kind": "rate-decision"}]
    diff = enumerate_decisions.watch_diff(documents, previous, known={"PARENT"})
    assert diff == {
        "known_to_pipeline": 1,
        "previous_enumerated": 1,
        "new_rate_decisions": [],
        "retitled": ["PARENT"],
    }


def test_the_pipeline_already_knows_the_documents_it_extracted_and_queued() -> None:
    known = enumerate_decisions.known_documents()
    extracted = json.loads((REPO_ROOT / "data" / "extracted-rates.json").read_text("utf-8"))
    queued = json.loads((REPO_ROOT / "data" / "extraction-queue.json").read_text("utf-8"))
    assert {row["document_id"] for row in extracted["rows"]} <= known
    assert {row["document_id"] for row in queued["pending"]} <= known


def test_known_documents_refuses_when_a_source_is_missing(tmp_path: Any) -> None:
    with pytest.raises(FileNotFoundError):
        enumerate_decisions.known_documents(tmp_path)
