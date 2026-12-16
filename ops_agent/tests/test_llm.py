import pytest

from ops_agent.agent import llm


@pytest.mark.parametrize("name,wrapped", [("propose_plan", True), ("resolve", False)])
def test_bare_list(monkeypatch, name, wrapped):
    text = f'<tool_call>\n{{"name": "{name}", "arguments": [{{"op": "return"}}]}}\n</tool_call>'

    class Tok:
        def apply_chat_template(self, *args, **kwargs):
            return ""

    class Reply:
        def raise_for_status(self):
            pass

        def json(self):
            return {"response": text}

    monkeypatch.setattr(llm, "_tok", lambda _: Tok())
    monkeypatch.setattr(llm.requests, "post", lambda *args, **kwargs: Reply())
    msg = llm.RawQwenChat(model="x").invoke("hi")
    if wrapped:
        assert msg.tool_calls[0]["args"] == {"operations": [{"op": "return"}]}
    else:
        assert msg.invalid_tool_calls and not msg.tool_calls