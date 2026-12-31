"""Things that only break on someone else's machine."""
import ast
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_every_file_read_and_write_names_utf8():
    """Windows defaults to cp1252, which can't read the Hindi and Marathi in data/."""
    bad = []
    for p in list((ROOT / "app").rglob("*.py")) + list((ROOT / "scripts").rglob("*.py")) + list((ROOT / "tests").rglob("*.py")):
        for n in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
            if not isinstance(n, ast.Call):
                continue
            f = n.func
            name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")
            if name not in ("read_text", "write_text", "open"):
                continue
            if name == "open":
                mode = n.args[1].value if len(n.args) > 1 and isinstance(n.args[1], ast.Constant) else "r"
                if "b" in str(mode) or isinstance(f, ast.Attribute):
                    continue
            if "encoding" not in {k.arg for k in n.keywords}:
                bad.append(f"{p.relative_to(ROOT)}:{n.lineno}")
    assert bad == []


def test_the_suite_never_uses_a_real_model_or_your_settings():
    assert os.environ["LLM_PROVIDER"] == "scripted"
    for name in ("GROQ_API_KEY", "GOOGLE_API_KEY", "LANGSMITH_API_KEY", "DATABASE_URL"):
        assert name not in os.environ, name


def test_a_model_that_gives_no_verdict_leaves_the_rules_in_charge():
    from app.agent import safety

    class Silent:
        def with_structured_output(self, schema):
            return type("R", (), {"invoke": lambda self, _: None})()
    assert safety.model_check(Silent(), "my tooth hurts") is None
    assert safety.check_message("my tooth hurts", use_model=True, llm=Silent()).level == "ok"
