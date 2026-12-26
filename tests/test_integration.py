"""端到端集成测试：模拟上游 + 真实 HTTP 服务 + Cookie 会话。"""
from __future__ import annotations

import gzip
import http.client
import io
import json
import math
import pathlib
import struct
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
import wave
from http.cookiejar import CookieJar

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from fake_upstream import FakeUpstreamServer  # noqa: E402
from yice_app.app import App  # noqa: E402
from yice_app.server import YiceServer  # noqa: E402
from yice_app.services import auto_fill_answer  # noqa: E402
from yice_app.settings import Config  # noqa: E402


def make_wav(seconds: float = 1.0, freq: float = 440.0, rate: int = 16000, amp: int = 3000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        frames = bytearray()
        for i in range(int(seconds * rate)):
            frames += struct.pack("<h", int(amp * math.sin(2 * math.pi * freq * i / rate)))
        w.writeframes(bytes(frames))
    return buf.getvalue()


class Resp:
    def __init__(self, status, data, raw, headers):
        self.status = status
        self.data = data
        self.raw = raw
        self.headers = headers

    @property
    def text(self):
        return self.raw.decode("utf-8", "replace")


class Client:
    def __init__(self, base: str):
        self.base = base.rstrip("/")
        self.jar = CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))

    def req(self, method, path, body=None, *, headers=None, content_type=None, raw=False):
        hdrs = dict(headers or {})
        data = None
        if body is not None:
            if isinstance(body, (bytes, bytearray)):
                data = bytes(body)
                hdrs.setdefault("Content-Type", content_type or "application/octet-stream")
            else:
                data = json.dumps(body, ensure_ascii=False).encode("utf-8")
                hdrs.setdefault("Content-Type", "application/json")
        req = urllib.request.Request(self.base + path, data=data, headers=hdrs, method=method)
        try:
            resp = self.opener.open(req, timeout=30)
            raw_body = resp.read()
            status = resp.status
            resp_headers = resp.headers
        except urllib.error.HTTPError as exc:
            raw_body = exc.read()
            status = exc.code
            resp_headers = exc.headers
        parsed = None
        ctype = resp_headers.get("Content-Type", "") if resp_headers else ""
        if "json" in ctype:
            try:
                parsed = json.loads(raw_body.decode("utf-8"))
            except json.JSONDecodeError:
                parsed = None
        return Resp(status, parsed, raw_body, resp_headers)


