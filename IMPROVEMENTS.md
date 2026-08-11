# Improvement Summary

This folder is an improved standalone copy of the supplied hydraulic-design system. It does not
write to or depend on the user's GitHub repository.

## Reliability and engineering correctness

- Added deterministic contracts between requirements, planning, topology, sizing, and simulation.
- A missing actuator, valve, function, connection, sizing case, phase, or held axis now blocks the
  pipeline instead of producing a false `ready` result.
- Component-builder output is reconciled with the approved component plan, preventing components
  from silently disappearing.
- Sizing uses one physical actuator stroke while supporting multiple motion segments and cases.
- Empty sizing can no longer return zero flow/zero power as a successful design.
- Simulation must cover the complete cycle, including return/reset motions, holds, concurrency,
  and required failure cases.
- Clamp retention is checked while another actuator moves, such as injection while the clamp holds.
- Capability, control, benchmark, safety, acceptance, and compliance failures are all release gates.

## Sizing and solver changes

- Added large, clearly marked `model_only` envelopes so high-force benchmark designs can be
  calculated without inventing a commercial part number.
- Extended port definitions for hydraulic and control connections.
- Load-holding hardware must be adjacent to the protected actuator rather than merely present
  somewhere in the circuit.
- Safety transients are scoped to the affected function.
- Acceptance metrics are scoped by function, phase, component, and verification stage.

## Standards and release evidence

- Added application-specific screening for injection-moulding machinery using ISO 20430.
- The result distinguishes executable-model readiness from engineering-release readiness.
- Manufacturer qualification, mandatory standard clauses, and functional-safety validation remain
  explicit release actions; the system never claims certification from simulation alone.

## Cost and latency

- Research queries are capped, deduplicated, and cached.
- Per-query LLM distillation is optional and disabled by default.
- Component planning is one structured call over a compact catalog envelope.
- Deterministic preflight failures skip expensive semantic reviewer calls.
- Retry budgets are bounded at every repair stage.

## Verification

- Python source compilation passes.
- 150 tests plus 173 subtests pass (`python -m pytest -q`).
- The TypeScript/Vite production frontend build passes.

## Newer work

This file describes the standalone copy as it stood at the end of that round.
`CHANGES_THIS_ROUND.md` covers the current round: the terminal runner and
per-agent tracing, the generated contract cards, the preflight/auto-repair
layer, the three missing safety analyses, and the catalog envelope extension.
`CHANGES_PREVIOUS_ROUND.md` holds the round before it.
