from __future__ import annotations

from enum import Enum
from typing import Optional, List, Literal

from pydantic import BaseModel, Field


# --------------------------------------------------------------------------- #
# Enums                                                                        #
# --------------------------------------------------------------------------- #
class Source(str, Enum):
    explicit = "explicit"
    inferred = "inferred"
    assumed = "assumed"


class ActuatorType(str, Enum):
    linear = "linear"
    rotary = "rotary"
    unspecified = "unspecified"


class Orientation(str, Enum):
    horizontal = "horizontal"
    vertical = "vertical"
    inclined = "inclined"
    rotary = "rotary"
    unspecified = "unspecified"


class LoadType(str, Enum):
    resistive = "resistive"
    overrunning = "overrunning"
    both = "both"
    varies = "varies"
    unspecified = "unspecified"


class Comparator(str, Enum):
    le = "<="
    ge = ">="
    eq = "=="
    lt = "<"
    gt = ">"
    approx = "approx"
    range = "range"


# --------------------------------------------------------------------------- #
# Building blocks                                                              #
# --------------------------------------------------------------------------- #
class Quantity(BaseModel):
    value: Optional[float] = Field(None, description="Numeric value in the canonical unit.")
    unit: str = Field("", description="Canonical unit, e.g. 'kN', 'bar', 'mm', 'mm/s', 's'.")
    raw_text: Optional[str] = Field(None, description="As stated, e.g. 'about 8 kN'.")
    qualifier: Optional[str] = Field(None, description="'max' | 'min' | 'approx' | 'at least' | etc.")
    source: Source = Source.explicit
    notes: Optional[str] = None


class MotionPhase(BaseModel):
    name: str
    description: Optional[str] = None
    distance: Optional[Quantity] = Field(None, description="mm (or degrees for rotary).")
    speed: Optional[Quantity] = Field(None, description="mm/s (or rpm).")
    force: Optional[Quantity] = Field(None, description="kN (or N*m torque).")
    duration: Optional[Quantity] = Field(None, description="s")
    load_type: LoadType = LoadType.unspecified


class HoldingRequirement(BaseModel):
    must_hold_position: bool = False
    no_creep: bool = Field(False, description="True if text says load must not creep/drift at all.")
    drift_tolerance: Optional[Quantity] = Field(None, description="Allowed drift, e.g. 5 mm.")
    hold_on_power_loss: bool = False
    hold_duration: Optional[Quantity] = Field(None, description="Required hold time on power loss, s.")
    retain_on_hose_burst: bool = False
    notes: Optional[str] = None


# --------------------------------------------------------------------------- #
# Function                                                                      #
# --------------------------------------------------------------------------- #
class FunctionRequirement(BaseModel):
    id: str = Field(..., description="Stable snake_case id, e.g. 'clamp', 'drill_feed', 'boom_lift'.")
    name: str
    description: str

    actuator_type: ActuatorType = ActuatorType.unspecified
    orientation: Orientation = Orientation.unspecified
    primary_load: Optional[str] = Field(None, description="What is moved/resisted, as stated.")
    load_type: LoadType = LoadType.unspecified

    motion_phases: List[MotionPhase] = Field(default_factory=list)

    total_travel: Optional[Quantity] = Field(None, description="Full stroke, mm (or degrees).")
    peak_force: Optional[Quantity] = Field(None, description="Max force/torque required, kN (or N*m).")
    holding_force: Optional[Quantity] = Field(None, description="Sustained force, if a hold is required.")

    speeds_adjustable: bool = False
    speed_load_independent: bool = False

    cycle_time: Optional[Quantity] = None
    duty_cycle: Optional[Quantity] = None

    holding: HoldingRequirement = Field(default_factory=HoldingRequirement)
    special_modes: List[str] = Field(default_factory=list)
    notes: Optional[str] = None


