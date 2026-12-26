"""业务规则：剩余作业筛选、题目归一化、标准答案转换、提交结果汇总。"""
from __future__ import annotations

import time
from collections import Counter, OrderedDict
from datetime import datetime, timezone
from typing import Any

from .upstream import (
    QUESTION_TYPES,
    SUBJECT_NAMES,
    UpstreamError,
    cdn_url,
    proxy_media_url,
)

OBJECTIVE_KINDS = {"single", "multi", "judge", "gapfilling", "pair", "dnd"}
SINGING_TYPES = {"singing", "modelsinging"}
REST_TOKENS = {"0", "休止", "休止符", "-", "—", "rest", "r", "R"}


def ms_to_iso(ms: Any) -> str | None:
    try:
        value = float(ms)
    except (TypeError, ValueError):
        return None
    if value <= 0:
        return None
    return datetime.fromtimestamp(value / 1000, tz=timezone.utc).isoformat(timespec="seconds")


def is_homework_open(hw: dict[str, Any], now_ms: float | None = None) -> bool:
    """开放时间：t0 <= 现在 <= t1。t1 缺失视为不可作答。"""
    now_ms = now_ms if now_ms is not None else time.time() * 1000
    try:
        t0 = float(hw.get("t0") or 0)
        t1 = float(hw.get("t1") or 0)
    except (TypeError, ValueError):
        return False
    if t1 <= 0:
        return False
    if t0 > 0 and now_ms < t0:
        return False
    return now_ms <= t1


def _type_summary(questions: list[dict[str, Any]]) -> tuple[dict[str, int], list[dict[str, Any]]]:
    counts: Counter[str] = Counter()
    scores: dict[str, float] = {}
    order: list[str] = []
    for q in questions:
        qtype = str(q.get("type") or "unknown")
        if qtype not in counts:
            order.append(qtype)
        counts[qtype] += 1
        try:
            scores[qtype] = scores.get(qtype, 0) + float(q.get("score") or 0)
        except (TypeError, ValueError):
            pass
    summary = [
        {
            "type": t,
            "name": QUESTION_TYPES.get(t, t),
            "count": counts[t],
            "score": round(scores.get(t, 0), 2),
        }
        for t in order
    ]
    return dict(counts), summary


