# fast-anything 타 PC 배포 가이드

- 작성일: 2026-12-02, 개정 2026-12-02 (전부 실측 기반, 추측 없음)
- 전제: 11개 포트 enabled + 1개 검증만, 교체 블록 5개 파일에 추가됨
  (`scripts/search/match.py`, `scripts/search/lang.py`, `scripts/search/parse.py`,
  `scripts/extractors/text_extractor.py`, `scripts/extractors/ledger/dates.py`;
  `search_synonyms.py`는 검증만이라 교체 블록 없음)
- `normalize/coerce_ledger_date` 시그니처 변경됨 (`ref_year` 필수). 저장소 내 호출부·테스트 전부 업데이트済み. 외부 호출자는 없음(전수 grep 확인: scripts·tests·tools).
- 2026-12-02 변경: 배포 패키지에 **호환 Rust 바이너리 번들** 포함.
  `sync_distributions.py` 전체 동기화가 부서/범용 두 패키지에
  `.fast/lib/*.pyd` 11종 + `.fast/BUILD_MANIFEST.json`을 복사하고
  SHA256으로 대조한다. 타 PC는 Rust toolchain 없이 가속 동작한다.

## 1. 기본 배포: 번들된 Rust가 그대로 동작 (없으면 폴백)

- 배포물(`build_universal_package.py` → 범용, `package_distribution.py` → 부서)은
  `scripts/`와 함께 `.fast/lib/*.pyd` + `.fast/BUILD_MANIFEST.json`을 복사한다.
  복사 대상은 교체 블록(`from fa_* import`)이 실제로 참조하는 11종으로 자동 수집된다
  (`scripts/distribution/copy.py: copy_fast_binaries`, `disable`로 블록이 지워지면 제외됨).
- 원본과 배포본의 상대 경로(`scripts/../../.fast/lib`)가 같아 로더를 고치지 않았다.
- 번들이 없거나 깨졌거나 Python 3.9 환경이면 교체 블록의 `try: from ... import`가
  `ImportError`가 되어 **자동으로 기존 Python 함수로 동작**한다. 기능·결과 동일, 속도만 원상복귀.
- 실측: `.fast/lib` 통째 제거 후 `score_row(...)` 호출 → `5.0` 정상 반환.
- 강제 폴백도 가능: `FAST_ANYTHING_DISABLE=1`
  (실측: `tests/test_fast_anything_deploy.py` 포함 폴백 모드 24 passed, 1 skipped).
- 회귀 테스트: `tests/test_fast_anything_deploy.py`
  (Rust 로드 11종 단언 + 폴백 동등성 + 번들 배치/매니페스트 + 바이너리 없어도 패키징 통과).

## 2. 이식성 빌드: target-cpu=native 제거 (2026-12-02 적용됨)

- 12개 포트 .cargo/config.toml에서 -C target-cpu=native를 제거했다
  (macOS link-arg=-undefined/dynamic_lookup은 유지).
  이 파일들은 untracked(도구 생성)라서 git push 범위에 안 들어가며,
  **다음 커밋에 포함해야 타 PC 재빌드도 호환 바이너리가 된다.**
- 적용 후 fast-anything build로 12종 재빌드, verify --all로 전수 재증명함
  (예: is_hybrid_term 555/555, score_row 771/771 — 결과와 배율 모두 유지).
- verify가 config를 덮어쓰지 않음을 실측 확인했다. 그래도 타 PC 재빌드 전에는
  config에 target-cpu=native가 없는지 한 번 확인한다.

## 3. 타 PC에서 직접 재빌드해야 할 때 (예외 절차 — 보통은 불필요)

배포본에 번들이 들어있으므로 재빌드는 예외 상황(새 포트 추가·toolchain 교체)용이다.
전제조건(타 PC): Python 3.10+, Rust toolchain(cargo), fast-anything CLI.

