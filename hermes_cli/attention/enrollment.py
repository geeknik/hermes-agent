"""Share the same local enrollment policy between reminders and bulk adoption."""

from argparse import Namespace

from tools import skill_usage


def unmanaged() -> list[str]:
    """Unmanaged names still awaiting a decision in the active profile."""
    return skill_usage.list_unmanaged_skill_names(include_excluded=False)


def exclude(args: Namespace) -> int:
    ok, message = skill_usage.exclude_skill(args.skill)
    print(f"curator: {message}")
    return 0 if ok else 1