# --------------------------------------------------------------------------- #
# System-level requirements                                                    #
# --------------------------------------------------------------------------- #
class GlobalConstraints(BaseModel):
    max_system_pressure: Optional[Quantity] = Field(None, description="bar")
    power_source: Literal["electric_motor", "ic_engine", "pto", "unspecified"] = "unspecified"
    installation_environment: Literal["stationary_industrial", "mobile", "unspecified"] = "unspecified"
    pump_count_preference: Optional[str] = None
    fluid_cleanliness: Optional[str] = None
    energy_efficiency_intent: Optional[str] = None
    simplicity_intent: Optional[str] = Field(
        None, description="Capture explicit 'keep it simple / low cost' wording if present."
    )
    other_constraints: List[str] = Field(default_factory=list)


class SequenceStep(BaseModel):
    order: int
    description: str
    function_ids: List[str] = Field(default_factory=list)
    precondition: Optional[str] = None


class OperationalLogic(BaseModel):
    trigger: Optional[str] = None
    modes: List[str] = Field(default_factory=list)
    sequence: List[SequenceStep] = Field(default_factory=list)
    interlocks: List[str] = Field(default_factory=list)
    notes: Optional[str] = None


class SafetyRequirement(BaseModel):
    id: str
    category: Literal[
        "overpressure", "power_loss_hold", "hose_burst", "emergency_stop",
        "emergency_manual_operation", "uncommanded_motion", "standard_compliance", "other",
    ]
    description: str
    related_function_ids: List[str] = Field(default_factory=list)
    parameter: Optional[Quantity] = None
    standard: Optional[str] = None
    source: Source = Source.explicit


class DerivedDesignDriver(BaseModel):
    capability: Literal[
        "load_holding",
        "counterbalance_overrunning",
        "regeneration_fast_approach",
        "energy_storage_peak_flow",
        "synchronization",
        "pressure_compensation_load_independence",
        "flow_priority_sharing",
        "two_speed_force_switching",
        "pressure_limiting_stall",
        "controlled_decompression",
        "stored_energy_isolation",
        "filtration",
        "float_mode",
        "safety_interlock",
    ]
    evidence: str
    related_function_ids: List[str] = Field(default_factory=list)


class AcceptanceCriterion(BaseModel):
    id: str
    description: str
    related_function_id: Optional[str] = None
    metric: str
    comparator: Comparator
    target: Quantity
    source: Source = Source.explicit
    binding: Optional["MetricBinding"] = None
    hard_constraint: bool = Field(
        True, description="Hard constraints receive no hidden numerical tolerance."
    )
    relative_tolerance: float = Field(0.0, ge=0.0)
    absolute_tolerance: float = Field(0.0, ge=0.0)


class MetricBinding(BaseModel):
    quantity_kind: Literal[
        "force", "pressure", "speed", "flow", "phase_time", "cycle_time", "drift", "length",
        "capability",
    ]
    phase_id: Optional[str] = None
    component_id: Optional[str] = None
    scenario_id: Optional[str] = None
    # "sum" is for a capacity the machine delivers with several actuators at
    # once -- a four-point lift's total rating is the sum of its points, and
    # judging it by the worst single point understates the machine fourfold.
    aggregation: Literal["worst", "max", "min", "mean", "sum"] = "worst"
    verification_stage: Literal["sizing", "simulation", "both"] = Field(
        "both",
        description="Stage responsible for producing proof of this metric.",
    )


class Assumption(BaseModel):
    id: str
    statement: str
    rationale: str
    affects: List[str] = Field(default_factory=list)
    confidence: Literal["high", "medium", "low"] = "medium"
    needs_human_approval: bool = False


class Clarification(BaseModel):
    id: str
    question: str
    why_it_matters: str
    blocking: bool
    related: List[str] = Field(default_factory=list)


class RequirementsSpec(BaseModel):
    title: str
    restated_problem: str
    benchmark_problem_id: Optional[int] = Field(None, ge=1, le=22)
    application: Optional[str] = None
    functions: List[FunctionRequirement]
    global_constraints: GlobalConstraints
    operational_logic: OperationalLogic = Field(default_factory=OperationalLogic)
    safety_requirements: List[SafetyRequirement] = Field(default_factory=list)
    derived_design_drivers: List[DerivedDesignDriver] = Field(default_factory=list)
    acceptance_criteria: List[AcceptanceCriterion] = Field(default_factory=list)
    assumptions: List[Assumption] = Field(default_factory=list)
    open_questions: List[Clarification] = Field(default_factory=list)