```powershell
# 1) 포트 소스 복사 (git push 범위가 이것이다. lib/, target/, recordings, state.json은 제외)
#    필요: .fast/ports/*/src + Cargo.toml
#    기록(recordings.jsonl)은 .fast/.gitignore에서 제외된다(실호출 포함 가능).
#    타 PC에서는 (a) 기록을 별도 안전 경로로 전달하거나 (b) port부터 재실행해 재기록한다.
#    (b)의 경우 합성 워크로드 드라이버($env:TEMP/*_workload.py)와 실DB 구축 스크립트가 필요하다.
#    enable 상태(state.json)도 git에 없으므로 타 PC에서는 verify 후 enable을 직접 실행한다
# 2) id별 재빌드+검증 (lib에 .pyd 재생성됨 — 실측 확인)
fast-anything verify search.match.score_row
fast-anything verify search.lang.strip_particle
fast-anything verify search.lang.get_choseong
fast-anything verify search.lang.is_hybrid_term
fast-anything verify search.match._nospace_lower
fast-anything verify search.parse._expand_terms
fast-anything verify extractors.text_extractor.mask_pii
fast-anything verify extractors.text_extractor.clean_for_excel
fast-anything verify extractors.ledger.dates._valid_date
fast-anything verify extractors.ledger.dates.normalize_ledger_date
fast-anything verify extractors.ledger.dates.coerce_ledger_date
# 3) 활성화 상태 확인 (state.json 유지됨) 및 체감 확인
fast-anything status
fast-anything bench
```

- `enable`/`disable` 재생성 후에는 `$env:TEMP/apply_noqa.py` + `$env:TEMP/apply_pyright_ignores.py`를 재실행한다.
  생성 블록의 `import os, sys`가 ruff(E401·I001)에, 중복 `_fast_anything_load` 정의와 `fa_*` import가 pyright에 걸리기 때문이다. 둘 다 라인 한정 억제라서 실제 코드 검사는 유지된다.

실측: `lib` 제거 상태에서 `verify` → 통과(533/533) 후 `.fast/lib`에 `.pyd` 재생성됨.

## 4. 버전·환경 매트릭스

| 타 PC 조건 | 동작 | 비고 |
|---|---|---|
| Python 3.10+ + 배포본 그대로 | Rust 가속 | 번들 11종 + 매니페스트, toolchain 불필요 |
| Python 3.10+ + 번들 삭제/손상 | Python 폴백 | 기능 동일, `verify`로 재생성 가능 |
| Python 3.9 | Python 폴백 | abi3-py310 import 불가 → 폴백 (안전, 실측 24 passed) |
| CPU가 다른 PC | Rust 가속 | portable baseline 빌드라 불법 명령어 없음 |
| frozen `.exe` | Rust 가속 또는 폴백 | `.spec`이 `.fast/lib/*.pyd` 수집, 실패 시 폴백 |

## 5. 남은 후속

- ~~`normalize_ledger_date` 68% 이식 불가~~ → 해소. `ref_year` 주입 리팩터로 결정성 확보 후 port 완료(4.0배). 호출부는 1회 계산 전달, 테스트는 고정값으로 시간 독립화.
- `_mask_email`은 인자가 `re.Match` 객체라 도구에서 이식 불가 판정. `mask_pii` Rust 구현이 내부 로직을 포함하므로 단독 포트는 불필요하다.
- ~~실데이터 end-to-end~~ → 400행 실DB로 측정済み (1.1배, FTS 주도). 전체 규모(754건·수천만 자) 재측정은 `00` 파이프라인 가동 후 가능하다 (kordoc·원문 필요).
- 2026-12-02 portable 재빌드 후 실DB A/B: 8종 질의 × 7반복 in-process 측정에서
  Rust/폴백 결과 100% 동일, 중앙값 합계 844ms vs 950ms (1.13배).
  FTS 주도 소규모 DB라 폴백 경로 비중이 작고, 이득은 기존 native 빌드 측정(1.1배)과 동급이다.
