from __future__ import annotations

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse

from chat_backend.models import CreateSessionResponse, SendMessageRequest, SendMessageResponse
from chat_backend.runtime import HydraulicChatRuntime, stream_events


app = FastAPI(title="Hydraulic Design Chat", version="0.1.0")
runtime = HydraulicChatRuntime()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/api/sessions", response_model=CreateSessionResponse)
def create_session() -> CreateSessionResponse:
    return runtime.create_session()


@app.get("/api/sessions/{session_id}", response_model=CreateSessionResponse)
def get_session(session_id: str) -> CreateSessionResponse:
    try:
        return runtime.snapshot(session_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Session not found.") from exc


@app.post("/api/sessions/{session_id}/messages", response_model=SendMessageResponse)
def send_message(session_id: str, payload: SendMessageRequest) -> SendMessageResponse:
    try:
        route = runtime.send_message(
            session_id,
            content=payload.content,
            clarification_answers=payload.clarification_answers,
        )
        status = runtime.snapshot(session_id).status
        return SendMessageResponse(session_id=session_id, status=status, route=route)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Session not found.") from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.get("/api/sessions/{session_id}/events")
def session_events(session_id: str, after: int = Query(default=0, ge=0)) -> StreamingResponse:
    try:
        runtime.snapshot(session_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Session not found.") from exc
    return StreamingResponse(
        stream_events(runtime, session_id, after=after),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )

