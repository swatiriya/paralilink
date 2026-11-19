"""Keeps the README honest: every API route must be documented."""
import re
from pathlib import Path

README = (Path(__file__).resolve().parent.parent / "README.md").read_text(encoding="utf8")


def test_every_api_route_is_documented(A):
    missing = []
    for rule in A.app.url_map.iter_rules():
        if not rule.rule.startswith("/api/"):
            continue
        for method in rule.methods - {"HEAD", "OPTIONS"}:
            if f"`{method} {rule.rule}`" not in README:
                missing.append(f"{method} {rule.rule}")
    assert not missing, f"Undocumented routes: {missing}"


def test_documented_env_vars_exist_in_config():
    cfg = (Path(__file__).resolve().parent.parent / "config.py").read_text(encoding="utf8")
    section = README.split("## Configuration")[1].split("## Database")[0]
    for var in re.findall(r"`([A-Z][A-Z_]+)`", section):
        if var not in ("APP_ENV",) and var.isupper():
            assert var in cfg or var in ("MONGODB_URI", "DB_NAME"), var


def test_every_collection_is_documented(D):
    for name in D.SCHEMAS:
        assert f"**`{name}`**" in README, name