class CritiqueResult(BaseModel):
    completeness_status: Literal["sufficient", "proceed_with_assumptions", "needs_clarification"]
    rationale: str
    blocking_questions: List[Clarification] = Field(default_factory=list)
    proposed_assumptions: List[Assumption] = Field(default_factory=list)
    consistency_issues: List[str] = Field(default_factory=list)
    physical_sanity_flags: List[str] = Field(default_factory=list)
    missing_fields: List[str] = Field(default_factory=list)


# =========================================================================== #
# RESEARCH PHASE                                                              #
# =========================================================================== #
ResearchCategory = Literal[
    "component_class", "circuit_pattern", "sizing_formula", "recommended_value", "standard", "general",
]


class ResearchTask(BaseModel):
    id: str
    category: ResearchCategory
    query: str
    objective: str
    related_function_ids: List[str] = Field(default_factory=list)
    related_capability: Optional[str] = None


class ResearchPlan(BaseModel):
    rationale: Optional[str] = None
    tasks: List[ResearchTask]


class Citation(BaseModel):
    title: Optional[str] = None
    url: str


class TaskFinding(BaseModel):
    task_id: str
    category: ResearchCategory
    summary: str
    key_points: List[str] = Field(default_factory=list)
    component_candidates: List[str] = Field(default_factory=list)
    formulas: List[str] = Field(default_factory=list)
    values: List[str] = Field(default_factory=list)
    standards: List[str] = Field(default_factory=list)
    citations: List[Citation] = Field(default_factory=list)
    confidence: Literal["high", "medium", "low"] = "medium"


class ComponentClassEvidence(BaseModel):
    capability: str
    recommended_component_classes: List[str] = Field(
        ..., description="MUST be drawn from the catalog-available classes provided to you."
    )
    rationale: str
    related_function_ids: List[str] = Field(default_factory=list)
    citations: List[Citation] = Field(default_factory=list)


class CircuitPattern(BaseModel):
    """A buildable circuit template -- not just a name. The skeletons give the designer a
    port-level wiring template so it does not improvise."""
    name: str
    description: str
    component_skeleton: List[str] = Field(
        default_factory=list,
        description="Ordered component classes the pattern needs, e.g. "
                    "['fixed pump','relief valve','4/3 closed-centre DCV','counterbalance valve on "
                    "cylinder cap line','single-rod cylinder','tank']."
    )
    connection_skeleton: List[str] = Field(
        default_factory=list,
        description="Ordered port-level connections, e.g. "
                    "['pump P -> DCV P','DCV A -> counterbalance V','counterbalance C -> cylinder cap',"
                    "'DCV B -> cylinder rod','relief P -> pump pressure line','relief T -> tank','DCV T -> tank']."
    )
    applies_to: List[str] = Field(default_factory=list)
    citations: List[Citation] = Field(default_factory=list)


class SizingGuidance(BaseModel):
    topic: str
    formula_or_rule: str
    typical_values: Optional[str] = None
    citations: List[Citation] = Field(default_factory=list)


class StandardRef(BaseModel):
    name: str
    relevance: str
    citations: List[Citation] = Field(default_factory=list)


class ResearchSynthesis(BaseModel):
    summary: str
    component_class_evidence: List[ComponentClassEvidence] = Field(default_factory=list)
    circuit_patterns: List[CircuitPattern] = Field(default_factory=list)
    sizing_guidance: List[SizingGuidance] = Field(default_factory=list)
    standards: List[StandardRef] = Field(default_factory=list)
    open_gaps: List[str] = Field(default_factory=list)