def build_homework_item(
    hw: dict[str, Any],
    source_type: int,
    user_id: str,
    submit_data: dict[str, Any] | None,
    now_ms: float | None = None,
) -> dict[str, Any]:
    now_ms = now_ms if now_ms is not None else time.time() * 1000
    questions = hw.get("questions") or []
    type_counts, type_summary = _type_summary(questions)
    me = next(
        (x for x in (hw.get("resProfile") or []) if str(x.get("sId")) == str(user_id)),
        None,
    )
    submit_data = submit_data or {}
    commits = submit_data.get("commits") if isinstance(submit_data, dict) else None
    submitted = bool(isinstance(commits, dict) and commits) or bool(
        isinstance(submit_data, dict) and submit_data.get("u")
    )
    my_state = int(me.get("state") or 0) if me else 0
    done = source_type == 4 or submitted or my_state == 1
    raw_score = None
    if submitted and isinstance(submit_data, dict):
        raw_score = submit_data.get("score")
    if raw_score is None and me:
        raw_score = me.get("score")
    score_num: float | None = None
    score_pending = False
    if isinstance(raw_score, (int, float)):
        if raw_score < 0:
            score_pending = submitted
        else:
            score_num = round(float(raw_score), 2)
    if submitted and isinstance(commits, dict):
        for c in commits.values():
            if isinstance(c, dict) and c.get("isAnswered") and (
                c.get("score") is None or c.get("score") == -1
            ):
                score_pending = True
                break

    try:
        t0 = float(hw.get("t0") or 0)
        t1 = float(hw.get("t1") or 0)
    except (TypeError, ValueError):
        t0, t1 = 0.0, 0.0
    remaining = max(0, int(t1 - now_ms)) if t1 else 0
    total_q_score = 0.0
    for q in questions:
        try:
            total_q_score += float(q.get("score") or 0)
        except (TypeError, ValueError):
            pass

    hw_type = hw.get("homeworkType")
    type_code = hw.get("type")
    return {
        "id": hw.get("_id"),
        "title": hw.get("title") or "未命名作业",
        "subject": hw.get("subject") or "",
        "subject_name": SUBJECT_NAMES.get(hw.get("subject"), hw.get("subject") or "作业"),
        "type": type_code,
        "type_name": "主观题作业" if type_code == 2 else "客观题作业",
        "homework_type": hw_type,
        "homework_type_name": "选做" if hw_type == 2 else "必做",
        "score": hw.get("score"),
        "total_question_score": round(total_q_score, 2),
        "t0": int(t0) if t0 else None,
        "t1": int(t1) if t1 else None,
        "start_at": ms_to_iso(t0),
        "deadline": ms_to_iso(t1),
        "remaining_ms": remaining,
        "is_open": True,
        "can_repeat": True,
        "source_type": source_type,
        "status": "done" if done else "todo",
        "status_label": "已完成 · 可重答" if done else "未提交",
        "is_completed": done,
        "submitted": submitted,
        "score_pending": score_pending,
        "my_score": score_num,
        "last_submit_at": ms_to_iso(submit_data.get("u")) if isinstance(submit_data, dict) else None,
        "my_record": {
            "score": me.get("score"),
            "state": me.get("state"),
            "homeworkComplete": me.get("homeworkComplete"),
            "opHomeworkCount": me.get("opHomeworkCount"),
            "klass": me.get("klass"),
        }
        if me
        else None,
        "question_count": len(questions),
        "type_counts": type_counts,
        "type_summary": type_summary,
        "teacher_name": hw.get("teacherName") or "",
        "created_at": ms_to_iso(hw.get("c")),
    }


def fetch_remaining_homeworks(
    upstream_call,
    user_id: str,
    *,
    now_ms: float | None = None,
    warnings: list[str] | None = None,
) -> list[dict[str, Any]]:
    """拉取未提交(3) + 已完成(4)，只保留开放时间内仍可作答/重新作答的作业。

    上游“已完成”列表中的作业带“重新作答”入口（重新作答会重新计分），
    因此也属于“剩余作业”；已截止或尚未开始的作业全部剔除。
    """
    now_ms = now_ms if now_ms is not None else time.time() * 1000
    raw_by_id: "OrderedDict[str, dict[str, Any]]" = OrderedDict()
    source_types: dict[str, set[int]] = {}
    for type_ in (3, 4):
        rows = upstream_call(lambda c, t=type_: c.homework_list(t, None))
        for hw in rows or []:
            if not isinstance(hw, dict) or not hw.get("_id"):
                continue
            hw_id = str(hw["_id"])
            if hw_id not in raw_by_id:
                raw_by_id[hw_id] = hw
            else:
                # 同一作业同时出现在两个列表时，保留信息更全的一份
                if len(hw.get("resProfile") or []) > len(raw_by_id[hw_id].get("resProfile") or []):
                    raw_by_id[hw_id] = hw
            source_types.setdefault(hw_id, set()).add(type_)

    items: list[dict[str, Any]] = []
    for hw_id, hw in raw_by_id.items():
        if not is_homework_open(hw, now_ms):
            continue
        source_type = 4 if 4 in source_types.get(hw_id, set()) else 3
        submit_data: dict[str, Any] = {}
        try:
            submit_data = upstream_call(lambda c, hid=hw_id: c.get_submit(hid, user_id)) or {}
        except UpstreamError as exc:
            if warnings is not None:
                warnings.append(f"作业「{hw.get('title') or hw_id}」的提交记录读取失败：{exc.message}")
            submit_data = {}
        items.append(build_homework_item(hw, source_type, user_id, submit_data, now_ms))

    items.sort(key=lambda x: (1 if x["status"] == "done" else 0, x.get("t1") or 0, x["title"]))
    return items


