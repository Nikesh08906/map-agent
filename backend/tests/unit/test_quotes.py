from app.agents.quotes import number_supported, numbers_in, unsupported_numbers


def test_numbers_are_canonical() -> None:
    assert numbers_in("Revenue was 1,590.0 and 12% of 3") == {"1590", "12", "3"}


def test_identifiers_are_not_numbers() -> None:
    text = (
        "Chart from computation 01a22b45-77d6-73b6-9b68-5f10b51fed1e, digest "
        "9f2c1e7a0b3d4c5e6f708192a3b4c5d6, 4 points."
    )
    assert numbers_in(text) == {"4"}
    assert unsupported_numbers(text, ["4 rows"]) == []


def test_rounding_to_claim_precision() -> None:
    assert number_supported("33.3", {"33.3333"})
    assert not number_supported("33.4", {"33.3333"})