# =========================================================================== #
# TOPOLOGY PHASE                                                              #
# =========================================================================== #
CompType = Literal[
    "pump", "relief_valve", "dcv", "flow_control_valve", "cylinder", "pipe", "tank",
    "counterbalance_valve", "pilot_check_valve", "pressure_comp_flow_control",
    "proportional_dcv", "accumulator", "pressure_reducing_valve", "sequence_valve",
    "check_valve", "unloading_valve", "priority_valve", "flow_divider_combiner",
    "filter", "cooler", "pressure_switch", "pressure_sensor", "position_sensor",
    "limit_switch", "controller", "safety_controller", "accumulator_safety_block",
    "decompression_valve", "shuttle_valve", "logic_valve", "servo_valve",
    "hose_rupture_valve", "prefill_valve",
]


# ---- Curated design brief (what the planner actually reads) ---------------- #
class FunctionBrief(BaseModel):
    function_id: str
    summary: str = Field(..., description="One line: what this motion must do.")
    actuator: str = Field(..., description="e.g. 'single-rod cylinder, vertical'.")
    load_type: str = Field(..., description="resistive | overrunning | both.")
    holding: str = Field(..., description="Holding/runaway needs, incl. power-loss behaviour.")
    speed_control: str = Field(..., description="Which side to meter and why, e.g. 'meter-out on lower (overrunning)'.")
    key_criteria: List[str] = Field(default_factory=list, description="2-3 governing acceptance criteria, as strings.")


class DesignBrief(BaseModel):
    application: str
    benchmark_problem_id: Optional[int] = Field(None, ge=1, le=22)
    simplicity_priority: bool = Field(False, description="True if the user asked to keep it simple / low cost.")
    hard_constraints: List[str] = Field(default_factory=list, description="e.g. 'max 180 bar', 'single pump'.")
    safety_essentials: List[str] = Field(default_factory=list, description="e.g. 'must not drop on power loss'.")
    design_directives: List[str] = Field(
        default_factory=list,
        description="Blunt topology directives the designer must obey, e.g. pressure ceiling or simplicity.",
    )
    functions: List[FunctionBrief]
    notes: Optional[str] = None


# ---- Component plan (designer step 1: think -> choose -> intent) ----------- #
class PlannedComponent(BaseModel):
    id: str
    comp_type: CompType
    role: str
    function_id: Optional[str] = None
    config: List[str] = Field(default_factory=list)
    candidate_catalog_keys: List[str] = Field(default_factory=list)


class ConnectionIntent(BaseModel):
    description: str = Field(..., description="Plain-language intent, e.g. 'DCV work port A feeds the counterbalance valve side'.")
    from_hint: str = Field(..., description="component_id.port hint, e.g. 'dcv1.A'.")
    to_hint: str = Field(..., description="component_id.port hint, e.g. 'cbv1.V'.")


class LedgerEntry(BaseModel):
    function_id: Optional[str] = Field(
        None,
        description="Related function id, or 'system' for shared power/safety components.",
    )
    component_id: Optional[str] = Field(
        None,
        description="Optional component id when the ledger is written per component.",
    )
    realized_by: List[str] = Field(
        default_factory=list,
        description="Component ids that implement this function or ledger item.",
    )
    how: Optional[str] = Field(None, description="How speed, force, holding and safety are achieved.")
    reason: Optional[str] = Field(None, description="Why this component or ledger item is included.")


class ComponentPlan(BaseModel):
    planning_summary: Optional[str] = Field(None, description="Brief human-readable summary of the component plan.")
    reasoning: str = Field(..., description="Step-by-step inventory and design choices BEFORE listing parts.")
    components: List[PlannedComponent]
    connection_intent: List[ConnectionIntent]
    design_ledger: List[LedgerEntry] = Field(default_factory=list)
    catalog_gaps: List["CatalogGap"] = Field(default_factory=list)
    open_issues: List[str] = Field(default_factory=list)


# ---- Final netlist ---------------------------------------------------------- #
class TopologyComponent(BaseModel):
    id: str
    comp_type: CompType
    role: str
    function_id: Optional[str] = None
    config: List[str] = Field(default_factory=list)
    candidate_catalog_keys: List[str] = Field(default_factory=list)
    rationale: Optional[str] = None


