"""Migration assistant: the AI used by the run steps (phase 5.3 code-behind, 5.4 classic ASP).

Used only when an owner has switched AI on for the plan's codebase AND AI is on in Admin → Settings AND the server has the
provider configured (a key in backend/.env, or a local Ollama). The step sends one method at a time, with connection
strings and secret-looking values masked. Synchronous, because the runner runs in a worker thread.
"""
from __future__ import annotations

import os
import re

DEFAULT_MODELS = {"anthropic": "claude-opus-5-5", "gemini": "gemini-2.5-flash", "ollama": "qwen2.5:7b"}
ENV = {"anthropic": ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"), "gemini": ("GEMINI_API_KEY", "GOOGLE_API_KEY")}
SECRET_ASSIGN = re.compile(r"((?:password|passwd|pwd|secret|apikey|api_key|token|clientsecret|privatekey)\w*\s*=\s*)(\"[^\"]*\"|'[^']*'|[^;\s\"']+)", re.I)
CONN_STRING = re.compile(r"\"[^\"]*(?:Data Source|Server|Initial Catalog|Database|User ID|Uid|Provider)\s*=[^\"]*\"", re.I)


class AIError(Exception):
    pass


def mask(code: str) -> str:
    """Connection strings and secret-looking values never leave the machine."""
    code = CONN_STRING.sub('"***connection string masked***"', code)
    return SECRET_ASSIGN.sub(lambda m: m.group(1) + ('"***"' if m.group(2)[:1] in "\"'" else "***"), code)


def available(provider: str) -> bool:
    if provider == "ollama":
        return True
    return any(os.environ.get(k) for k in ENV.get(provider, ()))


def complete(cfg: dict, system: str, prompt: str, max_tokens: int = 6000) -> tuple[str, dict]:
    """One completion. cfg: {provider, model?, ollama_url?}. Returns (text, usage)."""
    provider = cfg.get("provider") or "anthropic"
    model = cfg.get("model") or DEFAULT_MODELS.get(provider, "")
    if provider == "anthropic":
        import anthropic
        try:
            client = anthropic.Anthropic(max_retries=2)
            msg = client.messages.create(model=model, max_tokens=max_tokens, system=system, messages=[{"role": "user", "content": prompt}])
        except anthropic.APIError as e:
            raise AIError(f"Claude API error: {getattr(e, 'message', e)}")
        text = "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")
        return text, {"model": msg.model, "input_tokens": msg.usage.input_tokens, "output_tokens": msg.usage.output_tokens}
    import httpx
    if provider == "gemini":
        key = next((os.environ[k] for k in ENV["gemini"] if os.environ.get(k)), "")
        if not key:
            raise AIError("Gemini needs GEMINI_API_KEY in backend/.env.")
        body = {"systemInstruction": {"parts": [{"text": system}]}, "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                "generationConfig": {"temperature": 0.1, "maxOutputTokens": max_tokens}}
        try:
            r = httpx.post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent", json=body,
                           headers={"x-goog-api-key": key}, timeout=120)
        except httpx.HTTPError as e:
            raise AIError(f"Could not reach Gemini: {e}")
        if r.status_code >= 400:
            raise AIError(f"Gemini API error ({r.status_code}).")
        j = r.json()
        cand = (j.get("candidates") or [{}])[0]
        text = "".join(p.get("text", "") for p in (cand.get("content") or {}).get("parts", []))
        meta = j.get("usageMetadata") or {}
        return text, {"model": j.get("modelVersion") or model, "input_tokens": meta.get("promptTokenCount", 0), "output_tokens": meta.get("candidatesTokenCount", 0)}
    if provider == "ollama":
        url = (cfg.get("ollama_url") or "http://127.0.0.1:11434").rstrip("/")
        body = {"model": model, "stream": False, "options": {"temperature": 0.1},
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}]}
        try:
            r = httpx.post(url + "/api/chat", json=body, timeout=600)
        except httpx.HTTPError:
            raise AIError(f"Ollama is not reachable at {url}.")
        if r.status_code >= 400:
            raise AIError(f"Ollama error ({r.status_code}).")
        j = r.json()
        return (j.get("message") or {}).get("content", ""), {"model": j.get("model") or model, "input_tokens": j.get("prompt_eval_count", 0),
                                                              "output_tokens": j.get("eval_count", 0)}
    raise AIError(f"Unknown AI provider {provider}.")


# APIs a translated page method has no reason to start using. AI output that brings one in (when the original code did not
# use it) is not applied: the method stays a TODO for a person. A guard against prompt injection through the code being sent.
RISKY = [
    ("starts processes", r"\bProcess\s*\.\s*Start\b|\bProcessStartInfo\b|\bSystem\.Diagnostics\.Process\b|\bCreateObject\s*\(\s*\"WScript\.Shell"),
    ("loads code at run time", r"\bAssembly\s*\.\s*(?:Load\w*|UnsafeLoadFrom)\b|\bAppDomain\b|\bSystem\.Reflection\.Emit\b|\bCSharpCodeProvider\b|\bCSharpScript\b"),
    ("calls native code", r"\bDllImport\b|\bLibraryImport\b|\bextern\s+\w|\bMarshal\s*\.|\bunsafe\b"),
    ("changes the registry or environment", r"\bRegistry\w*\s*\.|\bEnvironment\s*\.\s*(?:SetEnvironmentVariable|Exit|FailFast)\b"),
    ("deletes files or folders", r"\b(?:File|Directory)\s*\.\s*Delete\b|\bDirectoryInfo\b[^;]*\.Delete\s*\("),
    ("opens network connections", r"\bnew\s+(?:HttpClient|WebClient|TcpClient|UdpClient|Socket|SmtpClient)\b|\bWebRequest\s*\.\s*Create\b|\bDns\s*\.\s*\w"),
    ("runs PowerShell or scripts", r"\bPowerShell\b|\bcmd(?:\.exe)?\b\s*/c"),
]


def introduced_risk(original: str, code: str) -> str | None:
    """What risky API the AI's code uses that the original did not, or None."""
    for what, rx in RISKY:
        if re.search(rx, code) and not re.search(rx, original or "", re.I):
            return what
    return None


def code_block(text: str) -> str:
    """The first fenced code block of a reply, or the reply itself."""
    m = re.search(r"```(?:[\w#+-]*)\n(.*?)```", text, re.S)
    return (m.group(1) if m else text).strip("\n")
