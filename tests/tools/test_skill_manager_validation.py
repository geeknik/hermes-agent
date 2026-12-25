"""Validation contracts for managed skill names, metadata and paths."""

from tools.skill_manager_tool import _validate_category, _validate_file_path, _validate_frontmatter, _validate_name


class TestValidateName:
    def test_valid_names(self):
        assert _validate_name("my-skill") is None
        assert _validate_name("skill123") is None
        assert _validate_name("my_skill.v2") is None
        assert _validate_name("a") is None

    def test_special_chars_rejected(self):
        for bad in ("skill/name", "skill name", "skill@name"):
            assert _validate_name(bad) is not None


class TestValidateCategory:
    def test_path_traversal_rejected(self):
        assert _validate_category("../escape") is not None

    def test_absolute_path_rejected(self):
        assert _validate_category("/tmp/escape") is not None


# ---------------------------------------------------------------------------
# _validate_frontmatter
# ---------------------------------------------------------------------------


class TestValidateFrontmatter:
    def test_no_frontmatter(self):
        err = _validate_frontmatter("# Just a heading\nSome content.\n")
        assert err is not None

    def test_invalid_yaml(self):
        content = "---\n: invalid: yaml: {{{\n---\n\nBody.\n"
        assert _validate_frontmatter(content) is not None


# ---------------------------------------------------------------------------
# _validate_file_path — path traversal prevention
# ---------------------------------------------------------------------------


class TestValidateFilePath:
    def test_valid_paths(self):
        assert _validate_file_path("references/api.md") is None
        assert _validate_file_path("templates/config.yaml") is None
        assert _validate_file_path("scripts/train.py") is None
        assert _validate_file_path("assets/image.png") is None

    def test_path_traversal_blocked(self):
        assert _validate_file_path("references/../../../etc/passwd") is not None


    def test_skill_md_traversal_still_rejected(self):
        # The SKILL.md exception must not weaken the traversal guard.
        assert _validate_file_path("../SKILL.md") is not None

    def test_other_root_md_still_rejected(self):
        # Only SKILL.md gets the root-level exception, not arbitrary files.
        assert _validate_file_path("README.md") is not None