class Connection(BaseModel):
    from_component: str
    from_port: str
    to_component: str
    to_port: str
    line: Literal[
        "pressure", "return", "work", "pilot", "suction", "drain",
        "signal", "mechanical", "unspecified",
    ] = "unspecified"
    notes: Optional[str] = None


class FunctionImplementation(BaseModel):
    function_id: str
    component_ids: List[str]
    circuit_pattern: Optional[str] = None
    how_requirements_met: str


class DesignDecision(BaseModel):
    decision: str
    rationale: str
    driven_by: List[str] = Field(default_factory=list)


class CatalogGap(BaseModel):
    capability: str
    needed_component_class: str
    reason: str
    related_function_ids: List[str] = Field(default_factory=list)
    chosen_workaround: Optional[str] = None
    blocking: bool = False


class PlanAmendment(BaseModel):
    """A component the builder needs that the approved plan does not contain.

    The repair prompt used to say "add the missing component" while the very
    next gate rejected anything not in the plan.  Declaring the addition makes
    the intent reviewable: plumbing and capability hardware is merged into the
    plan automatically, architecture is escalated to the component planner.
    """

    component: PlannedComponent
    reason: str = Field(..., description="Why wiring alone cannot resolve the issue without this part.")
    required_by: List[str] = Field(
        default_factory=list,
        description="The rule ids or validation errors that forced the addition.",
    )


class TopologyDesign(BaseModel):
    design_narrative: str
    components: List[TopologyComponent]
    connections: List[Connection]
    function_implementations: List[FunctionImplementation] = Field(default_factory=list)
    design_decisions: List[DesignDecision] = Field(default_factory=list)
    catalog_gaps: List[CatalogGap] = Field(default_factory=list)
    plan_amendments: List[PlanAmendment] = Field(default_factory=list)
    assumptions: List[str] = Field(default_factory=list)
    open_issues: List[str] = Field(default_factory=list)


class TopologyIssue(BaseModel):
    severity: Literal["error", "warning"]
    description: str
    related: List[str] = Field(default_factory=list)


class TopologyReview(BaseModel):
    verdict: Literal["valid", "invalid"]
    design_issues: List[TopologyIssue] = Field(default_factory=list)
    summary: str


ComponentPlan.model_rebuild()


# =========================================================================== #
# SIZING PHASE                                                               #
# =========================================================================== #
class ComponentSizingInput(BaseModel):
    """LLM JUDGMENT for one component. The deterministic engine does the arithmetic + selection
    from these inputs; it never asks the LLM to compute or to scan the catalog."""
    component_id: str = Field(..., description="Matches a topology component id.")
    comp_type: CompType
    function_id: Optional[str] = None

    # cylinders
    governing_force_kN: Optional[float] = Field(None, description="The peak force this actuator must develop.")
    loaded_side: Optional[Literal["cap", "rod", "both"]] = Field(
        None, description="Which side carries the load (cap = full bore, rod = annulus)."
    )
    force_margin: Optional[float] = Field(1.25, description="Multiplier on force for friction/back-pressure.")

    # speed / flow
    governing_speed_m_s: Optional[float] = Field(None, description="Max speed this actuator must reach.")
    speed_from: Optional[str] = Field(None, description="Where the speed comes from, e.g. 'phase lift 700mm/8s'.")

    # pressure
    design_pressure_bar: Optional[float] = Field(
        None, description="Working pressure to size at (<= system max, leaving relief headroom)."
    )

    # accumulator / peak demand / hold
    peak_flow_lpm: Optional[float] = None
    discharge_duration_s: Optional[float] = None
    recharge_duration_s: Optional[float] = None
    min_operating_pressure_bar: Optional[float] = None
    max_operating_pressure_bar: Optional[float] = None
    precharge_pressure_bar: Optional[float] = None
    required_hold_duration_s: Optional[float] = None
    allowable_drift_mm: Optional[float] = None
    assumed_leakage_lpm: Optional[float] = None

    notes: Optional[str] = None


