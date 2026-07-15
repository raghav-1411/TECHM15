"""Unit tests for P5 Stage 2: deterministic word-level diff planning."""
from __future__ import annotations

from app.compare.word_diff import plan_word_diff
from app.constants import RedlineOperation


def test_single_replace():
    ops = plan_word_diff("net 90 days", "net 30 days")
    assert len(ops) == 1
    assert ops[0].operation == RedlineOperation.REPLACE.value
    assert ops[0].original_text == "90"
    assert ops[0].revised_text == "30"


def test_insert_only():
    ops = plan_word_diff("pay within 30 days", "pay within 30 days after invoice")
    assert len(ops) == 1
    assert ops[0].operation == RedlineOperation.INSERT.value
    assert ops[0].original_text == ""
    assert ops[0].revised_text == "after invoice"


def test_delete_only():
    ops = plan_word_diff("pay within 30 days after invoice", "pay within 30 days")
    assert len(ops) == 1
    assert ops[0].operation == RedlineOperation.DELETE.value
    assert ops[0].original_text == "after invoice"
    assert ops[0].revised_text == ""


def test_identical_input_yields_empty_skeleton():
    ops = plan_word_diff("net 30 days", "net 30 days")
    assert ops == []
