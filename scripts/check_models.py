"""Probe the gateway for usable deployments.

The pipeline needs two things from a deployment: it must answer at all, and it
must support ``method="json_schema"`` structured output -- every design node
parses a strict pydantic schema, so a deployment without strict mode is useless
here even if it chats fine.

    python scripts/check_models.py
    python scripts/check_models.py --add my-deployment-name
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pydantic import BaseModel, Field  # noqa: E402

from utils import DEFAULT_DEPLOYMENT, deployment_for, make_llm  # noqa: E402

# Deployment names commonly exposed by Azure OpenAI gateways.  Probing is cheap
# and a 404 is harmless, so casting a wide net costs little.
CANDIDATES = [
    DEFAULT_DEPLOYMENT,
    "gpt-4o",
    "gpt-4o-mini",
    "gpt-4o-2024-08-06",
    "gpt-4.1",
    "gpt-4.1-2025-04-14",
    "gpt-4.1-mini",
    "gpt-5",
    "gpt-5-mini",
    "gpt-5-chat",
    "o3",
    "o3-mini",
    "o4-mini",
]


class _Probe(BaseModel):
    """Tiny strict-mode schema; if this parses, the design nodes will work."""

    answer: str = Field(description="the single word OK")
    confidence: int = Field(description="an integer from 1 to 10")


def probe(name: str, timeout: float) -> tuple[str, str]:
    """Return (status, detail) for one deployment name."""
    try:
        llm = make_llm(deployment=name).bind(timeout=timeout)
    except Exception as exc:
        return "config-error", f"{type(exc).__name__}: {exc}"
    try:
        llm.invoke("Reply with the single word OK.")
    except Exception as exc:
        detail = str(exc).splitlines()[0][:120]
        return "unreachable", detail
    try:
        structured = make_llm(deployment=name).with_structured_output(_Probe, method="json_schema")
        result = structured.invoke("Answer OK with confidence 10.")
        return "ok", f"strict structured output works (answer={result.answer!r})"
    except Exception as exc:
        detail = str(exc).splitlines()[0][:120]
        return "no-strict-mode", detail


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--add", action="append", default=[], metavar="NAME",
                        help="extra deployment name to probe (repeatable)")
    parser.add_argument("--only", action="append", default=[], metavar="NAME",
                        help="probe only these names")
    parser.add_argument("--timeout", type=float, default=30.0)
    args = parser.parse_args()

    names = args.only or list(dict.fromkeys(CANDIDATES + args.add))
    print(f"gateway deployment currently configured: {deployment_for()!r}")
    print(f"probing {len(names)} deployment name(s); this makes two small calls each\n")
    print(f"{'deployment':<28} {'status':<16} detail")
    print("-" * 100)

    usable: list[str] = []
    for name in names:
        status, detail = probe(name, args.timeout)
        if status == "ok":
            usable.append(name)
        print(f"{name:<28} {status:<16} {detail}")

    print()
    if usable:
        print("Usable deployments (answer AND support strict structured output):")
        for name in usable:
            print(f"  - {name}")
        print("\nSet the one you want in .env, for example:")
        print(f"  HYDRAULIC_LLM_DEPLOYMENT={usable[0]}")
        print("Per-node overrides are also available, e.g.")
        print(f"  HYDRAULIC_LLM_DEPLOYMENT_PLANNER={usable[0]}")
    else:
        print("No probed deployment worked. Check OPENAI_API_KEY and the gateway base URL in config.py,")
        print("then re-run with --only <name> once you know a valid deployment name.")
    return 0 if usable else 1


if __name__ == "__main__":
    raise SystemExit(main())
