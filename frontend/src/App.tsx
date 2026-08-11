import { AlertCircle, CheckCircle2, Circle, Loader2, Send, Wrench } from "lucide-react";
import { FormEvent, useEffect, useMemo, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { createSession, getSession, sendMessage } from "./api";
import type {
  ChatEvent,
  ChatMessage,
  ClarificationAnswer,
  DesignResult,
  SessionSnapshot,
  StageSnapshot
} from "./types";

const DEMO_PROMPT =
  "Design the hydraulic system for a clamping fixture on a CNC milling station. When the operator triggers the clamp, a single actuator must advance about 50 mm and press the workpiece, then apply and hold a clamping force of about 8 kN steadily while the part is machined. The clamp should reach full force in under about 1.5 seconds. System pressure must stay at or below 160 bar.";

const stageOrder = [
  "requirements",
  "clarification",
  "research",
  "topology",
  "validation",
  "sizing",
  "simulation",
  "revision",
  "final"
];

export function App() {
  const [session, setSession] = useState<SessionSnapshot | null>(null);
  const [input, setInput] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const bottomRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    createSession()
      .then(setSession)
      .catch((err) => setError(err.message));
  }, []);

  useEffect(() => {
    if (!session) return;
    const source = new EventSource(`/api/sessions/${session.session_id}/events`);
    const handle = (event: MessageEvent) => {
      const payload = JSON.parse(event.data) as ChatEvent;
      applyEvent(payload);
    };
    source.addEventListener("message", handle);
    source.addEventListener("stage", handle);
    source.addEventListener("result", handle);
    source.addEventListener("clarification", handle);
    source.addEventListener("error", handle);
    source.addEventListener("session", handle);
    source.onerror = () => {
      source.close();
      getSession(session.session_id).then(setSession).catch((err) => setError(err.message));
    };
    return () => source.close();
  }, [session?.session_id]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [session?.messages.length, session?.stages.length]);

  const pendingClarification = session?.pending_clarification;
  const canSend = Boolean(session && input.trim() && session.status !== "running" && !pendingClarification);

  function applyEvent(event: ChatEvent) {
    setSession((current) => {
      if (!current) return current;
      if (event.type === "message") {
        const message = event.payload.message as ChatMessage;
        const exists = current.messages.some((item) => item.id === message.id);
        return exists ? current : { ...current, messages: [...current.messages, message] };
      }
      if (event.type === "stage") {
        const stage = event.payload.stage as StageSnapshot;
        const stages = current.stages.filter((item) => item.stage !== stage.stage).concat(stage);
        return { ...current, stages };
      }
      if (event.type === "clarification") {
        return { ...current, pending_clarification: event.payload.clarification };
      }
      if (event.type === "result") {
        return { ...current, result: event.payload.result, pending_clarification: undefined };
      }
      if (event.type === "session") {
        return { ...current, status: event.payload.status ?? current.status };
      }
      return current;
    });
  }

  async function submitMessage(event: FormEvent) {
    event.preventDefault();
    if (!canSend || !session) return;
    const content = input.trim();
    setInput("");
    setError(null);
    try {
      await sendMessage(session.session_id, content);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }

  async function submitClarification(event: FormEvent) {
    event.preventDefault();
    if (!session || !pendingClarification) return;
    const payload: ClarificationAnswer[] = pendingClarification.questions.map((question) => ({
      question_id: question.id,
      answer: answers[question.id] ?? ""
    }));
    setAnswers({});
    setError(null);
    try {
      await sendMessage(session.session_id, "Clarification answers submitted.", payload);
      setSession({ ...session, pending_clarification: undefined });
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }

  return (
    <main className="app-shell">
      <aside className="sidebar">
        <div className="brand">
          <div className="brand-mark">
            <Wrench size={20} />
          </div>
          <div>
            <h1>Hydraulic Design Chat</h1>
            <p>{session?.status ?? "starting"}</p>
          </div>
        </div>
        <StageTimeline stages={session?.stages ?? []} />
      </aside>

      <section className="chat-panel">
        <div className="messages">
          {(session?.messages.length ?? 0) === 0 && (
            <div className="empty-state">
              <h2>Describe the hydraulic machine or task.</h2>
              <p>The assistant will extract requirements, ask for missing engineering details, research patterns, design a catalog-compatible topology, and validate it.</p>
              <button type="button" onClick={() => setInput(DEMO_PROMPT)}>
                Use clamping demo
              </button>
            </div>
          )}

          {session?.messages.map((message) => (
            <MessageBubble key={message.id} message={message} />
          ))}

          {pendingClarification && (
            <form className="clarification-card" onSubmit={submitClarification}>
              <h3>Clarification needed</h3>
              {pendingClarification.questions.map((question) => (
                <label key={question.id}>
                  <span>{question.question}</span>
                  {question.why_it_matters && <small>{question.why_it_matters}</small>}
                  <textarea
                    value={answers[question.id] ?? ""}
                    onChange={(event) => setAnswers({ ...answers, [question.id]: event.target.value })}
                    rows={3}
                  />
                </label>
              ))}
              <button type="submit">Submit answers</button>
            </form>
          )}

          {error && (
            <div className="error-banner">
              <AlertCircle size={18} />
              {error}
            </div>
          )}
          <div ref={bottomRef} />
        </div>

        <form className="composer" onSubmit={submitMessage}>
          <textarea
            value={input}
            disabled={!session || session.status === "running" || Boolean(pendingClarification)}
            onChange={(event) => setInput(event.target.value)}
            placeholder={session?.result ? "Ask for an explanation or request a design change..." : "Describe the hydraulic system you need..."}
            rows={3}
          />
          <button type="submit" disabled={!canSend} title="Send message">
            <Send size={18} />
          </button>
        </form>
      </section>
    </main>
  );
}

function StageTimeline({ stages }: { stages: StageSnapshot[] }) {
  const ordered = useMemo(
    () => [...stages].sort((a, b) => stageOrder.indexOf(a.stage) - stageOrder.indexOf(b.stage)),
    [stages]
  );
  return (
    <div className="timeline">
      <h2>Progress</h2>
      {ordered.length === 0 && <p className="muted">Stages appear when a run starts.</p>}
      {ordered.map((stage) => (
        <div key={stage.stage} className={`timeline-row ${stage.status}`}>
          <span className="timeline-icon">
            {stage.status === "active" ? (
              <Loader2 size={16} className="spin" />
            ) : stage.status === "complete" ? (
              <CheckCircle2 size={16} />
            ) : (
              <Circle size={16} />
            )}
          </span>
          <div>
            <strong>{stage.label}</strong>
            {stage.detail_lines && stage.detail_lines.length > 0 ? (
              <ul className="timeline-log">
                {stage.detail_lines.map((line, index) => (
                  <li key={index}>{line}</li>
                ))}
              </ul>
            ) : (
              stage.detail && <p>{stage.detail}</p>
            )}
          </div>
        </div>
      ))}
    </div>
  );
}

function MessageBubble({ message }: { message: ChatMessage }) {
  return (
    <article className={`message ${message.role} ${message.kind}`}>
      <div className="message-meta">{message.role === "user" ? "You" : "Assistant"}</div>
      <p>{message.content}</p>
      {message.result && <ResultCards result={message.result} />}
    </article>
  );
}

function ResultCards({ result }: { result: DesignResult }) {
  const reportMarkdown = typeof result.report_markdown === "string" ? result.report_markdown.trim() : "";

  return (
    <div className="result-report">
      {result.circuit_diagram_svg ? (
        // Trust boundary: this SVG is generated server-side by our own Graphviz call in
        // chat_backend/diagram.py from structured topology data, never from raw user/LLM text.
        <div className="circuit-diagram" dangerouslySetInnerHTML={{ __html: result.circuit_diagram_svg }} />
      ) : result.diagram_error ? (
        <div className="compact-card warning">Diagram unavailable: {result.diagram_error}</div>
      ) : null}

      <div className="markdown-report">
        {reportMarkdown ? (
          <ReactMarkdown remarkPlugins={[remarkGfm]}>{reportMarkdown}</ReactMarkdown>
        ) : (
          <StructuredResultFallback result={result} />
        )}
      </div>

      <section className="result-section wide">
        <h3>Citations</h3>
        <div className="citation-list">
          {result.citations.length === 0 && <span className="muted">No citations were returned.</span>}
          {result.citations.map((citation) => (
            <a href={citation.url} key={citation.url} target="_blank" rel="noreferrer">
              {citation.title ?? citation.url}
            </a>
          ))}
        </div>
      </section>
    </div>
  );
}

function StructuredResultFallback({ result }: { result: DesignResult }) {
  const functions = result.requirements?.functions ?? [];
  const criteria = result.requirements?.acceptance_criteria ?? [];
  const components = result.topology?.components ?? [];
  const connections = result.topology?.connections ?? [];
  const sizedComponents = result.sizing?.components ?? [];
  const sizingSystem = result.sizing?.system ?? {};
  const simulation = result.simulation ?? {};
  const simulationPhases = simulation.phases ?? [];
  const simulationChecks = simulation.validation?.acceptance_checks ?? [];

  return (
    <div className="structured-fallback">
      <h1>{result.title}</h1>
      <p>{String(result.summary?.headline ?? result.requirements?.restated_problem ?? "No report text was returned.")}</p>

      <h2>Summary</h2>
      <ul>
        <li>Topology verdict: {String(result.summary?.validation_verdict ?? "unknown")}</li>
        <li>Sizing verdict: {String(result.summary?.sizing_verdict ?? "unknown")}</li>
        <li>Solver verdict: {String(result.summary?.simulation_verdict ?? "unknown")}</li>
        <li>
          Flow {formatMaybeNumber(result.summary?.system_flow_lpm, "L/min")}, power{" "}
          {formatMaybeNumber(result.summary?.shaft_power_kw, "kW")}
        </li>
        <li>
          Cycle {formatMaybeNumber(result.summary?.cycle_time_s, "s")}, peak pressure{" "}
          {formatMaybeNumber(result.summary?.peak_system_pressure_bar, "bar")}
        </li>
      </ul>

      <h2>Requirements</h2>
      {functions.length === 0 ? <p>No functions were returned.</p> : (
        <ul>
          {functions.map((fn: any) => (
            <li key={fn.id ?? fn.name}>
              <strong>{fn.name ?? fn.id}</strong>: {fn.description ?? ""}
            </li>
          ))}
        </ul>
      )}
      {criteria.length > 0 && (
        <table>
          <thead>
            <tr>
              <th>Criterion</th>
              <th>Metric</th>
              <th>Target</th>
            </tr>
          </thead>
          <tbody>
            {criteria.map((item: any) => (
              <tr key={item.id ?? item.metric}>
                <td>{item.description ?? item.id}</td>
                <td>{item.metric}</td>
                <td>{[item.comparator, item.target].filter(Boolean).join(" ")}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      <h2>Topology</h2>
      {components.length === 0 ? <p>No components were returned.</p> : (
        <table>
          <thead>
            <tr>
              <th>Component</th>
              <th>Type</th>
              <th>Role</th>
            </tr>
          </thead>
          <tbody>
            {components.map((component: any) => (
              <tr key={component.id}>
                <td>{component.id}</td>
                <td>{component.comp_type}</td>
                <td>{component.role}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {connections.length > 0 && <p>{connections.length} connection(s) were generated.</p>}

      <h2>Sizing</h2>
      <p>
        Design pressure {formatMaybeNumber(sizingSystem.design_pressure_bar, "bar")}, system flow{" "}
        {formatMaybeNumber(sizingSystem.system_flow_lpm, "L/min")}, shaft power{" "}
        {formatMaybeNumber(sizingSystem.shaft_power_kw, "kW")}.
      </p>
      {sizedComponents.length > 0 && (
        <table>
          <thead>
            <tr>
              <th>Component</th>
              <th>Selected part</th>
              <th>OK</th>
            </tr>
          </thead>
          <tbody>
            {sizedComponents.map((component: any) => (
              <tr key={component.component_id}>
                <td>{component.component_id}</td>
                <td>{component.selected_key ?? "not selected"}</td>
                <td>{String(component.ok ?? true)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      <h2>Solver</h2>
      <p>
        Cycle {formatMaybeNumber(simulation.summary?.cycle_time_s, "s")}, peak pressure{" "}
        {formatMaybeNumber(simulation.summary?.peak_system_pressure_bar, "bar")}.
      </p>
      {simulationPhases.length > 0 && (
        <table>
          <thead>
            <tr>
              <th>Phase</th>
              <th>Pressure</th>
              <th>Velocity</th>
              <th>Time</th>
            </tr>
          </thead>
          <tbody>
            {simulationPhases.map((phase: any) => (
              <tr key={phase.name}>
                <td>{phase.name}</td>
                <td>{formatMaybeNumber(phase.system_pressure_bar, "bar")}</td>
                <td>{formatMaybeNumber(phase.velocity_m_s, "m/s")}</td>
                <td>{formatMaybeNumber(phase.phase_time_s, "s")}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {simulationChecks.length > 0 && (
        <ul>
          {simulationChecks.map((check: any) => (
            <li key={check.criterion_id ?? check.metric}>
              {check.metric ?? check.criterion_id}: target {check.target}, achieved {check.achieved ?? "not checked here"} (
              {check.passed ? "passed" : "failed"})
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function formatMaybeNumber(value: unknown, unit: string) {
  if (typeof value === "number") return `${value.toLocaleString(undefined, { maximumFractionDigits: 2 })} ${unit}`;
  if (value === null || value === undefined || value === "") return "unknown";
  return `${String(value)} ${unit}`;
}
