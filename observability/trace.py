"""The tracer itself: colour, layout, tee-to-file, and the agent-call renderer."""
from __future__ import annotations

import json
import os
import re
import sys
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Sequence

VERBOSITY_QUIET = 0
VERBOSITY_NORMAL = 1
VERBOSITY_FULL = 2

_ANSI = re.compile(r"\x1b\[[0-9;]*m")


class _Glyphs:
    """Box/arrow characters, with an ASCII fallback for legacy code pages.

    A Windows console still defaults to cp1252 in many setups, where printing a
    box-drawing character raises UnicodeEncodeError.  Losing the trace to an
    encoding error would defeat the whole point of this package.
    """

    UNICODE = {"h": "─", "eq": "=", "arrow_in": "<-", "arrow_out": "->",
               "branch": "└─", "play": "▶", "ellipsis": "…"}
    ASCII = {"h": "-", "eq": "=", "arrow_in": "<-", "arrow_out": "->",
             "branch": "\\_", "play": ">", "ellipsis": "..."}

    def __init__(self, unicode_ok: bool) -> None:
        self._map = self.UNICODE if unicode_ok else self.ASCII

    def __getattr__(self, name: str) -> str:
        try:
            return self._map[name]
        except KeyError as exc:  # pragma: no cover - programming error
            raise AttributeError(name) from exc


def _stream_supports_unicode(stream: Any) -> bool:
    encoding = getattr(stream, "encoding", None) or ""
    try:
        "─▶…".encode(encoding or "ascii")
        return True
    except (LookupError, UnicodeEncodeError):
        return False


def _try_utf8(stream: Any) -> None:
    """Best-effort switch of a console stream to UTF-8."""
    reconfigure = getattr(stream, "reconfigure", None)
    if reconfigure is None:
        return
    try:
        reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def _enable_windows_ansi() -> bool:
    """Turn on virtual-terminal processing so ANSI works in cmd.exe/PowerShell."""
    if os.name != "nt":
        return True
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        for handle_id in (-11, -12):  # stdout, stderr
            handle = kernel32.GetStdHandle(handle_id)
            mode = ctypes.c_uint32()
            if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
                kernel32.SetConsoleMode(handle, mode.value | 0x0004)
        return True
    except Exception:
        return False


class _Palette:
    """ANSI codes, or empty strings when colour is disabled."""

    NAMES = {
        "reset": "0", "bold": "1", "dim": "2", "italic": "3",
        "red": "31", "green": "32", "yellow": "33", "blue": "34",
        "magenta": "35", "cyan": "36", "grey": "90",
        "bright_red": "91", "bright_green": "92", "bright_yellow": "93",
        "bright_cyan": "96", "white": "97",
    }

    def __init__(self, enabled: bool) -> None:
        self.enabled = enabled
        for name, code in self.NAMES.items():
            setattr(self, name, f"\x1b[{code}m" if enabled else "")

    def paint(self, text: str, *styles: str) -> str:
        if not self.enabled or not styles:
            return text
        prefix = "".join(getattr(self, s, "") for s in styles)
        return f"{prefix}{text}{self.reset}"


# Status vocabulary shared by every renderer, so a "pass" always looks the same.
STATUS_STYLE = {
    "pass": ("green", "PASS"),
    "converged": ("green", "OK"),
    "complete": ("green", "OK"),
    "valid": ("green", "VALID"),
    "ok": ("green", "OK"),
    "validated": ("green", "VALIDATED"),
    "fail": ("bright_red", "FAIL"),
    "failed": ("bright_red", "FAILED"),
    "error": ("bright_red", "ERROR"),
    "invalid": ("bright_red", "INVALID"),
    "infeasible": ("bright_red", "INFEASIBLE"),
    "runaway": ("bright_red", "RUNAWAY"),
    "cavitating": ("bright_red", "CAVITATING"),
    "stalled": ("bright_red", "STALLED"),
    "solver_error": ("bright_red", "SOLVER-ERR"),
    "incomplete": ("yellow", "INCOMPLETE"),
    "not_evaluated": ("yellow", "NOT-EVAL"),
    "unsupported": ("yellow", "UNSUPPORTED"),
    "clarification_required": ("yellow", "NEEDS-INFO"),
    "declared_not_evaluated": ("yellow", "DECLARED-ONLY"),
    "validated_with_release_actions": ("yellow", "VALIDATED*"),
}


