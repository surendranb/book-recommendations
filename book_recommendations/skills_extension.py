# SPDX-License-Identifier: MIT

"""Skills over MCP extension (`io.modelcontextprotocol/skills`, SEP-2640).

Advertises the extension through the MCP SDK's `Skills` provider, serving
`skills/list`, `skills/get`, `resources/directory/read`, and the
`skill://<skill-name>/SKILL.md` resources. Content comes from the single
GitHub-first skill loader in `skills_catalog` that `skills_list` / `skill_read`
and the `skill://<name>` resources also use, so skills stay updatable on
GitHub without a release; those tools and resources remain the fallback for
clients that do not implement the extension.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping

from mcp.extensions.skills.catalog import SkillCatalog
from mcp.extensions.skills.server import Skills

from .skills_catalog import (
    build_catalog,
    cached_catalog,
    conformant_skill_md,
    load_skill_markdown,
)

__all__ = [
    "build_catalog",
    "build_skills_extension",
    "cached_catalog",
    "conformant_skill_md",
]


def build_skills_extension(
    registry: Mapping[str, str],
    loader: Callable[[str], tuple[str | None, bool]] = load_skill_markdown,
) -> Skills:
    """The Skills extension provider, serving the TTL-cached catalog."""

    async def _get_catalog(_ctx) -> SkillCatalog:
        return await asyncio.to_thread(cached_catalog, registry, loader)

    return Skills(get_catalog=_get_catalog)
