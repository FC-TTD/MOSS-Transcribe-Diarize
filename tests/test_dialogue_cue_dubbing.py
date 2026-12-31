import sys
from fractions import Fraction
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch


with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1] / "dialogue_cue" / "site"), *sys.path]):
    from matching import align


def translated_line(text, start=281.48):
    return {"text": text, "zh": text, "original": "Au colonel !", "start": start, "end": start + 0.76}


def match(lines, segments, ids, *, times=(281,), fit="uncertain"):
    def call(_prompt, data):
        return {
            "lines": [
                {"line": i, "parts": [{"fit": fit, "ids": ids[i]}] if ids[i] else []}
                for i in data["script"]
            ]
        }

    references = [{"role": "司机", "seconds": at} for at in times]
    return align(lines, segments, Fraction(24), False, 0, call=call, references=references)


class DialogueCueDubbingTest(TestCase):
    def test_linked_short_line_matches_its_complete_translation(self):
        rows = match(["上校！"], [translated_line("上校!"), translated_line("上校！", 500)], [[0]])

        self.assertEqual(rows[0]["status"], "ready")
        self.assertEqual(rows[0]["ids"], [0])

    def test_same_short_line_at_competing_times_needs_review(self):
        rows = match(["上校！"], [translated_line("上校！"), translated_line("上校！", 284)], [[0]])

        self.assertEqual(rows[0]["status"], "review")

    def test_missing_translation_does_not_promote_an_uncertain_link(self):
        segment = translated_line("上校！")
        del segment["zh"]
        rows = match(["上校！"], [segment], [[0]])

        self.assertEqual(rows[0]["status"], "review")

    def test_same_short_line_in_another_nearby_script_row_needs_review(self):
        rows = match(["上校！", "上校！"], [translated_line("上校！")], [[0], []], times=(281, 283))

        self.assertEqual(rows[0]["status"], "review")

    def test_same_speech_segment_shared_by_two_lines_needs_review(self):
        rows = match(["上校！", "你听见了吗？"], [translated_line("上校！")], [[0], [0]], times=(281, 282))

        self.assertEqual(rows[0]["reason"], "多句共用语音段，请核对边界")

    def test_explicit_mismatch_partial_text_or_far_link_needs_review(self):
        for segments, fit in (
            ([translated_line("上校！")], "adapted"),
            ([translated_line("上校快下车！")], "uncertain"),
            ([translated_line("上校！", 291)], "uncertain"),
        ):
            with self.subTest(segments=segments, fit=fit):
                rows = match(["上校！"], segments, [[0]], fit=fit)
                self.assertEqual(rows[0]["status"], "review")


def test_foreign_creative_translation_and_semantic_boundary():
    line = "好嘞，祝你顺利，船长！"
    segment = dict(translated_line("当然。祝你顺利。出发吧。"), original="Sure. Good luck. Off you go.")
    def evaluate(difference, fit="equivalent", ids=(0,)):
        def call(prompt, data):
            assert "meaning_difference" in prompt and "字面重合率" in prompt
            assert data["speech"][0]["original"] == segment["original"]
            return {"lines":[{"line":0,"parts":[dict(ids=list(ids), fit=fit, meaning_difference=difference)] if ids else []}]}
        return align([line], [segment], Fraction(24), False, 0, call=call,
                     references=[dict(role="约翰", seconds=281)])[0]
    for diff in (0, 30, 50):
        assert evaluate(diff)["status"] == "ready"
    for diff in (51, 100, -2, None, False, "0"):
        assert evaluate(diff)["status"] == "review"
    assert evaluate(10, ids=())["status"] == "review"
    assert evaluate(10, fit="uncertain")["status"] == "review"
    assert evaluate(100, fit="adapted")["status"] == "review"
