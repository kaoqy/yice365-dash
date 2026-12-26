"""测试用模拟上游（艺测学生端 + CDN），仅实现本项目用到的接口。"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time
import urllib.parse
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def _now_ms() -> int:
    return int(time.time() * 1000)


class FakeState:
    def __init__(self):
        self.lock = threading.Lock()
        self.login_attempts = 0
        self.uploaded: list[dict] = []
        self.submissions_received: list[dict] = []
        self.media_requests: list[str] = []
        self.schools = [
            {"_id": "school-1", "name": "测试第一中学", "period": 2, "ac3": "320115"},
            {"_id": "school-2", "name": "测试实验学校", "period": 3, "ac3": "320115"},
        ]
        self.users = {
            "20240001": {
                "password": "pw-test-123",
                "school_id": "school-1",
                "user": {
                    "_id": "stu-1",
                    "name": "测试同学",
                    "sn": "20240001",
                    "aId": "school-1",
                    "aName": "测试第一中学",
                    "grade": 9,
                    "klass": 10,
                    "idn": "320115201207174311",
                },
            },
            "20241030": {
                "password": "pw-test-456",
                "school_id": "school-1",
                "user": {
                    "_id": "stu-2",
                    "name": "李同学",
                    "sn": "20241030",
                    "aId": "school-1",
                    "aName": "测试第一中学",
                    "grade": 9,
                    "klass": 10,
                    "idn": "320115201207174312",
                },
            },
        }
        self.tokens: dict[str, str] = {}
        self.submissions: dict[tuple[str, str], dict] = {}
        self._build_homeworks()

    # ---------- 数据 ----------
    def _build_homeworks(self):
        now = _now_ms()
        self.questions = {
            "q-single": {
                "_id": "q-single",
                "type": "single",
                "question": {
                    "text": "聆听音频，选择正确的演唱形式。",
                    "audios": ["/media/audio-single.mp3"],
                    "images": ["/media/image-single.jpg"],
                    "videos": [],
                    "composes": {},
                },
                "o1": [
                    {"type": "text", "text": "独唱"},
                    {"type": "text", "text": "齐唱"},
                    {"type": "text", "text": "合唱"},
                    {"type": "text", "text": "对唱"},
                ],
                "o2": [],
                "answer": [2],
            },
            "q-multi": {
                "_id": "q-multi",
                "type": "multi",
                "question": {"text": "以下哪些属于中国民族乐器？", "audios": [], "images": [], "videos": []},
                "o1": [
                    {"type": "text", "text": "二胡"},
                    {"type": "text", "text": "小提琴"},
                    {"type": "text", "text": "琵琶"},
                    {"type": "text", "text": "长笛"},
                ],
                "o2": [],
                "answer": [0, 2],
            },
            "q-judge": {
                "_id": "q-judge",
                "type": "judge",
                "question": {"text": "《命运交响曲》的作者是贝多芬。", "audios": [], "images": [], "videos": []},
                "o1": [],
                "o2": [],
                "answer": [1],
            },
            "q-gap": {
                "_id": "q-gap",
                "type": "gapfilling",
                "question": {"text": "中国五声音阶为宫、商、角、徵、羽。", "audios": [], "images": [], "videos": []},
                "o1": [{"type": "text", "pos": [0, 1], "text": "请填写：1.____ 2.____"}],
                "o2": [],
                "answer": {"0": "宫", "1": "商"},
            },
            "q-pair": {
                "_id": "q-pair",
                "type": "pair",
                "question": {"text": "聆听片段并与乐器组别连线。", "audios": [], "images": [], "videos": []},
                "o1": [
                    {"type": "audio", "url": "/media/pair-a.mp3"},
                    {"type": "audio", "url": "/media/pair-b.mp3"},
                ],
                "o2": [{"type": "text", "text": "木管乐器组"}, {"type": "text", "text": "弦乐器组"}],
                "answer": {"0": 1, "1": 0},
            },
            "q-dnd": {
                "_id": "q-dnd",
                "type": "dnd",
                "question": {"text": "把乐器拖入对应的类别。", "audios": [], "images": [], "videos": []},
                "o1": [{"type": "text", "text": "二胡"}, {"type": "text", "text": "竹笛"}],
                "o2": [{"type": "text", "text": "拉弦乐器"}, {"type": "text", "text": "吹管乐器"}],
                "answer": {"0": [1], "1": [0]},
            },
            "q-rhythm": {
                "_id": "q-rhythm",
                "type": "rhythm",
                "question": {"text": "聆听音响并模仿敲击节奏。", "audios": [], "images": [], "videos": []},
                "o1": [],
                "o2": [],
                "answer": [],
                "rhythm": [
                    {
                        "composes": {"staff": ["/media/rhythm-staff.jpg"], "notation": ["/media/rhythm-notation.jpg"]},
                        "bpm": 0.0,
                        "et": 0.18,
                        "nodulecount": 4,
                        "nodule": [["1", "0.5"], ["0", "1"]],
                        "indicate": "/media/rhythm-indicate.wav",
                        "solo": "/media/rhythm-solo.wav",
                        "accompany": "/media/rhythm-accompany.wav",
                    }
                ],
            },
            "q-sing": {
                "_id": "q-sing",
                "type": "singing",
                "question": {"text": "请用原歌词完整演唱《测试歌》。", "audios": [], "images": [], "videos": []},
                "o1": [],
                "o2": [],
                "answer": {"0": {"lyricName": "测试歌", "data": []}},
                "singing": [
                    {
                        "lyricName": "测试歌",
                        "lyricText": "第一句歌词，第二句歌词。",
                        "bpm": 90,
                        "beats": "4",
                        "beatType": "4",
                        "barCount": "4",
                        "medias": ["/media/sing-solo.mp3", "/media/sing-accomp.mp3", "/media/sing-score.xml"],
                        "nopre_accompany": "/media/sing-accomp.mp3",
                        "indicate": "/media/sing-indicate.mp3",
                        "lsm": [{"type": "image", "url": "/media/sing-lsm.jpg"}],
                        "msm": [{"type": "image", "url": "/media/sing-msm.jpg"}],
                    }
                ],
            },
            "q-done-single": {
                "_id": "q-done-single",
                "type": "single",
                "question": {"text": "已完成作业里的单选题。", "audios": [], "images": [], "videos": []},
                "o1": [{"type": "text", "text": "A 选项"}, {"type": "text", "text": "B 选项"}],
                "o2": [],
                "answer": [1],
            },
            "q-done-sing": {
                "_id": "q-done-sing",
                "type": "singing",
                "question": {"text": "已完成作业里的演唱题。", "audios": [], "images": [], "videos": []},
                "o1": [],
                "o2": [],
                "answer": {"0": {"lyricName": "旧歌", "data": []}},
                "singing": [
                    {
                        "lyricName": "旧歌",
                        "lyricText": "旧歌歌词。",
                        "bpm": 80,
                        "beats": "4",
                        "beatType": "4",
                        "barCount": "4",
                        "medias": ["/media/old-solo.mp3", "/media/old-accomp.mp3"],
                        "nopre_accompany": "/media/old-accomp.mp3",
                        "indicate": "/media/old-indicate.mp3",
                        "lsm": [{"type": "image", "url": "/media/old-lsm.jpg"}],
                        "msm": [{"type": "image", "url": "/media/old-msm.jpg"}],
                    }
                ],
            },
            "q-art": {
                "_id": "q-art",
                "type": "single",
                "question": {"text": "美术作业单选题。", "audios": [], "images": ["/media/art.jpg"], "videos": []},
                "o1": [{"type": "text", "text": "红色"}, {"type": "text", "text": "蓝色"}],
                "o2": [],
                "answer": [0],
            },
        }

        def me_row(state=0, score=-1.0, complete=0, total=1):
            return {
                "sId": "stu-1",
                "sn": "20240001",
                "name": "测试同学",
                "klass": 10,
                "score": score,
                "state": state,
                "homeworkComplete": complete,
                "opHomeworkCount": total,
            }

        def qref(qid, score=10):
            q = self.questions[qid]
            return {"qId": qid, "score": score, "type": q["type"]}

        self.homeworks = [
            {
                "_id": "hw-active-todo",
                "title": "进行中的音乐作业（含全部题型）",
                "subject": "mu",
                "year": 2026,
                "term": 1,
                "grade": 9,
                "type": 1,
                "homeworkType": 1,
                "score": 100,
                "t0": now - 86400_000,
                "t1": now + 2 * 86400_000,
                "teacherName": "刘老师",
                "questions": [
                    qref("q-single", 10),
                    qref("q-multi", 10),
                    qref("q-judge", 10),
                    qref("q-gap", 10),
                    qref("q-pair", 10),
                    qref("q-dnd", 10),
                    qref("q-rhythm", 10),
                    qref("q-sing", 30),
                ],
                "resProfile": [me_row(0, -1.0, 0, 8)],
                "_source_type": 3,
            },
            {
                "_id": "hw-active-done",
                "title": "已完成可重新作答的音乐作业",
                "subject": "mu",
                "year": 2026,
                "term": 1,
                "grade": 9,
                "type": 1,
                "homeworkType": 1,
                "score": 100,
                "t0": now - 2 * 86400_000,
                "t1": now + 1 * 86400_000,
                "teacherName": "刘老师",
                "questions": [qref("q-done-single", 50), qref("q-done-sing", 50)],
                "resProfile": [me_row(1, 90.0, 2, 2)],
                "_source_type": 4,
            },
            {
                "_id": "hw-expired-done",
                "title": "已截止的历史作业",
                "subject": "mu",
                "year": 2026,
                "term": 1,
                "grade": 9,
                "type": 1,
                "homeworkType": 1,
                "score": 100,
                "t0": now - 5 * 86400_000,
                "t1": now - 1 * 86400_000,
                "questions": [qref("q-done-single", 100)],
                "resProfile": [me_row(1, 100.0, 1, 1)],
                "_source_type": 4,
            },
            {
                "_id": "hw-upcoming",
                "title": "尚未开始的美术作业",
                "subject": "ar",
                "year": 2026,
                "term": 1,
                "grade": 9,
                "type": 1,
                "homeworkType": 1,
                "score": 100,
                "t0": now + 86400_000,
                "t1": now + 3 * 86400_000,
                "questions": [qref("q-art", 100)],
                "resProfile": [me_row(0, -1.0, 0, 1)],
                "_source_type": 3,
            },
            {
                "_id": "hw-active-art",
                "title": "进行中的美术作业",
                "subject": "ar",
                "year": 2026,
                "term": 1,
                "grade": 9,
                "type": 1,
                "homeworkType": 1,
                "score": 100,
                "t0": now - 86400_000,
                "t1": now + 5 * 86400_000,
                "questions": [qref("q-art", 100)],
                "resProfile": [me_row(0, -1.0, 0, 1)],
                "_source_type": 3,
            },
        ]
        # 已完成作业的既有提交（含云端旧录音）
        self.submissions[("hw-active-done", "stu-1")] = {
            "_id": "sub-existing-done",
            "hwId": "hw-active-done",
            "sId": "stu-1",
            "type": 1,
            "score": 90.0,
            "u": now - 3600_000,
            "commits": {
                "q-done-single": {
                    "answer": [1],
                    "type": "single",
                    "fullScore": 50.0,
                    "score": 50.0,
                    "isCorrect": 1,
                    "isAnswered": 1,
                },
                "q-done-sing": {
                    "answer": {
                        "url": "/old/remote-take.wav",
                        "qId": "q-done-sing",
                        "qIndex": 0,
                        "pitchScore": 80.0,
                        "rhythmScore": 90.0,
                        "lyricScore": 0.0,
                        "score": 40.0,
                    },
                    "type": "singing",
                    "fullScore": 50.0,
                    "score": 40.0,
                    "isCorrect": 1,
                    "isAnswered": 1,
                },
            },
        }

    # ---------- 逻辑 ----------
    def login(self, login_name: str, password_md5: str, school_id: str):
        with self.lock:
            self.login_attempts += 1
            user = self.users.get(login_name)
            if not user:
                return None, "账号不存在"
            if user["school_id"] != school_id:
                return None, "学校不匹配"
            if hashlib.md5(user["password"].encode()).hexdigest() != password_md5:
                return None, "密码错误"
            token = "fake-token-" + uuid.uuid4().hex
            self.tokens[token] = login_name
            data = dict(user["user"])
            data["Authorization"] = token
            return data, None

    def token_user(self, token: str):
        login_name = self.tokens.get(token)
        if not login_name:
            return None
        return self.users[login_name]["user"]

    def homeworks_for(self, user_id: str, type_: int, subject: str | None):
        out = []
        with self.lock:
            for hw in self.homeworks:
                if hw["_source_type"] != type_:
                    continue
                if subject and hw["subject"] != subject:
                    continue
                if type_ == 4:
                    done_row = next((r for r in hw["resProfile"] if r["sId"] == user_id and r["state"] == 1), None)
                    if not done_row:
                        continue
                item = {k: v for k, v in hw.items() if k != "_source_type"}
                item["resProfile"] = [dict(x) for x in hw["resProfile"]]
                out.append(item)
        return out

    def get_submit(self, hw_id: str, s_id: str):
        with self.lock:
            return json.loads(json.dumps(self.submissions.get((hw_id, s_id), {})))

    def submit(self, user_id: str, body: dict):
        hw_id = body.get("hwId")
        with self.lock:
            hw = next((h for h in self.homeworks if h["_id"] == hw_id), None)
            if not hw:
                raise ValueError("作业不存在")
            commits_in = body.get("commits") or {}
            commits_out = {}
            total = 0.0
            answered = 0
            for ref in hw["questions"]:
                qid = ref["qId"]
                q = self.questions[qid]
                full = float(ref["score"])
                raw_ans = (commits_in.get(qid) or {}).get("answer")
                if q["type"] == "singing":
                    ans_obj = raw_ans[0] if isinstance(raw_ans, list) and raw_ans else raw_ans
                    url = ans_obj.get("url") if isinstance(ans_obj, dict) else ""
                    is_ans = bool(url)
                    if is_ans:
                        answered += 1
                        score = round(full * 0.8, 2)
                        total += score
                        commits_out[qid] = {
                            "answer": {
                                "url": url,
                                "qId": qid,
                                "qIndex": 0,
                                "pitchScore": 80.0,
                                "rhythmScore": 90.0,
                                "lyricScore": 0.0,
                                "score": score,
                            },
                            "type": "singing",
                            "fullScore": full,
                            "score": score,
                            "isCorrect": 1,
                            "isAnswered": 1,
                        }
                    else:
                        commits_out[qid] = {
                            "answer": {},
                            "type": "singing",
                            "fullScore": full,
                            "score": 0.0,
                            "isCorrect": 0,
                            "isAnswered": 0,
                        }
                else:
                    if q["type"] == "rhythm":
                        expected = []
                        for bar in q["rhythm"][0]["nodule"]:
                            expected.append([0 if str(tok) in ("0", "休止") else 1 for tok in bar])
                        ok = raw_ans == expected
                        is_ans = isinstance(raw_ans, list) and any(
                            any(int(x) == 1 for x in bar) for bar in raw_ans if isinstance(bar, list)
                        )
                    elif q["type"] == "multi":
                        ok = isinstance(raw_ans, list) and sorted(raw_ans) == sorted(q["answer"])
                        is_ans = bool(raw_ans)
                    elif q["type"] == "judge":
                        ok = isinstance(raw_ans, list) and raw_ans == q["answer"]
                        is_ans = bool(raw_ans)
                    elif q["type"] in ("gapfilling", "pair", "dnd"):
                        ok = raw_ans == q["answer"]
                        is_ans = bool(raw_ans)
                    else:
                        ok = isinstance(raw_ans, list) and raw_ans == q["answer"]
                        is_ans = bool(raw_ans)
                    score = full if (is_ans and ok) else 0.0
                    if is_ans:
                        answered += 1
                        total += score
                    commits_out[qid] = {
                        "answer": raw_ans if raw_ans is not None else {},
                        "type": q["type"],
                        "fullScore": full,
                        "score": score,
                        "isCorrect": 1 if (is_ans and ok) else 0,
                        "isAnswered": 1 if is_ans else 0,
                    }
            submission = {
                "_id": "sub-" + uuid.uuid4().hex[:8],
                "hwId": hw_id,
                "sId": user_id,
                "type": body.get("type", 1),
                "score": round(total, 2),
                "u": _now_ms(),
                "commits": commits_out,
            }
            self.submissions[(hw_id, user_id)] = submission
            # 模拟平台：提交后从未完成列表移到已完成列表，但仍可重新作答
            hw["_source_type"] = 4
            for row in hw["resProfile"]:
                if row["sId"] == user_id:
                    row["state"] = 1
                    row["score"] = round(total, 2)
                    row["homeworkComplete"] = len(hw["questions"])
            self.submissions_received.append({"user_id": user_id, "body": json.loads(json.dumps(body)), "score": round(total, 2)})
            return {"ok": True, "submission_id": submission["_id"]}

    def sing_upload(self, user_id: str, body: bytes):
        # 不完整解析 multipart，只检查字段与数据是否存在
        if b'name="singId"' not in body or b'name="filename"' not in body:
            raise ValueError("缺少 singId 或 filename")
        m = re.search(rb'name="singId"\r\n\r\n([^\r]+)', body)
        qid = m.group(1).decode("utf-8", "replace") if m else "unknown"
        filename_m = re.search(rb'name="filename"; filename="([^"]+)"', body)
        filename = filename_m.group(1).decode("utf-8", "replace") if filename_m else "rec.wav"
        idx = body.find(b"\r\n\r\n", body.find(b'name="filename"'))
        data_start = idx + 4
        data_end = body.rfind(b"\r\n--")
        data = body[data_start:data_end] if data_end > data_start else b""
        singurl = f"/upload/singCommits/{qid}/{uuid.uuid4().hex[:10]}_{filename}"
        with self.lock:
            self.uploaded.append(
                {"user_id": user_id, "qid": qid, "filename": filename, "size": len(data), "singurl": singurl}
            )
        return {"singurl": singurl}


class FakeUpstreamServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self):
        self.state = FakeState()
        super().__init__(("127.0.0.1", 0), FakeHandler)

    @property
    def base_url(self) -> str:
        host, port = self.server_address[0], self.server_address[1]
        return f"http://{host}:{port}"


class FakeHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    @property
    def state(self) -> FakeState:
        return self.server.state  # type: ignore[attr-defined]

    def log_message(self, fmt, *args):
        pass

    def _send(self, status: int, data, ctype="application/json; charset=utf-8", headers=None):
        if isinstance(data, (dict, list)):
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        elif isinstance(data, str):
            body = data.encode("utf-8")
        else:
            body = data
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _token(self) -> str:
        return self.headers.get("Authorization") or ""

    def _body(self) -> bytes:
        length = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(length) if length else b""

    def do_GET(self):  # noqa: N802
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)
        if path == "/v2/divisions":
            self._send(
                200,
                [
                    {
                        "name": "江苏省",
                        "code": "320000",
                        "children": {
                            "320100": {
                                "name": "南京市",
                                "code": "320100",
                                "children": {
                                    "320115": {"name": "江宁区", "code": "320115"},
                                    "320102": {"name": "玄武区", "code": "320102"},
                                },
                            }
                        },
                    }
                ],
            )
            return
        if path == "/v2/authorities":
            self._send(200, self.state.schools)
            return
        if path == "/v2/homework/list":
            user = self.state.token_user(self._token())
            if not user:
                self._send(401, {"error_msg": "未登录"})
                return
            type_ = int((qs.get("type") or ["3"])[0])
            subject = (qs.get("subject") or [None])[0]
            self._send(200, self.state.homeworks_for(user["_id"], type_, subject))
            return
        if path == "/v2/homework/getSubmit":
            user = self.state.token_user(self._token())
            if not user:
                self._send(401, {"error_msg": "未登录"})
                return
            hw_id = (qs.get("hwId") or [""])[0]
            s_id = (qs.get("sId") or [""])[0]
            self._send(200, self.state.get_submit(hw_id, s_id))
            return
        if path.startswith("/media/") or path.startswith("/upload/") or path.startswith("/old/"):
            ua = self.headers.get("User-Agent") or ""
            if not ua:
                self._send(403, {"error": "UA required"})
                return
            with self.state.lock:
                self.state.media_requests.append(path)
            if path.endswith(".jpg") or path.endswith(".jpeg"):
                ctype = "image/jpeg"
            elif path.endswith(".mp3"):
                ctype = "audio/mpeg"
            elif path.endswith(".xml"):
                ctype = "application/xml"
            elif path.endswith(".wav"):
                ctype = "audio/wav"
            else:
                ctype = "application/octet-stream"
            payload = b"FAKE-MEDIA:" + path.encode() + b":" + (b"x" * 2048)
            self._send(200, payload, ctype)
            return
        self._send(404, {"error": "not found"})

    def do_POST(self):  # noqa: N802
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        body = self._body()
        if path == "/v2/sessions":
            data = json.loads(body.decode("utf-8"))
            user, err = self.state.login(
                str(data.get("login_name") or ""),
                str(data.get("password") or ""),
                str(data.get("school_id") or ""),
            )
            if err:
                self._send(400, {"error_code": 300012, "error_msg": err})
            else:
                self._send(200, {"code": 200, "data": user})
            return
        token_user = self.state.token_user(self._token())
        if not token_user:
            self._send(401, {"error_msg": "未登录"})
            return
        if path == "/v2/questions/getByIds":
            data = json.loads(body.decode("utf-8"))
            ids = list(data.get("ids") or [])
            # 故意倒序返回，测试后端是否按作业题序重排
            qs = [self.state.questions[qid] for qid in reversed(ids) if qid in self.state.questions]
            self._send(200, {"code": 200, "data": qs})
            return
        if path == "/v2/homework/submit":
            data = json.loads(body.decode("utf-8"))
            try:
                res = self.state.submit(token_user["_id"], data)
            except ValueError as exc:
                self._send(400, {"error_msg": str(exc)})
                return
            self._send(200, {"code": 200, "data": res})
            return
        if path == "/v3/exams/singupload":
            try:
                res = self.state.sing_upload(token_user["_id"], body)
            except ValueError as exc:
                self._send(400, {"code": 400, "msg": str(exc)})
                return
            self._send(200, {"code": 200, "data": res, "msg": "上传cdn成功"})
            return
        self._send(404, {"error": "not found"})