def fetch_homework_meta(
    upstream_call,
    hw_id: str,
    subject_hint: str | None = None,
    now_ms: float | None = None,
) -> tuple[dict[str, Any] | None, int | None]:
    """从上游列表中定位作业，返回 (hw, source_type)。"""
    now_ms = now_ms if now_ms is not None else time.time() * 1000
    found: dict[str, tuple[dict[str, Any], int]] = {}
    queries: list[str | None] = [subject_hint] if subject_hint else []
    if None not in queries:
        queries.append(None)
    for subject in queries:
        for type_ in (3, 4):
            try:
                rows = upstream_call(lambda c, t=type_, s=subject: c.homework_list(t, s))
            except UpstreamError:
                if subject is None:
                    raise
                continue
            for hw in rows or []:
                if isinstance(hw, dict) and str(hw.get("_id")) == str(hw_id):
                    found[hw_id] = (hw, type_)
            if hw_id in found:
                break
        if hw_id in found:
            break
    if hw_id not in found:
        return None, None
    hw, source_type = found[hw_id]
    # 若仅以 subject_hint 找到的是 type=3，再尝试 type=4 以拿到已完成标记
    if source_type == 3:
        for type_ in (4,):
            try:
                rows = upstream_call(lambda c, t=type_, s=hw.get("subject"): c.homework_list(t, s))
            except UpstreamError:
                rows = []
            for cand in rows or []:
                if isinstance(cand, dict) and str(cand.get("_id")) == str(hw_id):
                    return cand, 4
    if not is_homework_open(hw, now_ms):
        return hw, source_type
    return hw, source_type


# ---------- 题目归一化 ----------
def _proxy_url(raw_path: str, cfg) -> str:
    if not raw_path:
        return ""
    return proxy_media_url(cdn_url(raw_path, cfg.cdn_base))


def _proxy_list(paths: Any, cfg) -> list[str]:
    return [_proxy_url(x, cfg) for x in (paths or []) if x]


def _norm_composes(comp: Any, cfg) -> dict[str, list[str]]:
    if not isinstance(comp, dict):
        return {}
    out: dict[str, list[str]] = {}
    if comp.get("staff"):
        out["staff"] = _proxy_list(comp.get("staff"), cfg)
    if comp.get("notation"):
        out["notation"] = _proxy_list(comp.get("notation"), cfg)
    return out


def _norm_option(opt: dict[str, Any], idx: int, cfg) -> dict[str, Any]:
    native = opt.get("nativeIndex")
    try:
        native_idx = int(native) if native is not None else idx
    except (TypeError, ValueError):
        native_idx = idx
    item: dict[str, Any] = {
        "index": native_idx,
        "native_index": native_idx,
        "type": opt.get("type") or "text",
        "text": opt.get("text") or "",
    }
    if opt.get("url"):
        item["url"] = _proxy_url(opt["url"], cfg)
    comp = _norm_composes(opt.get("composes"), cfg)
    if comp:
        item["composes"] = comp
    return item


def answer_kind_for(qtype: str) -> str:
    if qtype in ("single", "multi", "judge", "gapfilling", "pair", "dnd"):
        return qtype
    if qtype in SINGING_TYPES:
        return "singing"
    if qtype == "rhythm":
        return "rhythm"
    return "unsupported"


