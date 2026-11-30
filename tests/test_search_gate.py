"""The evidence gate and the fusion weights share one score scale (D31). If someone edits the
weights in config/visidata.yaml without re-deriving the gate, this test says so."""
from pathlib import Path

from app.config import gate_problems, load_config

CFG = Path(__file__).resolve().parents[1] / "config" / "visidata.yaml"


def test_shipped_weights_and_gate_agree():
    assert gate_problems(load_config(CFG).search) == []


def test_a_weight_edit_that_would_refuse_every_meaning_only_question_is_flagged():
    s = load_config(CFG).search.model_copy(update={"meaning_weight": 1.0})
    assert any("meaning" in p for p in gate_problems(s))


def test_a_weight_edit_that_lets_word_match_only_results_through_is_flagged():
    s = load_config(CFG).search.model_copy(update={"bm25_weight": 2.0})
    assert any("BM25" in p for p in gate_problems(s))
