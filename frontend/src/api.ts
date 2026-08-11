import type { ClarificationAnswer, SessionSnapshot } from "./types";

export async function createSession(): Promise<SessionSnapshot> {
  const response = await fetch("/api/sessions", { method: "POST" });
  if (!response.ok) throw new Error(await response.text());
  return response.json();
}

export async function getSession(sessionId: string): Promise<SessionSnapshot> {
  const response = await fetch(`/api/sessions/${sessionId}`);
  if (!response.ok) throw new Error(await response.text());
  return response.json();
}

export async function sendMessage(
  sessionId: string,
  content: string,
  clarificationAnswers: ClarificationAnswer[] = []
): Promise<void> {
  const response = await fetch(`/api/sessions/${sessionId}/messages`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ content, clarification_answers: clarificationAnswers })
  });
  if (!response.ok) throw new Error(await response.text());
}

