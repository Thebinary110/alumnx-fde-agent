"""The model client's handling of the key's endpoint, its per-minute allowance and its budget.

Nothing here reaches a network: the provider's client is replaced by one that raises what the provider would.
"""

from __future__ import annotations

import pytest
from google.genai import errors

from app import progress
from app.config import Settings
from app.llm import BudgetExhausted, LLMError, Turn
from app.llm.gemini import GeminiLLM, classify, client_options
from app.llm.pacing import QUEUED_TEXT, Pacer, track_waits


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


async def test_pacer_lets_the_allowance_through_and_delays_the_next_request():
    clock = Clock()
    pacer = Pacer(3, clock=clock, sleep=clock.sleep)
    for _ in range(3):
        assert await pacer.wait() == 0.0
        clock.now += 1.0  # requests at 1000, 1001, 1002
    waited = await pacer.wait()  # at 1003 the window is full until the first request is 60 s old
    assert waited == pytest.approx(57.05)
    assert clock.now == pytest.approx(1060.05)
    assert await pacer.wait() == pytest.approx(0.95 + 0.05)  # the second request leaves the window at 1061


async def test_a_hold_keeps_everyone_back_until_it_ends():
    clock = Clock()
    pacer = Pacer(30, clock=clock, sleep=clock.sleep)
    pacer.hold(22.0)
    assert await pacer.wait() == pytest.approx(22.0)
    assert await pacer.wait() == 0.0


async def test_a_queued_request_is_counted_and_the_chat_is_told():
    clock = Clock()
    pacer = Pacer(1, clock=clock, sleep=clock.sleep)
    steps: list[tuple[str, str]] = []

    async def on_step(step: str, text: str) -> None:
        steps.append((step, text))

    progress.listen(on_step)
    waits = track_waits()
    try:
        assert await pacer.wait() == 0.0
        assert waits == [] and steps == []
        assert await pacer.wait() == pytest.approx(60.05)
        assert waits == [pytest.approx(60.05)] and steps == [("queue", QUEUED_TEXT)]
    finally:
        progress.listen(None)


async def test_pacer_switched_off_never_waits():
    clock = Clock()
    pacer = Pacer(0, clock=clock, sleep=clock.sleep)
    assert [await pacer.wait() for _ in range(100)] == [0.0] * 100
    assert clock.slept == []


def test_the_key_can_come_under_the_hunts_name_and_the_endpoint_is_passed_on(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("GEMINI_FDE_TALENT_HUNT_KEY", "not-a-real-key")
    monkeypatch.setenv("GEMINI_BASE_URL", "https://keys.example.org")
    settings = Settings(_env_file=None)
    assert settings.gemini_api_key.get_secret_value() == "not-a-real-key"
    options = client_options(settings)
    assert options.base_url == "https://keys.example.org"
    assert options.timeout == 60_000


def test_no_endpoint_set_means_the_providers_own():
    assert client_options(Settings(_env_file=None, gemini_base_url="")).base_url is None


def test_a_failed_request_is_sorted_into_stop_wait_or_fail():
    assert classify(429, "Monthly budget used up") == "budget"
    assert classify(429, "Rate limit: 30 requests per minute") == "retry"
    assert classify(502, "upstream did not reply") == "retry"
    assert classify(400, "Unknown model") == "fail"
    assert classify(401, "wrong key") == "fail"


def _failing_client(monkeypatch, llm: GeminiLLM, failures: list[errors.APIError]):
    """Make the provider raise each failure in turn, then answer."""
    calls = {"n": 0}

    async def generate_content(**_):
        calls["n"] += 1
        if failures:
            raise failures.pop(0)
        raise AssertionError("the test should not get as far as a real answer")

    monkeypatch.setattr(llm._client.aio.models, "generate_content", generate_content)
    return calls


def _error(code: int, message: str) -> errors.APIError:
    return errors.APIError(code, {"error": {"code": code, "message": message, "status": "X"}})


async def test_a_used_up_budget_is_not_asked_again(monkeypatch):
    clock = Clock()
    llm = GeminiLLM("not-a-real-key", sleep=clock.sleep)
    calls = _failing_client(monkeypatch, llm, [_error(429, "Monthly budget used up")])
    with pytest.raises(BudgetExhausted):
        await llm.generate(model="m", system="s", turns=[Turn("user", text="hello")])
    assert calls["n"] == 1
    assert clock.slept == []


async def test_a_per_minute_limit_is_waited_out_and_the_key_never_reaches_the_message(monkeypatch):
    clock = Clock()
    llm = GeminiLLM("not-a-real-key", sleep=clock.sleep)
    failures = [_error(429, "30 requests per minute for key not-a-real-key")] * 4
    calls = _failing_client(monkeypatch, llm, failures)
    with pytest.raises(LLMError) as raised:
        await llm.generate(model="m", system="s", turns=[Turn("user", text="hello")])
    assert not isinstance(raised.value, BudgetExhausted)
    assert calls["n"] == 4
    assert clock.slept == [8.0, 22.0, 32.0]
    assert "not-a-real-key" not in str(raised.value)