@dataclass
class _NodeRun:
    name: str
    started: float
    attempt: int | None = None
    budget: int | None = None


@dataclass
class Tracer:
    verbosity: int = VERBOSITY_NORMAL
    colour: bool = True
    width: int = 100
    log_path: Path | None = None
    stream: Any = None

    _palette: _Palette = field(init=False)
    _log: Any = field(init=False, default=None)
    _stack: list[_NodeRun] = field(init=False, default_factory=list)
    _llm_calls: int = field(init=False, default=0)
    _elapsed_llm: float = field(init=False, default=0.0)

    _glyphs: _Glyphs = field(init=False)

    def __post_init__(self) -> None:
        self.stream = self.stream or sys.stdout
        _try_utf8(self.stream)
        ansi_ok = _enable_windows_ansi()
        is_tty = bool(getattr(self.stream, "isatty", lambda: False)())
        self._palette = _Palette(self.colour and ansi_ok and is_tty)
        self._glyphs = _Glyphs(_stream_supports_unicode(self.stream))
        if self.log_path:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            self._log = self.log_path.open("w", encoding="utf-8")

    # ------------------------------------------------------------------ #
    # plumbing                                                            #
    # ------------------------------------------------------------------ #
    def close(self) -> None:
        if self._log:
            self._log.close()
            self._log = None

    def write(self, text: str = "") -> None:
        try:
            print(text, file=self.stream)
        except UnicodeEncodeError:
            encoding = getattr(self.stream, "encoding", None) or "ascii"
            print(text.encode(encoding, "replace").decode(encoding), file=self.stream)
        if self._log:
            self._log.write(_ANSI.sub("", text) + "\n")
            self._log.flush()

    @property
    def c(self) -> _Palette:
        return self._palette

    def status(self, value: Any, *, width: int = 0) -> str:
        key = str(value or "").strip().lower()
        if key.startswith("blocked_"):
            style, label = "bright_red", key.upper()
        else:
            style, label = STATUS_STYLE.get(key, ("grey", str(value or "-")))
        if width:
            label = label.ljust(width)
        return self.c.paint(label, style, "bold")

    # ------------------------------------------------------------------ #
    # structure                                                           #
    # ------------------------------------------------------------------ #
    def banner(self, title: str, subtitle: str = "") -> None:
        self.write()
        self.write(self.c.paint("=" * self.width, "bright_cyan"))
        self.write(self.c.paint(f"  {title}", "bright_cyan", "bold"))
        if subtitle:
            for line in _wrap(subtitle, self.width - 4):
                self.write(self.c.paint(f"  {line}", "cyan"))
        self.write(self.c.paint("=" * self.width, "bright_cyan"))

    def section(self, title: str) -> None:
        self.write()
        bar = self._glyphs.h
        self.write(self.c.paint(f"{bar*2} {title} " + bar * max(0, self.width - len(title) - 4), "blue"))

    @contextmanager
    def node(self, name: str, *, kind: str = "agent", attempt: int | None = None,
             budget: int | None = None, note: str = ""):
        """Frame one pipeline node: header, body, elapsed footer."""
        run = _NodeRun(name=name, started=time.perf_counter(), attempt=attempt, budget=budget)
        self._stack.append(run)
        marker = {"agent": "AGENT", "engine": "ENGINE", "gate": "GATE", "io": "I/O"}.get(kind, kind.upper())
        style = {"agent": "magenta", "engine": "cyan", "gate": "yellow"}.get(kind, "white")
        attempt_text = f"  attempt {attempt}/{budget}" if attempt and budget else ""
        header = f"{self._glyphs.play} {marker:<6} {name}{attempt_text}"
        self.write()
        self.write(self.c.paint(self._glyphs.h * self.width, style))
        self.write(self.c.paint(header, style, "bold") + (self.c.paint(f"   {note}", "grey") if note else ""))
        self.write(self.c.paint(self._glyphs.h * self.width, style))
        try:
            yield self
        finally:
            self._stack.pop()
            elapsed = time.perf_counter() - run.started
            self.write(self.c.paint(f"  {self._glyphs.branch} {name} finished in {elapsed:.1f}s", "grey"))

    # ------------------------------------------------------------------ #
    # content                                                             #
    # ------------------------------------------------------------------ #
    def note(self, text: str, *, indent: int = 2) -> None:
        for line in _wrap(text, self.width - indent):
            self.write(" " * indent + self.c.paint(line, "grey"))

    def info(self, text: str, *, indent: int = 2) -> None:
        for line in _wrap(text, self.width - indent):
            self.write(" " * indent + line)

    def good(self, text: str, *, indent: int = 2) -> None:
        self.write(" " * indent + self.c.paint(text, "green"))

    def warn(self, text: str, *, indent: int = 2) -> None:
        for line in _wrap(text, self.width - indent - 2):
            self.write(" " * indent + self.c.paint("! " + line, "yellow"))

    def bad(self, text: str, *, indent: int = 2) -> None:
        for line in _wrap(text, self.width - indent - 2):
            self.write(" " * indent + self.c.paint("x " + line, "bright_red"))

    def bullets(self, items: Iterable[Any], *, indent: int = 4, style: str = "", limit: int = 0) -> None:
        items = [str(x) for x in items if str(x).strip()]
        shown = items[:limit] if limit else items
        for item in shown:
            wrapped = _wrap(item, self.width - indent - 2)
            for i, line in enumerate(wrapped):
                prefix = "- " if i == 0 else "  "
                text = " " * indent + prefix + line
                self.write(self.c.paint(text, style) if style else text)
        if limit and len(items) > limit:
            self.write(" " * indent + self.c.paint(f"... {len(items) - limit} more", "grey"))

    def kv(self, pairs: Sequence[tuple[str, Any]], *, indent: int = 2) -> None:
        if not pairs:
            return
        key_width = max(len(str(k)) for k, _ in pairs)
        for key, value in pairs:
            self.write(
                " " * indent
                + self.c.paint(f"{str(key):<{key_width}}", "grey")
                + "  "
                + ("-" if value is None else str(value))
            )

    def table(self, headers: Sequence[str], rows: Sequence[Sequence[Any]], *,
              indent: int = 2, title: str = "", limit: int = 0) -> None:
        rows = [["-" if c is None else str(c) for c in row] for row in rows]
        if title:
            self.write(" " * indent + self.c.paint(title, "bold"))
        if not rows:
            self.write(" " * (indent + 2) + self.c.paint("(none)", "grey"))
            return
        shown = rows[:limit] if limit else rows
        widths = [len(str(h)) for h in headers]
        for row in shown:
            for i, cell in enumerate(row[: len(widths)]):
                widths[i] = max(widths[i], len(_ANSI.sub("", cell)))
        # Keep the table inside the terminal by trimming the widest column.
        budget = self.width - indent - 2 * len(widths)
        while sum(widths) > budget and max(widths) > 8:
            widths[widths.index(max(widths))] -= 1
        head = "  ".join(str(h).ljust(w) for h, w in zip(headers, widths))
        self.write(" " * indent + self.c.paint(head, "bold", "grey"))
        self.write(" " * indent + self.c.paint("  ".join("-" * w for w in widths), "grey"))
        for row in shown:
            cells = []
            for cell, w in zip(row, widths):
                visible = _ANSI.sub("", cell)
                if len(visible) > w:
                    cell = visible[: max(0, w - 1)] + self._glyphs.ellipsis[:1]
                    cells.append(cell.ljust(w))
                else:
                    cells.append(cell + " " * (w - len(visible)))
            self.write(" " * indent + "  ".join(cells))
        if limit and len(rows) > limit:
            self.write(" " * indent + self.c.paint(f"... {len(rows) - limit} more rows", "grey"))

    def json_block(self, title: str, obj: Any, *, indent: int = 2, min_verbosity: int = VERBOSITY_FULL) -> None:
        if self.verbosity < min_verbosity:
            return
        self.write(" " * indent + self.c.paint(title, "grey"))
        text = obj if isinstance(obj, str) else json.dumps(_plain(obj), indent=2, default=str)
        for line in text.splitlines():
            self.write(" " * (indent + 2) + self.c.paint(line, "grey"))

    # ------------------------------------------------------------------ #
    # the agent-call view -- the reason this package exists               #
    # ------------------------------------------------------------------ #
    def llm_call(self, node: str, system: str, human: str, output: Any, elapsed: float,
                 *, context_labels: Sequence[str] = (), retry_errors: Sequence[str] = ()) -> None:
        self._llm_calls += 1
        self._elapsed_llm += elapsed
        if self.verbosity < VERBOSITY_NORMAL:
            return
        sys_lines = system.count("\n") + 1
        hum_lines = human.count("\n") + 1
        self.write(
            "  " + self.c.paint(f"IN  {self._glyphs.arrow_in}", "cyan", "bold") + "  "
            + (", ".join(context_labels) if context_labels else "prompt")
            + self.c.paint(
                f"   [system {sys_lines} lines / {len(system)} chars"
                f" | input {hum_lines} lines / {len(human)} chars]",
                "grey",
            )
        )
        if retry_errors:
            self.write("  " + self.c.paint("        repairs requested:", "yellow"))
            self.bullets(retry_errors, indent=10, style="yellow", limit=12)
        if self.verbosity >= VERBOSITY_FULL:
            self.json_block("SYSTEM PROMPT", system, indent=6, min_verbosity=VERBOSITY_FULL)
            self.json_block("INPUT MESSAGE", human, indent=6, min_verbosity=VERBOSITY_FULL)
        self.write(
            "  " + self.c.paint(f"OUT {self._glyphs.arrow_out}", "magenta", "bold") + "  "
            + type(output).__name__
            + self.c.paint(f"   [{elapsed:.1f}s]", "grey")
        )

    def gate(self, name: str, errors: Sequence[str], warnings: Sequence[str] = (),
             repairs: Sequence[str] = (), auto_repairs: Sequence[str] = ()) -> None:
        verdict = self.status("fail" if errors else "pass")
        self.write("  " + self.c.paint("GATE  ", "yellow", "bold") + f"{name}: {verdict}"
                   + self.c.paint(f"   {len(errors)} error(s), {len(warnings)} warning(s)", "grey"))
        if auto_repairs:
            self.write("  " + self.c.paint("        auto-repaired:", "green"))
            self.bullets(auto_repairs, indent=10, style="green", limit=10)
        if errors:
            self.write("  " + self.c.paint("        blocking:", "bright_red"))
            self.bullets(errors, indent=10, style="bright_red", limit=15)
        if repairs and self.verbosity >= VERBOSITY_NORMAL:
            self.write("  " + self.c.paint("        how to fix:", "cyan"))
            self.bullets(repairs, indent=10, style="cyan", limit=15)
        if warnings and self.verbosity >= VERBOSITY_NORMAL:
            self.write("  " + self.c.paint("        advisory:", "yellow"))
            self.bullets(warnings, indent=10, style="yellow", limit=8)

    @property
    def stats(self) -> dict[str, Any]:
        return {"llm_calls": self._llm_calls, "llm_seconds": round(self._elapsed_llm, 1)}


