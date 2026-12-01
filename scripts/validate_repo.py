#!/usr/bin/env python3
"""Validate repository structure, configuration contracts, stage registry, and docs links."""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXPECTED_STAGE_COUNT = 19  # 18 baseline stages + optional ClinVar (P21)
MARKDOWN_LINK = re.compile(r"!?\[[^\]]+\]\(([^)]+)\)")


def fail(message: str) -> None:
    raise SystemExit(f"ERROR: {message}")


def require_paths() -> None:
    required = [
        ROOT / "README.md",
        ROOT / "docs/README.md",
        ROOT / "docs/architecture.md",
        ROOT / "docs/operations-runbook.md",
        ROOT / "docs/security-threat-model.md",
        ROOT / ".gitignore",
        ROOT / ".env.example",
        ROOT / "compose.yml",
        ROOT / "frontend/package.json",
        ROOT / "frontend/src/shared/api/client.ts",
        ROOT / "backend/pyproject.toml",
        ROOT / "backend/app/main.py",
        ROOT / "backend/app/worker.py",
        ROOT / "backend/app/manage.py",
        ROOT / "backend/alembic/versions/0001_initial.py",
        ROOT / ".github/workflows/ci.yml",
    ]
    for path in required:
        if not path.exists():
            fail(f"missing required path: {path.relative_to(ROOT)}")


def validate_ports_and_config() -> None:
    compose = (ROOT / "compose.yml").read_text(encoding="utf-8")
    if '"8742:8742"' not in compose or '"4742:4742"' not in compose:
        fail("compose.yml no longer exposes the declared 8742/4742 ports")
    if "4321" in compose or "8000" in compose:
        fail("obsolete scaffold ports found in compose.yml")

    env = (ROOT / ".env.example").read_text(encoding="utf-8")
    for required in (
        "PUBLIC_API_BASE_URL=http://localhost:8742/api/v1",
        "CORS_ORIGINS=http://localhost:4742",
    ):
        if required not in env:
            fail(f"missing declared environment value: {required}")


def validate_no_product_fixtures() -> None:
    forbidden = [ROOT / "frontend/public/mock", ROOT / "frontend/public/mock-artifacts"]
    for path in forbidden:
        if path.exists():
            fail(f"product fixture directory must be absent: {path.relative_to(ROOT)}")

    source_files = list((ROOT / "frontend/src").rglob("*"))
    source_text = "\n".join(
        path.read_text(encoding="utf-8")
        for path in source_files
        if path.is_file() and path.suffix in {".astro", ".js", ".jsx", ".ts", ".tsx"}
    )
    for marker in (
        "mockAnnotations",
        "MOCK_PROTEINS",
        "mock-artifacts",
        "protein-pipeline-demo-session",
    ):
        if marker in source_text:
            fail(f"product source still references removed fixture marker: {marker}")


def validate_registry() -> None:
    registry = (ROOT / "backend/app/features/stages/registry.py").read_text(encoding="utf-8")
    definitions = re.findall(r'StageDefinition\(\s*"([a-z0-9_]+)"', registry)
    if len(definitions) != EXPECTED_STAGE_COUNT:
        fail(f"expected {EXPECTED_STAGE_COUNT} stage definitions, found {len(definitions)}")
    if len(set(definitions)) != len(definitions):
        fail("stage registry contains duplicate IDs")


def validate_markdown_links() -> None:
    markdown_files = sorted(
        list(ROOT.glob("*.md")) + list((ROOT / "docs").rglob("*.md"))
    )
    broken: list[str] = []
    for md_file in markdown_files:
        text = md_file.read_text(encoding="utf-8")
        # Strip fenced code blocks so examples are not checked as live links.
        text_no_code = re.sub(r"```.*?```", "", text, flags=re.DOTALL)
        for match in MARKDOWN_LINK.finditer(text_no_code):
            raw_target = match.group(1).strip()
            if not raw_target or raw_target.startswith(
                ("http://", "https://", "#", "mailto:")
            ):
                continue
            target_path = raw_target.split("#", 1)[0]
            if not target_path:
                continue
            resolved = (md_file.parent / target_path).resolve()
            if not resolved.exists():
                broken.append(f"{md_file.relative_to(ROOT)} -> {raw_target}")
    if broken:
        fail("broken local markdown links:\n  - " + "\n  - ".join(broken))


def main() -> int:
    require_paths()
    validate_ports_and_config()
    validate_no_product_fixtures()
    validate_registry()
    validate_markdown_links()
    print("repo validation: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
