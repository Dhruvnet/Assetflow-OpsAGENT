import json
import re
import uuid

import requests
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import (
    AIMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.utils.function_calling import convert_to_openai_tool


_TOOL_CALL_RE = re.compile(r"<tool_call>\s*(\{.*?\})\s*</tool_call>", re.S)
_TOK_CACHE = {}
STATS = {"calls": 0, "invalid": 0}  # model calls and malformed first tries, read by the eval runner


def _tok(model_id):
    if model_id not in _TOK_CACHE:
        from transformers import AutoTokenizer

        _TOK_CACHE[model_id] = AutoTokenizer.from_pretrained(model_id)
    return _TOK_CACHE[model_id]


def _to_dicts(messages):
    out = []
    for m in messages:
        if isinstance(m, SystemMessage):
            out.append({"role": "system", "content": m.content})
        elif isinstance(m, HumanMessage):
            out.append({"role": "user", "content": m.content})
        elif isinstance(m, ToolMessage):
            c = m.content
            if isinstance(c, list):
                c = "".join(b.get("text", "") if isinstance(b, dict) else str(b) for b in c)
            c = str(c)
            try:  # training saw compact JSON, the MCP server pretty-prints it
                c = json.dumps(json.loads(c))
            except ValueError:
                pass
            out.append({"role": "tool", "content": c})
        elif isinstance(m, AIMessage):
            d = {"role": "assistant", "content": m.content or ""}
            if m.tool_calls:
                d["tool_calls"] = [
                    {"type": "function",
                     "function": {"name": tc["name"], "arguments": tc["args"]}}
                    for tc in m.tool_calls
                ]
            out.append(d)
    return out


def _tool_spec(t):
    """MCP tools carry the raw inputSchema as a dict, the same JSON the training rows hold."""
    if isinstance(getattr(t, "args_schema", None), dict):
        return {"type": "function",
                "function": {"name": t.name, "description": t.description,
                             "parameters": t.args_schema}}
    return convert_to_openai_tool(t)



class RawQwenChat(BaseChatModel):
    """Builds the prompt with the HF Qwen template (same as training) and
    sends it to Ollama in raw mode. Bypasses Ollama's own template."""

    model: str
    tokenizer_id: str = "Qwen/Qwen2.5-3B-Instruct"
    temperature: float = 0
    num_ctx: int = 8192
    num_predict: int = 512
    base_url: str = "http://localhost:11434"
    tools: list = []

    @property
    def _llm_type(self):
        return "raw-qwen-ollama"

    def bind_tools(self, tools, **kwargs):
        return self.model_copy(update={"tools": [_tool_spec(t) for t in tools]})
      
    def _complete(self, prompt):
        r = requests.post(
            f"{self.base_url}/api/generate",
            json={"model": self.model, "prompt": prompt, "raw": True, "keep_alive": "30m", "stream": False,
                  "options": {"temperature": self.temperature, "num_ctx": self.num_ctx,
                              "num_predict": self.num_predict}},
            timeout=600,
        )
        r.raise_for_status()
        j = r.json()
        keys = ("prompt_eval_count", "prompt_eval_duration", "eval_count", "eval_duration")
        return j["response"], {k: j.get(k) for k in keys}

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        prompt = _tok(self.tokenizer_id).apply_chat_template(
            _to_dicts(messages), tools=self.tools or None,
            tokenize=False, add_generation_prompt=True,
        )
        text, timing = self._complete(prompt)
        text = re.sub(r"\]\s*</tool_call>", "]}</tool_call>", text)  # model sometimes drops the last brace

        calls, invalid = [], []
        for blob in _TOOL_CALL_RE.findall(text):
            cid = f"call_{uuid.uuid4().hex[:8]}"
            try:
                d = json.loads(blob)
            except json.JSONDecodeError:
                invalid.append({"name": None, "args": blob, "id": cid,
                                "error": "malformed JSON", "type": "invalid_tool_call"})
                continue
            args = d.get("arguments", {})
            # the 3B models often send the operations list without its wrapper object
            if d.get("name") == "propose_plan" and isinstance(args, list):
                args = {"operations": args}
            if not isinstance(args, dict):
                invalid.append({"name": d.get("name"), "args": json.dumps(args), "id": cid,
                                "error": "arguments must be a JSON object, not a list",
                                "type": "invalid_tool_call"})
                continue
            calls.append({"name": d.get("name", ""), "args": args, "id": cid, "type": "tool_call"})
        STATS["calls"] += 1
        STATS["invalid"] += bool(invalid)
        content = "" if (calls or invalid) else text.strip()
        msg = AIMessage(content=content, tool_calls=calls, invalid_tool_calls=invalid,
                        response_metadata=timing)
        return ChatResult(generations=[ChatGeneration(message=msg)])

class RawQwenVLLM(RawQwenChat):
    api_key: str

    def _complete(self, prompt):
        r = requests.post(
            f"{self.base_url}/v1/completions",
            headers={"Authorization": f"Bearer {self.api_key}"},
            json={"model": self.model, "prompt": prompt, "temperature": self.temperature,
                  "max_tokens": self.num_predict},
            timeout=600,
        )
        r.raise_for_status()
        j = r.json()
        return j["choices"][0]["text"], j["usage"]
    
    

def get_llm(config, env):
    backend = config["backend"]
    model = config["models"][backend]
    if backend == "hosted":
        if not env.groq_api_key:
            raise SystemExit("GROQ_API_KEY is not set in .env")
        from langchain_groq import ChatGroq

        return ChatGroq(
            model=model,
            temperature=config["temperature"],
            api_key=env.groq_api_key.strip(),
            reasoning_effort=config.get("reasoning_effort"),
        )
    if backend in ("ollama_base", "ollama_tuned"):
        return RawQwenChat(model=model, temperature=config["temperature"], num_ctx=8192)
    if backend in ("vllm_base", "vllm_tuned"):
        return RawQwenVLLM(model=model, temperature=config["temperature"],
                           base_url=env.vllm_base_url, api_key=env.vllm_api_key)
    raise ValueError(f"Unknown backend {backend!r}")