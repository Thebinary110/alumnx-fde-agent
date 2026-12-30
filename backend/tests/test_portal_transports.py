"""The jobs portal over a real socket on this machine, on both HTTP transports an MCP link can speak.

The other tests reach the stand-in portal inside the process, which never exercises HTTP. The real portal is
reached by a link, and a link can be answered by streamable HTTP or by the older SSE transport.
"""

from __future__ import annotations

import asyncio
import contextlib
import socket

import pytest
import uvicorn

from app.jobs.portal import JobsPortal, PortalError
from tests.conftest import build_portal_server, posted


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@contextlib.asynccontextmanager
async def served(app, port: int):
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    task = asyncio.create_task(server.serve())
    try:
        for _ in range(250):
            if server.started:
                break
            await asyncio.sleep(0.02)
        assert server.started, "the stand-in portal did not start"
        yield
    finally:
        server.should_exit = True
        await task


@pytest.mark.parametrize(("transport", "path"), [("streamable-http", "/mcp"), ("sse", "/sse")])
async def test_the_portal_is_searched_over_http(transport: str, path: str):
    mcp = build_portal_server()
    app = mcp.streamable_http_app() if transport == "streamable-http" else mcp.sse_app()
    port = free_port()
    async with served(app, port):
        portal = JobsPortal(f"http://127.0.0.1:{port}{path}", timeout_s=5)
        results = await portal.search_many(
            [("search_jobs_by_keyword", "engineer"), ("search_jobs_by_resume", "Python, RAG and MCP")]
        )
    assert [error for *_, error in results] == [None, None]
    assert {j.title for j in results[0][2]} == {"AI Engineer", "Forward Deployed Engineer"}
    assert all(j.link.startswith("https://alumnx.com/jobs/") for _, _, jobs, _ in results for j in jobs)
    assert portal.transport == transport and "post_job" in portal.offered and posted == []


async def test_an_sse_portal_is_found_when_its_link_does_not_say_so():
    port = free_port()
    async with served(build_portal_server().sse_app(sse_path="/connect"), port):
        portal = JobsPortal(f"http://127.0.0.1:{port}/connect?token=abc", timeout_s=5)
        assert portal._transports() == ["streamable-http", "sse"]  # nothing in the link says SSE
        ((_, _, jobs, error),) = await portal.search_many([("search_jobs_by_keyword", "react")])
        assert error is None and [j.title for j in jobs] == ["React Developer"]
        assert portal.transport == "sse" and portal._transports() == ["sse"]  # remembered for the next search
        ((_, _, jobs, error),) = await portal.search_many([("search_jobs_by_keyword", "data")])
        assert error is None and [j.title for j in jobs] == ["Senior Data Scientist"]


async def test_a_portal_that_is_down_is_reported_without_its_link(caplog):
    link = f"http://127.0.0.1:{free_port()}/mcp?token=personal-secret"
    with pytest.raises(PortalError) as failure:
        await JobsPortal(link, timeout_s=2).search_many([("search_jobs_by_keyword", "engineer")])
    assert "personal-secret" not in str(failure.value) and "personal-secret" not in caplog.text
