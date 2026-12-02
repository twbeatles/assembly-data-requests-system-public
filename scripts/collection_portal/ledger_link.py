# -*- coding: utf-8 -*-
"""02번 대장·엑셀 자동 연계 (STATUS 운영 개선 항목).

대외 제출 확인(`sent`) 시점에 취합 포털의 확정 내용을 02번 관리대장
(`request_ledger`)에 자동 반영한다. 사람이 `ledger` 동작으로 확인하는 흐름은
그대로 둔다. 수동 확인 없이 덮어쓰지 않는다:

* 재시도 중복: `portal-sent-{request_id}` 멱등 키로 같은 요구 건은 한 행만 만든다.
* 수기 변경 충돌: 마지막으로 자동 반영한 값(스냅샷)과 달라진 칸은 건드리지 않고
  `conflict`로 보고한다. 사람이 엑셀·대장에서 고친 내용이 사라지지 않는다.
* 엑셀 잠금·최종 반영: LedgerService 결과(`excel_synced`/`pending`/`quarantine`)를
  그대로 받아 `recorded`/`pending`/`conflict`로 기록한다.
* 실패해도 포털 트랜잭션을 깨지 않는다. `failed`로 남기고 `ledger?auto=1`로 재시도한다.
"""

import datetime
import json
from pathlib import Path
from typing import Any, Dict, Optional

from extractors.ledger.dates import coerce_ledger_date
from extractors.text_extractor import mask_pii

# 자동 연계가 쓰는 대장 칸. status·department·year 등은 사람의 영역이라
# 만들 때만 정하고, 이후 자동 갱신은 하지 않는다.
MANAGED_FIELDS = ("title", "requester", "deadline", "details", "note", "submit_date")

# ledger_state 값. 'confirmed'는 기존 수동 확인 흐름이 쓴다.
STATE_RECORDED = "recorded"  # 엑셀까지 반영됨
STATE_PENDING = "pending"  # DB 반영됨, 엑셀 반영 대기 중
STATE_CONFLICT = "conflict"  # 수기 변경과 달라 멈춤, 사람 확인 필요
STATE_FAILED = "failed"  # 자동 반영 실패, 재시도 가능
STATE_UNRECORDED = "unrecorded"  # 아직 자동 반영을 시도하지 않음


def _clean(value: Any) -> str:
    return str(value or "").strip()


def _normalize(desired: Dict[str, str], year: str) -> Dict[str, str]:
    """서버가 저장하는 형태(마스킹·날짜 정규화)로 맞춘다. 스냅샷 비교용."""
    out = {
        "title": mask_pii(_clean(desired.get("title"))),
        "requester": mask_pii(_clean(desired.get("requester"))),
        "deadline": coerce_ledger_date(
            desired.get("deadline"), year, datetime.date.today().year + 1
        )
        or "",
        "details": mask_pii(_clean(desired.get("details"))),
        "note": mask_pii(_clean(desired.get("note"))),
        "submit_date": coerce_ledger_date(
            desired.get("submit_date"), year, datetime.date.today().year + 1
        )
        or "",
    }
    return out


def build_desired(request: Any, final: Any, sent_on: str) -> Dict[str, str]:
    """포털 확정 내용 → 대장 입력값(원문). 저장은 서버가 정규화한다."""
    return {
        "title": _clean(request["title"]),
        "requester": _clean(request["requester"]),
        "deadline": _clean(request["due"]),
        "details": _clean(final["body"]),
        "note": _clean(final["exception"]),
        "submit_date": _clean(sent_on),
    }


def _service_for(ledger_db: Path):
    from services.ledger_service import LedgerService

    ledger_db = Path(ledger_db)
    return LedgerService(
        db_path=ledger_db,
        json_path=ledger_db.parent / "data_requests.json",
        base_dir=ledger_db.parent,
    )


def _read_link(conn, request_id: int) -> Optional[Any]:
    return conn.execute(
        "SELECT * FROM ledger_links WHERE request_id=?", (request_id,)
    ).fetchone()


def _write_link(
    conn, request_id: int, ledger_id: str, snapshot: Dict[str, str]
) -> None:
    conn.execute(
        "INSERT INTO ledger_links(request_id, ledger_id, synced, updated) VALUES (?, ?, ?, ?) "
        "ON CONFLICT(request_id) DO UPDATE SET ledger_id=excluded.ledger_id, "
        "synced=excluded.synced, updated=excluded.updated",
        (request_id, ledger_id, json.dumps(snapshot, ensure_ascii=False), _now(conn)),
    )


