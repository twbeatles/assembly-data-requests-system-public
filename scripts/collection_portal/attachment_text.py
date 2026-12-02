# -*- coding: utf-8 -*-
"""첨부 본문 검색 색인: 별도 추출 워커 (STATUS 확장 검토 과제).

제출·요청 흐름을 막지 않으려고 변환(KorDoc)은 요청 트랜잭션 밖의 별도 워커가
맡는다. `python -m collection_portal --db 포털.db extract-texts`로 실행한다.
`attachment_texts`에 본문을 적재하면 검색(`store.search_requests`)이 파일명뿐
아니라 본문으로도 찾는다. 같은 부서 범위 규칙을 그대로 적용한다.

* `.txt`는 디코딩만 한다(변환기 불필요).
* `.hwp/.hwpx/.pdf/.docx/.xlsx`는 KorDoc으로 변환한다. 없거나 실패하면
  `error`에 남기고 다음 실행(`--retry-failed`) 때 다시 시도한다.
* 이미지는 본문 추출 대상이 아니다(스캔용 OCR은 파이프라인 영역).
"""

from pathlib import Path, PurePath

EXTRACTABLE = (".hwp", ".hwpx", ".pdf", ".docx", ".xlsx")
IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg")
MAX_TEXT_CHARS = 200000


class SkippedDocument(Exception):
    """추출 대상이 아니라 건너뛴다. 실패가 아니므로 재시도해도 결과는 같다."""


class ExtractionFailed(Exception):
    """변환기 문제로 이번에는 건너뛴다. `--retry-failed`로 다시 시도한다."""


def extract_one(name, data, *, convert=None) -> str:
    """첨부 한 개의 검색용 본문을 돌려준다. 변환기가 필요하면 `convert`를 쓴다."""
    ext = PurePath(name).suffix.lower()
    if ext == ".txt":
        # 한글 Windows 메모장 기본 저장(CP949/EUC-KR)이 흔하다. utf-8 strict만
        # 쓰면 한글 txt가 전부 UnicodeDecodeError로 영구 실패한다.
        # 공개 동기화 `read_source_text`와 같은 순서(utf-8 → cp949)로 푼다.
        raw = bytes(data)
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError:
            pass
        try:
            return raw.decode("cp949")
        except UnicodeDecodeError:
            return raw.decode("utf-8", errors="replace")
    if ext in IMAGE_EXTENSIONS:
        raise SkippedDocument("이미지 본문 추출은 지원하지 않습니다.")
    if ext not in EXTRACTABLE:
        raise SkippedDocument(
            "본문 추출 대상 형식이 아닙니다: %s" % (ext or "확장자 없음")
        )
    converter = convert or _kordoc_convert
    text = converter(name, bytes(data))
    if len(text) > MAX_TEXT_CHARS:
        text = text[:MAX_TEXT_CHARS]
    return text


def _kordoc_convert(name, data, timeout=120) -> str:
    import tempfile

    from parse_all import KORDOC_PARSE_FLAGS, kordoc_cmd, run_converter

    ext = PurePath(name).suffix.lower()
    with tempfile.TemporaryDirectory(prefix="portal-extract-") as tmp:
        src = Path(tmp) / ("attach%s" % ext)
        src.write_bytes(data)
        out = Path(tmp) / "attach.md"
        run_converter(
            kordoc_cmd(str(src), *KORDOC_PARSE_FLAGS, "-o", str(out)), timeout
        )
        return out.read_text(encoding="utf-8", errors="replace")


def extract_pending(db_path, *, convert=None, limit=100, retry_failed=False) -> dict:
    """색인이 없는 첨부를 변환한다. 변환 중에는 쓰기 트랜잭션을 잡지 않는다."""
    from . import store

    with store.connect(db_path) as conn:
        if retry_failed:
            rows = conn.execute(
                "SELECT a.id, a.name, a.content FROM attachments a "
                "JOIN attachment_texts t ON t.attachment=a.id "
                "WHERE t.error <> '' AND t.text = '' LIMIT ?",
                (limit,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT a.id, a.name, a.content FROM attachments a "
                "LEFT JOIN attachment_texts t ON t.attachment=a.id "
                "WHERE t.attachment IS NULL LIMIT ?",
                (limit,),
            ).fetchall()
        pending = [(row["id"], row["name"], row["content"]) for row in rows]
    stats = {"processed": 0, "ok": 0, "skipped": 0, "failed": []}
    results = []
    for attachment_id, name, content in pending:
        stats["processed"] += 1
        try:
            text = extract_one(name, content, convert=convert)
            results.append((attachment_id, text, ""))
            stats["ok"] += 1
        except SkippedDocument as exc:
            results.append((attachment_id, "", str(exc)))
            stats["skipped"] += 1
        except Exception as exc:  # noqa: BLE001 - 실패는 기록하고 계속한다
            results.append((attachment_id, "", "%s: %s" % (type(exc).__name__, exc)))
            stats["failed"].append((attachment_id, str(exc)))
    if results:
        _store_texts(db_path, results)
    return stats


def _store_texts(db_path, results) -> None:
    from . import store

    with store.connect(db_path, write=True) as conn:
        conn.executemany(
            "INSERT INTO attachment_texts(attachment, text, error, extracted_at) "
            "VALUES (?, ?, ?, datetime('now', 'localtime')) "
            "ON CONFLICT(attachment) DO UPDATE SET text=excluded.text, "
            "error=excluded.error, extracted_at=excluded.extracted_at",
            [(attachment_id, text, error) for attachment_id, text, error in results],
        )
