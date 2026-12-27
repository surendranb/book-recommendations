# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.2.1] - 2026-12-27

### Fixed
- Skills catalog: `skills/list` no longer blocks on one sequential GitHub fetch per skill. The catalog is fetched concurrently (bounded 8-worker pool) and cached for 5 minutes, so repeated `skills/list`, `skills/get`, and `skill_read` calls make no network requests; the bundled `skills/` directory remains the offline fallback when GitHub fails or is slow.
- Server instructions and the `skills_list` / `skill_read` descriptions now prefer the native Skills extension (`io.modelcontextprotocol/skills`: `skills/list` then `skill://<name>/SKILL.md`) when the client advertises it, and describe the legacy tools as the fallback.
- One canonical skill layout (`skills/<name>/SKILL.md`) and one loader (`skills_catalog.load_skill_markdown`) shared by the extension, the `skill://` resources and `skills_list` / `skill_read`; removed the duplicate flat copies and legacy `skills/setup.md` duplicate.

## [0.2.0] - 2026-12-25

### Added
- Skills over MCP extension (`io.modelcontextprotocol/skills`, SEP-2640, Final 2026-09-13): the server advertises the extension in its capabilities and serves `skills/list`, `skills/get`, `resources/directory/read`, and `skill://<name>/SKILL.md` resources. The `skills_list` / `skill_read` tools remain as the fallback for clients without the extension.
- Telemetry: `skills_ext_supported` boolean and a distinct `skills_ext_called` event for extension method calls.

### Changed
- Requires Python >= 3.11 and `mcp[skills]>=2.4.1,<3`.