class IntegrationTest(unittest.TestCase):
    def setUp(self):
        self.fake = FakeUpstreamServer()
        self.fake_thread = threading.Thread(target=self.fake.serve_forever, daemon=True)
        self.fake_thread.start()
        self.tmp = tempfile.TemporaryDirectory(prefix="yice-test-")
        self.data_dir = pathlib.Path(self.tmp.name) / "data"
        cfg = Config(
            data_dir=self.data_dir,
            upstream_base=self.fake.base_url,
            cdn_base=self.fake.base_url,
            allowed_media_hosts={"127.0.0.1"},
            host="127.0.0.1",
            port=0,
            default_admin_user="admin",
            default_admin_password="admin123",
        )
        self.cfg = cfg
        self.app = App(cfg)
        self.server = YiceServer(("127.0.0.1", 0), self.app)
        self.port = self.server.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self.server_thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.server_thread.start()
        self.client = Client(self.base)
        self.state = self.fake.state

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.fake.shutdown()
        self.fake.server_close()
        self.tmp.cleanup()

    def admin_login(self):
        r = self.client.req("POST", "/api/admin/login", {"username": "admin", "password": "admin123"})
        self.assertEqual(r.status, 200, r.text)
        return r

    def student_login(self):
        r = self.client.req("POST", "/api/student/login", {"account_id": self.account_id})
        self.assertEqual(r.status, 200, r.text)
        return r

    def create_account(self, **overrides):
        payload = {
            "label": "测试同学",
            "login_name": "20240001",
            "password": "pw-test-123",
            "school_id": "school-1",
            "school_name": "测试第一中学",
            "area_code": "320115",
            "remark": "集成测试账号",
        }
        payload.update(overrides)
        r = self.client.req("POST", "/api/admin/accounts", payload)
        if r.status == 200 and r.data and r.data.get("account"):
            self.account_id = r.data["account"]["id"]
        return r

    def test_01_auth_and_account_flow(self):
        # 健康检查公开；全站入口鉴权：未登录管理员时，选号、学生与媒体接口全部拒绝
        r = self.client.req("GET", "/api/health")
        self.assertEqual(r.status, 200)
        self.assertTrue(r.data["ok"])
        r = self.client.req("GET", "/api/admin/session")
        self.assertEqual(r.status, 200)
        self.assertFalse(r.data["authenticated"])
        r = self.client.req("GET", "/api/public/accounts")
        self.assertEqual(r.status, 401, r.text)
        self.assertIn("管理员", r.data["error"])
        r = self.client.req("GET", "/api/student/session")
        self.assertEqual(r.status, 401)
        r = self.client.req("POST", "/api/student/login", {"account_id": 1})
        self.assertEqual(r.status, 401)
        r = self.client.req("GET", "/api/media?url=" + urllib.parse.quote("http://127.0.0.1/media/a.jpg", safe=""))
        self.assertEqual(r.status, 401)

        # 后台接口未登录
        r = self.client.req("GET", "/api/admin/accounts")
        self.assertEqual(r.status, 401)

        # 管理员错误密码
        r = self.client.req("POST", "/api/admin/login", {"username": "admin", "password": "bad"})
        self.assertEqual(r.status, 401)

        # 管理员登录（入口验证通过后才可读取选号列表等）
        r = self.admin_login()
        self.assertTrue(r.data["admin"]["must_change_password"])
        r = self.client.req("GET", "/api/admin/session")
        self.assertTrue(r.data["authenticated"])
        r = self.client.req("GET", "/api/public/accounts")
        self.assertEqual(r.status, 200)
        self.assertEqual(r.data["accounts"], [])

        # 地区与学校
        r = self.client.req("GET", "/api/admin/areas")
        self.assertEqual(r.status, 200)
        codes = {a["code"] for a in r.data["areas"]}
        self.assertIn("320115", codes)
        self.assertIn("320102", codes)
        r = self.client.req("GET", "/api/admin/schools?ac3=320115&q=" + urllib.parse.quote("实验"))
        self.assertEqual(r.status, 200)
        self.assertEqual(len(r.data["schools"]), 1)
        self.assertEqual(r.data["schools"][0]["id"], "school-2")

        # 创建账号：错误密码校验失败
        r = self.create_account(password="wrong-password")
        self.assertEqual(r.status, 400, r.text)
        self.assertIn("密码错误", r.data["error"])

        # 创建成功
        r = self.create_account()
        self.assertEqual(r.status, 200, r.text)
        self.account_id = r.data["account"]["id"]
        self.assertEqual(r.data["account"]["student_name"], "测试同学")
        self.assertEqual(r.data["account"]["grade"], "9")

        # 重复账号
        r = self.create_account()
        self.assertEqual(r.status, 409)

        # 公共列表不泄露密码
        r = self.client.req("GET", "/api/public/accounts")
        self.assertEqual(r.status, 200)
        self.assertEqual(len(r.data["accounts"]), 1)
        self.assertNotIn("pw-test-123", json.dumps(r.data, ensure_ascii=False))
        self.assertNotIn("password", json.dumps(r.data, ensure_ascii=False).lower())

        # 未登录学生
        r = self.client.req("GET", "/api/student/session")
        self.assertFalse(r.data["authenticated"])
        r = self.client.req("GET", "/api/student/homeworks")
        self.assertEqual(r.status, 401)

        # 上游密码被改 -> 学生登录失败（401），不创建会话
        self.state.users["20240001"]["password"] = "changed-pw"
        r = self.client.req("POST", "/api/student/login", {"account_id": self.account_id})
        self.assertEqual(r.status, 401, r.text)
        self.assertIn("学号或密码错误", r.data["error"])
        self.state.users["20240001"]["password"] = "pw-test-123"

        # 正常登录
        r = self.student_login()
        self.assertEqual(r.data["user"]["name"], "测试同学")
        r = self.client.req("GET", "/api/student/session")
        self.assertTrue(r.data["authenticated"])
        self.assertEqual(r.data["account"]["id"], self.account_id)

    def test_02_remaining_homeworks_and_detail(self):
        self.admin_login()
        r = self.create_account()
        self.assertEqual(r.status, 200, r.text)
        self.account_id = r.data["account"]["id"]
        self.student_login()

        r = self.client.req("GET", "/api/student/homeworks")
        self.assertEqual(r.status, 200, r.text)
        data = r.data
        ids = [h["id"] for h in data["homeworks"]]
        # 含未提交 + 已完成可重答 + 美术进行中；不含已截止、未开始
        self.assertIn("hw-active-todo", ids)
        self.assertIn("hw-active-done", ids)
        self.assertIn("hw-active-art", ids)
        self.assertNotIn("hw-expired-done", ids)
        self.assertNotIn("hw-upcoming", ids)
        by_id = {h["id"]: h for h in data["homeworks"]}
        self.assertEqual(by_id["hw-active-todo"]["status"], "todo")
        self.assertEqual(by_id["hw-active-done"]["status"], "done")
        self.assertEqual(by_id["hw-active-done"]["status_label"], "已完成 · 可重答")
        self.assertTrue(by_id["hw-active-done"]["can_repeat"])
        self.assertEqual(by_id["hw-active-done"]["my_score"], 90.0)
        self.assertEqual(by_id["hw-active-art"]["subject_name"], "美术")
        self.assertIn("重新作答", data["definition"])
        # 默认排序：未提交在前，已完成在后
        self.assertEqual(ids[-1], "hw-active-done")

        # 已截止 / 未开始 / 不存在
        r = self.client.req("GET", "/api/student/homeworks/hw-expired-done")
        self.assertEqual(r.status, 403, r.text)
        r = self.client.req("GET", "/api/student/homeworks/hw-upcoming")
        self.assertEqual(r.status, 403, r.text)
        r = self.client.req("GET", "/api/student/homeworks/hw-missing")
        self.assertEqual(r.status, 404, r.text)

        # 详情：题序重排 + 媒体代理 + 标准答案
        r = self.client.req("GET", "/api/student/homeworks/hw-active-todo")
        self.assertEqual(r.status, 200, r.text)
        detail = r.data
        self.detail_todo = detail
        qids = [q["id"] for q in detail["questions"]]
        self.assertEqual(
            qids,
            ["q-single", "q-multi", "q-judge", "q-gap", "q-pair", "q-dnd", "q-rhythm", "q-sing"],
        )
        kinds = {q["id"]: q["answer_kind"] for q in detail["questions"]}
        self.assertEqual(kinds["q-gap"], "gapfilling")
        self.assertEqual(kinds["q-sing"], "singing")
        self.assertEqual(kinds["q-rhythm"], "rhythm")
        single = detail["questions"][0]
        self.assertEqual(single["standard_answer"], [2])
        self.assertTrue(single["images"][0].startswith("/api/media?url="))
        self.assertTrue(single["audios"][0].startswith("/api/media?url="))
        sing = detail["questions"][-1]
        self.assertEqual(sing["singing"]["lyricName"], "测试歌")
        self.assertTrue(sing["singing"]["lsm"][0].startswith("/api/media?url="))
        self.assertTrue(sing["singing"]["accompany"].startswith("/api/media?url="))
        gap = next(q for q in detail["questions"] if q["id"] == "q-gap")
        self.assertEqual(gap["gap"]["positions"], [0, 1])

        # 已完成作业详情：预填答案 + 云端旧录音
        r = self.client.req("GET", "/api/student/homeworks/hw-active-done")
        self.assertEqual(r.status, 200, r.text)
        done = r.data
        self.done_detail = done
        self.assertEqual(done["answers"].get("q-done-single"), [1])
        self.assertEqual(done["selected_recordings"].get("q-done-sing"), "remote:/old/remote-take.wav")
        self.assertIn("q-done-sing", done["remote_singing_by_q"])
        self.assertEqual(done["result"]["total_score"], 90.0)
        self.assertEqual(done["result"]["has_submission"], True)

    def test_03_media_cache_and_range(self):
        self.admin_login()
        r = self.create_account()
        self.account_id = r.data["account"]["id"]
        self.student_login()
        detail = self.client.req("GET", "/api/student/homeworks/hw-active-todo").data
        proxy_url = detail["questions"][0]["images"][0]
        r1 = self.client.req("GET", proxy_url)
        self.assertEqual(r1.status, 200, r1.text[:200])
        self.assertIn(r1.headers.get("X-Cache"), ("HIT", "MISS"))
        self.assertTrue(r1.raw.startswith(b"FAKE-MEDIA:"))
        self.assertIn("image/jpeg", r1.headers.get("Content-Type", ""))
        r2 = self.client.req("GET", proxy_url)
        self.assertEqual(r2.status, 200)
        self.assertEqual(r2.headers.get("X-Cache"), "HIT")
        self.assertEqual(r1.raw, r2.raw)
        # 未预取的地址：首次 MISS，第二次 HIT
        fresh_url = "/api/media?url=" + urllib.parse.quote(self.fake.base_url + "/media/unlisted.jpg", safe="")
        rf1 = self.client.req("GET", fresh_url)
        self.assertEqual(rf1.status, 200)
        self.assertEqual(rf1.headers.get("X-Cache"), "MISS")
        rf2 = self.client.req("GET", fresh_url)
        self.assertEqual(rf2.headers.get("X-Cache"), "HIT")
        self.assertEqual(rf1.raw, rf2.raw)
        # Range
        r3 = self.client.req("GET", fresh_url, headers={"Range": "bytes=0-19"})
        self.assertEqual(r3.status, 206)
        self.assertEqual(r3.raw, rf1.raw[:20])
        self.assertEqual(r3.headers.get("Content-Range"), f"bytes 0-19/{len(rf1.raw)}")
        # 缓存文件落盘
        cached = list((self.data_dir / "cache" / "media").rglob("*.jpg"))
        self.assertGreaterEqual(len(cached), 1)
        # 禁止代理任意外部地址
        bad = self.client.req("GET", "/api/media?url=" + urllib.parse.quote("http://example.com/a.jpg", safe=""))
        self.assertEqual(bad.status, 502, bad.text)
        # 未登录不能访问缓存代理
        anon = Client(self.base)
        self.assertEqual(anon.req("GET", proxy_url).status, 401)

    def test_04_recordings_draft_submit_and_reuse(self):
        self.admin_login()
        r = self.create_account()
        self.account_id = r.data["account"]["id"]
        self.student_login()
        detail = self.client.req("GET", "/api/student/homeworks/hw-active-todo").data
        qids = [q["id"] for q in detail["questions"]]
        sing_qid = "q-sing"

        # 生成三段不同录音
        wav1 = make_wav(1.0, 440)
        wav2 = make_wav(1.2, 880)
        wav3 = make_wav(0.7, 220)
        self.assertGreater(len(wav1), 10000)

        def upload(wav: bytes, name="test.wav"):
            return self.client.req(
                "POST",
                f"/api/student/recordings?hw_id=hw-active-todo&q_id={sing_qid}&label={urllib.parse.quote(name)}",
                wav,
                content_type="audio/wav",
            )

        r = upload(wav1, "第一段")
        self.assertEqual(r.status, 200, r.text)
        rec1 = r.data["recording"]
        self.assertEqual(rec1["take_no"], 1)
        r = upload(wav2, "第二段")
        self.assertEqual(r.status, 200, r.text)
        rec2 = r.data["recording"]
        self.assertEqual(rec2["take_no"], 2)
        self.assertNotEqual(rec1["id"], rec2["id"])

        # 非法/过小文件
        r = self.client.req(
            "POST",
            f"/api/student/recordings?hw_id=hw-active-todo&q_id={sing_qid}",
            b"not a wav",
            content_type="audio/wav",
        )
        self.assertEqual(r.status, 400)
        tiny = make_wav(0.2, 440)
        r = self.client.req(
            "POST",
            f"/api/student/recordings?hw_id=hw-active-todo&q_id={sing_qid}",
            tiny,
            content_type="audio/wav",
        )
        self.assertEqual(r.status, 400)

        # 两段录音独立落盘
        rec_dir = self.data_dir / "recordings" / f"account_{self.account_id}" / "hw-active-todo" / sing_qid
        path1 = self.app.recordings.abs_path(self.app.recordings.get(rec1["id"]))
        path2 = self.app.recordings.abs_path(self.app.recordings.get(rec2["id"]))
        self.assertNotEqual(path1, path2)
        self.assertEqual(len(list(rec_dir.glob("*.wav"))), 2)
        self.assertEqual(path1.read_bytes(), wav1)
        self.assertEqual(path2.read_bytes(), wav2)

        # 本地音频 Range
        r = self.client.req("GET", rec1["play_url"], headers={"Range": "bytes=0-11"})
        self.assertEqual(r.status, 206)
        self.assertEqual(r.raw, wav1[:12])

        # 录音列表
        r = self.client.req("GET", "/api/student/recordings?hw_id=hw-active-todo&q_id=q-sing")
        self.assertEqual(r.status, 200)
        self.assertEqual(len(r.data["recordings"]), 2)

        # 保存草稿：选第二段
        answers = {}
        for q in detail["questions"]:
            val = auto_fill_answer(q)
            if val is not None:
                answers[q["id"]] = val
        self.assertEqual(answers["q-single"], [2])
        self.assertEqual(answers["q-multi"], [0, 2])
        self.assertEqual(answers["q-judge"], [1])
        self.assertEqual(answers["q-gap"], {"0": "宫", "1": "商"})
        self.assertEqual(answers["q-pair"], {"0": 1, "1": 0})
        self.assertEqual(answers["q-dnd"], {"0": [1], "1": [0]})
        self.assertEqual(answers["q-rhythm"], [[1, 1], [0, 1]])
        self.assertNotIn("q-sing", answers)
        selected = {sing_qid: rec2["id"]}
        r = self.client.req(
            "PUT",
            "/api/student/homeworks/hw-active-todo/draft",
            {"answers": answers, "selected_recordings": selected},
        )
        self.assertEqual(r.status, 200, r.text)
        r = self.client.req("GET", "/api/student/homeworks/hw-active-todo")
        self.assertEqual(r.data["answers"]["q-single"], [2])
        self.assertEqual(r.data["selected_recordings"][sing_qid], rec2["id"])
        self.assertEqual(len(r.data["recording_library"]), 2)
        self.assertTrue(r.data["draft_updated_at"])

        # 第一次提交：只上传选中的第二段
        r = self.client.req(
            "POST",
            "/api/student/homeworks/hw-active-todo/submit",
            {"answers": answers, "selected_recordings": selected},
        )
        self.assertEqual(r.status, 200, r.text)
        result1 = r.data["result"]
        self.assertEqual(result1["total_score"], 94.0, result1)
        self.assertEqual(result1["full_score"], 100.0)
        self.assertEqual(len(result1["items"]), 8)
        self.assertFalse(result1["score_pending"])
        self.assertEqual(len(self.state.uploaded), 1)
        self.assertEqual(len(self.state.submissions_received), 1)
        sent = self.state.submissions_received[-1]["body"]
        self.assertEqual(set(sent["commits"].keys()), set(qids))
        sing_commit = sent["commits"][sing_qid]["answer"]
        self.assertEqual(len(sing_commit), 1)
        first_url = sing_commit[0]["url"]
        self.assertTrue(first_url.startswith("/upload/singCommits/q-sing/"))
        self.assertEqual(sing_commit[0]["qId"], sing_qid)
        self.assertEqual(sing_commit[0]["qIndex"], 0)
        self.assertEqual(sent["commits"]["q-pair"]["answer"], {"0": 1, "1": 0})
        self.assertEqual(sent["commits"]["q-rhythm"]["answer"], [[1, 1], [0, 1]])
        self.assertEqual(sent["type"], 1)
        # 草稿已清空，但重新进入可看到上次答案与录音
        r = self.client.req("GET", "/api/student/homeworks/hw-active-todo")
        self.assertIsNone(r.data["draft_updated_at"])
        self.assertEqual(r.data["answers"]["q-single"], [2])
        self.assertEqual(r.data["selected_recordings"][sing_qid], rec2["id"])
        # 本地两段录音均保留，第二段记录了远端地址
        self.assertEqual(len(list(rec_dir.glob("*.wav"))), 2)
        self.assertEqual(path1.read_bytes(), wav1)
        self.assertEqual(path2.read_bytes(), wav2)
        rec2_row = self.app.recordings.get(rec2["id"])
        self.assertEqual(rec2_row["remote_url"], first_url)

        # 提交后作业从“未提交”变为“已完成可重答”，仍在剩余作业列表中
        hws = self.client.req("GET", "/api/student/homeworks").data["homeworks"]
        hw = next(h for h in hws if h["id"] == "hw-active-todo")
        self.assertEqual(hw["status"], "done")
        self.assertEqual(hw["status_label"], "已完成 · 可重答")
        self.assertTrue(hw["can_repeat"])
        self.assertEqual(hw["my_score"], 94.0)
        self.assertIn("hw-active-todo", [h["id"] for h in hws])

        # 第二次提交：复用第二段 -> 不重新上传，远端地址不变
        r = self.client.req(
            "POST",
            "/api/student/homeworks/hw-active-todo/submit",
            {"answers": answers, "selected_recordings": selected},
        )
        self.assertEqual(r.status, 200, r.text)
        self.assertEqual(len(self.state.uploaded), 1)
        self.assertEqual(
            self.state.submissions_received[-1]["body"]["commits"][sing_qid]["answer"][0]["url"],
            first_url,
        )
        self.assertEqual(len(list(rec_dir.glob("*.wav"))), 2)

        # 第三次提交：改用第一段旧录音 -> 只上传第一段，旧文件不被覆盖
        r = self.client.req(
            "POST",
            "/api/student/homeworks/hw-active-todo/submit",
            {"answers": answers, "selected_recordings": {sing_qid: rec1["id"]}},
        )
        self.assertEqual(r.status, 200, r.text)
        self.assertEqual(len(self.state.uploaded), 2)
        second_url = self.state.submissions_received[-1]["body"]["commits"][sing_qid]["answer"][0]["url"]
        self.assertNotEqual(second_url, first_url)
        self.assertEqual(self.app.recordings.get(rec1["id"])["remote_url"], second_url)
        self.assertEqual(len(list(rec_dir.glob("*.wav"))), 2)
        self.assertEqual(path1.read_bytes(), wav1)
        self.assertEqual(path2.read_bytes(), wav2)

        # 录一段新的第三段 -> 新增文件，不覆盖旧文件
        r = upload(wav3, "第三段")
        self.assertEqual(r.status, 200, r.text)
        rec3 = r.data["recording"]
        self.assertEqual(rec3["take_no"], 3)
        path3 = self.app.recordings.abs_path(self.app.recordings.get(rec3["id"]))
        self.assertEqual(len(list(rec_dir.glob("*.wav"))), 3)
        self.assertEqual(path1.read_bytes(), wav1)
        self.assertEqual(path2.read_bytes(), wav2)
        self.assertEqual(path3.read_bytes(), wav3)
        r = self.client.req(
            "POST",
            "/api/student/homeworks/hw-active-todo/submit",
            {"answers": answers, "selected_recordings": {sing_qid: rec3["id"]}},
        )
        self.assertEqual(r.status, 200, r.text)
        self.assertEqual(len(self.state.uploaded), 3)
        third_url = self.state.submissions_received[-1]["body"]["commits"][sing_qid]["answer"][0]["url"]
        self.assertNotIn(third_url, (first_url, second_url))
        self.assertEqual(len(list(rec_dir.glob("*.wav"))), 3)

        # 结果接口
        r = self.client.req("GET", "/api/student/homeworks/hw-active-todo/result")
        self.assertEqual(r.status, 200, r.text)
        self.assertEqual(r.data["result"]["total_score"], 94.0)
        self.assertEqual(r.data["result"]["has_submission"], True)

        # 已完成作业：复用云端旧录音提交，不触发上传
        done = self.client.req("GET", "/api/student/homeworks/hw-active-done").data
        before_uploads = len(self.state.uploaded)
        r = self.client.req(
            "POST",
            "/api/student/homeworks/hw-active-done/submit",
            {
                "answers": {"q-done-single": [1]},
                "selected_recordings": {"q-done-sing": done["selected_recordings"]["q-done-sing"]},
            },
        )
        self.assertEqual(r.status, 200, r.text)
        self.assertEqual(len(self.state.uploaded), before_uploads)
        self.assertEqual(
            self.state.submissions_received[-1]["body"]["commits"]["q-done-sing"]["answer"][0]["url"],
            "/old/remote-take.wav",
        )

        # 已截止作业提交被拒
        r = self.client.req(
            "POST",
            "/api/student/homeworks/hw-expired-done/submit",
            {"answers": {}, "selected_recordings": {}},
        )
        self.assertEqual(r.status, 403, r.text)

        self.rec1, self.rec2, self.rec3 = rec1, rec2, rec3

    def test_05_admin_management_and_cleanup(self):
        # 准备：一个账号、一段录音、一次提交、一次媒体缓存
        self.admin_login()
        r = self.create_account()
        self.assertEqual(r.status, 200, r.text)
        acc_id = r.data["account"]["id"]
        self.student_login()
        detail = self.client.req("GET", "/api/student/homeworks/hw-active-todo").data
        answers = {}
        for q in detail["questions"]:
            val = auto_fill_answer(q)
            if val is not None:
                answers[q["id"]] = val
        r = self.client.req(
            "POST",
            "/api/student/recordings?hw_id=hw-active-todo&q_id=q-sing",
            make_wav(1.0, 440),
            content_type="audio/wav",
        )
        self.assertEqual(r.status, 200, r.text)
        rec_id = r.data["recording"]["id"]
        r = self.client.req(
            "POST",
            "/api/student/homeworks/hw-active-todo/submit",
            {"answers": answers, "selected_recordings": {"q-sing": rec_id}},
        )
        self.assertEqual(r.status, 200, r.text)
        img_url = detail["questions"][0]["images"][0]
        self.assertEqual(self.client.req("GET", img_url).status, 200)

        admin = Client(self.base)
        r = admin.req("POST", "/api/admin/login", {"username": "admin", "password": "admin123"})
        self.assertEqual(r.status, 200, r.text)
        r = admin.req("GET", "/api/admin/accounts")
        accounts = r.data["accounts"]
        self.assertEqual(len(accounts), 1)
        self.assertEqual(accounts[0]["id"], acc_id)
        self.assertEqual(accounts[0]["recording_count"], 1)
        self.assertEqual(accounts[0]["submission_count"], 1)

        # 概览
        r = admin.req("GET", "/api/admin/overview")
        self.assertEqual(r.status, 200, r.text)
        ov = r.data
        self.assertEqual(ov["stats"]["accounts"], 1)
        self.assertEqual(ov["stats"]["recordings"]["count"], 1)
        self.assertEqual(ov["stats"]["submissions"], 1)
        self.assertGreaterEqual(ov["stats"]["media"]["files"], 1)
        self.assertEqual(len(ov["recent_submissions"]), 1)

        # 录音库 + 管理端播放 + Range
        r = admin.req("GET", "/api/admin/recordings")
        self.assertEqual(r.status, 200, r.text)
        recs = r.data["recordings"]
        self.assertEqual(len(recs), 1)
        self.assertTrue(recs[0]["uploaded"])
        r = admin.req("GET", recs[0]["play_url"], headers={"Range": "bytes=0-15"})
        self.assertEqual(r.status, 206)
        self.assertEqual(len(r.raw), 16)
        # 没有管理员会话时，学生/选号/后台录音接口全部不可访问
        anon = Client(self.base)
        self.assertEqual(anon.req("GET", "/api/public/accounts").status, 401)
        self.assertEqual(anon.req("POST", "/api/student/login", {"account_id": acc_id}).status, 401)
        self.assertEqual(anon.req("GET", "/api/admin/recordings").status, 401)
        self.assertEqual(anon.req("GET", recs[0]["play_url"]).status, 401)

        # 测试账号登录
        r = admin.req("POST", f"/api/admin/accounts/{acc_id}/test", {})
        self.assertEqual(r.status, 200, r.text)
        self.assertEqual(r.data["user"]["name"], "测试同学")

        # 编辑账号：留空密码保持原密码
        r = admin.req(
            "PUT",
            f"/api/admin/accounts/{acc_id}",
            {
                "label": "测试同学（改）",
                "login_name": "20240001",
                "password": "",
                "school_id": "school-1",
                "school_name": "测试第一中学",
                "area_code": "320115",
                "remark": "已编辑",
            },
        )
        self.assertEqual(r.status, 200, r.text)
        self.assertEqual(r.data["account"]["label"], "测试同学（改）")
        # 用原密码仍可登录（新会话也需要先通过管理员入口）
        c2 = Client(self.base)
        self.assertEqual(c2.req("POST", "/api/admin/login", {"username": "admin", "password": "admin123"}).status, 200)
        r = c2.req("POST", "/api/student/login", {"account_id": acc_id})
        self.assertEqual(r.status, 200, r.text)

        # 改错密码被上游校验拦截
        r = admin.req(
            "PUT",
            f"/api/admin/accounts/{acc_id}",
            {"login_name": "20240001", "password": "bad-new-pw", "school_id": "school-1"},
        )
        self.assertEqual(r.status, 400, r.text)
        self.assertIn("密码错误", r.data["error"])
        c3 = Client(self.base)
        self.assertEqual(c3.req("POST", "/api/admin/login", {"username": "admin", "password": "admin123"}).status, 200)
        r = c3.req("POST", "/api/student/login", {"account_id": acc_id})
        self.assertEqual(r.status, 200, r.text)

        # 修改管理员密码
        r = admin.req("POST", "/api/admin/password", {"current_password": "bad", "new_password": "newpass123"})
        self.assertEqual(r.status, 400)
        r = admin.req("POST", "/api/admin/password", {"current_password": "admin123", "new_password": "newpass123"})
        self.assertEqual(r.status, 200, r.text)
        # 当前会话仍有效
        self.assertEqual(admin.req("GET", "/api/admin/accounts").status, 200)
        # 旧密码登录失败，新密码成功
        c4 = Client(self.base)
        self.assertEqual(c4.req("POST", "/api/admin/login", {"username": "admin", "password": "admin123"}).status, 401)
        self.assertEqual(c4.req("POST", "/api/admin/login", {"username": "admin", "password": "newpass123"}).status, 200)

        # 清理媒体缓存
        r = admin.req("POST", "/api/admin/cache/clear", {})
        self.assertEqual(r.status, 200, r.text)
        self.assertEqual(r.data["media"]["files"], 0)
        self.assertEqual(admin.req("GET", "/api/admin/overview").data["stats"]["media"]["files"], 0)

        # 删除账号：账号、草稿、提交与会话删除；共享录音库中的音频保留
        acc_dir = self.data_dir / "recordings" / f"account_{acc_id}"
        self.assertTrue(acc_dir.exists())
        r = admin.req("DELETE", f"/api/admin/accounts/{acc_id}")
        self.assertEqual(r.status, 200, r.text)
        self.assertTrue(acc_dir.exists())
        self.assertEqual(admin.req("GET", "/api/admin/accounts").data["accounts"], [])
        ov_after = admin.req("GET", "/api/admin/overview").data
        self.assertEqual(ov_after["stats"]["recordings"]["count"], 1)
        recs_after = admin.req("GET", "/api/admin/recordings").data["recordings"]
        self.assertEqual(len(recs_after), 1)
        self.assertEqual(recs_after[0]["account_label"], "测试同学")
        self.assertTrue(self.app.recordings.abs_path(self.app.recordings.get(recs_after[0]["id"])).exists())
        c5 = Client(self.base)
        self.assertEqual(c5.req("POST", "/api/admin/login", {"username": "admin", "password": "newpass123"}).status, 200)
        self.assertEqual(c5.req("POST", "/api/student/login", {"account_id": acc_id}).status, 404)

    def test_08_shared_audio_library_and_answer_isolation(self):
        self.admin_login()
        r = self.create_account()
        self.assertEqual(r.status, 200, r.text)
        acc_a = r.data["account"]["id"]
        r = self.create_account(label="李同学", login_name="20241030", password="pw-test-456")
        self.assertEqual(r.status, 200, r.text)
        acc_b = r.data["account"]["id"]

        # 账号 A 登录，初始共享录音库为空
        r = self.client.req("POST", "/api/student/login", {"account_id": acc_a})
        self.assertEqual(r.status, 200, r.text)
        detail_todo = self.client.req("GET", "/api/student/homeworks/hw-active-todo").data
        self.assertEqual(detail_todo["recording_library"], [])
        self.assertEqual(detail_todo["answers"], {})
        self.assertIsNone(detail_todo["selected_recordings"]["q-sing"])
        answers_todo = {}
        for q in detail_todo["questions"]:
            val = auto_fill_answer(q)
            if val is not None:
                answers_todo[q["id"]] = val

        # A 在“进行中的音乐作业”上传一段录音（带曲目/作业来源）
        wav_a = make_wav(1.0, 520)
        upload_url = (
            "/api/student/recordings?hw_id=hw-active-todo&q_id=q-sing&label="
            + urllib.parse.quote("A的录音")
            + "&song_name=" + urllib.parse.quote("测试歌")
            + "&hw_title=" + urllib.parse.quote("进行中的音乐作业（含全部题型）")
        )
        r = self.client.req("POST", upload_url, wav_a, content_type="audio/wav")
        self.assertEqual(r.status, 200, r.text)
        take_a = r.data["recording"]
        self.assertEqual(take_a["take_no"], 1)
        self.assertEqual(take_a["song_name"], "测试歌")
        self.assertEqual(take_a["origin_account_label"], "测试同学")
        self.assertEqual(take_a["origin_hw_title"], "进行中的音乐作业（含全部题型）")

        # 保存作业 1 草稿（答案 1 + 录音 take_a）
        r = self.client.req(
            "PUT", "/api/student/homeworks/hw-active-todo/draft",
            {"answers": answers_todo, "selected_recordings": {"q-sing": take_a["id"]}},
        )
        self.assertEqual(r.status, 200, r.text)

        # 打开“已完成可重答”的另一份作业：共享录音库可见，但答案/默认选择不串作业
        detail_done = self.client.req("GET", "/api/student/homeworks/hw-active-done").data
        self.assertEqual(len(detail_done["recording_library"]), 1)
        self.assertEqual(detail_done["recording_library"][0]["id"], take_a["id"])
        self.assertEqual(detail_done["recording_library"][0]["origin_hw_id"], "hw-active-todo")
        # 另一份作业只有它自己的上次提交答案，不包含作业 1 的自动填入答案
        self.assertEqual(detail_done["answers"], {"q-done-single": [1]})
        self.assertNotIn("q-single", detail_done["answers"])
        # 曲目不同（测试歌 vs 旧歌）时，不会把共享库里别的曲目自动选中；默认仍是本题的云端旧录音
        self.assertEqual(detail_done["selected_recordings"]["q-done-sing"], "remote:/old/remote-take.wav")

        # 为已完成作业明确选用共享录音 take_a（用于另一道演唱题 q-done-sing）
        r = self.client.req(
            "PUT", "/api/student/homeworks/hw-active-done/draft",
            {"answers": {"q-done-single": [1]}, "selected_recordings": {"q-done-sing": take_a["id"]}},
        )
        self.assertEqual(r.status, 200, r.text)
        # 作业 1 的答案与选择保持独立，不受作业 2 草稿影响
        todo_again = self.client.req("GET", "/api/student/homeworks/hw-active-todo").data
        self.assertEqual(todo_again["answers"], answers_todo)
        self.assertEqual(todo_again["selected_recordings"]["q-sing"], take_a["id"])
        done_again = self.client.req("GET", "/api/student/homeworks/hw-active-done").data
        self.assertEqual(done_again["selected_recordings"]["q-done-sing"], take_a["id"])
        self.assertEqual(done_again["answers"], {"q-done-single": [1]})

        # 作业 2 提交：同一段本地录音按 q-done-sing 上传一次；重复提交复用同一云端地址
        r = self.client.req(
            "POST", "/api/student/homeworks/hw-active-done/submit",
            {"answers": {"q-done-single": [1]}, "selected_recordings": {"q-done-sing": take_a["id"]}},
        )
        self.assertEqual(r.status, 200, r.text)
        self.assertEqual(len(self.state.uploaded), 1)
        url_done_1 = self.state.submissions_received[-1]["body"]["commits"]["q-done-sing"]["answer"][0]["url"]
        self.assertTrue(url_done_1.startswith("/upload/singCommits/q-done-sing/"))
        r = self.client.req(
            "POST", "/api/student/homeworks/hw-active-done/submit",
            {"answers": {"q-done-single": [1]}, "selected_recordings": {"q-done-sing": take_a["id"]}},
        )
        self.assertEqual(r.status, 200, r.text)
        self.assertEqual(len(self.state.uploaded), 1)
        self.assertEqual(
            self.state.submissions_received[-1]["body"]["commits"]["q-done-sing"]["answer"][0]["url"],
            url_done_1,
        )

        # 作业 1 也选用同一段共享录音提交：按 q-sing 再上传一次对应云端副本，互不影响
        r = self.client.req(
            "POST", "/api/student/homeworks/hw-active-todo/submit",
            {"answers": answers_todo, "selected_recordings": {"q-sing": take_a["id"]}},
        )
        self.assertEqual(r.status, 200, r.text)
        self.assertEqual(len(self.state.uploaded), 2)
        url_todo = self.state.submissions_received[-1]["body"]["commits"]["q-sing"]["answer"][0]["url"]
        self.assertTrue(url_todo.startswith("/upload/singCommits/q-sing/"))
        self.assertNotEqual(url_todo, url_done_1)
        # 再次提交作业 1 仍复用各自的云端副本
        r = self.client.req(
            "POST", "/api/student/homeworks/hw-active-todo/submit",
            {"answers": answers_todo, "selected_recordings": {"q-sing": take_a["id"]}},
        )
        self.assertEqual(r.status, 200, r.text)
        self.assertEqual(len(self.state.uploaded), 2)

        # 账号 B 也能看到账号 A 上传的共享录音，但答案草稿互相隔离（用美术作业 hw-active-art 验证）
        r = self.client.req("POST", "/api/student/login", {"account_id": acc_b})
        self.assertEqual(r.status, 200, r.text)
        detail_b = self.client.req("GET", "/api/student/homeworks/hw-active-art").data
        self.assertEqual(len(detail_b["recording_library"]), 1)
        self.assertEqual(detail_b["recording_library"][0]["id"], take_a["id"])
        self.assertEqual(detail_b["answers"], {})
        r = self.client.req(
            "PUT", "/api/student/homeworks/hw-active-art/draft",
            {"answers": {"q-art": [1]}, "selected_recordings": {}},
        )
        self.assertEqual(r.status, 200, r.text)
        # 切回账号 A：A 的美术作业答案未被 B 的草稿覆盖
        r = self.client.req("POST", "/api/student/login", {"account_id": acc_a})
        self.assertEqual(r.status, 200, r.text)
        detail_a_art = self.client.req("GET", "/api/student/homeworks/hw-active-art").data
        self.assertEqual(detail_a_art["answers"], {})
        # B 的草稿仍然独立存在
        r = self.client.req("POST", "/api/student/login", {"account_id": acc_b})
        self.assertEqual(r.status, 200, r.text)
        detail_b_after = self.client.req("GET", "/api/student/homeworks/hw-active-art").data
        self.assertEqual(detail_b_after["answers"], {"q-art": [1]})
        self.assertEqual(detail_b_after["recording_library"][0]["id"], take_a["id"])

    def test_07_recording_upload_filename_and_gate(self):
        self.admin_login()
        r = self.create_account()
        self.assertEqual(r.status, 200, r.text)
        acc_id = r.data["account"]["id"]
        self.student_login()
        wav = make_wav(0.9, 330)
        filename = "上传测试录音.wav"
        path = "/api/student/recordings?hw_id=hw-active-todo&q_id=q-sing&filename=" + urllib.parse.quote(filename)
        r = self.client.req("POST", path, wav, content_type="audio/wav")
        self.assertEqual(r.status, 200, r.text)
        rec = r.data["recording"]
        self.assertEqual(rec["label"], filename)
        self.assertEqual(rec["take_no"], 1)
        self.assertEqual(rec["duration_ms"], 900)
        self.assertFalse(rec["uploaded"])
        # 未登录管理员不能上传或读取录音
        anon = Client(self.base)
        self.assertEqual(anon.req("POST", path, wav, content_type="audio/wav").status, 401)
        self.assertEqual(anon.req("GET", rec["play_url"]).status, 401)
        # 非 WAV 且无法转码时返回 400 而不是 500
        bad_path = "/api/student/recordings?hw_id=hw-active-todo&q_id=q-sing&filename=bad.mp3"
        r = self.client.req("POST", bad_path, b"not an audio file" * 1000, content_type="audio/mpeg")
        self.assertEqual(r.status, 400, r.text)
        # 非法音频类型
        r = self.client.req("POST", path, b"hello", content_type="text/plain")
        self.assertEqual(r.status, 415, r.text)

    def test_09_admin_recording_note_and_delete(self):
        self.admin_login()
        r = self.create_account()
        self.assertEqual(r.status, 200, r.text)
        acc_id = r.data["account"]["id"]
        self.student_login()
        wav = make_wav(0.9, 420)
        path = "/api/student/recordings?hw_id=hw-active-todo&q_id=q-sing&label=" + urllib.parse.quote("可管理测试.wav") + "&song_name=" + urllib.parse.quote("测试歌")
        r = self.client.req("POST", path, wav, content_type="audio/wav")
        self.assertEqual(r.status, 200, r.text)
        rec = r.data["recording"]
        rid = rec["id"]
        file_path = self.app.recordings.abs_path(self.app.recordings.get(rid))
        self.assertTrue(file_path.exists())

        admin = Client(self.base)
        self.assertEqual(admin.req("POST", "/api/admin/login", {"username": "admin", "password": "admin123"}).status, 200)
        # 添加备注（自动去除首尾空白）
        r = admin.req("PUT", f"/api/admin/recordings/{rid}", {"note": "  范唱对齐版，优先选用  "})
        self.assertEqual(r.status, 200, r.text)
        self.assertEqual(r.data["recording"]["note"], "范唱对齐版，优先选用")
        r = admin.req("GET", "/api/admin/recordings")
        self.assertEqual(r.data["recordings"][0]["note"], "范唱对齐版，优先选用")
        # 学生答题页共享录音库立即可见备注
        r = self.client.req("GET", "/api/student/homeworks/hw-active-todo")
        self.assertEqual(r.data["recording_library"][0]["note"], "范唱对齐版，优先选用")
        # 备注过长与不存在
        r = admin.req("PUT", f"/api/admin/recordings/{rid}", {"note": "x" * 301})
        self.assertEqual(r.status, 400, r.text)
        r = admin.req("PUT", "/api/admin/recordings/999999", {"note": "不存在"})
        self.assertEqual(r.status, 404, r.text)
        # 留空清除备注
        r = admin.req("PUT", f"/api/admin/recordings/{rid}", {"note": "   "})
        self.assertEqual(r.status, 200, r.text)
        self.assertEqual(r.data["recording"]["note"], "")
        # 学生草稿选中该录音后，管理员删除：库、文件、音频接口同步清理，详情优雅回退
        self.client.req(
            "PUT", "/api/student/homeworks/hw-active-todo/draft",
            {"answers": {}, "selected_recordings": {"q-sing": rid}},
        )
        r = admin.req("DELETE", f"/api/admin/recordings/{rid}")
        self.assertEqual(r.status, 200, r.text)
        self.assertFalse(file_path.exists())
        self.assertEqual(admin.req("GET", "/api/admin/recordings").data["recordings"], [])
        self.assertEqual(admin.req("GET", "/api/admin/overview").data["stats"]["recordings"]["count"], 0)
        self.assertEqual(admin.req("DELETE", f"/api/admin/recordings/{rid}").status, 404)
        self.assertEqual(admin.req("PUT", f"/api/admin/recordings/{rid}", {"note": "x"}).status, 404)
        self.assertEqual(admin.req("GET", f"/api/admin/recordings/{rid}/audio").status, 404)
        self.assertEqual(self.client.req("GET", rec["play_url"]).status, 404)
        detail = self.client.req("GET", "/api/student/homeworks/hw-active-todo").data
        self.assertEqual(detail["recording_library"], [])
        self.assertIsNone(detail["selected_recordings"]["q-sing"])
        # 删除后仍可继续上传新录音
        r = self.client.req("POST", path, wav, content_type="audio/wav")
        self.assertEqual(r.status, 200, r.text)
        self.assertEqual(len(admin.req("GET", "/api/admin/recordings").data["recordings"]), 1)

    def test_10_token_auth(self):
        # 无 Cookie 的客户端：完全依赖 Mini App 的请求头 / 媒体 URL 查询参数令牌
        c = Client(self.base)
        r = c.req("POST", "/api/admin/login", {"username": "admin", "password": "admin123"})
        self.assertEqual(r.status, 200, r.text)
        admin_tok = r.data.get("token")
        self.assertTrue(admin_tok)
        c.jar.clear()
        H_ADMIN = {"X-Yice-Admin-Token": admin_tok}
        r = c.req("GET", "/api/admin/session", headers=H_ADMIN)
        self.assertTrue(r.data["authenticated"])
        r = c.req("GET", "/api/admin/session")
        self.assertFalse(r.data["authenticated"])
        r = c.req("GET", "/api/public/accounts")
        self.assertEqual(r.status, 401)
        r = c.req("GET", "/api/public/accounts", headers=H_ADMIN)
        self.assertEqual(r.status, 200)
        # 创建账号 + 用管理员头登录学生，拿到学生令牌
        r = c.req("POST", "/api/admin/accounts", {
            "label": "测试同学", "login_name": "20240001", "password": "pw-test-123",
            "school_id": "school-1", "school_name": "测试第一中学", "area_code": "320115",
        }, headers=H_ADMIN)
        self.assertEqual(r.status, 200, r.text)
        acc_id = r.data["account"]["id"]
        r = c.req("POST", "/api/student/login", {"account_id": acc_id}, headers=H_ADMIN)
        self.assertEqual(r.status, 200, r.text)
        student_tok = r.data.get("token")
        self.assertTrue(student_tok)
        c.jar.clear()
        H_BOTH = dict(H_ADMIN)
        H_BOTH["X-Yice-Student-Token"] = student_tok
        # 学生作业数据
        r = c.req("GET", "/api/student/homeworks", headers=H_BOTH)
        self.assertEqual(r.status, 200, r.text)
        self.assertIn("hw-active-todo", [h["id"] for h in r.data["homeworks"]])
        r = c.req("GET", "/api/student/homeworks/hw-active-todo", headers=H_BOTH)
        self.assertEqual(r.status, 200, r.text)
        detail = r.data
        image_url = detail["questions"][0]["images"][0]
        # 媒体 URL：接口返回的是相对地址，Mini App 端自行拼 base + 查询参数；
        # 这里模拟媒体元素带 admin_token/student_token 查询参数直接访问
        q = urllib.parse.urlencode({"admin_token": admin_tok, "student_token": student_tok})
        r = c.req("GET", image_url + "&" + q)
        self.assertEqual(r.status, 200, r.text[:120])
        self.assertTrue(r.raw.startswith(b"FAKE-MEDIA:"))
        self.assertEqual(c.req("GET", image_url + "&admin_token=" + admin_tok).status, 401)
        # 录音上传（WAV Blob）与音频 URL 查询令牌访问
        wav = make_wav(0.9, 440)
        path = "/api/student/recordings?hw_id=hw-active-todo&q_id=q-sing&filename=" + urllib.parse.quote("mini.wav") + "&song_name=" + urllib.parse.quote("测试歌")
        r = c.req("POST", path, wav, headers=H_BOTH, content_type="audio/wav")
        self.assertEqual(r.status, 200, r.text)
        rec = r.data["recording"]
        self.assertEqual(rec["label"], "mini.wav")
        self.assertEqual(rec["song_name"], "测试歌")
        r = c.req("GET", rec["play_url"] + "?" + q)
        self.assertEqual(r.status, 200, r.text[:120])
        self.assertEqual(r.raw, wav)
        self.assertEqual(c.req("GET", rec["play_url"]).status, 401)  # 无令牌
        # 管理员录音列表、备注修改与管理员音频试听（仅需 admin_token）
        r = c.req("GET", "/api/admin/recordings", headers=H_ADMIN)
        self.assertEqual(r.status, 200, r.text)
        self.assertEqual(len(r.data["recordings"]), 1)
        r = c.req("PUT", f"/api/admin/recordings/{rec['id']}", {"note": "测试备注"}, headers=H_ADMIN)
        self.assertEqual(r.status, 200, r.text)
        self.assertEqual(r.data["recording"]["note"], "测试备注")
        admin_audio_url = r.data["recording"]["play_url"]
        r = c.req("GET", admin_audio_url + "?admin_token=" + admin_tok)
        self.assertEqual(r.status, 200, r.text[:120])
        self.assertEqual(r.raw, wav)
        # 学生退出：学生令牌失效，但管理员令牌仍有效
        r = c.req("POST", "/api/student/logout", {}, headers=H_BOTH)
        self.assertEqual(r.status, 200, r.text)
        r = c.req("GET", "/api/student/session", headers=H_BOTH)
        self.assertEqual(r.status, 200)
        self.assertFalse(r.data["authenticated"])
        # 管理员退出后管理员令牌失效
        r = c.req("POST", "/api/admin/logout", {}, headers=H_ADMIN)
        self.assertEqual(r.status, 200, r.text)
        r = c.req("GET", "/api/admin/session", headers=H_ADMIN)
        self.assertFalse(r.data["authenticated"])

    def test_11_preset_answer_bank(self):
        # 未登录不可访问题库接口
        anon = Client(self.base)
        self.assertEqual(anon.req("GET", "/api/admin/presets").status, 401)
        admin_tok = self.admin_login().data["token"]
        # 没有账号时同步给出明确提示
        r = self.client.req("POST", "/api/admin/presets/sync", {})
        self.assertEqual(r.status, 400, r.text)
        self.assertIn("学生账号", r.data["error"])

        r = self.create_account()
        self.assertEqual(r.status, 200, r.text)
        self.account_id = r.data["account"]["id"]

        # 从艺测同步开放作业：导入客观题/节奏题，跳过演唱题，不含已截止/未开始作业
        r = self.client.req("POST", "/api/admin/presets/sync", {})
        self.assertEqual(r.status, 200, r.text)
        sync = r.data
        self.assertTrue(sync["ok"])
        self.assertEqual(sync["homeworks"], 3)
        self.assertEqual(sync["added"], 9)
        self.assertEqual(sync["updated"], 0)
        self.assertEqual(sync["skipped"], 2)

        r = self.client.req("GET", "/api/admin/presets")
        self.assertEqual(r.status, 200, r.text)
        bank = r.data
        self.assertEqual(bank["stats"]["total"], 9)
        self.assertEqual(bank["stats"]["homeworks"], 3)
        self.assertEqual(bank["stats"]["answered"], 9)
        self.assertEqual(bank["stats"]["customized"], 0)
        hw_ids = {h["hw_id"] for h in bank["homeworks"]}
        self.assertEqual(hw_ids, {"hw-active-todo", "hw-active-done", "hw-active-art"})
        by_qid = {p["q_id"]: p for p in bank["presets"]}
        self.assertNotIn("q-sing", by_qid)
        self.assertNotIn("q-done-sing", by_qid)
        self.assertEqual(by_qid["q-single"]["answer"], [2])
        self.assertEqual(by_qid["q-pair"]["answer"], {"0": 1, "1": 0})
        self.assertEqual(by_qid["q-rhythm"]["answer"], [[1, 1], [0, 1]])
        self.assertEqual(by_qid["q-art"]["answer"], [0])
        self.assertEqual(by_qid["q-art"]["subject_name"], "美术")
        self.assertEqual(by_qid["q-art"]["q_type_name"], "单选题")
        single_id = by_qid["q-single"]["id"]

        # 学生答题详情：预设答案初始与标准答案一致，字段完整
        self.student_login()
        detail = self.client.req("GET", "/api/student/homeworks/hw-active-todo").data
        q_single = next(q for q in detail["questions"] if q["id"] == "q-single")
        self.assertEqual(q_single["standard_answer"], [2])
        self.assertEqual(q_single["preset_answer"], [2])
        self.assertFalse(q_single["preset_customized"])
        self.assertEqual(auto_fill_answer(q_single), [2])

        # 后台编辑预设：越界/空答案/错误类型都被拒绝
        r = self.client.req("PUT", f"/api/admin/presets/{single_id}", {"answer": [99]})
        self.assertEqual(r.status, 400, r.text)
        r = self.client.req("PUT", f"/api/admin/presets/{single_id}", {"answer": []})
        self.assertEqual(r.status, 400, r.text)
        pair_id = by_qid["q-pair"]["id"]
        r = self.client.req("PUT", f"/api/admin/presets/{pair_id}", {"answer": {"0": 99}})
        self.assertEqual(r.status, 400, r.text)
        r = self.client.req("PUT", "/api/admin/presets/999999", {"answer": [0]})
        self.assertEqual(r.status, 404, r.text)

        # 修改预设答案：覆盖题目标准答案供一键填入，同时保留 standard_answer
        r = self.client.req("PUT", f"/api/admin/presets/{single_id}", {"answer": [1]})
        self.assertEqual(r.status, 200, r.text)
        updated = r.data["preset"]
        self.assertEqual(updated["answer"], [1])
        self.assertEqual(updated["standard_answer"], [2])
        self.assertTrue(updated["customized"])

        detail = self.client.req("GET", "/api/student/homeworks/hw-active-todo").data
        q_single = next(q for q in detail["questions"] if q["id"] == "q-single")
        self.assertEqual(q_single["standard_answer"], [2])
        self.assertEqual(q_single["preset_answer"], [1])
        self.assertTrue(q_single["preset_customized"])
        self.assertEqual(auto_fill_answer(q_single), [1])
        # 其他题目未受影响
        q_multi = next(q for q in detail["questions"] if q["id"] == "q-multi")
        self.assertEqual(q_multi["preset_answer"], [0, 2])

        # 再次同步：不覆盖已自定义答案，只更新其他题目的标准答案
        r = self.client.req("POST", "/api/admin/presets/sync", {})
        self.assertEqual(r.status, 200, r.text)
        self.assertEqual(r.data["added"], 0)
        self.assertEqual(r.data["custom_kept"], 1)
        self.assertEqual(r.data["updated"], 8)
        bank = self.client.req("GET", "/api/admin/presets").data
        by_qid = {p["q_id"]: p for p in bank["presets"]}
        self.assertEqual(by_qid["q-single"]["answer"], [1])
        self.assertEqual(by_qid["q-single"]["standard_answer"], [2])
        self.assertEqual(by_qid["q-single"]["customized"], True)

        # 恢复题目标准答案
        r = self.client.req("POST", f"/api/admin/presets/{single_id}/reset", {})
        self.assertEqual(r.status, 200, r.text)
        self.assertEqual(r.data["preset"]["answer"], [2])
        self.assertFalse(r.data["preset"]["customized"])
        detail = self.client.req("GET", "/api/student/homeworks/hw-active-todo").data
        q_single = next(q for q in detail["questions"] if q["id"] == "q-single")
        self.assertEqual(q_single["preset_answer"], [2])

        # HTTP/1.1 长连接：POST 带请求体但接口不读取时，不能污染下一次 GET（否则 501）
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        try:
            hdrs = {"Content-Type": "application/json", "X-Yice-Admin-Token": admin_tok}
            conn.request("POST", f"/api/admin/presets/{single_id}/reset", body=b"{}", headers=hdrs)
            resp1 = conn.getresponse()
            resp1.read()
            self.assertEqual(resp1.status, 200)
            conn.request("GET", "/api/admin/presets", headers={"X-Yice-Admin-Token": admin_tok})
            resp2 = conn.getresponse()
            raw2 = resp2.read()
            self.assertEqual(resp2.status, 200, raw2[:200])
            self.assertEqual(json.loads(raw2)["stats"]["total"], 9)
        finally:
            conn.close()

        # 删除预设：学生回退到题目自带标准答案；删除不存在记录返回 404
        art_id = by_qid["q-art"]["id"]
        r = self.client.req("DELETE", f"/api/admin/presets/{art_id}")
        self.assertEqual(r.status, 200, r.text)
        self.assertEqual(self.client.req("DELETE", f"/api/admin/presets/{art_id}").status, 404)
        self.assertEqual(self.client.req("POST", f"/api/admin/presets/{art_id}/reset", {}).status, 404)
        detail_art = self.client.req("GET", "/api/student/homeworks/hw-active-art").data
        q_art = detail_art["questions"][0]
        self.assertIsNone(q_art["preset_answer"])
        self.assertEqual(q_art["standard_answer"], [0])
        self.assertEqual(auto_fill_answer(q_art), [0])
        # 删除后该题不再出现在预设列表
        bank = self.client.req("GET", "/api/admin/presets").data
        self.assertNotIn("q-art", {p["q_id"] for p in bank["presets"]})
        # 搜索/筛选参数
        r = self.client.req("GET", "/api/admin/presets?hw_id=hw-active-done")
        self.assertEqual(r.status, 200, r.text)
        self.assertEqual([p["q_id"] for p in r.data["presets"]], ["q-done-single"])
        r = self.client.req("GET", "/api/admin/presets?q=" + urllib.parse.quote("五声音阶"))
        self.assertEqual([p["q_id"] for p in r.data["presets"]], ["q-gap"])

    def test_12_batch_complete_art_homework(self):
        # 未登录 / 非学生会话不可调用批量完成
        anon = Client(self.base)
        r = anon.req("POST", "/api/student/homeworks/batch-complete", {"hw_ids": ["hw-active-art"]})
        self.assertEqual(r.status, 401)

        admin_tok = self.admin_login().data["token"]
        r = self.create_account()
        self.assertEqual(r.status, 200, r.text)
        self.account_id = r.data["account"]["id"]
        self.student_login()
        r = self.client.req("POST", "/api/student/homeworks/batch-complete", {"hw_ids": []})
        self.assertEqual(r.status, 400, r.text)
        r = self.client.req("POST", "/api/student/homeworks/batch-complete", {"hw_ids": 123})
        self.assertEqual(r.status, 400, r.text)

        # 美术作业：后端按题目标准答案填入并提交，立即读取得分
        r = self.client.req("POST", "/api/student/homeworks/batch-complete", {"hw_ids": ["hw-active-art"]})
        self.assertEqual(r.status, 200, r.text)
        batch = r.data
        self.assertTrue(batch["ok"])
        self.assertEqual(batch["completed"], 1)
        self.assertEqual(batch["failed"], 0)
        item = batch["results"][0]
        self.assertTrue(item["ok"])
        self.assertEqual(item["hw_id"], "hw-active-art")
        self.assertEqual(item["title"], "进行中的美术作业")
        self.assertEqual(item["filled"], 1)
        self.assertEqual(item["question_count"], 1)
        self.assertEqual(item["score"], 100.0)
        self.assertEqual(item["full_score"], 100.0)
        self.assertFalse(item["score_pending"])
        self.assertEqual(self.state.submissions_received[-1]["body"]["commits"]["q-art"]["answer"], [0])
        # 提交后该作业进入“已完成可重答”
        homeworks = self.client.req("GET", "/api/student/homeworks").data["homeworks"]
        hw_art = next(h for h in homeworks if h["id"] == "hw-active-art")
        self.assertEqual(hw_art["status"], "done")
        self.assertEqual(hw_art["my_score"], 100.0)

        # 题库预设优先于题目标准答案：把预设改为错误答案后，批量完成使用预设并得到 0 分
        r = self.client.req("POST", "/api/admin/presets/sync", {})
        self.assertEqual(r.status, 200, r.text)
        presets = self.client.req("GET", "/api/admin/presets?hw_id=hw-active-art").data["presets"]
        art_preset = next(p for p in presets if p["q_id"] == "q-art")
        r = self.client.req("PUT", f"/api/admin/presets/{art_preset['id']}", {"answer": [1]})
        self.assertEqual(r.status, 200, r.text)
        r = self.client.req("POST", "/api/student/homeworks/batch-complete", {"hw_ids": ["hw-active-art"]})
        self.assertEqual(r.status, 200, r.text)
        item2 = r.data["results"][0]
        self.assertTrue(item2["ok"])
        self.assertEqual(item2["filled"], 1)
        self.assertEqual(item2["score"], 0.0)
        self.assertEqual(self.state.submissions_received[-1]["body"]["commits"]["q-art"]["answer"], [1])

        # 不存在的作业：作为单项失败返回，不影响响应结构
        r = self.client.req("POST", "/api/student/homeworks/batch-complete", {"hw_ids": ["hw-missing"]})
        self.assertEqual(r.status, 200, r.text)
        self.assertFalse(r.data["ok"])
        self.assertEqual(r.data["completed"], 0)
        self.assertEqual(r.data["failed"], 1)
        self.assertFalse(r.data["results"][0]["ok"])
        self.assertEqual(r.data["results"][0]["hw_id"], "hw-missing")
        self.assertEqual(r.data["results"][0]["status"], 404)

    def test_13_http_cache_gzip_and_homework_ttl(self):
        # SQLite WAL 模式
        with self.app.db.connect() as conn:
            mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        self.assertEqual(str(mode).lower(), "wal")

        # 静态资源 gzip + ETag/304
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        try:
            conn.request("GET", "/js/app.js", headers={"Accept-Encoding": "gzip"})
            r = conn.getresponse()
            body = r.read()
            etag = r.getheader("ETag")
            self.assertEqual(r.status, 200)
            self.assertEqual(r.getheader("Content-Encoding"), "gzip")
            self.assertTrue(etag)
            plain = gzip.decompress(body)
            self.assertIn(b"Yice", plain)
            self.assertLess(len(body), len(plain))
            conn.request(
                "GET",
                "/js/app.js",
                headers={"Accept-Encoding": "gzip", "If-None-Match": etag},
            )
            r304 = conn.getresponse()
            self.assertEqual(r304.status, 304)
            self.assertEqual(r304.read(), b"")
        finally:
            conn.close()

        admin_tok = self.admin_login().data["token"]
        r = self.create_account()
        self.assertEqual(r.status, 200, r.text)
        self.account_id = r.data["account"]["id"]
        self.student_login()
        r = self.client.req("POST", "/api/admin/presets/sync", {})
        self.assertEqual(r.status, 200, r.text)

        # JSON 响应 gzip
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        try:
            conn.request(
                "GET",
                "/api/admin/presets",
                headers={"Accept-Encoding": "gzip", "X-Yice-Admin-Token": admin_tok},
            )
            rg = conn.getresponse()
            gz = rg.read()
            self.assertEqual(rg.status, 200, gz[:100])
            self.assertEqual(rg.getheader("Content-Encoding"), "gzip")
            data = json.loads(gzip.decompress(gz))
            self.assertGreater(len(data["presets"]), 0)
        finally:
            conn.close()

        # 作业列表短 TTL 缓存：第二次直接命中；refresh=1 强制刷新
        r1 = self.client.req("GET", "/api/student/homeworks")
        self.assertEqual(r1.status, 200, r1.text)
        self.assertFalse(r1.data["cached"])
        r2 = self.client.req("GET", "/api/student/homeworks")
        self.assertEqual(r2.status, 200, r2.text)
        self.assertTrue(r2.data["cached"])
        self.assertFalse(r2.data["stale"])
        self.assertEqual(r2.data["fetched_at"], r1.data["fetched_at"])
        r3 = self.client.req("GET", "/api/student/homeworks?refresh=1")
        self.assertEqual(r3.status, 200, r3.text)
        self.assertFalse(r3.data["cached"])

    def test_06_static_index_exists(self):
        # 前端文件由后续步骤生成；存在时检查可访问与安全头
        index = ROOT / "public" / "index.html"
        if not index.exists():
            self.skipTest("前端尚未生成")
        r = self.client.req("GET", "/")
        self.assertEqual(r.status, 200)
        self.assertIn("text/html", r.headers.get("Content-Type", ""))
        self.assertIn("Content-Security-Policy", r.headers)


if __name__ == "__main__":
    unittest.main()
