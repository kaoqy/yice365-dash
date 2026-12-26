"""后端单元测试：加密、WAV 解析、录音落盘、作业筛选与答案格式。"""
from __future__ import annotations

import io
import json
import math
import pathlib
import struct
import sys
import tempfile
import unittest
import wave

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from yice_app import crypto  # noqa: E402
from yice_app.db import Database  # noqa: E402
from yice_app.recordings import RecordingError, RecordingStore, parse_wav_info  # noqa: E402
from yice_app.services import (  # noqa: E402
    auto_fill_answer,
    canonical_preset_answer,
    fetch_remaining_homeworks,
    flatten_areas,
    is_homework_open,
    normalize_answer_for_submit,
    normalize_question,
    preset_question_snapshot,
    result_summary,
    rhythm_reference,
)
from yice_app.settings import Config  # noqa: E402


def make_wav(seconds=1.0, freq=440.0, rate=16000, amp=3000, channels=1):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(rate)
        frames = bytearray()
        for i in range(int(seconds * rate)):
            value = int(amp * math.sin(2 * math.pi * freq * i / rate))
            for _ in range(channels):
                frames += struct.pack("<h", value)
        w.writeframes(bytes(frames))
    return buf.getvalue()


class CryptoTest(unittest.TestCase):
    def test_hash_and_verify(self):
        h = crypto.hash_password("s3cret-pass")
        self.assertTrue(h.startswith("pbkdf2_sha256$"))
        self.assertTrue(crypto.verify_password("s3cret-pass", h))
        self.assertFalse(crypto.verify_password("wrong", h))
        self.assertFalse(crypto.verify_password("s3cret-pass", "garbage"))

    def test_encrypt_roundtrip_and_tamper(self):
        key = b"k" * 32
        token = crypto.encrypt_text(key, "wry123456")
        self.assertTrue(token.startswith("v1:"))
        self.assertNotIn("wry123456", token)
        self.assertEqual(crypto.decrypt_text(key, token), "wry123456")
        # 篡改密文
        raw = crypto._b64d(token[3:])
        raw = raw[:-1] + bytes([raw[-1] ^ 1])
        tampered = "v1:" + crypto._b64e(raw)
        with self.assertRaises(ValueError):
            crypto.decrypt_text(key, tampered)
        # 错误密钥
        with self.assertRaises(ValueError):
            crypto.decrypt_text(b"x" * 32, token)


