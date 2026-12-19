import os
import subprocess
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).parent.parent


def write_executable(path: Path, content: str) -> None:
    path.write_text(content, encoding="utf-8")
    path.chmod(0o755)


def run_update_script(
    tmp_path: Path,
    *,
    fail_update: bool = False,
    changed_file: str | None = None,
) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    call_log = tmp_path / "calls.log"

    write_executable(
        bin_dir / "python",
        """#!/usr/bin/env bash
printf 'python %s\n' "$*" >> "$CALL_LOG"
if [[ "${FAIL_UPDATE:-0}" == "1" && "$1" == "update.py" ]]; then
    exit 1
fi
""",
    )
    write_executable(
        bin_dir / "git",
        """#!/usr/bin/env bash
printf 'git %s\n' "$*" >> "$CALL_LOG"
if [[ "$1" == "diff" && -n "${CHANGED_FILE:-}" && "$*" == *"$CHANGED_FILE"* ]]; then
    exit 1
fi
""",
    )

    env = os.environ.copy()
    env.update(
        {
            "PATH": f"{bin_dir}{os.pathsep}{env['PATH']}",
            "CALL_LOG": str(call_log),
            "FAIL_UPDATE": "1" if fail_update else "0",
            "CHANGED_FILE": changed_file or "",
        },
    )
    result = subprocess.run(
        ["/bin/bash", str(REPOSITORY_ROOT / "update.sh")],
        cwd=REPOSITORY_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    calls = call_log.read_text(encoding="utf-8").splitlines()
    return result, calls


def test_update_script_stops_before_git_when_update_fails(tmp_path: Path) -> None:
    result, calls = run_update_script(tmp_path, fail_update=True)

    assert result.returncode == 1
    assert calls == ["python prepare_webhooks.py", "python update.py"]


def test_update_script_commits_only_changed_files(tmp_path: Path) -> None:
    result, calls = run_update_script(tmp_path, changed_file="data/android.json")

    assert result.returncode == 0, result.stderr
    commits = [call for call in calls if call.startswith("git commit")]
    assert len(commits) == 1
    assert "data/android.json" in commits[0]
    assert calls[-1] == "git push"
