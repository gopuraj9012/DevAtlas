"""Ask the codebase: retrieval over the stored code map, then a grounded answer from Claude.

Retrieval (no embeddings, no source code):
  1. score every method, view and KB doc of the codebase against the question
     (names split on camelCase, signatures, routes, view paths, tables touched)
  2. walk the graph from the best hits: front-end callers -> action -> calls
     (service -> repository) -> data access, plus the views an action returns
     and, more shallowly, who calls the hits
  3. hand Claude a compact, numbered context pack (n1..nN) of those nodes

Claude answers only from that pack and points at nodes by id, so every step in
the answer is a real method, view or doc with a file and line. Only names,
signatures, file paths, line numbers, table names and KB excerpts are sent;
method bodies are never stored, so they can never be sent.

Without an API key (or with AI switched off) the same retrieval still returns
the chain it found, without the prose.
"""
from __future__ import annotations

import json
import os
import re
from collections import deque

MODEL = "claude-opus-5-5"
MAX_NODES = 60
MAX_SEEDS = 8

STOP = set("""a an the of to in on at for from by with and or is are was were be been do does did what which who whom whose where when
why how that this these those it its we our you your they their i me my can could should would will shall may might must about into
than then there here any all some each every not no yes if else via per as up out over under show tell find give list explain
happen happens happening when user users code codebase method methods class classes call calls called get gets""".split())
INTENT = {
    "write": {"write", "writes", "writing", "save", "saves", "saving", "insert", "inserts", "update", "updates", "delete", "deletes", "store", "stores", "persist"},
    "read": {"read", "reads", "load", "loads", "query", "queries", "fetch", "select"},
    "form": {"submit", "submits", "post", "posts", "form", "button", "click", "clicks"},
    "ajax": {"ajax", "fetch", "javascript", "js", "api"},
}

SYSTEM = """You are DevAtlas, an assistant that explains a .NET codebase to engineers who are new to it.

You are given a CONTEXT PACK: numbered nodes (n1, n2, ...) taken from a static code map of the codebase - methods with their file, line, signature, HTTP route, callers, callees, the views they return and the database tables or stored procedures they touch; views and scripts with the links, forms and AJAX calls in them; and knowledge-base articles. You never see method bodies.

Rules:
- Answer only from the context pack. If the pack does not contain enough to answer, say what is missing and which part of the code you would look at next. Never invent class, method, file, table or route names.
- Cite nodes inline as [n3]. Every claim about the code must cite at least one node.
- When the question is about a flow ("what happens when...", "where do we write to..."), fill `chain` with the ordered path through the code, one step per node: front end (view, form, script) -> controller action or page handler -> services / business logic -> repository / data access -> table or stored procedure. Each step says in one sentence what that node does in this flow.
- Edges in the pack carry a confidence (exact, interface, likely, ambiguous). If the path depends on a likely or ambiguous edge, say so.
- Keep `answer` short: a direct answer first, then the key details. Plain language, no filler.
- `follow_ups`: up to three short questions the engineer is likely to ask next, answerable from this codebase."""

ANSWER_SCHEMA = {
    "type": "object",
    "properties": {
        "answer": {"type": "string"},
        "chain": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"node": {"type": "string"}, "step": {"type": "string"}},
                "required": ["node", "step"],
                "additionalProperties": False,
            },
        },
        "related": {"type": "array", "items": {"type": "string"}},
        "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
        "follow_ups": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["answer", "chain", "related", "confidence", "follow_ups"],
    "additionalProperties": False,
}


# ---------------------------------------------------------------- retrieval

def _words(text: str) -> list[str]:
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text or "")
    text = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1 \2", text)
    return [w for w in re.split(r"[^A-Za-z0-9]+", text.lower()) if w]


def _stem(w: str) -> str:
    for suf in ("ings", "ing", "ies", "es", "s", "ed"):
        if len(w) > len(suf) + 2 and w.endswith(suf):
            return w[: -len(suf)] + ("y" if suf == "ies" else "")
    return w


def question_terms(q: str) -> tuple[set[str], set[str]]:
    words = _words(q)
    intents = {k for k, vs in INTENT.items() if vs & set(words)}
    terms = {_stem(w) for w in words if w not in STOP and len(w) > 1}
    # quoted or code-looking tokens count fully, e.g. "usp_SaveOrder", HomeController.Contact
    for tok in re.findall(r"[A-Za-z_][\w.]{2,}", q):
        if any(c.isupper() for c in tok[1:]) or "_" in tok or "." in tok:
            terms |= {_stem(w) for w in _words(tok)}
    return terms, intents