def _now(conn) -> str:
    return conn.execute("SELECT datetime('now', 'localtime')").fetchone()[0]


def _record_state(
    conn, request_id: int, final_id: int, ledger_id: str, state: str, message: str
) -> None:
    from . import store

    if ledger_id:
        conn.execute(
            "UPDATE requests SET ledger_id=? WHERE id=?", (ledger_id, request_id)
        )
    conn.execute("UPDATE finals SET ledger_state=? WHERE id=?", (state, final_id))
    store.event(
        conn,
        "자동 연계",
        "대장 자동 반영",
        request_id,
        None,
        f"{ledger_id} {state}: {message}" if ledger_id else f"{state}: {message}",
    )


def _state_from_excel(res: Dict[str, Any]) -> tuple:
    if res.get("excel_synced"):
        return STATE_RECORDED, res.get("excel_message") or "엑셀에 반영했습니다."
    if res.get("quarantined") or res.get("conflict"):
        return STATE_CONFLICT, res.get("excel_message") or res.get(
            "message"
        ) or "엑셀과 달라 멈췄습니다."
    return STATE_PENDING, res.get("excel_message") or res.get(
        "message"
    ) or "DB에 반영하고 엑셀 반영을 기다립니다."


def push_sent_to_ledger(conn, request_id: int, ledger_db) -> Dict[str, Any]:
    """대외 제출 확인된 요구 건을 02번 대장에 반영한다. 절대 예외를 던지지 않는다.

    returns {"ledger_id": str|None, "state": ..., "message": ...}.
    """
    from . import store

    try:
        return _push(conn, request_id, Path(ledger_db))
    except Exception as e:  # noqa: BLE001 - 포털 트랜잭션을 깨면 안 된다
        try:
            final = store.latest_final(conn, request_id)
            if final is not None:
                conn.execute(
                    "UPDATE finals SET ledger_state=? WHERE id=?",
                    (STATE_FAILED, final["id"]),
                )
                store.event(
                    conn, "자동 연계", "대장 자동 반영 실패", request_id, None, str(e)
                )
        except Exception:
            pass
        return {"ledger_id": None, "state": STATE_FAILED, "message": str(e)}