class OperatingCase(BaseModel):
    id: str
    phase_id: str
    actuator_id: str
    function_id: Optional[str] = None
    direction: Literal["extend", "retract", "hold", "float"]
    load_N: float = 0.0
    force_margin: float = Field(1.25, gt=0.0)
    stroke_mm: float = Field(0.0, ge=0.0)
    target_speed_m_s: Optional[float] = Field(None, ge=0.0)
    target_time_s: Optional[float] = Field(None, gt=0.0)
    target_flow_lpm: Optional[float] = Field(None, ge=0.0)
    simultaneous_group: Optional[str] = None
    priority: int = 0
    mode: Literal["normal", "regenerative", "meter_in", "meter_out", "pressure_control"] = "normal"
    hold_duration_s: Optional[float] = Field(None, ge=0.0)
    allowable_drift_mm: Optional[float] = Field(None, ge=0.0)
    notes: Optional[str] = None


# --------------------------------------------------------------------------- #
# Key/value pair carriers.
#
# OpenAI structured outputs in strict mode require `required` to enumerate every
# key in `properties` and forbid free-form `additionalProperties`. A mapping
# with arbitrary keys (an actuator id -> value table) therefore cannot be
# expressed as a JSON-schema object; the API rejects the whole schema.
#
# The model-facing shape is a list of explicit pairs. `normalize_plan_maps`
# converts these back into the plain dictionaries the deterministic engine
# expects, so nothing downstream of the boundary has to change.
# --------------------------------------------------------------------------- #
class ActuatorStroke(BaseModel):
    actuator_id: str = Field(..., description="Topology cylinder id.")
    stroke_mm: float = Field(..., description="One physical end-to-end stroke for that cylinder.")


class ActuatorLoad(BaseModel):
    actuator_id: str = Field(..., description="Topology cylinder id.")
    load_N: float = Field(..., description="Load along motion for that actuator in this phase.")


class ComponentState(BaseModel):
    component_id: str = Field(..., description="Topology component id, e.g. a directional valve.")
    state: str = Field(..., description="extend | retract | closed_centre | open_centre | float | regen.")


class SizingPlan(BaseModel):
    system_design_pressure_bar: float = Field(..., description="Working pressure for the circuit (<= max).")
    pump_speed_rpm: float = Field(1450, description="Prime-mover speed for pump sizing.")
    line_velocity_pressure_m_s: float = Field(4.0, description="Target velocity for pressure lines.")
    line_velocity_return_m_s: float = Field(2.5, description="Target velocity for return lines.")
    simultaneous_functions: bool = Field(
        False, description="True if actuators run at once (sum flows); False -> size pump to the max single flow."
    )
    max_system_pressure_bar: Optional[float] = None
    relief_setting_bar: Optional[float] = None
    actuator_strokes: List[ActuatorStroke] = Field(
        default_factory=list,
        description=(
            "One physical end-to-end stroke per cylinder, as a list of "
            "{actuator_id, stroke_mm} pairs. Phase segments of one cylinder share a "
            "single stroke and must not be listed as separate cylinders."
        ),
    )
    operating_cases: List[OperatingCase] = Field(default_factory=list)
    concurrency_groups: List[List[str]] = Field(default_factory=list)
    components: List[ComponentSizingInput]
    rationale: Optional[str] = None
    assumptions: List[str] = Field(default_factory=list)


class SizedComponent(BaseModel):
    component_id: str
    comp_type: CompType
    selected_key: Optional[str] = Field(None, description="Chosen catalog key, or None if nothing fits.")
    computed_requirements: dict = Field(default_factory=dict, description="e.g. {min_bore_mm, min_flow_lpm, min_pressure_bar}.")
    selected_params: dict = Field(default_factory=dict, description="Key params of the chosen part.")
    achieved: dict = Field(default_factory=dict, description="e.g. {force_kN, speed_m_s, flow_lpm} with the chosen part.")
    ok: bool = True
    shortfalls: List[str] = Field(default_factory=list, description="Why nothing fit (undersized catalog).")