def _score(text_words: list[str], terms: set[str], weight: float) -> float:
    if not terms:
        return 0.0
    stems = {_stem(w) for w in text_words}
    hits = terms & stems
    return weight * len(hits) / (1 + 0.15 * max(0, len(stems) - 6))


class CodeGraph:
    """In-memory view of one stored codebase."""

    def __init__(self, types: list[dict], views: list[dict], articles: list[dict]):
        self.types = {t["id"]: t for t in types}
        self.members: dict[str, tuple[dict, dict]] = {}
        for t in types:
            for m in t["members"]:
                if m.get("kind") in ("method", "constructor", "property"):
                    self.members[m["id"]] = (t, m)
        self.views = {v["path"]: v for v in views}
        self.articles = articles
        self.tables: dict[str, list[tuple[str, str]]] = {}
        for mid, (_, m) in self.members.items():
            for d in m.get("data_access", []):
                self.tables.setdefault(d["target"].lower(), []).append((mid, d["kind"]))

    # ---- scoring
    def seeds(self, q: str) -> list[tuple[str, str, float]]:
        terms, intents = question_terms(q)
        scored: list[tuple[str, str, float]] = []
        for mid, (t, m) in self.members.items():
            s = _score(_words(m["name"]), terms, 10) + _score(_words(t["name"]), terms, 5)
            s += _score(_words(m.get("signature", "")), terms, 2)
            if m.get("http"):
                s += _score(_words(" ".join(m["http"].get("routes", []))), terms, 4)
            data = m.get("data_access", [])
            if data:
                s += _score(_words(" ".join(d["target"] for d in data)), terms, 9)
                if "write" in intents and any(d["kind"] in ("write", "proc") for d in data):
                    s += 3 * (1 if _score(_words(" ".join(d["target"] for d in data)), terms, 1) else 0.2)
            if "form" in intents and m.get("is_action") and "POST" in (m.get("http") or {}).get("verbs", []):
                s += 2
            if m.get("kind") == "property":
                s *= 0.4
            if s > 0:
                scored.append(("member", mid, s))
        for path, v in self.views.items():
            s = _score(_words(path.rsplit("/", 1)[-1]), terms, 7) + _score(_words(path), terms, 1.5)
            if "form" in intents and any(ln["kind"] == "form" for ln in v.get("links", [])):
                s += 1.5 if s else 0
            if "ajax" in intents and any(ln["kind"] in ("ajax", "fetch", "page_method") for ln in v.get("links", [])):
                s += 1.5 if s else 0
            if s > 0:
                scored.append(("view", path, s))
        for a in self.articles:
            s = _score(_words(a["title"]), terms, 4) + _score(_words(a.get("summary", "")), terms, 2) + _score(_words(a.get("source_md", "")[:4000]), terms, 0.8)
            if s > 0:
                scored.append(("doc", a["slug"], s))
        scored.sort(key=lambda x: -x[2])
        return scored

    # ---- graph walk
    def collect(self, q: str) -> list[tuple[str, str]]:
        seeds = self.seeds(q)
        order: list[tuple[str, str]] = []
        seen: set[tuple[str, str]] = set()

        def add(kind: str, key: str) -> bool:
            if (kind, key) in seen or len(order) >= MAX_NODES:
                return False
            if kind == "member" and key not in self.members:
                return False
            if kind == "view" and key not in self.views:
                return False
            seen.add((kind, key))
            order.append((kind, key))
            return True

        code_seeds = [s for s in seeds if s[0] != "doc"][:MAX_SEEDS]
        top = code_seeds[0][2] if code_seeds else 0
        queue: deque = deque()
        for kind, key, sc in code_seeds:
            if sc >= top * 0.35 and add(kind, key):
                queue.append((kind, key, 0, "both"))
        while queue and len(order) < MAX_NODES:
            kind, key, depth, direction = queue.popleft()
            if kind == "view":
                v = self.views[key]
                for ln in v.get("links", [])[:15]:
                    for tg in ln.get("targets", [])[:3]:
                        if add("member", tg):
                            queue.append(("member", tg, depth + 1, "down"))
                for r in v.get("rendered_by", [])[:3]:
                    if add("member", r["id"]):
                        queue.append(("member", r["id"], depth + 1, "down"))
                continue
            _, m = self.members[key]
            if direction in ("both", "down") and depth < 5:
                for c in m.get("calls", [])[:20]:
                    for tg in c.get("targets", [])[:3]:
                        if tg in self.members and add("member", tg):
                            queue.append(("member", tg, depth + 1, "down"))
                for r in m.get("results", []):
                    if r.get("view") and add("view", r["view"]):
                        pass
                    for tg in r.get("targets", []) or []:
                        if add("member", tg):
                            queue.append(("member", tg, depth + 1, "down"))
            if direction in ("both", "up") and depth < 3:
                for c in m.get("ui_callers", [])[:6]:
                    if c.get("view") and add("view", c["view"]):
                        pass
                for c in m.get("called_by", [])[:6]:
                    if add("member", c["id"]):
                        queue.append(("member", c["id"], depth + 1, "up"))
        # table questions: every writer/reader of a named table
        terms, intents = question_terms(q)
        for table, users in self.tables.items():
            if _stem(table) in terms or table in terms:
                for mid, k in users:
                    if "write" not in intents or k in ("write", "proc"):
                        if add("member", mid):
                            for c in self.members[mid][1].get("called_by", [])[:4]:
                                add("member", c["id"])
        for kind, key, _ in [s for s in seeds if s[0] == "doc"][:3]:
            add("doc", key)
        return order

    # ---- context pack
    def pack(self, q: str) -> tuple[str, dict[str, dict]]:
        nodes = self.collect(q)
        ids = {nk: f"n{i + 1}" for i, nk in enumerate(nodes)}
        refs: dict[str, dict] = {}
        lines = []

        def ref(kind: str, key: str) -> str:
            return ids.get((kind, key)) or (_short(key) if kind == "member" else key.rsplit("/", 1)[-1])

        for (kind, key), nid in ids.items():
            if kind == "member":
                t, m = self.members[key]
                refs[nid] = {"kind": "method" if m["kind"] != "property" else "property", "id": key, "type": t["id"], "label": f"{t['name']}.{m['name']}",
                             "file": t["file"], "line": m.get("line"), "layer": t["layer"]}
                entry = {"node": nid, "kind": m["kind"], "name": f"{t['name']}.{m['name']}", "layer": t["layer"], "file": f"{t['file']}:{m.get('line')}",
                         "signature": m.get("signature")}
                if m.get("http"):
                    entry["http"] = f"{' '.join(m['http'].get('verbs') or ['ANY'])} {', '.join(m['http'].get('routes', [])[:2])}"
                if m.get("results"):
                    entry["returns"] = [f"{r['kind']} {ref('view', r['view']) if r.get('view') else (', '.join(ref('member', x) for x in r.get('targets') or []) or r.get('target_label') or '')}".strip()
                                        for r in m["results"]][:4]
                if m.get("calls"):
                    entry["calls"] = [f"{', '.join(ref('member', x) for x in c['targets'][:2])} ({c['confidence']}, line {c['line']})" for c in m["calls"] if c["targets"]][:10]
                if m.get("called_by"):
                    entry["called_by"] = [f"{ref('member', c['id'])} ({c['confidence']})" for c in m["called_by"]][:8]
                if m.get("ui_callers"):
                    entry["front_end"] = [f"{c.get('ui_kind')} in {ref('view', c['view'])} line {c['line']}" for c in m["ui_callers"]][:8]
                if m.get("data_access"):
                    entry["data"] = [f"{d['kind']} {d['target']} ({d['via']}, line {d['line']})" for d in m["data_access"]][:10]
                lines.append(json.dumps(entry, ensure_ascii=False))
            elif kind == "view":
                v = self.views[key]
                refs[nid] = {"kind": "view", "id": key, "label": v["name"], "file": key, "line": None, "layer": "View"}
                entry = {"node": nid, "kind": v["kind"], "path": key}
                if v.get("layout_resolved") or v.get("layout"):
                    entry["layout"] = (v.get("layout_resolved") or v.get("layout")).rsplit("/", 1)[-1]
                if v.get("code_behind_type"):
                    entry["code_behind"] = v["code_behind_type"].rsplit(".", 1)[-1]
                entry["links"] = [f"{ln['kind']} {ln.get('url') or ((ln.get('controller') or '') + '/' + (ln.get('action') or '')) if ln.get('action') or ln.get('url') else ln.get('method') or ''} line {ln['line']} -> "
                                  f"{', '.join(ref('member', x) for x in ln.get('targets', [])[:2]) or 'unmatched'}" for ln in v.get("links", [])][:12]
                if v.get("events"):
                    entry["events"] = [f"{e['control'] or e['control_type']} {e['event']} -> {e['handler']}" for e in v["events"]][:10]
                lines.append(json.dumps(entry, ensure_ascii=False))
            else:
                a = next(x for x in self.articles if x["slug"] == key)
                refs[nid] = {"kind": "doc", "id": key, "label": a["title"], "file": None, "line": None, "layer": "Doc"}
                body = re.sub(r"\s+", " ", a.get("source_md", ""))[:1200]
                lines.append(json.dumps({"node": nid, "kind": "kb_article", "title": a["title"], "summary": a.get("summary", ""), "excerpt": body}, ensure_ascii=False))
        return "\n".join(lines), refs

    # ---- answer without AI
    def plain_chain(self, refs: dict[str, dict]) -> list[dict]:
        """The no-AI fallback: follow one real path from the front end down to data access."""
        by_id = {r["id"]: nid for nid, r in refs.items()}

        def reaches_data(mid: str, depth: int = 0, seen: frozenset = frozenset()) -> bool:
            if mid not in self.members or mid in seen or depth > 5:
                return False
            m = self.members[mid][1]
            if m.get("data_access"):
                return True
            return any(reaches_data(x, depth + 1, seen | {mid}) for c in m.get("calls", []) for x in c.get("targets", [])[:3])

        def walk(seed: str) -> list[str]:
            path: list[str] = []
            sm = self.members[refs[seed]["id"]][1]
            fe = next((by_id[c["view"]] for c in sm.get("ui_callers", []) if c.get("view") in by_id and c.get("ui_kind") == "form"), None) \
                or next((by_id[c["view"]] for c in sm.get("ui_callers", []) if c.get("view") in by_id), None)
            if fe:
                path.append(fe)
            cur, visited = seed, set(path)
            while cur and cur not in visited and len(path) < 9:
                path.append(cur)
                visited.add(cur)
                m = self.members[refs[cur]["id"]][1]
                nxt = [by_id[x] for c in m.get("calls", []) for x in c.get("targets", []) if x in by_id and by_id[x] not in visited]
                depth_rank = {"DAL": 0, "BAL": 1, "Service": 2}
                nxt.sort(key=lambda n: (not reaches_data(refs[n]["id"]), refs[n]["layer"] == "Interface", depth_rank.get(refs[n]["layer"], 3), int(n[1:])))
                cur = nxt[0] if nxt else None
            return path

        seeds = [nid for nid, r in refs.items() if r["kind"] in ("method", "property")][:5]
        candidates = [walk(s) for s in seeds]
        best = max(candidates, key=lambda p: (any(self.members[refs[n]["id"]][1].get("data_access") for n in p if refs[n]["kind"] != "view"), len(p)), default=[])
        if best:
            path = best
            if len(path) >= 2:
                out = []
                for i, nid in enumerate(path):
                    r = refs[nid]
                    if r["kind"] == "view":
                        nxt = refs[path[i + 1]] if i + 1 < len(path) else None
                        caller = next((c for c in self.members[nxt["id"]][1].get("ui_callers", []) if c.get("view") == r["id"]), None) if nxt and nxt["kind"] != "view" else None
                        if caller:
                            how = (caller.get("ui_kind") or "link").replace("actionlink", "link")
                            step = f"The {how} on line {caller.get('line')} of {r['label']} calls {nxt['label']}."
                        else:
                            step = f"{r['label']} is the page the user sees."
                        out.append({"node": nid, "step": step})
                        continue
                    m = self.members[r["id"]][1]
                    step = f"{r['label']} runs ({r['layer'].lower()})."
                    data = m.get("data_access", [])
                    if data:
                        step += " Data access: " + ", ".join(f"{d['kind']} {d['target']}" for d in data[:4]) + "."
                    views = [x["view"] for x in m.get("results", []) if x.get("view")]
                    if views:
                        step += " Returns the view " + ", ".join(v.split("/")[-1] for v in views[:2]) + "."
                    out.append({"node": nid, "step": step})
                    for v in views[:1]:
                        if v in by_id and by_id[v] not in path:
                            out.append({"node": by_id[v], "step": f"{refs[by_id[v]]['label']} is rendered back to the user."})
                return out
        rank = {"View": 0, "Razor page": 1, "Web Forms page": 1, "Controller": 2, "Service": 3, "BAL": 4, "Other": 5, "Infrastructure": 6, "DAL": 7, "Model": 8, "Interface": 9}
        code = [(nid, r) for nid, r in refs.items() if r["kind"] != "doc"]
        code.sort(key=lambda x: (rank.get(x[1]["layer"], 5), int(x[0][1:])))
        out = []
        for nid, r in code[:12]:
            what = {"View": "front end", "Controller": "controller action"}.get(r["layer"], r["layer"].lower())
            out.append({"node": nid, "step": f"{r['label']} ({what})"})
        return out