def normalize_question(q: dict[str, Any], cfg, *, order: int = 0, score: Any = None) -> dict[str, Any]:
    qtype = str(q.get("type") or "unknown")
    qbody = q.get("question") or {}
    kind = answer_kind_for(qtype)
    out: dict[str, Any] = {
        "id": q.get("_id"),
        "order": order,
        "type": qtype,
        "type_name": QUESTION_TYPES.get(qtype, qtype),
        "answer_kind": kind,
        "supported": kind != "unsupported",
        "support_note": ""
        if kind != "unsupported"
        else f"当前版本暂不支持「{QUESTION_TYPES.get(qtype, qtype)}」在线作答，可跳过此题，其余题目仍可正常提交。",
        "score": score if score is not None else q.get("score"),
        "text": qbody.get("text") or "",
        "images": _proxy_list(qbody.get("images"), cfg),
        "audios": _proxy_list(qbody.get("audios"), cfg),
        "videos": _proxy_list(qbody.get("videos"), cfg),
        "composes": _norm_composes(qbody.get("composes"), cfg),
        "options": [_norm_option(o, i, cfg) for i, o in enumerate(q.get("o1") or [])],
        "right": [_norm_option(o, i, cfg) for i, o in enumerate(q.get("o2") or [])],
        "standard_answer": q.get("answer"),
        "singing": None,
        "rhythm": None,
        "gap": None,
    }
    if kind == "gapfilling":
        o1 = q.get("o1") or []
        first = o1[0] if o1 and isinstance(o1[0], dict) else {}
        positions: list[int] = []
        for p in first.get("pos") or []:
            try:
                positions.append(int(p))
            except (TypeError, ValueError):
                pass
        if not positions and isinstance(q.get("answer"), dict):
            for k in q["answer"].keys():
                try:
                    positions.append(int(k))
                except (TypeError, ValueError):
                    pass
            positions.sort()
        out["gap"] = {"positions": positions, "text": first.get("text") or ""}
    if qtype in SINGING_TYPES and q.get("singing"):
        s = q["singing"][0] if isinstance(q["singing"], list) and q["singing"] else {}
        raw_medias = s.get("medias") or []
        raw_solo = raw_medias[0] if len(raw_medias) > 0 else ""
        raw_accomp = s.get("nopre_accompany") or (raw_medias[1] if len(raw_medias) > 1 else "")
        raw_indicate = s.get("indicate") or ""
        out["singing"] = {
            "lyricName": s.get("lyricName") or "",
            "lyricText": s.get("lyricText") or "",
            "bpm": s.get("bpm"),
            "beats": s.get("beats"),
            "beatType": s.get("beatType"),
            "barCount": s.get("barCount"),
            "solo": _proxy_url(raw_solo, cfg),
            "accompany": _proxy_url(raw_accomp, cfg),
            "indicate": _proxy_url(raw_indicate, cfg),
            "medias": _proxy_list(raw_medias, cfg),
            "lsm": _proxy_list([x.get("url") for x in (s.get("lsm") or []) if isinstance(x, dict)], cfg),
            "msm": _proxy_list([x.get("url") for x in (s.get("msm") or []) if isinstance(x, dict)], cfg),
        }
    if qtype == "rhythm" and q.get("rhythm"):
        r = q["rhythm"][0] if isinstance(q["rhythm"], list) and q["rhythm"] else {}
        comp = r.get("composes") or {}
        out["rhythm"] = {
            "bpm": r.get("bpm"),
            "et": r.get("et"),
            "nodulecount": r.get("nodulecount"),
            "nodule": r.get("nodule") or [],
            "staff": _proxy_list(comp.get("staff"), cfg),
            "notation": _proxy_list(comp.get("notation"), cfg),
            "solo": _proxy_url(r.get("solo") or "", cfg),
            "accompany": _proxy_url(r.get("accompany") or "", cfg),
            "indicate": _proxy_url(r.get("indicate") or "", cfg),
        }
    return out


def collect_raw_media_urls(q: dict[str, Any], cfg) -> list[str]:
    """收集原始 CDN 绝对地址，用于后台预取缓存。"""
    urls: list[str] = []

    def add(raw: Any):
        if not raw:
            return
        if isinstance(raw, dict):
            raw = raw.get("url") or ""
        if not raw:
            return
        url = cdn_url(str(raw), cfg.cdn_base)
        if url:
            urls.append(url)

    qbody = q.get("question") or {}
    for key in ("images", "audios", "videos"):
        for x in qbody.get(key) or []:
            add(x)
    comp = qbody.get("composes") or {}
    for key in ("staff", "notation"):
        for x in comp.get(key) or []:
            add(x)
    for key in ("o1", "o2"):
        for opt in q.get(key) or []:
            if not isinstance(opt, dict):
                continue
            add(opt.get("url"))
            oc = opt.get("composes") or {}
            for k2 in ("staff", "notation"):
                for x in oc.get(k2) or []:
                    add(x)
    if q.get("singing"):
        s = q["singing"][0] if isinstance(q["singing"], list) and q["singing"] else {}
        for x in s.get("medias") or []:
            add(x)
        for key in ("nopre_accompany", "indicate"):
            add(s.get(key))
        for key in ("lsm", "msm"):
            for x in s.get(key) or []:
                add(x)
    if q.get("rhythm"):
        r = q["rhythm"][0] if isinstance(q["rhythm"], list) and q["rhythm"] else {}
        rc = r.get("composes") or {}
        for key in ("staff", "notation"):
            for x in rc.get(key) or []:
                add(x)
        for key in ("solo", "accompany", "indicate"):
            add(r.get(key))
    return list(dict.fromkeys(u for u in urls if u))


