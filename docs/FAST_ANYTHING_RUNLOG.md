# fast-anything 실행 로그 (Run Log)

port → verify → enable → bench → report 전 과정을 시간순으로 기록한다.
분석 배경은 [병목 분석 문서](./FAST_ANYTHING_BOTTLENECK_ANALYSIS.md),
재개 절차는 [인수인계서](./FAST_ANYTHING_HANDOVER.md)를 본다.

## 2026-12-02 — 스캔 확정

- `scan --explain`: Python 앱 정상 인식
- 실데이터 스캔 실패: `data_requests.db` 없음 (`dataset_unavailable`, exit 3)
- 합성 워크로드(1500행 × 6쿼리 × 60반복) 스캔 2회:
  - 1회차는 진입점이 `$env:TEMP`에 있어 전원 `✗ can't be imported` (수치는 score_row 63.1%로 일치)
  - 2회차는 진입점을 `scripts/__fast_scan_tmp.py`로 옮겨 측정 (후 삭제, 원본은 `$env:TEMP/fast_scan_workload.py` 보관)
- 확정 port 대상 4건: score_row 63.4%, strip_particle 22.8%, get_choseong 13.9%, is_hybrid_term 7.1%
- 스킵: mask_pii 1.6%, hybrid_match 1.3%, clean_for_excel 0.3%, _mask_email 0.3%, _valid_date 0.2%, parse_query 0.0%

## 2026-12-02 — port 착수

(아래에 각 id별 port/verify/enable 결과와 bench/report를 누적한다)

## 2026-12-02 — 기준일 주입 리팩터 + 날짜 2건 추가 (합계 9건 on)

- `normalize_ledger_date`/`coerce_ledger_date`가 `datetime.date.today()`를 직접 읽어 이식 불가(`✗ not deterministic`) 판정 → `ref_year: int` 인자 주입 리팩터. 호출자가 연 1회 계산해 전달하고, 함수 본문에서 달력을 읽지 않는다.
- 호출부: `load.py` 3곳(루프 밖 1회 계산), `service.py` 3곳(요청당 계산), `ledger_link.py` 2곳. `ledger_parser`·`extract_and_build_db`는 재수출이라 변경 없음. 테스트 3개 파일은 고정 `ref_year=2027`로 시간 독립화.
- 재스캔: `normalize` 74.1%·`coerce` 23.3% → 둘 다 port it. verify `normalize` 800/800(4.0배), `coerce` 800/800(3.0배, normalize 내장). enable 후 ingest bench 4.17s → 1.95s, **2.2배**.
- `_valid_date`는 이미 on. 날짜 3종 모두 Rust.

## 2026-12-02 — ingest 혼합 스캔 + 3건 추가 (합계 7건 on)

- ingest 드라이버(3000행×60반복, 날짜·마스킹 가중) 스캔(프로파일러 하 10.90초):
  `normalize_ledger_date` 68.2%이나 `✗ not deterministic: datetime.date.today`로 이식 불가 확정.
  `coerce_ledger_date` 21.5%도 동일 사유 불가. `mask_pii` 19.8%·`_valid_date` 3.2%·`clean_for_excel` 2.9%·`_mask_email` 2.2%는 port 대상.
  `_mask_email`은 port 단계에서 인자가 `re.Match` 객체라 도구에서 이식 불가 판정 → 제외 (`mask_pii` Rust 구현이 내부 로직 포함).
- 추가 verify 결과:

| id | verify | 호출당 |
|---|---|---|
| `extractors.text_extractor.mask_pii` | 744/744 | 1.5µs → 1.2µs (1.2×) |
| `extractors.text_extractor.clean_for_excel` | 716/716 | 1.4µs → 756ns (1.8×) |
| `extractors.ledger.dates._valid_date` | 533/533 | 166ns → 53ns (3.2×) |

