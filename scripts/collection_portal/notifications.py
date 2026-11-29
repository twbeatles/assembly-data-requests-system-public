# -*- coding: utf-8 -*-
"""외부 통지(전자결재·메일·메신저) 발송 기반 (STATUS 운영 개선 과제).

포털 안내는 `notices`가 맡고, 이 모듈은 기관이 승인한 외부 채널로의 재전송을
맡는다. `store.event(notify=...)`가 생길 때 같은 트랜잭션에서 outbox에 적재하고
(`notify-dispatch`가) 별도 실행으로 발송한다. DB에 먼저 쓰고 ack는 나중에
지우는 순서라 중복 발송은 있어도 유실은 없다(at-least-once).

* 수신자는 발송 시점에 다시 계산한다. 계정이 잠기거나 권한이 회수되면 제외하고
  `skipped`로 남긴다. 링크는 상대 경로만 싣는다(수신 측 공개 주소를 붙인다).
* 기본 백엔드는 로그 파일이다. 외부 연동은 `COLLECTION_NOTIFY_WEBHOOK`로 받은
  단일 웹훅 URL에만 POST한다(메일·메신저 게이트웨이는 기관이 승인한 것으로 둔다).
* 5회 실패하면 `dead`로 두고 재시도하지 않는다.
"""

import json
import os
import urllib.request

MAX_ATTEMPTS = 5


def queue_for_notice(conn, event_id) -> None:
    """notice가 붙은 감사 이력을 외부 통지 outbox에 적재한다."""
    row = conn.execute(
        "SELECT e.request_id, e.assignment, e.action, e.detail, n.message, n.audience "
        "FROM events e JOIN notices n ON n.event_id=e.id WHERE e.id=?",
        (event_id,),
    ).fetchone()
    if row is None:
        return
    if row["assignment"]:
        path = "/assignments/%s" % row["assignment"]
    elif row["request_id"]:
        path = "/requests/%s" % row["request_id"]
    else:
        path = "/"
    message = row["message"] or ("%s %s" % (row["action"], row["detail"])).strip()
    conn.execute(
        "INSERT INTO notification_outbox(event_id, request_id, path, message) "
        "VALUES (?, ?, ?, ?) ON CONFLICT(event_id) DO NOTHING",
        (event_id, row["request_id"], path, message),
    )


def recipients(conn, event_id):
    """지금 이 링크를 열 권한이 있는 계정 목록. 없으면 빈 목록."""
    audience = conn.execute(
        "SELECT audience FROM notices WHERE event_id=?", (event_id,)
    ).fetchone()
    if audience is None:
        return []
    if audience["audience"] == "team":
        rows = conn.execute(
            "SELECT DISTINCT g.login FROM grants g JOIN accounts u ON u.login=g.login "
            "JOIN events e ON e.id=? JOIN requests r ON r.id=e.request_id "
            "WHERE g.scope=r.team AND g.role IN ('collector','lead') AND u.enabled=1",
            (event_id,),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT DISTINCT g.login FROM notice_assignments t "
            "JOIN assignments a ON a.id=t.assignment "
            "JOIN grants g ON g.scope=a.department AND g.role='department' "
            "JOIN accounts u ON u.login=g.login "
            "WHERE t.event_id=? AND u.enabled=1",
            (event_id,),
        ).fetchall()
    return sorted({r["login"] for r in rows})


def _backends():
    return {"log": send_log, "webhook": send_webhook}


def send_log(db_path, row, logins):
    line = json.dumps(
        {
            "event": row["event_id"],
            "request": row["request_id"],
            "path": row["path"],
            "message": row["message"],
            "recipients": logins,
        },
        ensure_ascii=False,
    )
    path = str(db_path) + ".notifications.log"
    with open(path, "a", encoding="utf-8") as fp:
        fp.write(line + "\n")


def send_webhook(db_path, row, logins):  # noqa: ARG001 - backend signature 통일
    from urllib.error import URLError

    url = os.environ.get("COLLECTION_NOTIFY_WEBHOOK", "")
    if not url:
        raise RuntimeError("COLLECTION_NOTIFY_WEBHOOK이 설정되지 않았습니다.")
    body = json.dumps(
        {
            "event": row["event_id"],
            "request": row["request_id"],
            "path": row["path"],
            "message": row["message"],
            "recipients": logins,
        },
        ensure_ascii=False,
    ).encode("utf-8")
    request = urllib.request.Request(
        url, data=body, method="POST", headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            if not 200 <= response.status < 300:
                raise RuntimeError("webhook HTTP %s" % response.status)
    except URLError as exc:
        raise RuntimeError("webhook 호출 실패: %s" % exc) from exc


def dispatch_pending(db_path, backend="log", limit=100) -> dict:
    """발송 대기 건을 처리한다. returns {"sent": n, "skipped": n, "failed": n, "dead": n}."""
    from . import store

    sender = _backends()[backend]
    stats = {"sent": 0, "skipped": 0, "failed": 0, "dead": 0}
    with store.connect(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM notification_outbox WHERE status IN ('queued', 'failed') "
            "AND attempts < ? ORDER BY event_id LIMIT ?",
            (
                MAX_ATTEMPTS,
                limit,
            ),
        ).fetchall()
        pending = [dict(r) for r in rows]
    for row in pending:
        with store.connect(db_path, write=True) as conn:
            logins = recipients(conn, row["event_id"])
            if not logins:
                conn.execute(
                    "UPDATE notification_outbox SET status='skipped', "
                    "updated=datetime('now','localtime') WHERE event_id=?",
                    (row["event_id"],),
                )
                store.event(
                    conn,
                    "외부 통지",
                    "수신자 없음",
                    row["request_id"],
                    detail="event %s" % row["event_id"],
                )
                stats["skipped"] += 1
                continue
            try:
                sender(db_path, row, logins)
            except Exception as exc:  # noqa: BLE001 - 실패는 세어 다음으로 간다
                attempts = row["attempts"] + 1
                status = "dead" if attempts >= MAX_ATTEMPTS else "failed"
                conn.execute(
                    "UPDATE notification_outbox SET status=?, attempts=?, "
                    "updated=datetime('now','localtime') WHERE event_id=?",
                    (status, attempts, row["event_id"]),
                )
                store.event(
                    conn,
                    "외부 통지",
                    "발송 실패",
                    row["request_id"],
                    detail="event %s: %s" % (row["event_id"], exc),
                )
                stats["dead" if status == "dead" else "failed"] += 1
                continue
            conn.execute(
                "UPDATE notification_outbox SET status='sent', attempts=attempts+1, "
                "updated=datetime('now','localtime') WHERE event_id=?",
                (row["event_id"],),
            )
            store.event(
                conn,
                "외부 통지",
                "발송 완료",
                row["request_id"],
                detail="event %s to %s" % (row["event_id"], ",".join(logins)),
            )
            stats["sent"] += 1
    return stats