# ---------- 答案规范化与标准答案 ----------
def _as_int(value: Any) -> int | None:
    try:
        if isinstance(value, bool):
            return int(value)
        if isinstance(value, float) and not value.is_integer():
            return None
        return int(value)
    except (TypeError, ValueError):
        return None


def is_rest_token(token: Any) -> bool:
    if token is None:
        return True
    text = str(token).strip()
    if not text:
        return True
    if text in REST_TOKENS or text.lower() in REST_TOKENS:
        return True
    if text.startswith("休止"):
        return True
    return False


def rhythm_reference(nodule: Any) -> list[list[int]]:
    if not isinstance(nodule, list):
        return []
    return [
        [0 if is_rest_token(tok) else 1 for tok in (bar if isinstance(bar, list) else [bar])]
        for bar in nodule
    ]


def normalize_answer_for_submit(q: dict[str, Any], answer: Any) -> tuple[Any, bool]:
    """把前端答案整理成上游提交格式；返回 (value, is_empty)。"""
    kind = q.get("answer_kind")
    if kind in ("single", "judge"):
        if isinstance(answer, (list, tuple)) and len(answer) >= 1:
            v = _as_int(answer[0])
            if v is not None:
                return [v], False
        return {}, True
    if kind == "multi":
        if isinstance(answer, (list, tuple)):
            vals = sorted({v for v in (_as_int(x) for x in answer) if v is not None})
            if vals:
                return vals, False
        return {}, True
    if kind == "gapfilling":
        src = answer
        if isinstance(src, list) and src and isinstance(src[0], dict):
            src = src[0]
        if isinstance(src, dict):
            out = {}
            for k, v in src.items():
                text = str(v).strip() if v is not None else ""
                if text:
                    out[str(k)] = text
            if out:
                return out, False
        return {}, True
    if kind == "pair":
        if isinstance(answer, dict):
            out = {}
            for k, v in answer.items():
                ki, vi = _as_int(k), _as_int(v)
                if ki is not None and vi is not None:
                    out[str(ki)] = vi
            if out:
                return out, False
        return {}, True
    if kind == "dnd":
        if isinstance(answer, dict):
            out = {}
            for k, v in answer.items():
                ki = _as_int(k)
                if ki is None:
                    continue
                vals = v if isinstance(v, (list, tuple)) else [v]
                ints = []
                for x in vals:
                    xi = _as_int(x)
                    if xi is not None and xi not in ints:
                        ints.append(xi)
                if ints:
                    out[str(ki)] = ints
            if out:
                return out, False
        return {}, True
    if kind == "rhythm":
        if isinstance(answer, list) and answer and all(isinstance(bar, list) for bar in answer):
            out: list[list[int]] = []
            any_one = False
            for bar in answer:
                row = []
                for x in bar:
                    xi = _as_int(x)
                    bit = 1 if xi == 1 else 0
                    any_one = any_one or bit == 1
                    row.append(bit)
                out.append(row)
            if any_one:
                return out, False
        return {}, True
    if kind == "singing":
        return {}, True
    # 未支持题型：若前端明确给了非空答案，原样带上
    if answer not in (None, {}, []):
        return answer, False
    return {}, True


