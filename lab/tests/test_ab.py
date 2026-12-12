"""ab.py's bookkeeping: blindness before rating, and the tally. No model or server is started."""
import json

import ab

CFG = {**ab.DEFAULTS, "models": ["small-model", "big-model"]}


def test_round_is_blind_until_rated(tmp_path, monkeypatch):
    monkeypatch.setattr(ab, "RESULTS", tmp_path / "ab.jsonl")
    rnd = ab.new_round(CFG, "hi", "chat")
    assert sorted(rnd["models"].values()) == ["big-model", "small-model"]
    for label in ("A", "B"):
        rnd["sides"][label] = {"status": "done", "text": "answer", "metrics": {"tok_per_s": 20.0}}
    seen = ab.public(rnd)
    assert "models" not in seen and all("metrics" not in s for s in seen["sides"].values())
    ab.save_rating(rnd, {"winner": "A", "A": {"lag": 5, "speed": 4, "quality": 3}, "B": {"lag": 2, "speed": 2, "quality": 4}})
    seen = ab.public(rnd)
    assert seen["models"] == rnd["models"] and seen["sides"]["A"]["metrics"] == {"tok_per_s": 20.0}


def test_tally(tmp_path, monkeypatch):
    monkeypatch.setattr(ab, "RESULTS", tmp_path / "ab.jsonl")
    rows = [
        {"models": {"A": "small-model", "B": "big-model"}, "rating": {"winner": "A", "A": {"lag": 5}, "B": {"lag": 1}},
         "metrics": {"A": {"tok_per_s": 20.0}, "B": {"tok_per_s": 10.0}}},
        {"models": {"A": "big-model", "B": "small-model"}, "rating": {"winner": "tie", "A": {"lag": 3}, "B": {"lag": 4}},
         "metrics": {"A": {"tok_per_s": 12.0}, "B": None}},
    ]
    (tmp_path / "ab.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    t = ab.tally(CFG["models"])
    assert t["small-model"]["rounds"] == 2 and t["small-model"]["wins"] == 1 and t["small-model"]["ties"] == 1
    assert t["small-model"]["ratings"]["lag"] == 4.5 and t["big-model"]["ratings"]["lag"] == 2.0
    assert t["big-model"]["metrics"]["tok_per_s"] == 11.0 and t["small-model"]["metrics"]["tok_per_s"] == 20.0