class SizingResult(BaseModel):
    system_design_pressure_bar: float
    system_flow_lpm: Optional[float] = None
    shaft_power_kw: Optional[float] = None
    components: List[SizedComponent]
    notes: List[str] = Field(default_factory=list)
    operating_cases: List[dict] = Field(default_factory=list)
    metrics: dict = Field(default_factory=dict)
    status: Literal["complete", "incomplete", "clarification_required", "error"] = "complete"


class AcceptanceCheck(BaseModel):
    criterion_id: str
    metric: str
    target: str = Field(..., description="Human-readable target, e.g. '>= 8 kN'.")
    achieved: Optional[str] = None
    passed: bool
    status: Literal["pass", "fail", "not_evaluated", "unsupported", "error"] = "not_evaluated"
    detail: Optional[str] = None


class SizingReview(BaseModel):
    """LLM review of the sizing (semantic). Deterministic acceptance checks are added by the node."""
    verdict: Literal["valid", "invalid"]
    issues: List[TopologyIssue] = Field(default_factory=list)
    summary: str


class SizingValidation(BaseModel):
    verdict: Literal["valid", "invalid"]
    acceptance_checks: List[AcceptanceCheck] = Field(default_factory=list)
    selection_errors: List[str] = Field(default_factory=list)
    design_issues: List[TopologyIssue] = Field(default_factory=list)
    summary: str


# =========================================================================== #
# SIMULATION / SOLVER PHASE                                                   #
# =========================================================================== #
class PhaseSpec(BaseModel):
    """LLM FRAMING for one operating phase to simulate. No math -- just which actuator moves,
    which way, under what load. The deterministic solver builds the network and does the numbers."""
    name: str = Field(..., description="e.g. 'extend', 'press', 'hold', 'retract', 'lower', 'stall'.")
    actuator_id: str = Field(..., description="Topology cylinder id that moves in this phase.")
    driving_side: Literal["cap", "rod"] = Field(..., description="Which side pressure is applied to.")
    load_N: float = Field(..., description="Load along motion: resistive positive, aiding/overrunning negative.")
    stroke_mm: float = Field(..., description="Distance travelled in this phase.")
    metered: bool = Field(False, description="True if a flow-control/pc valve sets the speed this phase.")
    is_hold: bool = Field(False, description="True if the actuator holds still (DCV centred, no pump flow).")
    is_stall: bool = Field(False, description="True if the actuator pushes against an immovable load (relief test).")
    actuator_ids: List[str] = Field(default_factory=list)
    held_actuator_ids: List[str] = Field(
        default_factory=list,
        description="Other actuators that must remain positively held while this phase runs.",
    )
    loads_per_actuator: List[ActuatorLoad] = Field(
        default_factory=list,
        description="For a simultaneous phase: the load on each actuator, as {actuator_id, load_N} pairs.",
    )
    target_flow_lpm: Optional[float] = Field(None, ge=0.0)
    target_speed_m_s: Optional[float] = Field(None, ge=0.0)
    duration_s: Optional[float] = Field(None, ge=0.0)
    component_state_list: List[ComponentState] = Field(
        default_factory=list,
        description="Explicit valve states for this phase, as {component_id, state} pairs.",
    )
    failure_injections: List[str] = Field(default_factory=list)
    synchronization_tolerance_mm: Optional[float] = Field(None, ge=0.0)
    control_strategy: Optional[Literal[
        "none", "flow_divider", "closed_loop_position", "priority", "load_sensing"
    ]] = None
    notes: Optional[str] = None


class SimulationPlan(BaseModel):
    """Operating scenarios the circuit must be proven in."""
    phases: List[PhaseSpec]
    scenarios: List[str] = Field(
        default_factory=list,
        description="Special checks to run, e.g. 'power_loss_hold', 'runaway_on_hose_burst', "
                    "'load_independent_speed', 'synchronization'."
    )
    rationale: Optional[str] = None
    assumptions: List[str] = Field(default_factory=list)
    benchmark_problem_id: Optional[int] = Field(None, ge=1, le=22)