def auto_fill_answer(q: dict[str, Any]) -> Any | None:
    """生成前端“一键填入”答案；预设答案优先，其次题目自带标准答案。"""
    kind = q.get("answer_kind")
    preset = q.get("preset_answer")
    if preset is not None:
        value, is_empty = normalize_answer_for_submit(q, preset)
        if not is_empty:
            return value
    raw = q.get("standard_answer")
    if kind in ("single", "judge"):
        if isinstance(raw, (list, tuple)) and raw:
            v = _as_int(raw[0])
            if v is not None:
                return [v]
        return None
    if kind == "multi":
        if isinstance(raw, (list, tuple)):
            vals = sorted({v for v in (_as_int(x) for x in raw) if v is not None})
            if vals:
                return vals
        return None
    if kind == "pair":
        if isinstance(raw, dict):
            out = {}
            for k, v in raw.items():
                ki, vi = _as_int(k), _as_int(v)
                if ki is not None and vi is not None:
                    out[str(ki)] = vi
            return out or None
        return None
    if kind == "dnd":
        if isinstance(raw, dict):
            out = {}
            for k, v in raw.items():
                ki = _as_int(k)
                if ki is None:
                    continue
                vals = v if isinstance(v, (list, tuple)) else [v]
                ints = [xi for xi in (_as_int(x) for x in vals) if xi is not None]
                if ints:
                    out[str(ki)] = ints
            return out or None
        return None
    if kind == "gapfilling":
        if isinstance(raw, dict):
            out = {str(k): str(v) for k, v in raw.items() if v is not None and str(v).strip()}
            return out or None
        if isinstance(raw, list):
            if raw and isinstance(raw[0], dict):
                return auto_fill_answer({**q, "standard_answer": raw[0]})
            gap = q.get("gap") or {}
            positions = gap.get("positions") or list(range(len(raw)))
            if len(raw) == len(positions):
                out = {str(p): str(v) for p, v in zip(positions, raw) if str(v).strip()}
                return out or None
        return None
    if kind == "rhythm":
        rhythm = q.get("rhythm") or {}
        ref = rhythm_reference(rhythm.get("nodule"))
        return ref or None
    return None


PRESET_ANSWER_KINDS = {"single", "multi", "judge", "gapfilling", "pair", "dnd", "rhythm"}


def preset_question_snapshot(q: dict[str, Any]) -> dict[str, Any]:
    """保存到题库预设中的题目快照（不含演唱题等大媒体数据）。"""
    def option_item(o: Any) -> dict[str, Any]:
        item: dict[str, Any] = {
            "index": o.get("index"),
            "type": o.get("type") or "text",
            "text": o.get("text") or "",
        }
        if o.get("url"):
            item["url"] = o["url"]
        if o.get("composes"):
            item["composes"] = o["composes"]
        return item

    snap: dict[str, Any] = {
        "answer_kind": q.get("answer_kind"),
        "type": q.get("type"),
        "type_name": q.get("type_name"),
        "text": q.get("text") or "",
        "images": list(q.get("images") or []),
        "options": [option_item(o) for o in (q.get("options") or []) if isinstance(o, dict)],
        "right": [option_item(o) for o in (q.get("right") or []) if isinstance(o, dict)],
    }
    gap = q.get("gap")
    if isinstance(gap, dict):
        snap["gap"] = {"positions": list(gap.get("positions") or []), "text": gap.get("text") or ""}
    rhythm = q.get("rhythm")
    if isinstance(rhythm, dict):
        snap["rhythm"] = {"nodule": rhythm.get("nodule") or []}
    return snap


def _option_index_set(items: Any) -> set[int]:
    out: set[int] = set()
    for pos, opt in enumerate(items or []):
        if not isinstance(opt, dict):
            continue
        try:
            out.add(int(opt.get("index")))
        except (TypeError, ValueError):
            out.add(pos)
    return out


