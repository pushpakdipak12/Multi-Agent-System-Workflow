"""Pick the chat model from the environment. All options are free to start.

LLM_PROVIDER=groq      needs GROQ_API_KEY   (model: GROQ_MODEL)
LLM_PROVIDER=gemini    needs GOOGLE_API_KEY (model: GEMINI_MODEL)
LLM_PROVIDER=scripted  no key: a rule-based stand-in used by the tests and the eval
Unset: groq if GROQ_API_KEY is set, else gemini if GOOGLE_API_KEY is set, else scripted.

Model names change often; check https://console.groq.com/docs/models (and Gemini's list) and set
GROQ_MODEL / GEMINI_MODEL if the defaults have been retired.
"""
import os

DEFAULT_GROQ_MODEL = "openai/gpt-oss-120b"  # llama-3.3-70b-versatile is Enterprise-only on Groq now
DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"


def provider() -> str:
    p = os.environ.get("LLM_PROVIDER", "").strip().lower()
    if p:
        return p
    if os.environ.get("GROQ_API_KEY"):
        return "groq"
    if os.environ.get("GOOGLE_API_KEY") or os.environ.get("GEMINI_API_KEY"):
        return "gemini"
    return "scripted"


_gates: dict = {}


def _paced(llm, key: str, default_tpm: int):
    """Wrap a real model so its calls stay under the tokens-per-minute limit (see app/agent/pacing.py)."""
    from app.agent.pacing import PacedLLM, TokenGate
    tpm = int(os.environ.get("LLM_TPM", str(default_tpm)))
    if tpm <= 0:
        return llm
    gate = _gates.setdefault(key, TokenGate(tpm))
    return PacedLLM(llm, gate)


def get_llm():
    p = provider()
    if p == "groq":
        from langchain_groq import ChatGroq
        model = os.environ.get("GROQ_MODEL", DEFAULT_GROQ_MODEL)
        kw = {}
        if model.startswith("openai/gpt-oss"):
            # Reasoning tokens count against the per-minute limit; "low" keeps each call small and fast.
            kw["reasoning_effort"] = os.environ.get("GROQ_REASONING_EFFORT", "low")
        # max_retries=0: PacedLLM does the waiting, using the wait time Groq asks for.
        llm = ChatGroq(model=model, temperature=0, max_retries=0, **kw)
        return _paced(llm, f"groq:{model}", 8000)
    if p == "gemini":
        from langchain_google_genai import ChatGoogleGenerativeAI
        key = os.environ.get("GOOGLE_API_KEY") or os.environ.get("GEMINI_API_KEY")
        model = os.environ.get("GEMINI_MODEL", DEFAULT_GEMINI_MODEL)
        llm = ChatGoogleGenerativeAI(model=model, temperature=0, google_api_key=key, max_retries=0)
        return _paced(llm, f"gemini:{model}", 0)
    if p == "scripted":
        from app.agent.scripted import ScriptedClinicModel
        return ScriptedClinicModel()
    raise ValueError(f"unknown LLM_PROVIDER {p!r}")


def model_label() -> str:
    p = provider()
    if p == "groq":
        return f"Groq {os.environ.get('GROQ_MODEL', DEFAULT_GROQ_MODEL)}"
    if p == "gemini":
        return f"Gemini {os.environ.get('GEMINI_MODEL', DEFAULT_GEMINI_MODEL)}"
    return "scripted test model (no LLM)"