- enable 후 ingest bench: 4.76s → 4.35s, **end-to-end 1.1배** (정직한 수치: 68% 날짜 경로는 Python 잔류).
- report 재생성됨(`.fast/report.md`). 검색 혼합 1.7배 수치는 본 로그 앞부분에 보존.
- 기존 테스트(7개 on): 검색·리트리벌·원장 28 passed, `FAST_ANYTHING_DISABLE=1` 폴백 18 passed.
- 배포 실측: `.fast/lib` 제거 후 호출 정상(폴백), `verify`로 `.pyd` 재생성 확인. 상세는 [배포 가이드](./FAST_ANYTHING_DEPLOYMENT.md).
- 임시 진입점 삭제済み. 원본 드라이버 2종 `$env:TEMP/fast_scan_workload.py`, `$env:TEMP/fast_ingest_workload.py` 보관.

## 2026-12-02 — 실데이터 end-to-end + 2건 추가 (합계 11건 on, 1건 검증만)

- 전체 파이프라인 구축은 불가(kordoc 부재·원문 없음 확인). 대신 `DatabaseManager.init_schema`로 스키마 v4 실DB를 만들고 대표 400행씩 투입(본문 총 100만 자): `$env:TEMP/realbench/data_requests.db`. `--data-root`로 `datareq_cli search` 정상 동작 확인(`ok: true`, FTS 경로).
- 실데이터 스캔(프로파일러 하 2.19초): `_expand_terms` 5.9%·`_nospace_lower` 6.0%·`expand` 4.7% port it. 나머지는 FTS가 처리해 2% 미만.
- verify: `_expand_terms` 546/546(1.4배), `_nospace_lower` 762/762(3.1배) → enable. `expand`는 546/546 정확하나 호출당 1.5배 느려(FFI 비용) 도구가 활성화 거부 → 검증만 유지(정확성 증명). 호출자(`_expand_terms`)가 이미 가속되어 있어 경로상 손실 없음.
- 실데이터 bench(15라운드): 1.64s → 1.47s, **1.1배**(1.1–1.1, A/A ±4.2%). FTS 주도 소규모 DB라 폴백 경로 비중이 작다. 폴백 경로(긴 본문·초성/혼합 질의) 비중이 클수록 이득이 커진다.
- 기존 테스트(전부 on): 102 passed. `FAST_ANYTHING_DISABLE=1` 폴백 18 passed.

## 2026-12-02 — 배포 번들화: portable 빌드 + 양 패키지 `.fast/lib` 포함

- 12개 `.cargo/config.toml`에서 `-C target-cpu=native` 제거 (macOS link-arg 유지).
  `verify`가 config를 덮어쓰지 않음을 1건으로 먼저 확인 후 11건에 확대 적용.
- `fast-anything build` 12종 재빌드 → `verify --all` 전수 통과
  (예: `_valid_date` 533/533·3.0배, `normalize` 800/800·3.8배, `score_row` 771/771·3.8배).
  portable 빌드인데도 호출당 배율이 native 측정과 동급이다.
- 패키징: `scripts/distribution/copy.py`에 `copy_fast_binaries()` 추가.
  교체 블록 참조 11종을 자동 수집해 부서/범용 두 패키지의 `.fast/lib/`에 복사하고
  `.fast/BUILD_MANIFEST.json`을 쓴다. `verify_fast_binaries()`가 양 패키지 SHA256을 대조한다.
- 부수 수정: `sync_distributions.py`가 범용 패키지를 `PARENT_DIR` 고정 경로(없는 곳)에서
  검증하던 버그 → `system_config.find_workspace_root()`와 같은 판정으로 통일.
  수정 후 전체 동기화에서 코드 167종 100% + Rust 번들 11종 SHA256 일치 확인.
  (부서 패키지 대시보드 html 1건 미달은 데이터 없는 체크아웃의 기존 조건, Rust와 무관)
- `.spec`에 `.fast/lib/*.pyd` 수집 추가 (frozen exe 가속, 실패 시 폴백).
- `tests/test_fast_anything_deploy.py` 신규: Rust 로드 11종 단언 + 폴백 동등성 +
  번들 배치/매니페스트 + 바이너리 없어도 패키징 통과.
  정상 133 passed, `FAST_ANYTHING_DISABLE=1` 24 passed.
- 실DB A/B (400행, 8종 질의 × 7반복 in-process): Rust/폴백 결과 100% 동일,
  중앙값 합계 844ms vs 950ms (1.13배, FTS 주도라 기존 1.1배와 동급).