def canonical_preset_answer(q: dict[str, Any], answer: Any) -> Any:
    """校验并规范化后台提交的预设答案；失败抛出 ValueError。"""
    kind = q.get("answer_kind")
    if kind not in PRESET_ANSWER_KINDS:
        raise ValueError("该题型不支持预设答案")
    value, is_empty = normalize_answer_for_submit({"answer_kind": kind}, answer)
    if is_empty:
        raise ValueError("答案不能为空")

    left_ids = _option_index_set(q.get("options"))
    right_ids = _option_index_set(q.get("right"))
    if kind in ("single", "judge"):
        idx = value[0]
        if kind == "judge":
            if idx not in (0, 1):
                raise ValueError("判断题答案只能是“错误”或“正确”")
        else:
            if not left_ids:
                raise ValueError("题目缺少选项，无法设置答案")
            if idx not in left_ids:
                raise ValueError("所选答案不在题目选项范围内")
    elif kind == "multi":
        if not left_ids:
            raise ValueError("题目缺少选项，无法设置答案")
        if any(v not in left_ids for v in value):
            raise ValueError("所选答案不在题目选项范围内")
    elif kind == "gapfilling":
        positions = (q.get("gap") or {}).get("positions") or []
        if positions:
            allowed = {str(p) for p in positions}
            if any(k not in allowed for k in value):
                raise ValueError("填空答案的题号不在题目空格范围内")
    elif kind == "pair":
        if not left_ids or not right_ids:
            raise ValueError("题目缺少连线项，无法设置答案")
        for k, v in value.items():
            try:
                ki = int(k)
            except (TypeError, ValueError) as exc:
                raise ValueError("连线答案格式不正确") from exc
            if ki not in left_ids or int(v) not in right_ids:
                raise ValueError("连线答案不在题目选项范围内")
    elif kind == "dnd":
        if not left_ids or not right_ids:
            raise ValueError("题目缺少归类项，无法设置答案")
        for k, vals in value.items():
            try:
                ki = int(k)
            except (TypeError, ValueError) as exc:
                raise ValueError("归类答案格式不正确") from exc
            if ki not in left_ids:
                raise ValueError("归类答案的左侧项目不在题目范围内")
            if any(int(v) not in right_ids for v in vals):
                raise ValueError("归类答案的右侧项目不在题目范围内")
    elif kind == "rhythm":
        nodule = (q.get("rhythm") or {}).get("nodule") or []
        if nodule:
            if len(value) != len(nodule):
                raise ValueError("节奏答案的小节数与题目不一致")
            for row, bar in zip(value, nodule):
                expected = len(bar) if isinstance(bar, list) else 1
                if len(row) != expected:
                    raise ValueError("节奏答案的拍数与题目不一致")
    return value


# ---------- 提交记录 ----------
def extract_singing_url(answer: Any) -> str:
    if isinstance(answer, dict):
        return str(answer.get("url") or "")
    if isinstance(answer, list):
        for item in answer:
            if isinstance(item, dict) and item.get("url"):
                return str(item["url"])
        if answer and isinstance(answer[0], str):
            return answer[0]
    if isinstance(answer, str):
        return answer
    return ""