class WavAndRecordingTest(unittest.TestCase):
    def test_parse_wav_info(self):
        info = parse_wav_info(make_wav(1.0))
        self.assertEqual(info["channels"], 1)
        self.assertEqual(info["sample_rate"], 16000)
        self.assertEqual(info["bits"], 16)
        self.assertEqual(info["duration_ms"], 1000)
        with self.assertRaises(RecordingError):
            parse_wav_info(b"not a wav")
        # 8k 立体声也能解析（保存时会尝试转 16k 单声道）
        info2 = parse_wav_info(make_wav(0.5, rate=8000, channels=2))
        self.assertEqual(info2["channels"], 2)
        self.assertEqual(info2["sample_rate"], 8000)

    def test_recording_store_never_overwrites(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Config(data_dir=pathlib.Path(tmp))
            cfg.ensure_dirs()
            key = crypto.load_or_create_key(cfg.key_path)
            db = Database(cfg.db_path, key, "admin", "admin123")
            store = RecordingStore(cfg, db)
            wav1 = make_wav(1.0, 440)
            wav2 = make_wav(1.2, 880)
            r1 = store.save(account_id=1, hw_id="hw-1", q_id="q-1", data=wav1)
            r2 = store.save(account_id=1, hw_id="hw-1", q_id="q-1", data=wav2)
            self.assertNotEqual(r1["id"], r2["id"])
            self.assertNotEqual(r1["rel_path"], r2["rel_path"])
            self.assertEqual(r1["duration_ms"], 1000)
            self.assertEqual(r2["duration_ms"], 1200)
            p1 = store.abs_path(r1)
            p2 = store.abs_path(r2)
            self.assertEqual(p1.read_bytes(), wav1)
            self.assertEqual(p2.read_bytes(), wav2)
            rows = store.list_for_question(1, "hw-1", "q-1")
            self.assertEqual([x["take_no"] for x in rows], [1, 2])
            # 列表（给前端）新录音在前，但 take_no 仍按创建顺序
            grouped = store.list_for_homework(1, "hw-1")["q-1"]
            self.assertEqual([x["id"] for x in grouped], [r2["id"], r1["id"]])
            self.assertEqual([x["take_no"] for x in grouped], [2, 1])
            # 过小 / 太短拒绝
            with self.assertRaises(RecordingError):
                store.save(account_id=1, hw_id="hw-1", q_id="q-1", data=make_wav(0.2))
            with self.assertRaises(RecordingError):
                store.save(account_id=1, hw_id="hw-1", q_id="q-1", data=b"bad")
            # 非法 id 拒绝
            with self.assertRaises(RecordingError):
                store.save(account_id=1, hw_id="../x", q_id="q-1", data=wav1)
            # 管理员备注与删除（文件一并清理）
            updated = store.update_note(r1["id"], "  范唱对齐版，优先选用  ")
            self.assertEqual(updated["note"], "范唱对齐版，优先选用")
            with self.assertRaises(RecordingError):
                store.update_note(r1["id"], "x" * 301)
            deleted = store.delete(r1["id"])
            self.assertEqual(deleted["id"], r1["id"])
            self.assertFalse(p1.exists())
            self.assertTrue(p2.exists())
            with self.assertRaises(RecordingError):
                store.get(r1["id"])
            with self.assertRaises(RecordingError):
                store.delete(r1["id"])


class ServicesTest(unittest.TestCase):
    def test_is_homework_open(self):
        now = 1_000_000.0
        self.assertTrue(is_homework_open({"t0": now - 10, "t1": now + 10}, now))
        self.assertFalse(is_homework_open({"t0": now + 1, "t1": now + 10}, now))
        self.assertFalse(is_homework_open({"t0": now - 10, "t1": now - 1}, now))
        self.assertFalse(is_homework_open({"t0": now - 10}, now))

    def test_fetch_remaining_filters_and_includes_repeatable(self):
        now = 1_000_000.0

        def me(state=0, score=-1.0):
            return [{"sId": "stu", "state": state, "score": score, "homeworkComplete": 0, "opHomeworkCount": 1}]

        lists = {
            3: [
                {"_id": "todo", "title": "未提交", "subject": "mu", "type": 1, "questions": [], "t0": now - 100, "t1": now + 100, "resProfile": me()},
                {"_id": "upcoming", "title": "未开始", "subject": "mu", "type": 1, "questions": [], "t0": now + 100, "t1": now + 200, "resProfile": me()},
            ],
            4: [
                {"_id": "done-repeat", "title": "已完成可重答", "subject": "mu", "type": 1, "questions": [], "t0": now - 200, "t1": now + 100, "resProfile": me(1, 90)},
                {"_id": "expired", "title": "已截止", "subject": "mu", "type": 1, "questions": [], "t0": now - 300, "t1": now - 10, "resProfile": me(1, 100)},
            ],
        }

        class FakeClient:
            def homework_list(self, type_, subject=None):
                return lists[type_]

            def get_submit(self, hw_id, user_id):
                if hw_id == "done-repeat":
                    return {"_id": "s1", "u": 999991, "score": 90, "commits": {"q": {"isAnswered": 1, "score": 90, "fullScore": 100}}}
                return {}

        items = fetch_remaining_homeworks(lambda fn: fn(FakeClient()), "stu", now_ms=now)
        self.assertEqual({x["id"] for x in items}, {"todo", "done-repeat"})
        self.assertEqual(items[0]["status"], "todo")
        done = next(x for x in items if x["id"] == "done-repeat")
        self.assertEqual(done["status"], "done")
        self.assertEqual(done["status_label"], "已完成 · 可重答")
        self.assertTrue(done["can_repeat"])
        self.assertEqual(done["my_score"], 90.0)

    def test_normalize_and_auto_fill(self):
        cfg = Config(data_dir=pathlib.Path(tempfile.mkdtemp()))
        raw_single = {
            "_id": "q1", "type": "single",
            "question": {"text": "单选题", "audios": ["/a/x.mp3"], "images": ["/i/a.jpg"]},
            "o1": [{"type": "text", "text": "A"}, {"type": "text", "text": "B"}],
            "answer": [1],
        }
        q = normalize_question(raw_single, cfg, order=0, score=5)
        self.assertEqual(q["answer_kind"], "single")
        self.assertEqual(auto_fill_answer(q), [1])
        self.assertTrue(q["images"][0].startswith("/api/media?url="))
        self.assertEqual(normalize_answer_for_submit(q, [1]), ([1], False))
        self.assertEqual(normalize_answer_for_submit(q, []), ({}, True))

        q_multi = normalize_question({"_id": "q2", "type": "multi", "o1": [{"text": "a"}, {"text": "b"}, {"text": "c"}], "answer": [2, 0]}, cfg)
        self.assertEqual(auto_fill_answer(q_multi), [0, 2])

        q_gap = normalize_question({"_id": "q3", "type": "gapfilling", "o1": [{"pos": [1, 3]}], "answer": {"1": "甲", "3": "乙"}}, cfg)
        self.assertEqual(q_gap["gap"]["positions"], [1, 3])
        self.assertEqual(auto_fill_answer(q_gap), {"1": "甲", "3": "乙"})
        self.assertEqual(normalize_answer_for_submit(q_gap, {"1": " 甲 ", "3": "  "}), ({"1": "甲"}, False))

        q_pair = normalize_question({"_id": "q4", "type": "pair", "o1": [{}, {}], "o2": [{}, {}], "answer": {"0": 1, "1": 0}}, cfg)
        self.assertEqual(auto_fill_answer(q_pair), {"0": 1, "1": 0})
        self.assertEqual(normalize_answer_for_submit(q_pair, {"0": 1, "1": "0"}), ({"0": 1, "1": 0}, False))

        q_dnd = normalize_question({"_id": "q5", "type": "dnd", "o1": [{}, {}], "o2": [{}, {}, {}], "answer": {"0": [2], "1": [0, 1]}}, cfg)
        self.assertEqual(auto_fill_answer(q_dnd), {"0": [2], "1": [0, 1]})
        self.assertEqual(normalize_answer_for_submit(q_dnd, {"0": 2, "1": [0, "1"]}), ({"0": [2], "1": [0, 1]}, False))

        q_rhythm = normalize_question({
            "_id": "q6", "type": "rhythm",
            "rhythm": [{"nodule": [["1", "0.5"], ["0", "休止"], ["八分", "1", "0.5"]]}],
        }, cfg)
        self.assertEqual(rhythm_reference(q_rhythm["rhythm"]["nodule"]), [[1, 1], [0, 0], [1, 1, 1]])
        self.assertEqual(auto_fill_answer(q_rhythm), [[1, 1], [0, 0], [1, 1, 1]])
        self.assertEqual(normalize_answer_for_submit(q_rhythm, [[0, 0], [0, 0], [0, 0, 0]]), ({}, True))
        self.assertEqual(normalize_answer_for_submit(q_rhythm, [[1, 0], [0, 0], [0, 0, 1]]), ([[1, 0], [0, 0], [0, 0, 1]], False))

        raw_sing = {
            "_id": "q7", "type": "singing",
            "singing": [{"lyricName": "测试歌", "lyricText": "歌词", "bpm": 90, "medias": ["/m/s.mp3", "/m/a.mp3"], "nopre_accompany": "/m/a.mp3", "lsm": [{"url": "/m/l.jpg"}], "msm": []}],
            "answer": [],
        }
        qs = normalize_question(raw_sing, cfg)
        self.assertEqual(qs["answer_kind"], "singing")
        self.assertIsNone(auto_fill_answer(qs))
        self.assertTrue(qs["singing"]["solo"].startswith("/api/media?url="))
        self.assertTrue(qs["singing"]["accompany"].startswith("/api/media?url="))
        self.assertEqual(len(qs["singing"]["lsm"]), 1)

    def test_preset_answers_and_validation(self):
        cfg = Config(data_dir=pathlib.Path(tempfile.mkdtemp()))
        q_single = normalize_question({
            "_id": "q1", "type": "single",
            "question": {"text": "单选题"},
            "o1": [{"type": "text", "text": "A"}, {"type": "text", "text": "B"}],
            "answer": [1],
        }, cfg)
        # 预设优先于题目标准答案；无效预设回退标准答案
        self.assertEqual(auto_fill_answer({**q_single, "preset_answer": [0]}), [0])
        self.assertEqual(auto_fill_answer({**q_single, "preset_answer": []}), [1])
        self.assertEqual(auto_fill_answer({**q_single, "preset_answer": None}), [1])
        self.assertEqual(canonical_preset_answer(q_single, [0]), [0])
        self.assertEqual(canonical_preset_answer(q_single, ["1"]), [1])
        with self.assertRaises(ValueError):
            canonical_preset_answer(q_single, [2])
        with self.assertRaises(ValueError):
            canonical_preset_answer(q_single, [])

        q_judge = normalize_question({"_id": "qj", "type": "judge", "answer": [1]}, cfg)
        self.assertEqual(canonical_preset_answer(q_judge, [0]), [0])
        with self.assertRaises(ValueError):
            canonical_preset_answer(q_judge, [2])

        q_pair = normalize_question({
            "_id": "qp", "type": "pair",
            "o1": [{"type": "text", "text": "A"}, {"type": "text", "text": "B"}],
            "o2": [{"type": "text", "text": "1"}, {"type": "text", "text": "2"}],
            "answer": {"0": 1, "1": 0},
        }, cfg)
        self.assertEqual(canonical_preset_answer(q_pair, {"0": 0, "1": 1}), {"0": 0, "1": 1})
        with self.assertRaises(ValueError):
            canonical_preset_answer(q_pair, {"0": 5})
        snap = preset_question_snapshot(q_pair)
        self.assertEqual(snap["answer_kind"], "pair")
        self.assertEqual(len(snap["options"]), 2)
        self.assertEqual(snap["options"][0]["text"], "A")

        q_gap = normalize_question({"_id": "qg", "type": "gapfilling", "o1": [{"pos": [0, 1]}], "answer": {"0": "宫", "1": "商"}}, cfg)
        self.assertEqual(canonical_preset_answer(q_gap, {"0": " 角 "}), {"0": "角"})
        with self.assertRaises(ValueError):
            canonical_preset_answer(q_gap, {"9": "宫"})

        q_rhythm = normalize_question({
            "_id": "qr", "type": "rhythm",
            "rhythm": [{"nodule": [["1", "0"], ["0", "1"]]}],
        }, cfg)
        self.assertEqual(auto_fill_answer({**q_rhythm, "preset_answer": [[1, 0], [0, 0]]}), [[1, 0], [0, 0]])
        with self.assertRaises(ValueError):
            canonical_preset_answer(q_rhythm, [[1, 0]])
        with self.assertRaises(ValueError):
            canonical_preset_answer(q_rhythm, [[0, 0], [0, 0]])

    def test_result_summary(self):
        questions = [
            {"id": "a", "type": "single", "type_name": "单选题", "order": 0, "score": 5},
            {"id": "b", "type": "singing", "type_name": "演唱题", "order": 1, "score": 20},
        ]
        pending = {
            "_id": "s1", "u": 1700000000000, "score": 5,
            "commits": {
                "a": {"answer": [0], "score": 5, "fullScore": 5, "isAnswered": 1, "isCorrect": 1},
                "b": {"answer": [{"url": "/x.wav"}], "score": -1, "fullScore": 20, "isAnswered": 1},
            },
        }
        res = result_summary(questions, pending)
        self.assertEqual(res["total_score"], 5.0)
        self.assertEqual(res["full_score"], 25.0)
        self.assertTrue(res["score_pending"])
        done = {
            "_id": "s1", "u": 1700000000000,
            "commits": {
                "a": {"answer": [0], "score": 5, "fullScore": 5, "isAnswered": 1, "isCorrect": 1},
                "b": {"answer": {"url": "/x.wav", "pitchScore": 90, "rhythmScore": 80}, "score": 16.4, "fullScore": 20, "isAnswered": 1, "isCorrect": 1},
            },
        }
        res2 = result_summary(questions, done)
        self.assertEqual(res2["total_score"], 21.4)
        self.assertFalse(res2["score_pending"])
        self.assertEqual(res2["items"][1]["pitchScore"], 90)
        empty = result_summary(questions, {})
        self.assertFalse(empty["has_submission"])

    def test_flatten_areas(self):
        divisions = [
            {
                "name": "江苏省", "code": "320000",
                "children": {
                    "320100": {
                        "name": "南京市", "code": "320100",
                        "children": {"320115": {"name": "江宁区", "code": "320115"}},
                    }
                },
            }
        ]
        areas = flatten_areas(divisions)
        self.assertEqual(len(areas), 1)
        self.assertEqual(areas[0]["code"], "320115")
        self.assertEqual(areas[0]["full_name"], "江苏省 / 南京市 / 江宁区")


if __name__ == "__main__":
    unittest.main()