def _push(conn, request_id: int, ledger_db: Path) -> Dict[str, Any]:
    from . import store

    request = conn.execute(
        "SELECT * FROM requests WHERE id=?", (request_id,)
    ).fetchone()
    if request is None:
        return {
            "ledger_id": None,
            "state": STATE_FAILED,
            "message": "요구 건을 찾을 수 없습니다.",
        }
    if request["status"] != "sent":
        return {
            "ledger_id": request["ledger_id"] or None,
            "state": STATE_UNRECORDED,
            "message": "대외 제출 확인 상태가 아닙니다.",
        }
    final = store.latest_final(conn, request_id)
    if final is None or not final["sent_on"]:
        return {
            "ledger_id": request["ledger_id"] or None,
            "state": STATE_UNRECORDED,
            "message": "대외 제출 기록이 없습니다.",
        }
    if final["ledger_state"] == "confirmed":
        # 사람이 확정한 내용은 자동 반영이 바꾸지 않는다.
        return {
            "ledger_id": request["ledger_id"] or None,
            "state": "confirmed",
            "message": "이미 수동 확인되었습니다.",
        }
    if final["ledger_state"] == "confirmed":
        return {
            "ledger_id": request["ledger_id"] or None,
            "state": "confirmed",
            "message": "이미 수동 확인되었습니다.",
        }

    year = _clean(request["due"])[:4] or _clean(final["created"])[:4]
    desired = build_desired(request, final, final["sent_on"])
    normalized = _normalize(desired, year)
    svc = _service_for(ledger_db)
    link = _read_link(conn, request_id)

    if link is not None and link["ledger_id"]:
        return _push_update(conn, svc, request, final, link, desired, normalized, year)
    if request["ledger_id"]:
        # 사람이 미리 연결해 둔 대장 ID가 있으면 새 행을 만들지 않고 입양한다.
        # 스냅샷은 포털 현재값으로 두어, 기존 수기 내용과 다르면 첫 반영부터
        # 충돌로 보고하고 덮어쓰지 않는다.
        try:
            adopted = svc.get_ledger_item(request["ledger_id"])
        except Exception as exc:  # noqa: BLE001 - 조회 실패도 failed로 기록한다
            return {
                "ledger_id": request["ledger_id"],
                "state": STATE_FAILED,
                "message": str(exc),
            }
        if adopted:
            _write_link(conn, request_id, request["ledger_id"], dict(normalized))
            link = _read_link(conn, request_id)
            return _push_update(
                conn, svc, request, final, link, desired, normalized, year
            )

    key = "portal-sent-%s" % request_id
    res = svc.insert_ledger_item(
        {
            "title": desired["title"],
            "requester": desired["requester"],
            "year": year,
            "request_date": _clean(final["created"])[:10],
            "deadline": desired["deadline"] or _clean(request["due"]),
            "submit_date": desired["submit_date"],
            "details": desired["details"],
            "note": desired["note"],
            "status": "완료",
            "idempotency_key": key,
        }
    )
    if res.get("replayed"):
        item = res.get("item") or {}
        ledger_id = item.get("ledger_id") or ""
        if ledger_id:
            # 같은 키·같은 내용의 재시도. 스냅샷은 우리가 쓴 값(정규화 형태)을 유지한다.
            # 저장된 행을 그대로 스냅샷하면 그사이 수기 수정을 우리 것으로 오인한다.
            _write_link(conn, request_id, ledger_id, dict(normalized))
            _record_state(
                conn,
                request_id,
                final["id"],
                ledger_id,
                STATE_RECORDED,
                "이미 반영된 항목입니다.",
            )
            return {
                "ledger_id": ledger_id,
                "state": STATE_RECORDED,
                "message": "이미 반영된 항목입니다.",
            }
        return {
            "ledger_id": None,
            "state": STATE_FAILED,
            "message": "기존 항목을 찾지 못했습니다.",
        }
    if not res.get("success"):
        code = res.get("code")
        if code == "conflict" and "삭제" in str(res.get("error")):
            # 같은 키의 이전 행이 지워졌다. 새 키로 다시 만든다.
            retry_key = "portal-sent-%s-r%s" % (request_id, final["revision"])
            res2 = svc.insert_ledger_item(
                {
                    "title": desired["title"],
                    "requester": desired["requester"],
                    "year": year,
                    "request_date": _clean(final["created"])[:10],
                    "deadline": desired["deadline"] or _clean(request["due"]),
                    "submit_date": desired["submit_date"],
                    "details": desired["details"],
                    "note": desired["note"],
                    "status": "완료",
                    "idempotency_key": retry_key,
                }
            )
            if res2.get("success"):
                return _finish_insert(conn, svc, request_id, final, res2, normalized)
            res = res2
        if res.get("code") == "conflict" and request["ledger_id"]:
            # 같은 키로 다른 내용이 이미 있다. 수동 연결된 행이 있으면 갱신 경로로 간다.
            return _push_update(
                conn,
                svc,
                request,
                final,
                {"ledger_id": request["ledger_id"], "synced": "{}"},
                desired,
                normalized,
                year,
            )
        return {
            "ledger_id": request["ledger_id"] or None,
            "state": STATE_FAILED,
            "message": res.get("error") or "대장 등록에 실패했습니다.",
        }
    return _finish_insert(conn, svc, request_id, final, res, normalized)


def _finish_insert(
    conn,
    svc,
    request_id: int,
    final: Any,
    res: Dict[str, Any],
    normalized: Dict[str, str],
) -> Dict[str, Any]:
    item = res.get("item") or {}
    ledger_id = item.get("ledger_id") or ""
    if not ledger_id:
        return {
            "ledger_id": None,
            "state": STATE_FAILED,
            "message": "대장 ID를 받지 못했습니다.",
        }
    # 만든 값 전부가 우리가 쓴 값이다. 스냅샷은 서버 정규화 형태 그대로 둔다.
    _write_link(conn, request_id, ledger_id, dict(normalized))
    state, message = _state_from_excel(res)
    _record_state(conn, request_id, final["id"], ledger_id, state, message)
    return {"ledger_id": ledger_id, "state": state, "message": message}


