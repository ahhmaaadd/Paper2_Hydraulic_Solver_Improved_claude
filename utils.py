"""Language-model construction.

The gateway deployment is configuration, not a constant.  Hard-coding it in the
URL pinned the whole pipeline to one model, so a better deployment could not be
tried without editing code.  ``scripts/check_models.py`` discovers which
deployments this gateway actually serves.

The client is also built lazily: importing ``graph`` must not require an API
key, or the deterministic-only tests and ``run_design.py --deterministic``
cannot run offline.
"""
from __future__ import annotations

import os
from functools import lru_cache

from langchain_openai import ChatOpenAI

DEFAULT_DEPLOYMENT = "gpt-5.5-2026-04-24"

# Per-node overrides let a stronger deployment drive the design nodes while
# cheap extraction stays on the default.  Node names match graph.py.
_NODE_ENV = {
    "extractor": "HYDRAULIC_LLM_DEPLOYMENT_EXTRACTOR",
    "critic": "HYDRAULIC_LLM_DEPLOYMENT_CRITIC",
    "research": "HYDRAULIC_LLM_DEPLOYMENT_RESEARCH",
    "design_brief": "HYDRAULIC_LLM_DEPLOYMENT_BRIEF",
    "component_planner": "HYDRAULIC_LLM_DEPLOYMENT_PLANNER",
    "netlist_builder": "HYDRAULIC_LLM_DEPLOYMENT_BUILDER",
    "sizing_planner": "HYDRAULIC_LLM_DEPLOYMENT_SIZING",
    "simulation_framer": "HYDRAULIC_LLM_DEPLOYMENT_SIMULATION",
    "reviewer": "HYDRAULIC_LLM_DEPLOYMENT_REVIEWER",
    "assumptions": "HYDRAULIC_LLM_DEPLOYMENT_ASSUMPTIONS",
}


def deployment_for(node: str | None = None) -> str:
    if node and _NODE_ENV.get(node):
        specific = os.getenv(_NODE_ENV[node])
        if specific:
            return specific.strip()
    return (os.getenv("HYDRAULIC_LLM_DEPLOYMENT") or DEFAULT_DEPLOYMENT).strip()


@lru_cache(maxsize=None)
def make_llm(node: str | None = None, deployment: str | None = None) -> ChatOpenAI:
    """A chat model bound to one gateway deployment, cached per deployment."""
    from config import api_base, openai_api_key, http_client, responses_http_client

    name = (deployment or deployment_for(node)).strip()
    kwargs: dict = {}
    temperature = os.getenv("HYDRAULIC_LLM_TEMPERATURE")
    if temperature:
        try:
            kwargs["temperature"] = float(temperature)
        except ValueError:
            pass
    return ChatOpenAI(
        base_url=api_base,
        api_key=openai_api_key,
        default_headers={"Ocp-Apim-Subscription-Key": openai_api_key},
        http_client=responses_http_client,
        model=name,
        use_responses_api=True,
        **kwargs,
    )


class _LazyLLM:
    """Backwards-compatible ``utils.llm_4o``.

    Building the client at import time would make importing ``graph`` require a
    valid API key.  Attribute access forwards to the configured deployment.
    """

    def __getattr__(self, item: str):
        return getattr(make_llm(), item)

    def __call__(self, *args, **kwargs):
        return make_llm()(*args, **kwargs)

    def __repr__(self) -> str:
        return f"<lazy ChatOpenAI deployment={deployment_for()!r}>"


llm_4o = _LazyLLM()
