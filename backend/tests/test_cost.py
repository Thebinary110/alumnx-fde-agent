import pytest

from app.ledger import Ledger, summarise
from app.llm.pricing import Usage, estimate_cost


def test_cost_counts_cached_input_at_the_cached_rate_and_thinking_as_output():
    usage = Usage(
        input_tokens=1_000_000, cached_tokens=400_000, output_tokens=100_000, thinking_tokens=100_000
    )
    cost, priced = estimate_cost("gemini-3.5-flash-lite", usage)
    assert priced
    assert cost == pytest.approx(600_000 * 0.30 / 1e6 + 400_000 * 0.03 / 1e6 + 200_000 * 2.50 / 1e6)


def test_longest_model_prefix_wins():
    # "gemini-2.5-flash" is a prefix of "gemini-2.5-flash-lite"; each must get its own price.
    lite, _ = estimate_cost("gemini-2.5-flash-lite", Usage(input_tokens=1_000_000))
    flash, _ = estimate_cost("gemini-2.5-flash", Usage(input_tokens=1_000_000))
    assert lite == pytest.approx(0.10) and flash == pytest.approx(0.30)


def test_unknown_model_is_reported_as_unpriced_not_as_free():
    cost, priced = estimate_cost("some-new-model", Usage(input_tokens=1000))
    assert cost == 0.0 and priced is False
    ledger = Ledger()
    ledger.add_usage("agent:answer", "some-new-model", Usage(input_tokens=1000))
    assert ledger.summary()["total"]["all_priced"] is False


def test_summary_groups_by_stage():
    ledger = Ledger()
    ledger.add_usage("agent:plan", "gemini-3.5-flash-lite", Usage(input_tokens=100, output_tokens=10))
    ledger.add_usage("agent:answer", "gemini-3.5-flash-lite", Usage(input_tokens=300, output_tokens=50))
    ledger.add_usage("agent:answer", "gemini-3.5-flash-lite", Usage(input_tokens=100, output_tokens=10))
    summary = ledger.summary()
    stages = {s["stage"]: s for s in summary["by_stage"]}
    assert stages["agent:answer"]["calls"] == 2 and stages["agent:answer"]["input_tokens"] == 400
    assert summary["total"]["input_tokens"] == 500 and summary["total"]["calls"] == 3
    assert summarise([])["total"]["cost_usd"] == 0


def test_a_price_change_applies_from_its_date_and_not_before():
    from datetime import date

    usage = Usage(input_tokens=1_000_000, output_tokens=1_000_000)
    before, _ = estimate_cost("gemini-3.8-flash", usage, on=date(2026, 12, 31))
    after, _ = estimate_cost("gemini-3.8-flash", usage, on=date(2027, 1, 1))
    assert before == pytest.approx(0.75 + 3.75) and after == pytest.approx(1.50 + 7.50)
    # A model with one price period costs the same on both days.
    assert estimate_cost("gemini-3.5-flash-lite", usage, on=date(2026, 12, 31)) == estimate_cost(
        "gemini-3.5-flash-lite", usage, on=date(2027, 1, 1)
    )


def test_price_override_accepts_one_price_or_dated_periods(monkeypatch):
    from datetime import date

    from app.config import get_settings

    monkeypatch.setenv(
        "PRICING_JSON",
        '{"m-flat": {"input": 1, "output": 2}, "m-dated": [{"input": 1, "output": 1}, {"from": "2027-02-01", "input": 5, "output": 5}]}',
    )
    get_settings.cache_clear()
    try:
        million = Usage(input_tokens=1_000_000)
        assert estimate_cost("m-flat", million)[0] == pytest.approx(1.0)
        assert estimate_cost("m-dated", million, on=date(2027, 1, 31))[0] == pytest.approx(1.0)
        assert estimate_cost("m-dated", million, on=date(2027, 2, 1))[0] == pytest.approx(5.0)
    finally:
        monkeypatch.delenv("PRICING_JSON")
        get_settings.cache_clear()
