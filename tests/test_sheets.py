"""Sheet ids from a cover list and the bottom-right corner."""

from vera_ingest_plansheet.extract import TextSpan
from vera_ingest_plansheet.sheets import cover_index, sheet_number_for_page


def _span(text: str, x: float, y: float) -> TextSpan:
    return TextSpan(text, (x, y, x + 36, y + 12))


def test_corner_id_wins_over_a_stray_token_and_a_missing_index_entry():
    cover = [
        _span("C000", 40, 40),
        _span("C100", 40, 70),
        _span("C200", 40, 100),
        _span("C701", 40, 130),
        _span("N03", 40, 160),
        _span("C000", 900, 760),
    ]
    details = [
        _span("B12", 400, 400),
        _span("B12", 430, 430),
        _span("C200", 860, 700),
        _span("C701", 850, 690),
        _span("C100", 900, 760),
    ]
    last = [
        _span("L2.2", 200, 200),
        _span("L2.3", 900, 760),
    ]
    pages = [(cover, 1000, 800), (details, 1000, 800), (last, 1000, 800)]
    index = cover_index(pages)
    assert index[:4] == ["C000", "C100", "C200", "C701"]
    assert "N03" not in index
    assert sheet_number_for_page(cover, 1000, 800, index, 1, 3) == "C000"
    assert sheet_number_for_page(details, 1000, 800, index, 2, 3) == "C100"
    assert sheet_number_for_page(last, 1000, 800, index, 3, 3) == "L2.3"


def test_allowed_corner_id_beats_a_closer_stray_token():
    index = ["C000", "C100", "C200", "C701"]
    spans = [
        _span("B12", 960, 770),
        _span("C701", 900, 740),
    ]
    assert sheet_number_for_page(spans, 1000, 800, index, 2, 4) == "C701"


def test_empty_corner_is_not_filled_from_the_index():
    index = ["C100", "C200", "C300", "C400"]
    spans = [_span("C100", 100, 100), _span("C400", 140, 140)]
    assert sheet_number_for_page(spans, 1000, 800, index, 2, 4) == ""


def test_without_an_index_only_the_corner_is_the_sheet_number():
    spans = [_span("B12", 100, 100), _span("B12", 140, 140), _span("B12", 180, 180)]
    assert (
        sheet_number_for_page(
            spans,
            1000,
            800,
            [],
            1,
            1,
            title_block_text="B12 ISSUED",
        )
        == ""
    )
    off_corner = [_span("C-501", 200, 200)]
    assert (
        sheet_number_for_page(
            off_corner,
            1000,
            800,
            [],
            1,
            1,
            title_block_text="C-501 DETAILS",
            hinted="C-501",
        )
        == ""
    )


def test_closest_corner_token_without_an_index():
    spans = [
        _span("C200", 860, 690),
        _span("C701", 940, 760),
    ]
    assert sheet_number_for_page(spans, 1000, 800, [], 2, 4) == "C701"
