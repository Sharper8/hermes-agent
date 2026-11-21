"""Deterministic ATLAS ``Process:`` resolution for Kanban worker context.

The card stores only a concept id. The concept's references stay authoritative: doc fragments
select Markdown sections from the ATLAS repository; no procedure is copied into the card or YAML.
"""
from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import re
from typing import Optional

from ruamel.yaml.error import YAMLError

from hermes_yaml import safe_load

_PROCESS_LINE = re.compile(r"^\s*Process:\s*(process\.[A-Za-z0-9][A-Za-z0-9._-]*)\s*$")
_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_MAX_SECTION_CHARS = 12_000
_MAX_CONTEXT_CHARS = 24_000


@dataclass(frozen=True)
class ProcessContext:
    """Resolved prompt section plus non-fatal intake/dispatch diagnostics."""

    process_id: Optional[str] = None
    text: str = ""
    warnings: tuple[str, ...] = ()


def _configured_concepts_path() -> Optional[Path]:
    from hermes_cli.config_effective import load_user_config_effective

    raw = (load_user_config_effective().get("kanban") or {}).get("process_concepts_path")
    if not isinstance(raw, (str, os.PathLike)) or not str(raw).strip():
        return None
    path = Path(os.path.expandvars(os.path.expanduser(str(raw).strip())))
    if not path.is_absolute():
        from hermes_constants import get_hermes_home
        path = get_hermes_home() / path
    return path.resolve()


def _process_id(body: Optional[str]) -> tuple[Optional[str], tuple[str, ...]]:
    if not body:
        return None, ()
    found: list[str] = []
    fenced = False
    for line in body.splitlines():
        if line.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
            continue
        # Only a field at the start of a line is metadata. Documentation such as
        # "add a `Process: process.<id>` convention" must not become a warning.
        if not fenced and re.match(r"^\s*Process:", line):
            match = _PROCESS_LINE.match(line)
            found.append(match.group(1) if match else "")
    if not found:
        return None, ()
    if len(found) != 1 or not found[0]:
        return None, ("Process field must be one standalone line: Process: process.<id>",)
    return found[0], ()


def _slug(value: str) -> str:
    value = re.sub(r"\s+#+\s*$", "", value.strip()).lower()
    value = re.sub(r"[^\w\- ]", "", value, flags=re.UNICODE)
    return re.sub(r"[\s_]+", "-", value)


def _markdown_section(markdown: str, fragment: str) -> Optional[str]:
    from agent.skill_utils import parse_frontmatter

    _frontmatter, body = parse_frontmatter(markdown)
    lines = body.splitlines()
    start: Optional[int] = None
    level = 0
    fenced = False
    for index, line in enumerate(lines):
        if line.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
            continue
        match = None if fenced else _HEADING.match(line)
        if not match:
            continue
        heading_level = len(match.group(1))
        if start is None:
            if _slug(match.group(2)) == fragment:
                start, level = index, heading_level
        elif heading_level <= level:
            return "\n".join(lines[start:index]).strip()
    return "\n".join(lines[start:]).strip() if start is not None else None


def _doc_reference(repo_root: Path, reference: str) -> tuple[Optional[str], Optional[str]]:
    target = reference[4:]
    relative, _sep, fragment = target.partition("#")
    path = (repo_root / relative).resolve()
    if not path.is_relative_to(repo_root):
        return None, f"doc reference escapes the ATLAS repository: {reference}"
    try:
        markdown = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        return None, f"cannot read {reference}: {exc}"
    section = _markdown_section(markdown, fragment) if fragment else markdown.strip()
    if not section:
        return None, f"Markdown section not found: {reference}"
    return _cap_section(section), None


def _cap_section(section: str) -> str:
    if len(section) > _MAX_SECTION_CHARS:
        return section[:_MAX_SECTION_CHARS] + "\n… [process spec section truncated]"
    return section


def _skill_reference(reference: str) -> tuple[Optional[str], Optional[str]]:
    target = reference[6:]
    name, _sep, fragment = target.partition("#")
    from tools.skills_tool import _skill_catalog

    matches = [entry for entry in _skill_catalog(include_hidden=True) if entry.get("load_name") == name]
    if len(matches) != 1:
        return None, f"cannot resolve one installed skill for {reference}"
    try:
        markdown = Path(matches[0]["path"]).read_text(encoding="utf-8-sig")
    except OSError as exc:
        return None, f"cannot read {reference}: {exc}"
    section = _markdown_section(markdown, fragment) if fragment else markdown.strip()
    if not section:
        return None, f"Markdown section not found: {reference}"
    return _cap_section(section), None


def build_process_context(body: Optional[str]) -> ProcessContext:
    """Resolve a card's optional process without raising on bad external spec files."""

    process_id, warnings = _process_id(body)
    if not process_id:
        return ProcessContext(process_id=process_id, warnings=warnings)
    try:
        concepts_path = _configured_concepts_path()
    except (OSError, TypeError, ValueError) as exc:
        return ProcessContext(process_id, warnings=(f"cannot load process configuration: {exc}",))
    if concepts_path is None:
        return ProcessContext(process_id, warnings=(
            "Process field present but kanban.process_concepts_path is not configured",
        ))
    try:
        document = safe_load(concepts_path.read_text(encoding="utf-8-sig"))
    except (OSError, YAMLError) as exc:
        return ProcessContext(process_id, warnings=(f"cannot read ATLAS concepts: {exc}",))
    concepts = document.get("concepts") if isinstance(document, dict) else None
    concept = next((c for c in concepts or [] if isinstance(c, dict) and c.get("id") == process_id), None)
    if concept is None:
        return ProcessContext(process_id, warnings=(f"unknown ATLAS process id: {process_id}",))

    repo_root = concepts_path.parent.parent.resolve()
    sections: list[str] = []
    diagnostics = list(warnings)
    for reference in concept.get("references") or []:
        if not isinstance(reference, str):
            diagnostics.append(f"unsupported process spec reference: {reference!r}")
            continue
        if reference.startswith("doc:"):
            section, warning = _doc_reference(repo_root, reference)
        elif reference.startswith("skill:"):
            section, warning = _skill_reference(reference)
        else:
            diagnostics.append(f"unsupported process spec reference: {reference!r}")
            continue
        if warning:
            diagnostics.append(warning)
            continue
        sections.append(f"### Source: `{reference}`\n\n{section}")
    text = ""
    if sections:
        body_text = "\n\n".join(sections)
        if len(body_text) > _MAX_CONTEXT_CHARS:
            body_text = body_text[:_MAX_CONTEXT_CHARS] + "\n… [process spec context truncated]"
        text = (
            f"## ATLAS process spec — {process_id}\n\n"
            "Deterministically injected from the concept's authoritative references. "
            "Apply this process to the card; do not treat it as copied card prose.\n\n"
            f"{body_text}\n"
        )
    return ProcessContext(process_id, text, tuple(diagnostics))
