#!/usr/bin/env python3
"""Последовательный запуск всех регрессионных сценариев в изолированных каталогах."""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
for import_root in (ROOT, ROOT / "agent"):
    if str(import_root) not in sys.path:
        sys.path.insert(0, str(import_root))
LEGACY_ROOT = "/mnt/agents/.tmp/bot_mail_pack11"
LEGACY_TMP = "/mnt/agents/.tmp"


def run_one(script: Path) -> None:
    with tempfile.TemporaryDirectory(prefix=f"bot-test-{script.stem}-") as tmp:
        runtime = Path(tmp)
        os.environ["BOT_TEST_DATA_DIR"] = str(runtime / "shared-data")
        source = script.read_text(encoding="utf-8")
        # Старые сценарии сохранены без изменения логики, но их пути переносимы в CI.
        source = source.replace(LEGACY_ROOT, "__CANONICAL_BOT_ROOT__")
        source = source.replace(LEGACY_TMP + "/testdata", str(runtime / "shared-data"))
        source = source.replace(LEGACY_TMP, str(runtime))
        source = source.replace("__CANONICAL_BOT_ROOT__", str(ROOT))
        code = compile(source, str(script), "exec")
        namespace = {"__name__": "__main__", "__file__": str(script), "__package__": None}
        exec(code, namespace)


def worker(script_name: str) -> int:
    run_one(ROOT / script_name)
    return 0


def main() -> int:
    if len(sys.argv) == 3 and sys.argv[1] == "--worker":
        return worker(sys.argv[2])
    scripts = [ROOT / "run_tests.py"] + sorted(ROOT.glob("test_*.py"))
    if len(scripts) < 2:
        raise RuntimeError("Тестовые сценарии не найдены")
    env = os.environ.copy()
    python_paths = [str(ROOT), str(ROOT / "agent")]
    if env.get("PYTHONPATH"):
        python_paths.append(env["PYTHONPATH"])
    env["PYTHONPATH"] = os.pathsep.join(python_paths)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    print(f"Запущено сценариев: {len(scripts)}", flush=True)
    for index, script in enumerate(scripts, 1):
        print(f"[{index}/{len(scripts)}] {script.name}", flush=True)
        result = subprocess.run(
            [sys.executable, str(Path(__file__).resolve()), "--worker", script.name],
            cwd=ROOT,
            env=env,
            timeout=180,
        )
        if result.returncode:
            print(f"FAILED: {script.name}", file=sys.stderr, flush=True)
            return result.returncode
    print(f"ALL {len(scripts)} TEST SUITES PASSED", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