def _short(mid: str) -> str:
    head = mid.split("(")[0].split(".")
    return ".".join(head[-2:]) if len(head) >= 2 else mid


# ---------------------------------------------------------------- Claude

PROVIDERS: dict[str, dict] = {
    "anthropic": {"label": "Claude (Anthropic)", "model": MODEL, "env": ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"), "user_key": True},
    "gemini": {"label": "Gemini (Google)", "model": "gemini-2.5-flash", "env": ("GEMINI_API_KEY", "GOOGLE_API_KEY"), "user_key": True},
    "ollama": {"label": "Ollama (local model)", "model": "qwen2.5:7b", "env": (), "user_key": False},
}
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
MODEL_RX = re.compile(r"^[A-Za-z0-9._:/-]{1,80}$")
JSON_RULE = "\n\nReply with one JSON object only, no prose around it, matching this JSON schema:\n" + json.dumps(ANSWER_SCHEMA)


def ai_available(provider: str = "anthropic") -> bool:
    """Whether the server itself can answer with this provider (a key in backend/.env, or a configured Ollama)."""
    if provider == "ollama":
        return True
    return any(os.environ.get(k) for k in PROVIDERS.get(provider, {}).get("env", ()))


def _messages(question: str, pack: str, codebase: str, history: list[dict]) -> list[dict]:
    messages = []
    for h in history[-6:]:
        if h.get("role") in ("user", "assistant") and isinstance(h.get("content"), str) and h["content"].strip():
            messages.append({"role": h["role"], "content": h["content"][:4000]})
    if messages and messages[0]["role"] != "user":
        messages = messages[1:]
    messages.append({"role": "user", "content": f"Codebase: {codebase}\n\nCONTEXT PACK (one JSON node per line):\n{pack}\n\nQUESTION: {question}"})
    return messages


def _parse(text: str) -> dict:
    t = (text or "").strip()
    if t.startswith("```"):
        t = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", t)
    try:
        data = json.loads(t)
        if isinstance(data, dict) and isinstance(data.get("answer"), str):
            return data
    except json.JSONDecodeError:
        pass
    return {"answer": text or "No answer was returned.", "chain": [], "related": [], "confidence": "low", "follow_ups": []}


async def ask_ai(provider: str, question: str, pack: str, codebase: str, history: list[dict], *,
                 key: str | None = None, model: str | None = None, ollama_url: str | None = None, client=None) -> tuple[dict, dict]:
    """Route one grounded question to a provider. `key` is a person's own key: used for this call only, never stored or logged."""
    if provider == "anthropic":
        if key:
            import anthropic
            client = anthropic.AsyncAnthropic(api_key=key, max_retries=1)
        return await ask_claude(client, question, pack, codebase, history, model=model, own_key=bool(key))
    if provider == "gemini":
        server_key = next((os.environ[k] for k in PROVIDERS["gemini"]["env"] if os.environ.get(k)), "")
        return await _ask_gemini(key or server_key, model or PROVIDERS["gemini"]["model"], question, pack, codebase, history, own_key=bool(key))
    if provider == "ollama":
        return await _ask_ollama(ollama_url or "http://127.0.0.1:11434", model or PROVIDERS["ollama"]["model"], question, pack, codebase, history)
    raise QAError(400, "Unknown AI provider.")


async def _ask_gemini(key: str, model: str, question, pack, codebase, history, *, own_key: bool) -> tuple[dict, dict]:
    import httpx

    if not key:
        raise QAError(503, "Gemini needs GEMINI_API_KEY in backend/.env, or your own key.")
    contents = [{"role": "model" if m["role"] == "assistant" else "user", "parts": [{"text": m["content"]}]}
                for m in _messages(question, pack, codebase, history)]
    body = {"systemInstruction": {"parts": [{"text": SYSTEM + JSON_RULE}]}, "contents": contents,
            "generationConfig": {"responseMimeType": "application/json", "temperature": 0.2, "maxOutputTokens": 8192}}
    try:
        async with httpx.AsyncClient(timeout=90) as http:
            r = await http.post(GEMINI_URL.format(model=model), json=body, headers={"x-goog-api-key": key})
    except httpx.HTTPError:
        raise QAError(502, "Could not reach the Gemini API from the server.")
    if r.status_code in (401, 403) or (r.status_code == 400 and "API_KEY" in r.text):
        raise QAError(400, "Your Gemini API key was rejected.") if own_key else QAError(503, "The Gemini API key on the server was rejected. Check GEMINI_API_KEY in backend/.env.")
    if r.status_code == 404:
        raise QAError(400, f"Gemini has no model called {model}. Pick another model.")
    if r.status_code == 429:
        raise QAError(429, "Gemini is rate limiting this key right now (free keys have low limits). Try again in a minute.")
    if r.status_code >= 400:
        raise QAError(502, f"Gemini API error ({r.status_code}).")
    j = r.json()
    cand = (j.get("candidates") or [{}])[0]
    text = "".join(p.get("text", "") for p in (cand.get("content") or {}).get("parts", []))
    meta = j.get("usageMetadata") or {}
    usage = {"input_tokens": meta.get("promptTokenCount", 0), "output_tokens": meta.get("candidatesTokenCount", 0), "model": j.get("modelVersion") or model}
    if not text and cand.get("finishReason") in ("SAFETY", "BLOCKLIST", "PROHIBITED_CONTENT"):
        return {"answer": "Gemini declined to answer this question.", "chain": [], "related": [], "confidence": "low", "follow_ups": []}, usage
    return _parse(text), usage


async def _ask_ollama(url: str, model: str, question, pack, codebase, history) -> tuple[dict, dict]:
    import httpx

    body = {"model": model, "stream": False, "format": ANSWER_SCHEMA, "options": {"temperature": 0.2},
            "messages": [{"role": "system", "content": SYSTEM + JSON_RULE}, *_messages(question, pack, codebase, history)]}
    try:
        async with httpx.AsyncClient(timeout=300) as http:
            r = await http.post(url.rstrip("/") + "/api/chat", json=body)
    except httpx.HTTPError:
        raise QAError(502, f"Ollama is not reachable at {url}. Start Ollama, or pick another provider in Admin → Settings.")
    if r.status_code == 404:
        raise QAError(502, f"Ollama has no model {model}. Run: ollama pull {model}")
    if r.status_code >= 400:
        raise QAError(502, f"Ollama error ({r.status_code}).")
    j = r.json()
    usage = {"input_tokens": j.get("prompt_eval_count", 0), "output_tokens": j.get("eval_count", 0), "model": j.get("model") or model}
    return _parse((j.get("message") or {}).get("content", "")), usage


async def ask_claude(client, question: str, pack: str, codebase: str, history: list[dict], *, model: str | None = None, own_key: bool = False) -> tuple[dict, dict]:
    """One grounded answer from Claude. Returns (parsed answer, usage)."""
    import anthropic  # imported lazily so the API runs without the package configured

    messages = _messages(question, pack, codebase, history)
    try:
        resp = await client.beta.messages.create(
            model=model or MODEL,
            max_tokens=16000,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            system=[{"type": "text", "text": SYSTEM, "cache_control": {"type": "ephemeral"}}],
            output_config={"effort": "medium", "format": {"type": "json_schema", "schema": ANSWER_SCHEMA}},
            messages=messages,
        )
    except anthropic.AuthenticationError:
        if own_key:
            raise QAError(400, "Your Claude API key was rejected.")
        raise QAError(503, "The Claude API key on the server was rejected. Check ANTHROPIC_API_KEY in backend/.env.")
    except anthropic.NotFoundError:
        raise QAError(400, f"Claude has no model called {model or MODEL}. Pick another model.")
    except anthropic.RateLimitError:
        raise QAError(429, "Claude is rate limiting requests right now. Try again in a minute.")
    except anthropic.APIConnectionError:
        raise QAError(502, "Could not reach the Claude API from the server.")
    except anthropic.APIStatusError as e:
        raise QAError(502, f"Claude API error ({e.status_code}).")
    usage = {"input_tokens": resp.usage.input_tokens, "output_tokens": resp.usage.output_tokens,
             "cache_read_input_tokens": getattr(resp.usage, "cache_read_input_tokens", 0) or 0, "model": resp.model}
    if resp.stop_reason == "refusal":
        return {"answer": "Claude declined to answer this question.", "chain": [], "related": [], "confidence": "low", "follow_ups": []}, usage
    text = next((b.text for b in resp.content if getattr(b, "type", "") == "text"), "")
    return _parse(text), usage


class QAError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status = status
        self.detail = detail
