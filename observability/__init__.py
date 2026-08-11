"""Terminal tracing for the hydraulic design pipeline.

The pipeline is a chain of language-model agents wrapped in deterministic
gates.  When it fails, the useful question is almost never "what is the final
JSON" but "what was this agent asked, and what did it answer".  This package
prints exactly that, as the run happens, and tees a colour-free copy to a log
file so a run can be read afterwards.
"""
from .trace import Tracer, get_tracer, configure, VERBOSITY_QUIET, VERBOSITY_NORMAL, VERBOSITY_FULL
from .agent import TracedAgent, traced, call_context, transcript, reset_transcript
from .render import (
    render_requirements,
    render_component_plan,
    render_topology,
    render_sizing_plan,
    render_sizing,
    render_simulation_plan,
    render_simulation,
    render_acceptance,
    render_final,
    render_scoreboard,
)

__all__ = [
    "Tracer",
    "get_tracer",
    "configure",
    "VERBOSITY_QUIET",
    "VERBOSITY_NORMAL",
    "VERBOSITY_FULL",
    "TracedAgent",
    "traced",
    "call_context",
    "transcript",
    "reset_transcript",
    "render_requirements",
    "render_component_plan",
    "render_topology",
    "render_sizing_plan",
    "render_sizing",
    "render_simulation_plan",
    "render_simulation",
    "render_acceptance",
    "render_final",
    "render_scoreboard",
]
