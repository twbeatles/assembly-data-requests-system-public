# fast-anything 병목 조사 및 Rust 전환 이득 분석

- 분석일: 2026-12-02
- 대상: assembly-data-requests-system (Python)
- 방법: fast-anything 스킬 절차 + CodeGraph 탐색 + 코드 본문 대조 + critic 반증 + `fast-anything scan` 2회 실측
- 상태: **전부 완료** — 11건 on + 1건 검증만. 검색·ingest·실데이터 3종 혼합 실측, bench는 혼합별 1.7배/2.2배/1.1배. 상세는 [실행 로그](./FAST_ANYTHING_RUNLOG.md)

## 1. 프로젝트 요약

- Python 프로젝트. `requirements.txt`는 `openpyxl==3.1.5`, `olefile==0.47`를 요구하고, bat 파일에서 Python 3.9+를 탐지한다. 실측 환경은 Python 3.15.2이다.
- 진입점 파이프라인은 `scripts/run_pipeline.py:60-66`의 5단계(`parse_all` → `extract_and_build_db` → `generate_excel_db` → `generate_web_dashboard` → `package_distribution`)이며, 사전 투입은 `scripts/run_pipeline.py:40-58`의 `add_documents_smart.DROP_DIRS`가 담당한다.
- 웹서버 진입점은 `scripts/web_server.py:1-9`의 Facade 설명과 `scripts/web_server.py:41-45`의 경로 상수이며, 대표 실행은 `02 bat → python scripts/web_server.py`이다.
- 파싱 진입점은 `scripts/parse_all.py:15-17`의 kordoc 병렬 파싱 플래그와 `scripts/parse_all.py:50-64`의 대상 확장자/제외 디렉토리이며, DB 구축은 `scripts/extract_and_build_db.py:38-59`의 파사드·SQLite FTS5·원자 스왑이다.
- 검색 코어는 `scripts/search_query.py:1-18`의 검색 문법·trigram 2글자 FTS 우회 설명과 `scripts/search_query.py:20-49`의 shim 재수출(`search/lang`·`match`·`parse`)이다.
- 대시보드 생성은 `scripts/generate_web_dashboard.py:1-38`의 `DashboardRenderer` 위임이다.
- 배치 9종 전수 확인 결과:
  - `00` → `python scripts/add_documents_smart.py` (DB 동기화)
  - `01` → HTML 무설치 실행
  - `02` → `python scripts/web_server.py` (RC=3 `ALREADY_RUNNING` 분기)
  - `03` → 엑셀 우선순위 탐색 후 열기
  - `04` → `python scripts/set_department.py`
  - `05` → exe/dist 또는 `scripts/launcher_gui.py`
  - `06` → `python scripts/sync_distributions.py`
  - `07` → `python scripts/migrate_existing_install.py`
  - `08` → `python tools/sync_to_public.py --test --commit`
- 대표 워크로드는 `00` 일괄 파이프라인(kordoc 파싱 → DB/엑셀/HTML), 서버 검색(2글자 FTS 우회·행 단위 파이썬 필터), 엑셀 양방향 동기이다.

## 2. CodeGraph 활용 결과

- `.codegraph/` 인덱스 정상 확인: `248 files / 5140 nodes / 13174 edges / SQLite 17.62MB`.
- 사용한 탐색:
  - `codegraph explore "핵심 모듈과 핫패스: 파이프라인, 검색, 웹서버 진입점"` — 82 symbols 반환, JS 측 symbols(`15_ux.js` 등)가 상위에 섞여 Python 핫패스는 직접 파일 열람으로 보완함.
  - `codegraph explore "parsing validation transform heavy computation"` → `parse_query(scripts/search/parse.py:46, 17 callers)` 지목.
  - `codegraph explore "date parsing string normalization ledger dates ids"` → `LedgerParser`, `parse_date`, `normalize_ledger_date`/`coerce_ledger_date` 지목.
  - `codegraph explore "search query parse hash sha256 aggregation"` → `parse_query` 17 callers, `sha256(file_hash_cache)` 지목.
- 본문 대조로 확인한 호출 관계:
  - `scripts/extractors/ledger/load.py:136-194` — 시트×행 이중 루프에서 행당 `normalize_ledger_date` 3회 + `mask_pii` 3회.
  - `scripts/services/ledger/service.py:595-676` — 검색마다 `parse_query` + `build_fts_match`, `722-735` — 행 루프에서 `row_matches` + `score_row`.
  - `scripts/search/match.py:17-179` — `_nospace_lower` 정규식/행, `get_choseong` 글자 루프, hybrid `lru_cache`.
  - `scripts/search/lang.py:110-213` — `_clean_term`/`strip_particle`/`normalize_date`.
  - `scripts/extractors/text_extractor.py:72-116` — `mask_pii`/`parse_date`.

