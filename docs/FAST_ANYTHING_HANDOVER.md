# fast-anything 실행 인수인계서 (Agent Handover)

- 작성일: 2026-12-02
- 대상: assembly-data-requests-system (Python)
- 목표: 스캔 확정 함수 Rust 포팅 → verify → enable → bench → report (11건 on + 1건 검증만 달성)
- 선행 문서: [병목 분석 문서](./FAST_ANYTHING_BOTTLENECK_ANALYSIS.md) (프로젝트 구조·CodeGraph·스캔표·critic 반증), [배포 가이드](./FAST_ANYTHING_DEPLOYMENT.md), [실행 로그](./FAST_ANYTHING_RUNLOG.md)

## 1. 현재 상태 (이어받기 시작점)

- `fast-anything status`: 11건 on (Rust), 1건 검증만. 마지막 bench 실데이터 1.64s → 1.47s (1.1배, 15라운드)
- on 목록: `search.match.score_row`, `search.lang.strip_particle`, `search.lang.get_choseong`, `search.lang.is_hybrid_term`, `search.match._nospace_lower`, `search.parse._expand_terms`, `extractors.text_extractor.mask_pii`, `extractors.text_extractor.clean_for_excel`, `extractors.ledger.dates._valid_date`, `extractors.ledger.dates.normalize_ledger_date`, `extractors.ledger.dates.coerce_ledger_date`
- 검증만(활성화 거부): `search_synonyms.expand` — 546/546 정확하나 호출당 1.5배 느려(FFI 비용). 호출자(`_expand_terms`)가 가속되어 있어 손실 없음
- 불가 확정: `_mask_email` (`re.Match` 인자), 구 `normalize/coerce` (리팩터로 해소済み)
- 리팩터: `normalize/coerce_ledger_date`에 `ref_year` 주입 (본문 `today()` 제거). 호출부(`load`·`service`·`ledger_link`)와 테스트 3종 업데이트済み. 테스트는 고정 `ref_year=2027`로 시간 독립적
- 스캔 진입점은 삭제済み. 원본 드라이버: `fast_scan_workload.py` (검색 혼합), `fast_ingest_workload.py` (ingest 혼합), `real_e2e_workload.py` (실데이터, `$env:TEMP`). 재측정 시 `scripts/__fast_scan_tmp.py`로 복사 후 사용, 완료 후 삭제. 실데이터 DB: `$env:TEMP/realbench/data_requests.db` (스키마 v4, 합성 400행)
- 타 PC 배포는 [배포 가이드](./FAST_ANYTHING_DEPLOYMENT.md)를 따른다
  (2026-12-02부터 배포본에 호환 Rust 번들 11종 포함 — 타 PC는 toolchain 없이 가속 동작,
  번들 없음·Python 3.9는 기존 폴백. `sync_distributions.py`가 SHA256 대조한다)

## 2. Port 결과 (완료)

- on (11건): `score_row` 63.4%·3.4배, `strip_particle` 22.8%·3.9배, `get_choseong` 13.9%·11배, `is_hybrid_term` 7.1%·2.6배, `mask_pii` 19.8%(ingest)·1.2배, `clean_for_excel` 2.9%·1.8배, `_valid_date` 3.2%·3.2배, `normalize_ledger_date` 74.1%·4.0배, `coerce_ledger_date` 23.3%·3.0배, `_expand_terms` 5.9%(실데이터)·1.4배, `_nospace_lower` 6.0%(실데이터)·3.1배
- 검증만: `search_synonyms.expand` 546/546 정확·0.7배 → 활성화 거부됨 (호출자 가속으로 커버)
- 스킵/불가 확정: `hybrid_match` 1.3%·0.5%, `parse_query` 0.0%·0.3%, `mask_text` 1.2% (2% 룰), `_mask_email` (`re.Match` 인자)
- 스킵 판정은 혼합 기준이다. 검색 혼합에서 스킵된 `mask_pii` 등이 ingest 혼합에서 부활했고, ingest에서 스킵된 `_expand_terms` 등이 실데이터에서 부활했다. 워크로드가 바뀌면 스캔부터 다시 한다.

## 3. 함수별 실행 절차 (반복)

```powershell
fast-anything port <id>        # 앱 재실행 + 최대 500건 실호출 기록, .fast/ports/<id>/TASK.md 생성
```

1. `.fast/ports/<id>/TASK.md` 전체 읽기 (편집 대상 파일명·실 인자/반환값 확인)
2. 지정 파일에 Rust 작성 (`src/lib.rs` 또는 스킬 지정 파일. 함수명·모듈명 유지, `cargo check`)
   - 의미 동일성: 유니코드 코드포인트(`.chars()`), 정수 범위, 부동소수 연산 순서, 에러 케이스
   - 속도: borrow, 불필요 할당 금지, ASCII fast path, `with_capacity`
3. `fast-anything verify <id>` (release 빌드 + 전 기록 리플레이)
4. 불일치 시 기록물은 절대 수정 금지. 실패 호출을 읽고 Rust를 고쳐서 verify 반복
5. 통과 후 `fast-anything enable <id>`

전원 verify 통과 후:

```powershell
fast-anything bench
fast-anything report
```

## 4. 금지·주의 (스킬 규칙)

- 원본 Python 함수를 직접 고치지 않는다 (교체는 도구 appended block이 수행)
- `verify` 통과 전 `enable` 금지
- 기록물(`.fast/ports/<id>/` recordings) 수정 금지
- 되돌리기: `fast-anything disable <id>` 또는 1회성 `FAST_ANYTHING_DISABLE=1`
- 구 `normalize_ledger_date` 계열의 `today()` 비결정성은 `ref_year` 주입 리팩터로 해소済み (호출자가 연 1회 계산). 같은 패턴의 신규 함수는 처음부터 인자로 받는다
- `score_row` vs `row_matches` 혼동 금지: body 수만자 스캔은 `row_matches`/`_term_matches` 경로. port 단위는 스캐너가 정한 대로 따른다

## 5. 재개 방법 (새 세션용)

```powershell
fast-anything status     # 어디까지 됐는지 확인
fast-anything report     # 벤치 결과 확인
```

- `.fast/ports/<id>/TASK.md`가 있으면 해당 id부터 3절 반복
- 실행 기록은 [실행 로그](./FAST_ANYTHING_RUNLOG.md)에 누적한다
