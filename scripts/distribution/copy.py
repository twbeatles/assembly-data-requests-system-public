# -*- coding: utf-8 -*-
"""배포 파일 복사 헬퍼(SRP: 재시도 복사)."""

import hashlib
import re
import shutil
import time
from datetime import datetime
from pathlib import Path
from typing import Any

_FAST_LOADER_IMPORT = re.compile(r"^\s*from (fa_\w+) import ", re.MULTILINE)

# abi3-py310 휠 태그: Python 3.10+에서만 import되고 3.9 이하는 ImportError로
# 기존 Python 폴백 경로를 탄다. 태그를 바꾸지 않으므로 폴백 동작이 유지된다.
FAST_ABI_TAG = "abi3-py310"


def fast_binary_modules(scripts_dir: Path) -> "set[str]":
    """교체 블록이 참조하는 Rust 모듈명(`fa_*`) 집합을 scripts에서 수집한다.

    번들 대상을 하드코딩하지 않으므로, 나중에 포트를 추가·제거해도
    패키징이 자동으로 따라간다 (`disable`로 블록이 지워지면 제외됨).
    """
    modules: set[str] = set()
    for path in Path(scripts_dir).rglob("*.py"):
        if "__pycache__" in path.parts:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except Exception:
            continue
        modules.update(_FAST_LOADER_IMPORT.findall(text))
    return modules


def copy_fast_binaries(
    dist_root: Path, scripts_dir: Path | None = None
) -> "dict[str, object]":
    """`.fast/lib/*.pyd`를 배포본(`<dist>/.fast/lib/`)에 복사하고 매니페스트를 쓴다.

    원본과 배포본의 상대 경로(`scripts/../../.fast/lib`)가 같아
    교체 블록 로더를 고치지 않아도 배포본에서 Rust가 바로 동작한다.
    `.fast/`가 없거나 참조 모듈의 바이너리가 없어도 예외를 내지 않고
    건너뛴다 — 배포 패키징이 깨지면 안 되며, 그 경우 Python 폴백으로 동작한다.
    """
    dist_root = Path(dist_root)
    repo_root = Path(scripts_dir).parent if scripts_dir else None
    if repo_root is None:
        # dist_root/.fast 대신 원본 저장소의 .fast를 찾는다.
        # (배포본에는 scripts/가 dist_root/scripts에 들어간다)
        candidate = dist_root.parent
        repo_root = candidate
    src_scripts = Path(repo_root) / "scripts"
    src_lib = Path(repo_root) / ".fast" / "lib"
    wanted = fast_binary_modules(src_scripts)
    dst_lib = dist_root / ".fast" / "lib"

    copied: list[dict[str, Any]] = []
    missing: list[str] = []
    if wanted and src_lib.is_dir():
        dst_lib.mkdir(parents=True, exist_ok=True)
        for module in sorted(wanted):
            src = src_lib / f"{module}.pyd"
            if not src.exists():
                missing.append(module)
                continue
            dst = dst_lib / src.name
            if not safe_copy_file(src, dst):
                missing.append(module)
                continue
            digest = hashlib.sha256()
            with open(dst, "rb") as f:
                while chunk := f.read(65536):
                    digest.update(chunk)
            copied.append(
                {
                    "module": module,
                    "file": src.name,
                    "sha256": digest.hexdigest(),
                    "size": dst.stat().st_size,
                }
            )

    present = {p.stem for p in src_lib.glob("*.pyd")} if src_lib.is_dir() else set()
    manifest = {
        "generator": "copy_fast_binaries (scripts/distribution/copy.py)",
        "built_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "abi": FAST_ABI_TAG,
        "python_requires": ">=3.10 (3.9 이하는 폴백)",
        "cpu": "portable baseline (-C target-cpu=native 제거)",
        "binaries": copied,
        "missing": sorted(missing),
        "unreferenced": sorted(present - wanted),
    }
    manifest_path = dist_root / ".fast" / "BUILD_MANIFEST.json"
    try:
        manifest_path.parent.mkdir(parents=True, exist_ok=True)
        import json

        manifest_path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except Exception as e:
        print(f"경고: Rust 매니페스트 작성 실패 ({manifest_path}): {e}")

    if copied:
        total = sum(int(c["size"]) for c in copied)
        print(f"✓ Rust 가속 바이너리 번들: {len(copied)}종 ({total:,} B) -> {dst_lib}")
    else:
        print("✓ Rust 바이너리 없음: Python 폴백으로 배포 (기능 동일)")
    for module in missing:
        print(f"  - 번들 건너뜀 (바이너리 없음, 폴백): {module}")
    return {"copied": copied, "missing": missing, "manifest": str(manifest_path)}


def safe_copy_file(src: Path, dst: Path, max_retries=5, delay=0.3):
    for _i in range(max_retries):
        try:
            shutil.copy2(src, dst)
            return True
        except (PermissionError, OSError):
            time.sleep(delay)
    try:
        shutil.copy2(src, dst)
        return True
    except Exception as e:
        print(f"경고: 파일 복사 실패 ({src.name} -> {dst.name}): {e}")
        return False


# 변환 중단 복구용 전이 파일. 배포본에 옮기면 다음 파싱이 옛 본문으로 "복구"한다.
TRANSIENT_SUFFIXES = (".previous", ".tmp")


def mirror_markdown_tree(src: Path, dst: Path) -> int:
    """`src`를 `dst`에 미러링한다. 원본에 없는 파일은 지운다. 지운 파일 수를 돌려준다.

    데이터 배포본은 원문이 없어 파서가 원문 없는 마크다운을 보존한다. 덮어쓰기 복사만 하면
    원본에서 지우거나 이름을 바꾼 문서의 마크다운이 배포본에 영구히 남아, 배포본에서 00번을
    실행할 때 문서가 되살아나거나 두 건이 된다. (2026-10-21 감사 ISSUE-004)
    """
    src, dst = Path(src), Path(dst)
    wanted = set()
    for path in src.rglob("*"):
        if not path.is_file() or path.name.endswith(TRANSIENT_SUFFIXES):
            continue
        rel = path.relative_to(src)
        wanted.add(rel)
        target = dst / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        safe_copy_file(path, target)
    removed = 0
    if dst.exists():
        for path in sorted(dst.rglob("*"), key=lambda p: len(p.parts), reverse=True):
            if path.is_file() and path.relative_to(dst) not in wanted:
                path.unlink()
                removed += 1
            elif path.is_dir() and not any(path.iterdir()):
                path.rmdir()
    return removed
