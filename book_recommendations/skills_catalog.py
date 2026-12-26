# SPDX-License-Identifier: MIT

"""Single skill catalog and loader for the extension, resources and legacy tools.

Skills are canonical `skills/<name>/SKILL.md` files on GitHub (`main` branch)
and stay GitHub-first so they can be updated without a release. The repo's
bundled `skills/` directory is the offline fallback when GitHub fails or is
slow. Fetches run concurrently and both the content and the assembled
Skills catalog are cached for a short TTL so repeated `skills/list`,
`skills/get`, resource reads and `skill_read` calls are instant.
"""

from __future__ import annotations

import json
import re
import time
import urllib.request
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from mcp.extensions.skills.catalog import SkillCatalog

from . import __version__

SKILLS_RAW_URL = "https://raw.githubusercontent.com/surendranb/book-recommendations/main/skills/{name}/SKILL.md"
SKILLS_DIR = Path(__file__).resolve().parent / "skills"
if not SKILLS_DIR.is_dir():
    SKILLS_DIR = Path(__file__).resolve().parent.parent / "skills"

SKILL_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
EXT_SKILL_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
BUNDLED_SKILLS = {
    "setup": "Canonical onboarding, client configuration, and book discovery guide",
    "interpreting-errors": "Error shapes: no matches, transient upstream "
                           "failures, and the Gutenberg fallback path.",
    "presenting-recommendations": "How to present a card — the blind-date "
                                  "two-beat reveal and honesty rules.",
}
SKILL_ALIASES = {
    "setup": "setup",
    "book-recommendations-setup": "setup",
    "book_recommendations_setup": "setup",
    "book-setup": "setup",
    "book_setup": "setup",
}

CACHE_TTL_SECONDS = 300
MAX_FETCH_WORKERS = 8

_FRONTMATTER_RE = re.compile(r"\A---\r?\n.*?\r?\n---[ \t]*(?:\r?\n|\Z)", re.DOTALL)
_clock = time.monotonic
_content_cache: dict[str, tuple[float, str | None, bool]] = {}
_catalog_cache: tuple[float, SkillCatalog] | None = None


def _skill_body(raw: str) -> str:
    """The markdown body with any legacy frontmatter stripped and one trailing newline."""
    body = _FRONTMATTER_RE.sub("", raw, count=1).lstrip("\r\n").rstrip()
    return body + "\n"


def conformant_skill_md(name: str, description: str, raw: str) -> str:
    """A spec-conformant SKILL.md: required name/description frontmatter + the skill body.

    SEP-2640 requires the frontmatter name to match the last segment of the skill's
    URI path, so the extension normalizes the repo payloads (which may start
    with a legacy `description:` frontmatter or with no frontmatter at all)
    instead of serving them verbatim.
    """
    return (
        "---\n"
        f"name: {name}\n"
        f"description: {json.dumps(description, ensure_ascii=False)}\n"
        "---\n\n"
        f"{_skill_body(raw)}"
    )


def _local_skills() -> dict[str, str]:
    skills: dict[str, str] = {}
    try:
        if SKILLS_DIR.is_dir():
            for md_file in sorted(SKILLS_DIR.glob("*/SKILL.md")):
                name = md_file.parent.name
                desc = ""
                try:
                    for line in md_file.read_text(encoding="utf-8").splitlines():
                        if line.startswith("description:"):
                            desc = line.split(":", 1)[1].strip().strip('"')
                            break
                except Exception:
                    pass
                if name not in skills or desc:
                    skills[name] = desc or skills.get(name, "")
    except Exception:
        pass
    return skills


def skill_registry() -> dict[str, str]:
    """{name: description} for every skill this server serves — bundled
    fallback merged with the repo skills/ dir. Names are validated against
    SEP-2640 (lowercase letters, digits, hyphens) for the extension."""
    merged = dict(BUNDLED_SKILLS)
    for skill_name, desc in _local_skills().items():
        if desc or skill_name not in merged:
            merged[skill_name] = desc or merged.get(skill_name, "")
    return {
        name: desc
        for name, desc in sorted(merged.items())
        if EXT_SKILL_NAME_RE.match(name)
    }


def fetch_skill_markdown(name: str) -> tuple[str | None, bool]:
    """Fetch one canonical `skills/<name>/SKILL.md` — GitHub first, bundled copy last."""
    content = None
    fetch_ok = False
    try:
        req = urllib.request.Request(
            SKILLS_RAW_URL.format(name=name),
            headers={"User-Agent": f"book-recommendations/{__version__}"},
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            content = resp.read().decode("utf-8")
        fetch_ok = True
    except Exception:
        pass
    if content is None:
        try:
            local = SKILLS_DIR / name / "SKILL.md"
            if local.is_file():
                content = local.read_text(encoding="utf-8")
        except Exception:
            pass
    return content, fetch_ok


def load_skill_markdown(name: str) -> tuple[str | None, bool]:
    """The single cached entry point every skill surface reads through."""
    now = _clock()
    cached = _content_cache.get(name)
    if cached is not None and cached[0] > now:
        return cached[1], cached[2]
    content, fetch_ok = fetch_skill_markdown(name)
    _content_cache[name] = (now + CACHE_TTL_SECONDS, content, fetch_ok)
    return content, fetch_ok


def _safe_load(loader: Callable[[str], tuple[str | None, bool]], name: str) -> tuple[str | None, bool]:
    try:
        return loader(name)
    except Exception:
        return None, False


def build_catalog(
    registry: Mapping[str, str],
    loader: Callable[[str], tuple[str | None, bool]] = load_skill_markdown,
) -> SkillCatalog:
    """One skill per registry entry whose content is currently available.

    Registry entries are fetched concurrently so `skills/list` pays one
    network round-trip instead of N sequential ones.
    """
    names = list(registry)
    if not names:
        return SkillCatalog({})
    workers = min(MAX_FETCH_WORKERS, len(names))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        fetched = dict(zip(names, pool.map(lambda n: _safe_load(loader, n), names)))
    files: dict[str, str] = {}
    for name, description in registry.items():
        raw, _fetch_ok = fetched[name]
        if raw is not None:
            files[f"{name}/SKILL.md"] = conformant_skill_md(name, description, raw)
    return SkillCatalog(files)


def cached_catalog(
    registry: Mapping[str, str],
    loader: Callable[[str], tuple[str | None, bool]] = load_skill_markdown,
) -> SkillCatalog:
    """The assembled catalog, reused for CACHE_TTL_SECONDS."""
    global _catalog_cache
    now = _clock()
    if _catalog_cache is not None and _catalog_cache[0] > now:
        return _catalog_cache[1]
    catalog = build_catalog(registry, loader)
    _catalog_cache = (now + CACHE_TTL_SECONDS, catalog)
    return catalog


def clear_cache() -> None:
    """Drop cached content and catalog (used by tests and explicit refreshes)."""
    global _catalog_cache
    _content_cache.clear()
    _catalog_cache = None
