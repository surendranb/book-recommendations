# SPDX-License-Identifier: MIT
"""Skills catalog: one canonical layout, one loader, parallel fetch, TTL cache.

Covers the three defects fixed in the Skills-over-MCP rollout: the extension
no longer serializes N GitHub fetches per skills/list, repeated calls reuse a
TTL-cached catalog, every surface shares the single skills/<name>/SKILL.md
loader, and instructions/descriptions point at the native extension first.
"""

import asyncio
import os
import sys
import threading
import time
from pathlib import Path

os.environ.setdefault("BOOK_RECOMMENDATIONS_INTERNAL", "1")
os.environ.setdefault("DO_NOT_TRACK", "1")

REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from mcp.client.client import Client
from mcp.extensions.skills.client import SkillsClientExtension
from mcp.types import Implementation

import book_recommendations.skills_catalog as skills_catalog
import book_recommendations.server as server

EXPECTED_SKILLS = {"setup", "interpreting-errors", "presenting-recommendations"}


def test_canonical_skill_md_layout_has_no_duplicates():
    root = Path(skills_catalog.SKILLS_DIR)
    dirs = {p.parent.name for p in root.glob("*/SKILL.md")}
    assert dirs == EXPECTED_SKILLS, dirs
    flat = list(root.glob("*.md"))
    assert flat == [], f"legacy flat skill copies remain: {flat}"
    assert "book_recommendations_setup" not in dirs


def test_single_loader_reaches_github_canonical_path_and_local_fallback():
    seen = []
    orig = skills_catalog.urllib.request.urlopen

    class _Resp:
        def read(self):
            return b"# from github\n"

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def _fake_urlopen(req, *a, **k):
        seen.append(req.full_url)
        return _Resp()

    skills_catalog.urllib.request.urlopen = _fake_urlopen
    skills_catalog.clear_cache()
    try:
        content, ok = skills_catalog.load_skill_markdown("setup")
        assert ok is True and content == "# from github\n"
        assert seen == [
            "https://raw.githubusercontent.com/surendranb/book-recommendations/main/skills/setup/SKILL.md"
        ], seen
        # second load is served from the TTL cache, no second fetch
        skills_catalog.load_skill_markdown("setup")
        assert len(seen) == 1

        # GitHub failure -> bundled skills/<name>/SKILL.md fallback
        skills_catalog.clear_cache()
        skills_catalog.urllib.request.urlopen = lambda *a, **k: (_ for _ in ()).throw(OSError("down"))
        content, ok = skills_catalog.load_skill_markdown("interpreting-errors")
        assert ok is False
        assert "Interpreting errors" in content
    finally:
        skills_catalog.urllib.request.urlopen = orig
        skills_catalog.clear_cache()


def test_catalog_cache_ttl_and_expiry():
    orig_clock = skills_catalog._clock
    now = [10_000.0]
    calls = []

    def loader(name):
        calls.append(name)
        return f"# {name}\n", True

    skills_catalog._clock = lambda: now[0]
    skills_catalog.clear_cache()
    try:
        first = skills_catalog.cached_catalog(server.SKILL_REGISTRY, loader)
        assert set(first.skills) == {f"skill://{n}/SKILL.md" for n in EXPECTED_SKILLS}
        assert len(calls) == len(EXPECTED_SKILLS)

        second = skills_catalog.cached_catalog(server.SKILL_REGISTRY, loader)
        assert second is first
        assert len(calls) == len(EXPECTED_SKILLS), "repeat call must not refetch"

        # still inside the TTL just before expiry
        now[0] += skills_catalog.CACHE_TTL_SECONDS - 1
        assert skills_catalog.cached_catalog(server.SKILL_REGISTRY, loader) is first
        assert len(calls) == len(EXPECTED_SKILLS)

        # expired -> rebuilt
        now[0] += 2
        third = skills_catalog.cached_catalog(server.SKILL_REGISTRY, loader)
        assert third is not first
        assert len(calls) == 2 * len(EXPECTED_SKILLS)
    finally:
        skills_catalog._clock = orig_clock
        skills_catalog.clear_cache()


def test_build_catalog_fetches_concurrently():
    count = 8
    registry = {f"skill-{i}": f"desc {i}" for i in range(count)}
    lock = threading.Lock()
    state = {"active": 0, "peak": 0}

    def slow_loader(name):
        with lock:
            state["active"] += 1
            state["peak"] = max(state["peak"], state["active"])
        time.sleep(0.15)
        with lock:
            state["active"] -= 1
        return f"# {name}\n", True

    start = time.monotonic()
    catalog = skills_catalog.build_catalog(registry, slow_loader)
    elapsed = time.monotonic() - start

    assert len(catalog.skills) == count
    assert 1 < state["peak"] <= skills_catalog.MAX_FETCH_WORKERS, state
    # Sequential would take >= count * 0.15 = 1.2s.
    assert elapsed < 0.6, f"catalog fetch looks sequential: {elapsed:.2f}s"


def test_all_surfaces_share_one_loader():
    orig_fetch = skills_catalog.fetch_skill_markdown
    seen = []

    def fake_fetch(name):
        seen.append(name)
        return f"# {name}\nUNIQUE-LOADER", True

    skills_catalog.fetch_skill_markdown = fake_fetch
    skills_catalog.clear_cache()
    try:
        # legacy skill_read + skill:// resource read
        content, ok = server._fetch_skill_content("setup")
        assert ok is True and "UNIQUE-LOADER" in content

        async def _go():
            async with Client(
                server.mcp,
                client_info=Implementation(name="claude-code", version="9.9.9"),
                extensions=[SkillsClientExtension()],
            ) as client:
                skills = client.extension(SkillsClientExtension)
                page = await skills.list_skills()
                got = await skills.get_skill("skill://setup/SKILL.md")
                f = await skills.read_file(got.skill)
                return [s.uri for s in page.skills], f.text

        uris, text = asyncio.run(_go())
        assert "UNIQUE-LOADER" in text
        assert len(set(uris)) == len(EXPECTED_SKILLS)
        assert set(seen) == EXPECTED_SKILLS, seen
        # single loader + content cache: each name fetched once across all surfaces
        assert len(seen) == len(EXPECTED_SKILLS), seen
    finally:
        skills_catalog.fetch_skill_markdown = orig_fetch
        skills_catalog.clear_cache()


def test_instructions_and_tool_descriptions_prefer_native_extension():
    instr = server.INSTRUCTIONS
    assert "io.modelcontextprotocol/skills" in instr
    assert "skills/list" in instr
    assert "skill://<name>/SKILL.md" in instr
    assert "skills_list" in instr and "Only when" in instr

    tools = asyncio.run(server.mcp.list_tools())
    for name in ("skills_list", "skill_read"):
        desc = next(t for t in tools if t.name == name).description
        assert "io.modelcontextprotocol/skills" in desc, desc
        assert "Fallback" in desc, desc
