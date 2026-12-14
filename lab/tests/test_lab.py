"""Tests with a fake OpenAI client; no model is ever called."""
from types import SimpleNamespace

import openai
import pytest

import lab

CFG = lab.load_config()
# Test aliases, independent of what's installed: a thinking model with extra_body, and a plain one.
CFG["models"] = {
    "hermes": {"name": "hf.co/gabriellarson/Hermes-4-14B-GGUF:Q4_K_M", "params": {"temperature": 0.6, "top_p": 0.95},
               "extra_body": {"top_k": 20}},
    "devstral": {"name": "devstral-small-2", "params": {"temperature": 0.15}},
}


def chunk(content=None, reasoning=None, usage=None):
    if content is None and reasoning is None:
        return SimpleNamespace(choices=[], usage=usage)
    delta = SimpleNamespace(content=content, reasoning=reasoning)
    return SimpleNamespace(choices=[SimpleNamespace(delta=delta)], usage=None)


class FakeClient:
    base_url = "http://localhost:11434/v1"

    def __init__(self, chunks=(), model_ids=(), list_error=None):
        self.calls = []
        self._chunks = list(chunks)

        def list_models():
            if list_error:
                raise list_error
            return [SimpleNamespace(id=i) for i in model_ids]

        def create(**kwargs):
            self.calls.append(kwargs)
            return iter(self._chunks)

        self.models = SimpleNamespace(list=list_models)
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=create))


def test_think_filter_handles_tags_split_across_chunks():
    f = lab.ThinkFilter()
    shown = "".join(f.feed(p) for p in ["Hi <th", "ink>sec", "ret</thi", "nk> there <"]) + f.flush()
    assert shown == "Hi  there <"
    assert f.thought == "secret"


def test_stream_chat_hermes_strips_think_and_sends_sampling_params():
    model = lab.get_model(CFG, "hermes")
    usage = SimpleNamespace(prompt_tokens=12, completion_tokens=7)
    client = FakeClient([chunk("<think>plan"), chunk(" it</think>"), chunk("\n\nAnswer"), chunk("!"), chunk(usage=usage)])
    shown = []

    r = lab.stream_chat(client, model, [{"role": "user", "content": "hi"}], hide_think=True, on_text=shown.append)

    assert "".join(shown) == "Answer!"
    assert r["answer"] == "Answer!"
    assert r["thinking"] == "plan it"
    assert r["completion_tokens"] == 7 and not r["tokens_estimated"]
    call = client.calls[0]
    assert call["model"] == "hf.co/gabriellarson/Hermes-4-14B-GGUF:Q4_K_M"
    assert call["temperature"] == 0.6 and call["top_p"] == 0.95
    assert call["extra_body"] == {"top_k": 20}
    assert call["stream"] is True


def test_stream_chat_shows_think_when_not_hidden_and_estimates_tokens():
    model = lab.get_model(CFG, "devstral")
    client = FakeClient([chunk("<think>x</think>"), chunk("ok")])
    shown = []

    r = lab.stream_chat(client, model, [], hide_think=False, on_text=shown.append)

    assert "".join(shown) == "<think>x</think>ok"
    assert r["answer"] == "ok" and r["thinking"] == "x"
    assert r["tokens_estimated"] and r["completion_tokens"] == 2
    assert client.calls[0]["temperature"] == 0.15 and "extra_body" not in client.calls[0]


def test_check_ready_tells_you_the_pull_command():
    client = FakeClient(model_ids=["devstral-small-2:latest"])
    lab.check_ready(client, lab.get_model(CFG, "devstral"))  # untagged name matches :latest
    with pytest.raises(lab.LabError, match=r"ollama pull hf\.co/gabriellarson/Hermes-4-14B-GGUF:Q4_K_M"):
        lab.check_ready(client, lab.get_model(CFG, "hermes"))


def test_check_ready_when_ollama_is_down():
    # Built without __init__ so the test doesn't depend on which HTTP library openai uses.
    err = openai.APIConnectionError.__new__(openai.APIConnectionError)
    Exception.__init__(err, "Connection error.")
    with pytest.raises(lab.LabError, match="can't reach Ollama"):
        lab.check_ready(FakeClient(list_error=err), lab.get_model(CFG, "devstral"))


def test_system_presets_and_literal_text():
    assert lab.resolve_system(CFG, "concise") == CFG["system_presets"]["concise"]
    assert lab.resolve_system(CFG, "Talk like a pirate.") == "Talk like a pirate."
    assert lab.resolve_system(CFG, None) == CFG["system_presets"]["neutral"]


def test_bench_prompt_is_stable_after_the_nonce():
    import bench
    a, b = bench.agent_system_prompt("aaaaaa"), bench.agent_system_prompt("bbbbbb")
    assert a != b and a.replace("aaaaaa", "bbbbbb") == b
    assert len(a) > 25_000          # big enough to look like an agent's instructions (~7K tokens)


def test_bench_stream_parses_sse(monkeypatch):
    import io
    import bench
    sse = b"".join(b"data: " + line.encode() + b"\n\n" for line in [
        '{"choices":[{"delta":{"reasoning_content":"hm"}}]}',
        '{"choices":[{"delta":{"content":"Hi"}}]}',
        '{"choices":[],"usage":{"prompt_tokens":12,"completion_tokens":2},"timings":{"prompt_n":3}}',
    ]) + b"data: [DONE]\n\n"
    monkeypatch.setattr(bench.urllib.request, "urlopen", lambda req, timeout: io.BytesIO(sse))
    r = bench.stream("http://x/v1", "m", [], 10)
    assert r["reply"] == "Hi" and r["prompt_tokens"] == 12 and r["prompt_processed"] == 3 and r["out_tokens"] == 2
