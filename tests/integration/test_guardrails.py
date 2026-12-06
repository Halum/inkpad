"""The pre-commit guard (.githooks/pre-commit), run in a throwaway git repo."""

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
HAS_GITLEAKS = shutil.which("gitleaks") is not None


def git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=False)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    git(tmp_path, "init", "-q")
    git(tmp_path, "config", "user.email", "t@example.com")
    git(tmp_path, "config", "user.name", "t")
    shutil.copytree(ROOT / ".githooks", tmp_path / ".githooks")
    git(tmp_path, "config", "core.hooksPath", ".githooks")
    return tmp_path


def commit(repo: Path, files: dict[str, bytes | str]) -> subprocess.CompletedProcess[str]:
    for name, body in files.items():
        p = repo / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(body if isinstance(body, bytes) else body.encode())
        git(repo, "add", "--", name)
    return git(repo, "commit", "-q", "-m", "x")


def guard_range(repo: Path, base: str) -> subprocess.CompletedProcess[str]:
    cmd = [".githooks/guard.sh", "range", base, "HEAD"]
    return subprocess.run(cmd, cwd=repo, capture_output=True, text=True, check=False)


def refused(r: subprocess.CompletedProcess[str], rule: str) -> bool:
    return r.returncode != 0 and rule in r.stdout + r.stderr


def test_build_folder_refused(repo: Path) -> None:
    assert refused(commit(repo, {"ios/build-device/a.txt": "x"}), "build folder")
    assert refused(commit(repo, {"app/DerivedData/b.txt": "x"}), "build folder")


@pytest.mark.parametrize("name", ["a.mobileprovision", "k.p12", "c.cer", "ios/Local.xcconfig"])
def test_secret_file_types_refused(repo: Path, name: str) -> None:
    assert refused(commit(repo, {name: "x"}), "forbidden file type")


def test_tracked_xcconfig_may_change_new_one_may_not(repo: Path) -> None:
    git(repo, "add", "-f", "--", ".githooks")
    (repo / "ios/Config").mkdir(parents=True)
    (repo / "ios/Config/Shared.xcconfig").write_text("A = 1\n")
    git(repo, "add", "--", "ios/Config/Shared.xcconfig")
    git(repo, "commit", "-q", "-m", "seed", "--no-verify")
    assert not refused(commit(repo, {"ios/Config/Shared.xcconfig": "A = 2\n"}), "forbidden")
    assert refused(commit(repo, {"ios/Config/Other.xcconfig": "B = 1\n"}), "new .xcconfig")


def test_xcconfig_example_allowed(repo: Path) -> None:
    r = commit(repo, {"ios/Local.xcconfig.example": "X = 1"})
    if HAS_GITLEAKS:
        assert r.returncode == 0, r.stderr
    else:
        assert "forbidden file type" not in r.stdout + r.stderr


def test_too_many_files_refused(repo: Path) -> None:
    files: dict[str, bytes | str] = {f"d/f{i}.txt": str(i) for i in range(201)}
    assert refused(commit(repo, files), "files in one commit")


def test_big_file_refused(repo: Path) -> None:
    assert refused(commit(repo, {"big.bin": b"a" * 1_100_000}), "over 1 MB")


def test_personal_term_refused(repo: Path) -> None:
    (repo / ".personal-terms").write_text("# comment\n\nzorbleflax\n")
    assert refused(commit(repo, {"n.txt": "hello ZorbleFlax there"}), "personal term")


def test_blank_terms_file_matches_nothing(repo: Path) -> None:
    (repo / ".personal-terms").write_text("\n\n")
    r = commit(repo, {"n.txt": "hello"})
    assert "personal term" not in r.stdout + r.stderr


@pytest.mark.skipif(not HAS_GITLEAKS, reason="gitleaks not installed")
def test_secret_refused(repo: Path) -> None:
    key = "AKIA" + "Z3MSJV4WQKXPT7LB"
    assert refused(commit(repo, {"cfg.txt": f"aws_access_key_id = {key}\n"}), "gitleaks")


@pytest.mark.skipif(not HAS_GITLEAKS, reason="gitleaks not installed")
def test_normal_commit_passes(repo: Path) -> None:
    r = commit(repo, {"README.md": "hello\n", "src/a.py": "print(1)\n"})
    assert r.returncode == 0, r.stdout + r.stderr


def test_range_mode_flags_pushed_commits(repo: Path) -> None:
    git(repo, "commit", "-q", "--allow-empty", "-m", "base", "--no-verify")
    (repo / "a.p12").write_text("x")
    git(repo, "add", "a.p12")
    git(repo, "commit", "-q", "-m", "bad", "--no-verify")
    r = guard_range(repo, "HEAD~1")
    assert r.returncode == 1
    assert "forbidden file type" in r.stderr
    ok = guard_range(repo, "HEAD")
    assert ok.returncode == 0


def test_non_ascii_build_path_refused(repo: Path) -> None:
    assert refused(commit(repo, {"ios/build-dev/\xe4.o": "x"}), "build folder")


def test_extension_case_ignored(repo: Path) -> None:
    assert refused(commit(repo, {"a.P12": "x"}), "forbidden file type")


def test_term_in_file_name_or_binary_refused(repo: Path) -> None:
    (repo / ".personal-terms").write_text("zorbleflax\n")
    assert refused(commit(repo, {"notes/zorbleflax.txt": "x"}), "personal term")
    assert refused(commit(repo, {"b.bin": b"zorbleflax\x00\x00"}), "personal term")


def test_non_ascii_term_in_file_name_refused(repo: Path) -> None:
    (repo / ".personal-terms").write_text("z\xf6rble\n", encoding="utf-8")
    assert refused(commit(repo, {"notes/z\xf6rble.txt": "x"}), "personal term")


def test_range_with_unknown_base_fails_closed(repo: Path) -> None:
    git(repo, "commit", "-q", "--allow-empty", "-m", "base", "--no-verify")
    r = guard_range(repo, "deadbeef" * 5)
    assert r.returncode == 1


def test_range_catches_file_added_by_a_merge(repo: Path) -> None:
    git(repo, "commit", "-q", "--allow-empty", "-m", "base", "--no-verify")
    git(repo, "checkout", "-q", "-b", "side")
    git(repo, "commit", "-q", "--allow-empty", "-m", "side", "--no-verify")
    git(repo, "checkout", "-q", "-")
    git(repo, "commit", "-q", "--allow-empty", "-m", "main", "--no-verify")
    git(repo, "merge", "-q", "--no-commit", "--no-ff", "side")
    (repo / "k.p12").write_text("x")
    git(repo, "add", "k.p12")
    git(repo, "commit", "-q", "-m", "evil merge", "--no-verify")
    r = guard_range(repo, "HEAD~2")
    assert r.returncode == 1
    assert "k.p12" in r.stderr


def test_no_verify_bypasses(repo: Path) -> None:
    (repo / "a.p12").write_text("x")
    git(repo, "add", "a.p12")
    assert git(repo, "commit", "-q", "--no-verify", "-m", "x").returncode == 0