# --------------------------------------------------------------------------- #
# helpers                                                                      #
# --------------------------------------------------------------------------- #
def _wrap(text: str, width: int) -> list[str]:
    """Wrap on whitespace without importing textwrap's paragraph semantics."""
    width = max(20, width)
    out: list[str] = []
    for raw in str(text).splitlines() or [""]:
        line = ""
        for word in raw.split(" "):
            if not line:
                line = word
            elif len(line) + 1 + len(word) <= width:
                line += " " + word
            else:
                out.append(line)
                line = word
        out.append(line)
    return out or [""]


def _plain(obj: Any) -> Any:
    if hasattr(obj, "model_dump"):
        return obj.model_dump()
    if isinstance(obj, dict):
        return {k: _plain(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_plain(x) for x in obj]
    return obj


# --------------------------------------------------------------------------- #
# module-level singleton                                                       #
# --------------------------------------------------------------------------- #
_TRACER: Tracer | None = None


def get_tracer() -> Tracer:
    global _TRACER
    if _TRACER is None:
        _TRACER = Tracer()
    return _TRACER


def configure(*, verbosity: int = VERBOSITY_NORMAL, colour: bool = True,
              log_path: Path | None = None, width: int = 100) -> Tracer:
    """Install a fresh tracer.  Called once per problem by the CLI."""
    global _TRACER
    if _TRACER is not None:
        _TRACER.close()
    _TRACER = Tracer(verbosity=verbosity, colour=colour, log_path=log_path, width=width)
    return _TRACER