def _push_update(
    conn,
    svc,
    request: Any,
    final: Any,
    link: Any,
    desired: Dict[str, str],
    normalized: Dict[str, str],
    year: str,
) -> Dict[str, Any]:
    ledger_id = link["ledger_id"]
    try:
        snapshot = json.loads(link["synced"] or "{}")
    except (ValueError, TypeError):
        snapshot = {}
    try:
        stored = svc.get_ledger_item(ledger_id)
    except Exception as e:  # noqa: BLE001 - 조회 실패도 failed로 기록한다
        return {"ledger_id": ledger_id, "state": STATE_FAILED, "message": str(e)}
    if not stored:
        # 대장에서 지워졌다. 연결을 끊고 새로 만든다.
        conn.execute("DELETE FROM ledger_links WHERE request_id=?", (request["id"],))
        return _push(conn, request["id"], _service_db(svc))
    if _clean(stored.get("year")) != year and _clean(stored.get("year")):
        _record_state(
            conn,
            request["id"],
            final["id"],
            ledger_id,
            STATE_CONFLICT,
            "대장의 연도가 포털 요구와 다릅니다. 사람이 확인해 주세요.",
        )
        return {
            "ledger_id": ledger_id,
            "state": STATE_CONFLICT,
            "message": "대장의 연도가 포털 요구와 다릅니다. 사람이 확인해 주세요.",
        }
    manual = [
        f
        for f in MANAGED_FIELDS
        if _clean(stored.get(f)) != _clean(snapshot.get(f))
        and _clean(stored.get(f)) != _clean(normalized.get(f))
    ]
    writable = [f for f in MANAGED_FIELDS if f not in manual]
    if not writable:
        _record_state(
            conn,
            request["id"],
            final["id"],
            ledger_id,
            STATE_CONFLICT,
            "사람이 고친 칸(%s)은 그대로 두었습니다." % ", ".join(manual),
        )
        return {
            "ledger_id": ledger_id,
            "state": STATE_CONFLICT,
            "message": "사람이 고친 칸(%s)은 그대로 두었습니다." % ", ".join(manual),
        }
    data = {f: desired[f] for f in writable}
    res = svc.update_ledger_item(ledger_id, data)
    if not res.get("success"):
        if res.get("code") == "not_found":
            conn.execute(
                "DELETE FROM ledger_links WHERE request_id=?", (request["id"],)
            )
            return _push(conn, request["id"], _service_db(svc))
        return {
            "ledger_id": ledger_id,
            "state": STATE_FAILED,
            "message": res.get("error") or "대장 갱신에 실패했습니다.",
        }
    # 스냅샷은 실제로 쓴 칸만 갱신한다. 수기 칸을 저장된 값으로 덮으면
    # 다음 반영이 그 수정을 우리 것으로 오인해 지워 버린다.
    merged = dict(snapshot)
    if not res.get("unchanged"):
        merged.update({f: normalized[f] for f in writable})
    _write_link(conn, request["id"], ledger_id, merged)
    if manual:
        if res.get("unchanged"):
            message = "사람이 고친 칸(%s)은 그대로 두었습니다." % ", ".join(manual)
        else:
            message = (
                "일부는 반영하고, 사람이 고친 칸(%s)은 그대로 두었습니다."
                % ", ".join(manual)
            )
        _record_state(
            conn, request["id"], final["id"], ledger_id, STATE_CONFLICT, message
        )
        return {"ledger_id": ledger_id, "state": STATE_CONFLICT, "message": message}
    if res.get("unchanged"):
        keep = _keep_state(conn, request["id"], final["id"])
        _record_state(
            conn, request["id"], final["id"], ledger_id, keep, "바뀐 내용이 없습니다."
        )
        return {
            "ledger_id": ledger_id,
            "state": keep,
            "message": "바뀐 내용이 없습니다.",
        }
    state, message = _state_from_excel(res)
    _record_state(conn, request["id"], final["id"], ledger_id, state, message)
    return {"ledger_id": ledger_id, "state": state, "message": message}


def _keep_state(conn, request_id: int, final_id: int) -> str:
    row = conn.execute(
        "SELECT ledger_state FROM finals WHERE id=?", (final_id,)
    ).fetchone()
    state = row["ledger_state"] if row else STATE_UNRECORDED
    if state in (STATE_UNRECORDED, "confirmed"):
        return STATE_RECORDED if state == "confirmed" else STATE_PENDING
    return state


def _service_db(svc) -> Path:
    return Path(svc.db_path)
