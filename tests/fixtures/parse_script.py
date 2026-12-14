"""Run the PDF-to-Markdown shell script against a private home and an offline parse CLI."""

import shutil
from pathlib import Path


def setup_parse_script_env(
    tmp_path: Path, fake_parse_body: str | None = None
) -> tuple[Path, Path, Path, dict[str, str]]:
    script = tmp_path / "repo" / "scripts" / "parse_pdfs_to_md.sh"
    script.parent.mkdir(parents=True)
    shutil.copyfile(Path(__file__).resolve().parents[2] / "scripts" / script.name, script)
    samples = script.parents[1] / "sample_deeds"
    samples.mkdir()
    home, bin_dir = tmp_path / "home", tmp_path / "bin"
    home.mkdir()
    bin_dir.mkdir()
    for tool in (
        "bash",
        "dirname",
        "basename",
        "mktemp",
        "rm",
        "cat",
        "find",
        "sort",
        "cp",
        "tr",
        "python3",
    ):
        resolved = shutil.which(tool)
        assert resolved is not None, f"Missing shell test dependency: {tool}"
        (bin_dir / tool).symlink_to(resolved)

    env = {"PATH": str(bin_dir), "HOME": str(home), "LLAMA_CLOUD_API_KEY": "test-key"}
    cache = home / ".parse"
    if fake_parse_body is not None:
        cache.mkdir()
        # Give the stub its own process and exit code without executing a file from tmp.
        startup = home / "bash_env"
        startup.write_text(
            'unset BASH_ENV\nparse() { bash "$HOME/fake-parse" "$@"; }\n', encoding="utf-8"
        )
        (home / "fake-parse").write_text(
            'printf "%s\\n" "$@" >> "$HOME/parse-args"\n' + fake_parse_body, encoding="utf-8"
        )
        env["BASH_ENV"] = str(startup)
    return script, samples, cache, env


def assert_parse_invocation(env: dict[str, str], *pdfs: Path) -> None:
    """Expect a single invocation for exactly these PDFs and a cleaned-up config."""
    log = Path(env["HOME"]) / "parse-args"
    args = log.read_text(encoding="utf-8").splitlines()
    assert args[:2] == ["-v", "-c"]
    assert args[3:] == [str(pdf) for pdf in pdfs]
    config = Path(args[2])
    assert config.is_absolute()
    assert not config.exists(), "Temporary parse config survived script exit"
