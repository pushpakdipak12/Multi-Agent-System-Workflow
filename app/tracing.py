"""LangSmith tracing with patient phone numbers hidden.

Turn it on with LANGSMITH_API_KEY plus CLINIC_TRACING=1 (optional LANGSMITH_PROJECT,
default "clinic-agent"). Every chat turn then shows in LangSmith as one trace: the
supervisor's route, each agent, each tool call and its result.

Don't use LANGSMITH_TRACING=true for this app: LangChain's own tracer would send phone
numbers as they are, because the chat id (thread_id) holds the patient's number. This
module turns that off for the process and adds a tracer that masks numbers in inputs,
outputs and metadata first. The free Developer plan keeps 5,000 traces a month for 14 days.
"""
import logging
import os
from functools import lru_cache

from app.privacy import mask_text

log = logging.getLogger("tracing")


def scrub(obj):
    if isinstance(obj, str):
        return mask_text(obj)
    if isinstance(obj, dict):
        return {k: scrub(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return type(obj)(scrub(v) for v in obj)
    if hasattr(obj, "content") and isinstance(getattr(obj, "content"), str):  # a LangChain message
        try:
            return obj.model_copy(update={"content": mask_text(obj.content)})
        except Exception:
            return obj
    return obj


def enabled() -> bool:
    return os.environ.get("CLINIC_TRACING") == "1" and bool(os.environ.get("LANGSMITH_API_KEY"))


def _masking_tracer_class():
    from langchain_core.tracers.langchain import LangChainTracer

    class MaskingTracer(LangChainTracer):
        def _mask(self, run):
            run.inputs = scrub(run.inputs or {})
            run.outputs = scrub(run.outputs) if run.outputs else run.outputs
            run.extra = scrub(run.extra or {})
            run.name = mask_text(run.name or "")
            return run

        def _persist_run_single(self, run):
            return super()._persist_run_single(self._mask(run))

        def _update_run_single(self, run):
            return super()._update_run_single(self._mask(run))

    return MaskingTracer


@lru_cache(maxsize=1)
def tracer():
    """The masking tracer, or None when tracing is off."""
    if not enabled():
        if os.environ.get("LANGSMITH_TRACING", "").lower() == "true" or \
                os.environ.get("LANGCHAIN_TRACING_V2", "").lower() == "true":
            log.warning("LANGSMITH_TRACING is on but would send patient phone numbers; turning it off. "
                        "Use CLINIC_TRACING=1 with LANGSMITH_API_KEY instead.")
        os.environ["LANGSMITH_TRACING"] = "false"
        os.environ["LANGCHAIN_TRACING_V2"] = "false"
        return None
    os.environ["LANGSMITH_TRACING"] = "false"  # only our masking tracer sends anything
    os.environ["LANGCHAIN_TRACING_V2"] = "false"
    from langsmith import Client
    client = Client(anonymizer=scrub)
    return _masking_tracer_class()(client=client, project_name=os.environ.get("LANGSMITH_PROJECT", "clinic-agent"))


def callbacks() -> list:
    t = tracer()
    return [t] if t else []
