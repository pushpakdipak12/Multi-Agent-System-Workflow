import os

from app import dotenv


def test_parse_skips_comments_and_bad_lines():
    text = ("# Phase 6\nPhase 6: evals and tracing\nLLM_PROVIDER=groq\nGROQ_MODEL=openai/gpt-oss-20b   # small one\n"
            "LANGSMITH_PROJECT=\"clinic-agent\"\nEMPTY=\nBAD NAME=x\nexport X_Y='a # b'\n")
    assert dotenv.parse(text) == {"LLM_PROVIDER": "groq", "GROQ_MODEL": "openai/gpt-oss-20b",
                                  "LANGSMITH_PROJECT": "clinic-agent", "EMPTY": "", "X_Y": "a # b"}


def test_load_keeps_terminal_values(tmp_path, monkeypatch):
    f = tmp_path / ".env"
    f.write_text("CLINIC_T_A=from_file\nCLINIC_T_B=from_file\n", encoding="utf-8")
    monkeypatch.delenv("CLINIC_NO_DOTENV", raising=False)
    monkeypatch.setenv("CLINIC_T_A", "from_terminal")
    monkeypatch.delenv("CLINIC_T_B", raising=False)
    assert dotenv.load(f) == ["CLINIC_T_B"]
    assert os.environ["CLINIC_T_A"] == "from_terminal" and os.environ["CLINIC_T_B"] == "from_file"
    monkeypatch.delenv("CLINIC_T_B")


def test_tests_never_read_dotenv(tmp_path):
    f = tmp_path / ".env"
    f.write_text("CLINIC_T_C=x\n", encoding="utf-8")
    assert dotenv.load(f) == []
