"""Single entry point for every LLM call. Logs tokens, latency, cost, retries, errors."""
import json, os, re, time
import httpx
from pydantic import BaseModel, ValidationError
from .. import config, db
from .context import current


class LLMGateway:
    def __init__(self, client=None, model: str | None = None):
        self._client = client
        self.model = model or config.LLM_MODEL

    @property
    def client(self):
        if self._client is None:
            import anthropic  # reads ANTHROPIC_API_KEY from env
            self._client = anthropic.Anthropic()
        return self._client

    def _use_gemini(self) -> bool:
        if self._client is not None:
            return False
        prov = os.getenv("LLM_PROVIDER", "").lower()
        return prov == "gemini" or self.model.lower().startswith("gemini")

    def _call_gemini(self, prompt: str, system: str, max_tokens: int) -> tuple[str, int, int]:
        api_key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
        if not api_key:
            raise RuntimeError("GEMINI_API_KEY is not set")
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent"
        body: dict = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"maxOutputTokens": max_tokens},
        }
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        r = httpx.post(url, params={"key": api_key}, json=body, timeout=60)
        if r.status_code != 200:
            raise RuntimeError(f"Gemini API {r.status_code}: {r.text[:400]}")
        data = r.json()
        parts = data.get("candidates", [{}])[0].get("content", {}).get("parts", [])
        text = "".join(p.get("text", "") for p in parts)
        usage = data.get("usageMetadata", {})
        return text, int(usage.get("promptTokenCount", 0)), int(usage.get("candidatesTokenCount", 0))

    def _log(self, ctx, t0, tin, tout, status, error=None):
        cost = (tin * config.PRICE_IN_PER_MTOK + tout * config.PRICE_OUT_PER_MTOK) / 1_000_000
        db.execute(
            "INSERT INTO llm_calls(agent_run_id,run_id,agent,model,tokens_in,tokens_out,latency_ms,cost,status,error,at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (ctx.get("agent_run_id"), ctx.get("run_id"), ctx.get("agent"), self.model, tin, tout,
             int((time.perf_counter() - t0) * 1000), cost, status, error, db.now()))

    def complete(self, prompt: str, system: str = "", max_tokens: int = 1024) -> str:
        ctx = current.get() or {}
        last: Exception | None = None
        for attempt in range(1, config.LLM_MAX_RETRIES + 1):
            t0 = time.perf_counter()
            try:
                if self._use_gemini():
                    text, tin, tout = self._call_gemini(prompt, system, max_tokens)
                else:
                    resp = self.client.messages.create(
                        model=self.model, max_tokens=max_tokens, system=system,
                        messages=[{"role": "user", "content": prompt}])
                    text = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")
                    tin, tout = resp.usage.input_tokens, resp.usage.output_tokens
                self._log(ctx, t0, tin, tout, "ok")
                return text
            except Exception as e:
                last = e
                self._log(ctx, t0, 0, 0, "error", repr(e))
                time.sleep(config.BACKOFF_BASE_S * 2 ** (attempt - 1))
        raise RuntimeError(f"LLM call failed after {config.LLM_MAX_RETRIES} attempts: {last!r}")

    def complete_json(self, prompt: str, schema: type[BaseModel], system: str = "", max_tokens: int = 2048):
        """Ask for JSON matching `schema`; validate; retry once with the validation error."""
        sys_ = (system + "\n" if system else "") + \
            "Respond with ONLY a JSON object matching this JSON schema, no prose, no code fences:\n" + \
            json.dumps(schema.model_json_schema())
        p = prompt
        for _ in range(2):
            raw = self.complete(p, sys_, max_tokens)
            cleaned = re.sub(r"^```(?:json)?|```$", "", raw.strip(), flags=re.M).strip()
            try:
                return schema.model_validate_json(cleaned)
            except (ValidationError, ValueError) as e:
                p = f"{prompt}\n\nYour previous reply was invalid: {e}\nReturn valid JSON only."
        raise ValueError("LLM did not return valid JSON for schema " + schema.__name__)


gateway = LLMGateway()
