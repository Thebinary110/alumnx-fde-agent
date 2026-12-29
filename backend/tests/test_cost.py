import pytest

from app.ledger import Ledger, summarise
from app.llm.pricing import Usage, estimate_cost


def test_cost_counts_cached_input_at_the_cached_rate_and_thinking_as_output():
    usage = Usage(
        input_tokens=1_000_000, cached_tokens=400_000, output_tokens=100_000, thinking_tokens=100_000
    )
    cost, priced = estimate_cost("gemini-2.5-flash", usage)
    assert priced
    assert cost == pytest.approx(600_000 * 0.30 / 1e6 + 400_000 * 0.03 / 1e6 + 200_000 * 2.50 / 1e6)


def test_longest_model_prefix_wins():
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
    ledger.add_usage("agent:plan", "gemini-2.5-flash", Usage(input_tokens=100, output_tokens=10))
    ledger.add_usage("agent:answer", "gemini-2.5-flash", Usage(input_tokens=300, output_tokens=50))
    ledger.add_usage("agent:answer", "gemini-2.5-flash", Usage(input_tokens=100, output_tokens=10))
    summary = ledger.summary()
    stages = {s["stage"]: s for s in summary["by_stage"]}
    assert stages["agent:answer"]["calls"] == 2 and stages["agent:answer"]["input_tokens"] == 400
    assert summary["total"]["input_tokens"] == 500 and summary["total"]["calls"] == 3
    assert summarise([])["total"]["cost_usd"] == 0