def initial_state_from_submission(
    questions: list[dict[str, Any]], submit_data: dict[str, Any] | None, cfg
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    """从 getSubmit 返回中提取客观题答案与云端演唱录音。"""
    answers: dict[str, Any] = {}
    remote_singing: dict[str, dict[str, Any]] = {}
    commits = (submit_data or {}).get("commits") if isinstance(submit_data, dict) else None
    if not isinstance(commits, dict):
        return answers, remote_singing
    for q in questions:
        qid = q["id"]
        commit = commits.get(qid)
        if not isinstance(commit, dict):
            continue
        ans = commit.get("answer")
        if q["answer_kind"] == "singing":
            url = extract_singing_url(ans)
            if url:
                remote_singing[qid] = {
                    "url": url,
                    "cdn_url": cdn_url(url, cfg.cdn_base),
                    "play_url": proxy_media_url(cdn_url(url, cfg.cdn_base)),
                    "score": commit.get("score"),
                    "full_score": commit.get("fullScore"),
                    "submitted_at": ms_to_iso((submit_data or {}).get("u")),
                }
        else:
            if ans not in (None, {}, []):
                answers[qid] = ans
    return answers, remote_singing


def result_summary(questions: list[dict[str, Any]], submit_data: dict[str, Any] | None) -> dict[str, Any]:
    full_total = 0.0
    for q in questions:
        try:
            full_total += float(q.get("score") or 0)
        except (TypeError, ValueError):
            pass
    base = {
        "has_submission": False,
        "submission_id": None,
        "submit_time": None,
        "total_score": None,
        "full_score": round(full_total, 2),
        "score_pending": False,
        "items": [],
    }
    if not isinstance(submit_data, dict) or not submit_data:
        return base
    commits = submit_data.get("commits")
    if not isinstance(commits, dict) or not commits:
        if submit_data.get("u") or submit_data.get("score") is not None:
            raw = submit_data.get("score")
            base.update(
                {
                    "has_submission": True,
                    "submission_id": submit_data.get("_id"),
                    "submit_time": ms_to_iso(submit_data.get("u")),
                    "total_score": round(float(raw), 2) if isinstance(raw, (int, float)) and raw >= 0 else None,
                    "score_pending": isinstance(raw, (int, float)) and raw < 0,
                }
            )
        return base

    items = []
    total = 0.0
    full = 0.0
    pending = False
    answered_count = 0
    for q in questions:
        qid = q["id"]
        commit = commits.get(qid) if isinstance(commits.get(qid), dict) else {}
        ans = commit.get("answer")
        is_answered = bool(commit.get("isAnswered")) or ans not in (None, {}, [])
        if is_answered:
            answered_count += 1
        score = commit.get("score")
        full_score = commit.get("fullScore")
        if full_score is None:
            full_score = q.get("score") or 0
        try:
            full += float(full_score or 0)
        except (TypeError, ValueError):
            pass
        score_num = None
        if isinstance(score, (int, float)):
            score_num = round(float(score), 2)
        if is_answered and (score_num is None or score_num == -1):
            pending = True
        elif score_num is not None:
            total += score_num
        item = {
            "qid": qid,
            "order": q.get("order", 0) + 1,
            "type": q.get("type"),
            "type_name": q.get("type_name"),
            "score": score_num,
            "full_score": round(float(full_score or 0), 2),
            "is_correct": commit.get("isCorrect"),
            "is_answered": is_answered,
            "pending": is_answered and (score_num is None or score_num == -1),
            "answer": ans,
        }
        if isinstance(ans, dict):
            for extra in ("pitchScore", "rhythmScore", "lyricScore"):
                if ans.get(extra) is not None:
                    item[extra] = ans.get(extra)
        items.append(item)
    if not full:
        full = full_total
    # 若所有题都未作答但 getSubmit 存在，按 0 分处理
    base.update(
        {
            "has_submission": True,
            "submission_id": submit_data.get("_id"),
            "submit_time": ms_to_iso(submit_data.get("u")),
            "total_score": round(total, 2) if answered_count else 0.0,
            "full_score": round(full, 2),
            "score_pending": pending,
            "items": items,
        }
    )
    return base


# ---------- 地区 / 学校 ----------
def flatten_areas(divisions: Any) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []

    def walk(node: Any, path: list[str]):
        if not isinstance(node, dict):
            return
        name = str(node.get("name") or "").strip()
        code = str(node.get("code") or "").strip()
        new_path = path + ([name] if name else [])
        children = node.get("children")
        if isinstance(children, dict):
            child_nodes = list(children.values())
        elif isinstance(children, list):
            child_nodes = children
        else:
            child_nodes = []
        if child_nodes:
            for child in child_nodes:
                walk(child, new_path)
        elif code:
            province = new_path[0] if len(new_path) > 0 else ""
            city = new_path[1] if len(new_path) > 1 else ""
            out.append(
                {
                    "code": code,
                    "name": name,
                    "full_name": " / ".join(new_path),
                    "province": province,
                    "city": city,
                }
            )

    if isinstance(divisions, list):
        for node in divisions:
            walk(node, [])
    elif isinstance(divisions, dict):
        walk(divisions, [])
    return out