## 3. fast-anything 적용성

본 세션에서 직접 실측한 값이다:

- CLI: `fast-anything v1.5.0` 가용.
- `fast-anything doctor` 결과: `ready to scan` + `ready to port`, `cargo 1.100.1`, `Python 3.15.2`, `node v26.14.0`, `pwsh 5.1` 충족. Java 21은 22+ 미달이나 본 프로젝트와 무관하다.
- `fast-anything languages` 결과: Python 3.10+ 지원, 본 프로젝트는 지원 대상. 설치 표기는 4/12이다.
- MCP `fast_scan`/`fast_port`/`fast_verify` 등은 스킬 문서상 개념이며, 본 세션 도구 목록에는 없어 CLI 기준으로 판단했다.
- 절차는 `record → port → verify → enable`, `2% 룰`(2% 미만 스킵), 순수성 `✗` 조건(I/O·랜덤·전역·진입 스크립트)을 따른다.
- 민감데이터 주의: `port`는 실측 호출 최대 500건과 실 인자/반환값을 `TASK.md`에 저장한다. 작성자·연락처·개인정보 포함 승인본·부서 답변·대장 데이터가 기록될 수 있어 합성·정제 워크로드로만 기록해야 한다.

### scan 계획(승인 후 실행)

1. `fast-anything scan --explain` — 드라이런으로 프로파일 대상·언어 확인을 먼저 권장.
2. `fast-anything scan -- python scripts/datareq_cli.py search 딥페이크 --limit 10 --json` — 대표 검색 워크로드 측정. 단, `datareq_cli.py`의 `--limit`/`--json` 플래그 실존은 미열람이라 실행 전 확인 필요.
3. 서버형 측정 시 `fast-anything scan --duration 20 -- python scripts/web_server.py` — 종료하지 않는 서버용.
4. 테스트 스위트(`pytest`)는 대표 워크로드가 아니므로 제외한다.
5. 2% 이상인 것만 `port`하고, `verify`/`bench` 후 `enable`한다.

## 4. 전환 이득 분석(보수적 최종안)

critic 반증을 반영한 결과이다. 초안의 과대평가를 아래와 같이 정정한다.

### A. 검색 행 평가 — 조건부 최우선

- 위치: `scripts/search/match.py:17-179`의 `_nospace_lower`·`_term_matches`/`row_matches` + `scripts/search/lang.py:110-213`의 `_clean_term`/`strip_particle`/`get_choseong`, 호출 `scripts/services/ledger/service.py:595-676`, `722-735`.
- 정정 사항:
  - `score_row`는 body를 제외한 short-field만 배점한다(`service.py:719-720`, `727-735`). 본문 수만자 스캔 주장은 `row_matches`/`_term_matches`에만 해당한다.
  - 현행 최적화가 이미 있다: LIKE prefilter CTE `MATERIALIZED(692-708)` + `jamo_only` 단축(`677-689`), `cho_fields` 단축(`fts_spec.py:31-35`), hybrid `lru_cache(147-148)`는 질의 반복에만 유효하고 행 텍스트에는 무효하다.
- 결론: 폴백 검색 + 긴 본문에서만 이득이 있다. LIKE 프리필터가 대부분 걸러내는 경우 이득은 작다.
- 리스크: 동의어·초성·Jamo 동등성.
- 검증: recorded-input golden + 변환 전후 diff, LIKE 프리필터 on/off 비교.

### B. 대장 날짜 정규화 — 차순위, 재현성 주의 (리팩터로 해소済み)

- 위치: `scripts/extractors/ledger/dates.py`의 `normalize`/`coerce_ledger_date`, 호출 `load.py:192-194` 행당 3회.
- 정정 사항:
  - ISO fast-path로 정규행은 후단 정규식 4~6회를 실행하지 않는다. 최악 경로를 평균으로 보면 안 된다.
  - `datetime.date.today()` 의존 때문에 연도 경계에서 재현성이 깨진다 → `ref_year` 주입 리팩터로 해소 (본문 달력 접근 제거, 호출자가 연 1회 계산 전달).
- 결론: 대량 대장 임포트에서만 2% 가능성이 있다 → ingest 혼합 실측 68.2%·23.3%로 확정, port 완료(7.4절).
- 리스크: 정규식 의미 동등성 (날짜 경계는 `ref_year` 고정으로 해소, 테스트도 고정값).
- 검증: recorded-input golden 800/800씩 통과, 윤년·연말 경계 케이스 포함.

### C. PII 마스킹 — 차순위, 잔여분만