- ruff·pyright 0건. 배포 가이드는 [배포 가이드](./FAST_ANYTHING_DEPLOYMENT.md) 개정판으로 갱신.

## 2026-12-02 — 공개 동기화 도구 버그 3건 수정 (공개 반영 절차용)

- `read_source_text`가 CRLF를 정규화하지 않아 쓰기 때 `\r\n` → `\r\r\n` 이중 변환.
  공개본 모든 CRLF 파일에 빈 줄이 끼고 `\` 연속이 깨져 SyntaxError가 났다.
  재현 격리 확인 후 읽기 때 LF 정규화로 수정.
- `.rs`가 TEXT_EXTS에 없어 Rust 동의어표의 기관명이 무정제 복사되어 검증 탈락.
  `.rs`를 텍스트 정제 대상에 추가 (한글 리터럴만 바뀌어 컴파일 영향 없음).
- `("04. 내부 모니터링" → "04. 내부 모니터링링 자료")` 규칙이 자기 일치 (결과가 원본 포함).
  검증이 정제된 공개본까지 걸리므로 결과를 `04. 내부 모니터링`으로 변경.
- `tests/test_sync_to_public_gate.py`에 회귀 3건 추가 (CRLF 비이중·자기일치 금지·.rs 정제).

## 운영 메모 (사고 기록)

- PowerShell `Get-Content`/`Set-Content`로 UTF-8 한글 파일을 고치면 인코딩이 깨진다(4개 파일 손상 → HEAD 복원 후 편집 도구 + Python 명시 인코딩 스크립트로 재적용). 교훈: 저장소 텍스트 파일은 셸 문자열 치환 금지, 편집 도구 또는 `io.open(encoding="utf-8")` 스크립트만 사용.
- 생성 교체 블록은 `disable --all` + `enable`으로 깨끗이 재생성된다(실측). 재생성 후 `$env:TEMP/apply_noqa.py` + `$env:TEMP/apply_pyright_ignores.py`를 재실행해 린트/타입 억제를 복원한다.
- 현재 ruff·pyright 전부 통과, 테스트 102 passed.

### 검색 혼합 스캔 + 4건 (앞부분 기록, end-to-end 1.7배)

| id | verify | 호출당 |
|---|---|---|
| `search.match.score_row` | 771/771 (기록 400+보류 100+엣지 71+파생 200) | 11.9µs → 3.5µs (3.4×) |
| `search.lang.strip_particle` | 529/529 (400+100+14+15) | 764ns → 196ns (3.9×) |
| `search.lang.get_choseong` | 744/744 (400+100+44+200) | 2.3µs → 213ns (11×) |
| `search.lang.is_hybrid_term` | 555/555 (400+100+26+29) | 416ns → 159ns (2.6×) |

- 수정 포인트: `score_row` 첫 verify에서 int `0` vs float `0.0` 불일치 → Python 숫자 타워(int 유지, float 유입 시 float) 복제로 해결. pyo3 0.30에서 `downcast`→`cast`, `PyObject`→`Py<PyAny>` 변경 반영.
- `score_row` Rust 구현은 `_nospace_lower`·`_term_matches`·초성/하이브리드/동의어(`search_synonyms` SSOT 내장) 의존을 포함한다.
- enable 4건 완료 → bench: 합성 앱 9.48s → 5.90s, **end-to-end 1.7배** (중앙값, A/A ±5.5% 대비 유의).
- report: `.fast/report.md` + `.fast/report.svg` 생성.
- 기존 테스트(활성화 상태): `test_search_hybrid_parity` 11 passed, `test_db_and_search_advanced`+`test_agent_retrieval_quality` 10 passed, `test_refactor_split_no_loss*` 14 passed.
- 추적 파일 변경: `scripts/search/match.py`, `scripts/search/lang.py` (교체용 appended block). 원복: `fast-anything disable <id>` 또는 `FAST_ANYTHING_DISABLE=1`.
- 임시 진입점 `scripts/__fast_scan_tmp.py` 삭제済み (원본 `$env:TEMP/fast_scan_workload.py` 보관, 재측정 시 복원).