class PhaseResult(BaseModel):
    name: str
    system_pressure_bar: Optional[float] = None
    velocity_m_s: Optional[float] = None
    phase_time_s: Optional[float] = None
    relief_open: bool = False
    overrunning: bool = False
    controlled: bool = True
    runaway_risk: bool = False
    status: Literal[
        "converged", "stalled", "runaway", "cavitating", "infeasible", "unsupported",
        "clarification_required", "solver_error"
    ] = "unsupported"
    port_pressures_bar: dict[str, float] = Field(default_factory=dict)
    branch_flows_lpm: dict[str, float] = Field(default_factory=dict)
    diagnostics: dict = Field(default_factory=dict)
    detail: dict = Field(default_factory=dict)


class SimulationResult(BaseModel):
    phases: List[PhaseResult] = Field(default_factory=list)
    cycle_time_s: Optional[float] = None
    peak_system_pressure_bar: Optional[float] = None
    any_stall: bool = False
    scenario_findings: List[str] = Field(default_factory=list)
    notes: List[str] = Field(default_factory=list)
    status: Literal["complete", "incomplete", "failed", "error"] = "incomplete"
    cycle_complete: bool = False
    safety_checks: List[dict] = Field(default_factory=list)
    metrics: dict = Field(default_factory=dict)
    compliance: dict = Field(default_factory=dict)
    capability_assessment: dict = Field(default_factory=dict)
    control_assessment: dict = Field(default_factory=dict)
    benchmark_assessment: dict = Field(default_factory=dict)


class SimulationReview(BaseModel):
    """LLM review on top of the deterministic acceptance re-checks."""
    verdict: Literal["valid", "invalid"]
    issues: List[TopologyIssue] = Field(default_factory=list)
    summary: str


class SimulationValidation(BaseModel):
    verdict: Literal["valid", "invalid"]
    acceptance_checks: List[AcceptanceCheck] = Field(default_factory=list)
    safety_findings: List[str] = Field(default_factory=list)
    design_issues: List[TopologyIssue] = Field(default_factory=list)
    failure_class: Optional[Literal["parameter", "topology", "none"]] = Field(
        None, description="parameter -> re-size; topology -> re-design; none -> pass."
    )
    summary: str


# --------------------------------------------------------------------------- #
# Boundary normalisation
# --------------------------------------------------------------------------- #
def normalize_plan_maps(plan: dict) -> dict:
    """Convert model-facing pair lists back into the maps the engine expects.

    The deterministic engine, tests, and reproduction harnesses all use plain
    dictionaries (`actuator_strokes_mm`, `loads_N`, `component_states`). Only
    the LLM-facing wire format differs, because strict structured outputs cannot
    represent an arbitrary-key object.

    This is idempotent and tolerant: a plan that already carries the dict form
    passes through unchanged, and an explicit dict wins over the pair list.
    """
    if not isinstance(plan, dict):
        return plan
    plan = dict(plan)

    strokes = {
        str(item.get("actuator_id")): float(item.get("stroke_mm"))
        for item in plan.pop("actuator_strokes", []) or []
        if item and item.get("actuator_id") is not None and item.get("stroke_mm") is not None
    }
    if strokes:
        plan["actuator_strokes_mm"] = {**strokes, **(plan.get("actuator_strokes_mm") or {})}

    phases = []
    for phase in plan.get("phases", []) or []:
        if not isinstance(phase, dict):
            phases.append(phase)
            continue
        phase = dict(phase)
        loads = {
            str(item.get("actuator_id")): float(item.get("load_N"))
            for item in phase.pop("loads_per_actuator", []) or []
            if item and item.get("actuator_id") is not None and item.get("load_N") is not None
        }
        if loads:
            phase["loads_N"] = {**loads, **(phase.get("loads_N") or {})}
        states = {
            str(item.get("component_id")): str(item.get("state"))
            for item in phase.pop("component_state_list", []) or []
            if item and item.get("component_id") and item.get("state")
        }
        if states:
            phase["component_states"] = {**states, **(phase.get("component_states") or {})}
        phases.append(phase)
    if phases:
        plan["phases"] = phases
    return plan