- 위치: `scripts/extractors/text_extractor.py:30-80`의 `clean_for_excel` + `_PHONE`/`_RRN`/`_EMAIL` 정규식, `72-80`의 `mask_pii`.
- 호출 분산: `extract_and_build_db.py:247` 문서당 1회 + `load.py:220`, `222`, `228` 행당 3회 + `service.py:1181-1190`/`1388` 쓰기 경로. 지배 경로 미특정 상태라 서열 선언은 정성이다.
- 정정 사항: `0.91→0.05초(text_extractor.py:47-49)`는 적용済 최적화 결과라 잔여 이득이 아니다. 전수 스캔 잔여 비용만 대상이다.
- 결론: 대량 행 처리에서만 2% 가능성이 있고, 단가가 낮다 → ingest 혼합 실측 19.8%로 확정, port 완료(1.2배).
- 리스크: 전화·RRN·이메일 패턴 동등성 (`\d` ASCII 한정 — Python은 유니코드 숫자도 매칭, 엣지 케이스 주의).
- 검증: PII 합성셋 golden 744/744 통과.

### D. QA 분할·서식 복원 — 낮음

- 위치: `scripts/extractors/qa_splitter.py:20-198`의 `split_into_qa_items`(호출 `extract_and_build_db.py:46`/`315`, 비중 미계측) + `scripts/pipeline/parse/layout.py:63-91`의 `unsplit_bold_words`.
- 정정 사항: `unsplit_bold_words`는 `**` 미포함 시 조기 반환(`81-82`)이라 대다수 문서는 상수 반환이다. 전량 정규식 스캔 주장은 불가하다.

### 제외(확정)

- `neutralize_excel_value(workbook.py:130-138)` — 상수 연산이라 2% 불가.
- `parse_query` — 17 callers이나 질의당 1회라 비중 낮음.
- `compute_sha256`/`file_sha256(file_hash_cache.py:31-36`, `ingest/files.py:75-81)` — 파일 I/O(`✗`) + 캐시로 완화됨. Rust `sha2` 이득 주장은 무계측 단정이므로 제외 근거는 I/O-bound와 캐시에 둔다.
- `deneutralize_excel_value` — 빈 셀 skip(`gv() 151-162`) 후 비어 있지 않은 셀만 복원이라 전셀 정규식 아님.
- `build_header_map`/`cell_text` — 워크북 객체 I/O 상태 의존이라 `✗`.
- `parse_all` 오케스트레이션, `openpyxl` 전체 읽기/쓰기, SQLite WAL/원자 스왑, kordoc 외부 프로세스 — 모두 port 불가.

## 5. 실행 명령 (실행済み — 기록용)

```powershell
fast-anything scan --explain
fast-anything scan -- python scripts/datareq_cli.py search "딥페이크" --category qa --limit 10 --json
fast-anything port <id> → fast-anything verify <id> → fast-anything enable <id>
fast-anything bench [--runs 15]
fast-anything report
```

2% 초과분만 port → verify → enable, 마지막에 bench → report 순서로 진행했다 (`datareq_cli.py` 플래그·`search_synonyms.py:11` 구조 직접 확인済み).

## 6. 남은 미확정 항목

- ~~`fast-anything scan` 미실행~~ → 7절 실측으로 해소 (검색 혼합 기준).
- ~~`datareq_cli.py search --limit/--json` 플래그 실존 미검증~~ → 해소. 실제 사용법은 `python scripts/datareq_cli.py search "딥페이크" --category qa --limit 10 --json`이다 (`scripts/datareq_cli.py:5-7`).
- 실제 대표 워크로드(`datareq_cli search`)는 초기 `data_requests.db` 부재로 `dataset_unavailable` 실패했다. `AgentFacade`는 없는 DB를 만들지 않고 실패하도록 설계되어 있다 (`scripts/agent_bridge/facade.py:71-75`). 이후 스키마 v4 실DB(합성 400행)를 구축해 end-to-end 실측済み.
- ~~ingest 혼합 기준 미계측~~ → 해소. ingest 혼합 스캔 결과: `normalize_ledger_date` 68.2%·`coerce` 23.3% → 리팩터 후 port 완료(4.0배·3.0배), `mask_pii` 19.8%·`_valid_date` 3.2%·`clean_for_excel` 2.9% port 완료. 상세는 [실행 로그](./FAST_ANYTHING_RUNLOG.md), 타 PC 배포는 [배포 가이드](./FAST_ANYTHING_DEPLOYMENT.md).
- ~~`search_synonyms.expand` I/O 특성 미확인~~ → 해소. 모듈 상수(`SYNONYMS` dict)라 파일 I/O 없음. `expand` 자체는 port·verify 통과(546/546)했으나 호출당 FFI 비용으로 활성화 거부, 호출자(`_expand_terms`) 가속으로 커버.

## 7. `fast-anything scan` 실측 결과 (2026-12-02)

### 7.1 실행 조건

