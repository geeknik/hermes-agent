"""Load named on-disk guidance in the delegated child's own profile."""

import json
import re
from typing import Any

from agent.skill_utils import parse_frontmatter
from tools.skill_linter import _BODY_SOFT_BUDGET_CHARS

MAX_TASK_SKILLS = 5
_SKILL_NAME = re.compile(r"[\w-][\w.-]{0,63}")


def _validate_names(names: object) -> list[str]:
    if not isinstance(names, list) or len(names) > MAX_TASK_SKILLS:
        raise ValueError(f"Expected a list of at most {MAX_TASK_SKILLS} skill names.")
    if any(not isinstance(name, str) or not _SKILL_NAME.fullmatch(name) for name in names):
        raise ValueError("Expected bare skill names, without paths or namespaces.")
    if len(set(names)) != len(names):
        raise ValueError("Duplicate skill names.")
    return names


def with_task_skills(child: Any, text: str, task_id: str) -> str:
    """Append only complete bodies after the shared brief. Never render shell directives or install deps."""
    from agent.skill_commands import _skills_off
    from tools.skill_usage import bump_use
    from tools.skills_tool import bind_skill_inspection, skill_view

    names = _validate_names(child._delegate_skills)
    if not names:
        return text
    if _skills_off() or "skill_view" not in (getattr(child, "valid_tool_names", None) or ()):
        raise ValueError("Skill loading is unavailable for this child.")
    blocks = []
    remaining = _BODY_SOFT_BUDGET_CHARS
    with bind_skill_inspection():
        for index, name in enumerate(names, 1):
            result = json.loads(skill_view(name, preprocess=False))
            if not result.get("success") or result.get("name") != name:
                raise ValueError(f"Requested skill {index} is unavailable in the child profile.")
            _, body = parse_frontmatter(result["content"])
            if not body.strip():
                raise ValueError(f"Requested skill {index} has no instructions.")
            remaining -= len(body)
            if remaining < 0:
                raise ValueError(f"Combined skill bodies exceed {_BODY_SOFT_BUDGET_CHARS} characters.")
            blocks.append(f"### {name}\n{body}")
    for name in names:
        bump_use(name, task_id=task_id, session_id=getattr(child, "session_id", None))
    return text + "\n\nDelegated skill guidance (no additional permissions):\n\n" + "\n\n".join(blocks)
