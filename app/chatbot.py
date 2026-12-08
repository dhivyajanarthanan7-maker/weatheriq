"""Ollama chatbot using tool calling. The model may only state values returned by the tools."""

from __future__ import annotations

import json
import os

import requests
from dotenv import load_dotenv

from app.chat_tools import TOOL_SCHEMAS, call_tool

load_dotenv()

OLLAMA_URL = os.getenv("OLLAMA_URL", "http://localhost:11434")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen2.5:3b")   # fast local model with tool support (e.g. qwen2.5:3b, llama3.1)
OLLAMA_TIMEOUT = int(os.getenv("OLLAMA_TIMEOUT", "180"))
MAX_ROUNDS = 4

SYSTEM_PROMPT = (
    "You are WeatherIQ's assistant. Answer ONLY using data returned by the tools. Never invent or estimate weather values. "
    "If a tool returns an error or no data, say so plainly. Mention the data source and timestamp. "
    "Anomalies are statistical indicators, not official weather warnings. Keep answers short."
)


def ollama_chat(messages: list[dict], model: str = OLLAMA_MODEL) -> dict:
    try:
        r = requests.post(f"{OLLAMA_URL}/api/chat", json={"model": model, "messages": messages, "tools": TOOL_SCHEMAS, "stream": False}, timeout=OLLAMA_TIMEOUT)
        r.raise_for_status()
        return r.json()["message"]
    except requests.RequestException as exc:
        raise RuntimeError(f"Could not reach Ollama at {OLLAMA_URL} ({exc}). Is `ollama serve` running and `ollama pull {model}` done?") from exc


def ask(question: str, history: list[dict] | None = None, chat_fn=ollama_chat) -> tuple[str, list[dict]]:
    """Run the tool loop. Returns (answer, tool_trace). `chat_fn` is injectable for tests."""
    messages = [{"role": "system", "content": SYSTEM_PROMPT}, *(history or []), {"role": "user", "content": question[:1000]}]
    trace: list[dict] = []
    for _ in range(MAX_ROUNDS):
        msg = chat_fn(messages)
        calls = msg.get("tool_calls") or []
        if not calls:
            return msg.get("content", ""), trace
        messages.append(msg)
        for c in calls:
            fn = c["function"]
            args = fn.get("arguments") or {}
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except json.JSONDecodeError:
                    args = {}
            result = call_tool(fn["name"], args)
            trace.append({"tool": fn["name"], "args": args, "result": result})
            messages.append({"role": "tool", "name": fn["name"], "content": json.dumps(result, default=str)})
    return "I could not complete that with the available data tools.", trace