- 1차: `fast-anything scan -- python scripts/datareq_cli.py search "딥페이크" --category qa --limit 10 --json` → `dataset_unavailable` (SQLite DB 파일 없음, exit 3). 실데이터 end-to-end 측정은 DB 구축 후 가능하다.
- 2차(합성): 1500행 × 6쿼리 × 60반복 드라이버. 내용은 4절 A/B/C 경로와 동일한 호출 형태이며 민감정보는 없다(합성 전화·이메일·날짜). 단, 검색 연산 비중이 ingest 연산보다 크게 잡힌 혼합이므로 아래 수치는 검색 혼합 기준이다.
- 1차 합성 스캔은 진입 스크립트가 프로젝트 밖(`$env:TEMP`)에 있어 전원 `✗ can't be imported from the app's folder`가 떴다. 스킬 규칙대로 진입점을 프로젝트 안(`scripts/__fast_scan_tmp.py`, 측정 후 삭제)으로 옮겨 재측정했고, 이 파일은 삭제済み·원본은 `$env:TEMP/fast_scan_workload.py`에 보관되어 재실행 가능하다.

### 7.2 최종 스캔표 (프로파일러 하 36.38초)

| 순위 | 함수 | 전체 비중 | 자체 비중 | 호출 수 | 판정 |
|---|---|---|---|---|---|
| 1 | `search.match.score_row` | 63.4% | 4.9% | 540,000 | port it (`_nospace_lower`·`_term_matches` 동반) |
| 2 | `search.lang.strip_particle` | 22.8% | 12.9% | 774,000 | port it |
| 3 | `search.lang.get_choseong` | 13.9% | 8.2% | 300,000 | port it |
| 4 | `search.lang.is_hybrid_term` | 7.1% | 3.2% | 1,494,000 | port it |
| 5 | `text_extractor.mask_pii` | 1.6% | 0.1% | 90,000 | too small (2% 룰 스킵) |
| 6 | `search.lang.hybrid_match` | 1.3% | 0.8% | 684,000 | too small |
| 7 | `text_extractor.clean_for_excel` | 0.3% | 0.0% | 18,000 | too small |
| 8 | `text_extractor._mask_email` | 0.3% | 0.2% | 112,500 | too small |
| 9 | `ledger.dates._valid_date` | 0.2% | 0.2% | 245,520 | too small |
| 10 | `search.parse.parse_query` | 0.0% | 0.0% | 6 | too small |

스캐너 제안: `fast-anything port search.match.score_row`.

### 7.3 판정 변경점 (4절 대비)

- A(검색 행 평가): 실측 확정. `score_row`가 전체의 약 2/3를 차지하고, `strip_particle`·`get_choseong`·`is_hybrid_term`도 2%를 넘겨 4개 모두 port 대상이다. critic이 지적한 현행 최적화(LIKE 프리필터 등)에도 불구하고 합성 혼합에서는 폴백 평가가 지배적이다.
- B(대장 날짜): 검색 혼합에서는 `normalize_ledger_date` 본체가 10위권 밖, `_valid_date`만 0.2%라 2% 룰 스킵이다. ingest 혼합(행당 3회 × 전량 임포트)에서는 비중이 달라질 수 있어 B의 최종 판정은 ingest 혼합 스캔 후 확정한다.
- C(마스킹): 검색 혼합에서는 1.6%로 2% 룰 스킵이다. 단가 자체가 낮아 ingest 혼합에서도 단독 2%는 어려울 가능성이 크다.
- `parse_query` 질의당 1회·0.0%: 비후보 확정(정적 판단과 일치).
- `compute_sha256` 계열: 스캔 10위권 밖. I/O-bound + 캐시 완화라는 제외 근거 유지.

### 7.4 실행 완료 (2026-12-02)

- 검색 혼합 4건 verify 통과 후 enable, bench **1.7배**(9.48s → 5.90s).
- ingest 혼합 3건 추가 후 bench **1.1배**(날짜 경로 Python 잔류).
- 기준일 주입 리팩터 후 날짜 2건 추가: `normalize` 800/800(4.0배), `coerce` 800/800(3.0배). ingest bench **2.2배**(4.17s → 1.95s).
- 실데이터 end-to-end(DB 400행): `_expand_terms` 546/546(1.4배), `_nospace_lower` 762/762(3.1배) 추가. `expand`는 정확하나 FFI 비용으로 활성화 거부(검증만). bench **1.1배**(15라운드, 1.64s → 1.47s).
- 상세는 [실행 로그](./FAST_ANYTHING_RUNLOG.md), 재개 절차는 [인수인계서](./FAST_ANYTHING_HANDOVER.md), 배포는 [배포 가이드](./FAST_ANYTHING_DEPLOYMENT.md)를 본다.

되돌리기: `fast-anything disable <id>` 또는 1회성 `FAST_ANYTHING_DISABLE=1`.
