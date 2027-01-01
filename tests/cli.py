#!/usr/bin/env python3
"""Black-box contract tests for the zig-audit executable."""

from __future__ import annotations

if not __debug__:
    raise SystemExit("This test requires Python assertions; disable optimization")

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


REPO = Path(__file__).resolve().parents[1]


def run(executable: Path, args: list[str], *, cwd: Path, expected: int) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        [str(executable), *args],
        cwd=cwd,
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == expected, (
        args,
        result.returncode,
        result.stdout,
        result.stderr,
    )
    return result


def records(text: str) -> list[dict]:
    return [json.loads(line) for line in text.splitlines() if line]


def one_error(result: subprocess.CompletedProcess[str], code: str) -> dict:
    assert result.stdout == ""
    docs = records(result.stderr)
    assert len(docs) == 1, docs
    assert docs[0]["schema"] == "zig-audit.error/v1"
    assert docs[0]["ok"] is False
    assert docs[0]["error"]["code"] == code
    return docs[0]["error"]


def project(root: Path, source: str, *, schema: int = 2, baseline: str | None = None) -> Path:
    root.mkdir(parents=True)
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    (root / "src").mkdir()
    (root / "src/main.zig").write_text(source)
    config: dict[str, object] = {
        "schema": schema,
        "source": "git",
        "minimum_ruleset": 3,
        "include": ["src"],
    }
    if baseline is not None:
        config["baseline"] = baseline
    path = root / ".zig-audit.json"
    path.write_text(json.dumps(config) + "\n")
    return path


def main() -> None:
    assert len(sys.argv) == 2, "usage: cli.py /path/to/zig-audit"
    executable = Path(sys.argv[1]).resolve()
    assert executable.is_file()

    cache = REPO / ".zig-cache"
    cache.mkdir(exist_ok=True)
    scratch = Path(tempfile.mkdtemp(prefix="cli-contract-", dir=cache))
    try:
        bare = run(executable, [], cwd=REPO, expected=0)
        short_help = run(executable, ["-h"], cwd=REPO, expected=0)
        long_help = run(executable, ["--help"], cwd=REPO, expected=0)
        assert bare.stderr == short_help.stderr == long_help.stderr == ""
        assert bare.stdout == short_help.stdout == long_help.stdout
        assert "Usage:" in bare.stdout and "Exit status:" in bare.stdout

        check_help = run(executable, ["check", "--help"], cwd=REPO, expected=0)
        help_check = run(executable, ["help", "check"], cwd=REPO, expected=0)
        assert check_help.stderr == help_check.stderr == ""
        assert check_help.stdout == help_check.stdout
        assert "config file's parent directory is the project root" in check_help.stdout

        versions = [
            run(executable, argv, cwd=REPO, expected=0)
            for argv in (["version"], ["--version"], ["-v"])
        ]
        assert all(result.stderr == "" for result in versions)
        assert versions[0].stdout == versions[1].stdout == versions[2].stdout
        version = records(versions[0].stdout)
        assert len(version) == 1
        assert version[0]["schema"] == "zig-audit.version/v1"
        assert isinstance(version[0]["version"], str)
        assert version[0]["stable_ruleset"] == 3

        unknown = one_error(run(executable, ["chek"], cwd=REPO, expected=2), "Usage")
        assert unknown["argument"] == "chek"
        one_error(run(executable, ["check", "--bogus"], cwd=REPO, expected=2), "Usage")
        one_error(run(executable, ["check", ".zig-audit.json"], cwd=REPO, expected=2), "Usage")

        # Discovery and completion are offline even without a project config.
        described = run(executable, ["__cli_describe_v1"], cwd=scratch, expected=0)
        assert described.stderr == "" and described.stdout.endswith("\n")
        schema = json.loads(described.stdout)
        assert schema["schema"] == "cli-mod/grammar/v1"
        assert schema["syntax"]["version_options"] == ["-v", "--version"]
        commands = {tuple(node["path"]): node for node in schema["commands"]}
        check_node = commands[("zig-audit", "check")]
        assert check_node["help_standalone"] is True
        assert check_node["delimiter_policy"] == "forbidden"
        config = next(option for option in check_node["options"] if option["name"] == "config")
        assert config["value_syntax"] == "next_literal"
        assert config["default_value"] == ".zig-audit.json"
        assert commands[("zig-audit", "scan")]["delimiter_policy"] == "leading"
        shell_choices = commands[("zig-audit", "completion")]["arguments"][0]["choices"]
        assert [choice["value"] for choice in shell_choices] == ["bash", "fish", "zsh", "nu", "pwsh"]
        assert run(executable, ["__cli_describe_v1"], cwd=REPO, expected=0).stdout == described.stdout
        one_error(run(executable, ["__cli_describe_v1", "extra"], cwd=scratch, expected=2), "Usage")

        for args, expected in (
            (["ch"], ["check"]),
            (["-v"], ["-v"]),
            (["check", "-v"], ["-v"]),
            (["check", "-v", "-"], ["--config", "--names"]),
            (["check", "--config="], []),
            (["check", "--config", "-"], []),
            (["scan", "path", "-"], []),
            (["scan", "--", "-"], []),
            (["completion", ""], ["--help", "-h", "bash", "fish", "zsh", "nu", "pwsh"]),
            (["completion", "p"], ["pwsh"]),
        ):
            response = run(executable, ["__cli_complete_v1", *args], cwd=scratch, expected=0)
            assert response.stderr == ""
            assert [line.split("\t", 1)[0] for line in response.stdout.splitlines()] == expected, (args, response.stdout)
        one_error(run(executable, ["__cli_complete_v1"], cwd=scratch, expected=2), "InvalidCompletionRequest")
        one_error(run(executable, ["__cli_complete_v1", "check", "--bogus", ""], cwd=scratch, expected=2), "InvalidCompletionRequest")
        registrations = {
            "bash": "complete -o noquote -o nosort -F _cli_mod_complete_v1 -- zig-audit",
            "fish": "complete -c zig-audit",
            "zsh": "compdef '_cli_mod_zsh_complete_v1 zig-audit' zig-audit",
            "nu": 'def "cli-mod complete zig-audit"',
            "pwsh": "Register-ArgumentCompleter -Native -CommandName 'zig-audit'",
        }
        for shell, registration in registrations.items():
            generated = run(executable, ["completion", shell], cwd=scratch, expected=0)
            assert generated.stderr == "" and registration in generated.stdout
            assert "__cli_complete_v1" in generated.stdout
        one_error(run(executable, ["completion", "sh"], cwd=scratch, expected=2), "Usage")

        # Real path discovery is separate from source scanning/config loading.
        paths = scratch / "paths"
        paths.mkdir()
        for name in ("b.zig", "a space.zig", "日本語.zig", "-dash.zig", "notes.txt",
                     ".hidden.zig", "bad\n.zig", "project config.json"):
            (paths / name).write_text("not loaded by completion\n")
        (paths / "nested").mkdir()
        (paths / "nested" / "target.zig").write_text("_ = target;\n")
        (paths / "link.zig").symlink_to("b.zig")
        (paths / "dangling").symlink_to("absent")

        def complete_paths(args):
            result = run(executable, ["__cli_complete_v1", *args], cwd=paths, expected=0)
            assert result.stderr == ""
            return [line.split("\t", 1)[0] for line in result.stdout.splitlines()]

        assert complete_paths(["scan", ""]) == [
            "--help", "-h", "--", "a space.zig", "b.zig", "nested/", "日本語.zig",
        ]
        assert complete_paths(["scan", ".h"]) == [".hidden.zig"]
        assert complete_paths(["scan", "./nested//t"]) == ["./nested//target.zig"]
        assert complete_paths(["scan", "missing/"]) == []
        assert complete_paths(["scan", "--", "-d"]) == ["-dash.zig"]
        assert complete_paths(["scan", "-d"]) == []
        assert complete_paths(["scan", str(paths / "nested" / "t")]) == [
            str(paths / "nested" / "target.zig"),
        ]
        assert complete_paths(["check", "--config", "project"]) == ["project config.json"]
        assert complete_paths(["accept", "--config", ".h"]) == [".hidden.zig"]
        assert complete_paths(["check", "--config", "-d"]) == ["-dash.zig"]
        assert complete_paths(["check", "--config", "li"]) == ["link.zig"]
        assert complete_paths(["check", "--config", "dang"]) == []
        assert "notes.txt" in complete_paths(["check", "--config", ""])
        # A too-large response is a structured failure with no partial stdout.
        crowded = paths / "crowded"
        crowded.mkdir()
        for i in range(257):
            (crowded / f"{i:03}.zig").touch()
        one_error(run(executable, ["__cli_complete_v1", "scan", "crowded/"],
                      cwd=paths, expected=2), "PathMatchLimit")

        scan_file = scratch / "scan.zig"
        scan_file.write_text("_ = value;\n")
        scan = run(executable, ["scan", str(scan_file)], cwd=REPO, expected=0)
        assert scan.stderr == ""
        scan_docs = records(scan.stdout)
        assert len(scan_docs) == 1
        assert scan_docs[0] == {
            "schema": "zig-audit.scan/v1",
            "path": str(scan_file),
            "line": 1,
            "kind": "discard",
            "source": "_ = value;",
        }

        # Both paths and repeated lines must survive reuse of the file arena.
        tree = scratch / "tree"
        tree.mkdir()
        for name in ("beta", "alpha"):
            (tree / f"{name}.zig").write_text(f"_ = {name}; _ = {name};\n")
        recursive = run(executable, ["scan", "tree"], cwd=scratch, expected=0)
        assert [(row["path"], row["source"]) for row in records(recursive.stdout)] == [
            (f"tree/{name}.zig", f"_ = {name}; _ = {name};") for name in ("alpha", "beta") for _ in range(2)
        ]

        dash_file = scratch / "-generated.zig"
        dash_file.write_text("_ = generated;\n")
        dash = run(executable, ["scan", "--", "-generated.zig"], cwd=scratch, expected=0)
        assert records(dash.stdout)[0]["path"] == "-generated.zig"
        one_error(run(executable, ["scan", "-generated.zig"], cwd=scratch, expected=2), "Usage")
        missing_scan = one_error(run(executable, ["scan", "missing.zig"], cwd=scratch, expected=2), "PathNotFound")
        assert missing_scan["path"] == "missing.zig"
        multiple_scan = one_error(
            run(executable, ["scan", "scan.zig", "second-missing.zig"], cwd=scratch, expected=2),
            "PathNotFound",
        )
        assert multiple_scan["path"] == "second-missing.zig"

        clean_root = scratch / "clean"
        clean_config = project(clean_root, "const value = 1;\n")
        clean = run(executable, ["check"], cwd=clean_root, expected=0)
        assert clean.stderr == ""
        clean_docs = records(clean.stdout)
        assert clean_docs == [{
            "schema": "zig-audit.check/v1",
            "type": "summary",
            "result": "pass",
            "acknowledged": 0,
            "files_checked": 1,
        }]

        acknowledged_root = scratch / "acknowledged"
        project(
            acknowledged_root,
            "// zig-audit: acknowledge discard\n"
            "// reason: The value is intentionally ignored in this fixture.\n"
            "_ = value;\n",
        )
        verbose = run(executable, ["check", "-v"], cwd=acknowledged_root, expected=0)
        assert verbose.stderr == ""
        verbose_docs = records(verbose.stdout)
        assert [doc["type"] for doc in verbose_docs] == ["acknowledgement", "summary"]
        assert verbose_docs[0]["rule"] == "discard"
        assert verbose_docs[0]["line"] == 3
        assert verbose_docs[1]["acknowledged"] == 1

        # Name review uses the same source-local acknowledgements without enforcement.
        assert run(executable, ["check", "--names", "-v"], cwd=acknowledged_root, expected=0).stdout == verbose.stdout
        names_root = scratch / "names"
        names_source = "".join(line + "\n" for line in (
            "const core = 1;",
            "var nativeEngine = 2;",
            "fn GPUCore() void {}",
            'const @"engine" = 3;',
            "const score = 4; const nativeish = 5; const engineered = 6;",
            '// core native engine',
            'const text = "core native engine";',
            'const reference = api.nativeEngine;',
            'const pointer: *const Core = undefined;',
            'extern "platform" fn native_engine() void;',
            'const imported = @import("native/core.zig");',
            '// zig-audit: acknowledge vague_name',
            '// reason: Core modifiers is the protocol term.',
            'const CoreModifiers = 0;',
            '// zig-audit: acknowledge vague_name',
            '// reason: This is one legitimate declaration.',
            'const native = 1; const engine = 2;',
            '// zig-audit: acknowledge vague_name',
            '// reason: A stale marker must remain visible in name review.',
            'const precise = 0;',
            '// zig-audit: acknowledge vague_name',
            '// reason:',
            'const engine_state = 0;',
            '// zig-audit: acknowledge vague_name',
            'const native_state = 0;',
        ))
        project(names_root, names_source)
        assert run(executable, ["scan", "src/main.zig"], cwd=names_root, expected=0).stdout == ""
        names = run(executable, ["check", "--names", "-v"], cwd=names_root, expected=0)
        assert names.stderr == ""
        names_docs = records(names.stdout)
        findings = [doc for doc in names_docs if doc["type"] == "advisory" and "identifier" in doc]
        assert [(doc["line"], doc["identifier"]) for doc in findings] == [
            (1, "core"), (2, "nativeEngine"), (3, "GPUCore"), (4, '@"engine"'),
            (17, "engine"), (23, "engine_state"), (25, "native_state"),
        ], findings
        accepted = [doc for doc in names_docs if doc["type"] == "advisory_acknowledgement"]
        assert [(doc["line"], doc["reason"]) for doc in accepted] == [
            (14, "Core modifiers is the protocol term."), (17, "This is one legitimate declaration."),
        ]
        rejected = [doc for doc in names_docs if doc["type"] == "advisory" and "identifier" not in doc]
        assert [(doc["line"], doc["message"]) for doc in rejected] == [
            (18, "stale acknowledgement has no matching finding on its target source line"),
            (21, "acknowledgement reason is empty"),
            (24, "acknowledgement requires an adjacent // reason: line"),
        ]
        assert names_docs[-1] == clean_docs[0]
        assert run(executable, ["check", "--names", "-v"], cwd=names_root, expected=0).stdout == names.stdout
        default_names = run(executable, ["check"], cwd=names_root, expected=0)
        assert default_names.stdout == run(executable, ["check", "--names"], cwd=names_root, expected=0).stdout
        assert default_names.stdout != names.stdout
        assert run(executable, ["check", "-v"], cwd=names_root, expected=0).stdout == names.stdout
        assert [doc for doc in records(default_names.stdout) if doc["type"] != "summary"] == [
            doc for doc in names_docs if doc["type"] == "advisory"
        ]

        stacked_root = scratch / "stacked-names"
        project(stacked_root,
            "// zig-audit: acknowledge vague_name\n"
            "// reason: Native is the ABI term.\n"
            "// zig-audit: acknowledge anytype\n"
            "// reason: This fixture exercises an existing sharp rule.\n"
            "const native: anytype = undefined;\n")
        stacked = records(run(executable, ["check", "--names", "-v"], cwd=stacked_root, expected=0).stdout)
        assert [doc["type"] for doc in stacked] == ["advisory_acknowledgement", "acknowledgement", "summary"]
        assert stacked[-1]["acknowledged"] == 1
        assert stacked == records(run(executable, ["check", "-v"], cwd=stacked_root, expected=0).stdout)

        mixed_root = scratch / "mixed-names"
        project(mixed_root,
            "// zig-audit: acknowledge vague_name\n"
            "// reason: Wrong target.\n"
            "_ = value;\n")
        mixed = run(executable, ["check"], cwd=mixed_root, expected=1)
        mixed_names = run(executable, ["check", "--names"], cwd=mixed_root, expected=1)
        mixed_docs = records(mixed_names.stdout)
        assert mixed_docs[0]["type"] == "advisory"
        assert mixed_docs[0]["message"] == "acknowledgement names the wrong rule for its target source line"
        assert mixed_docs == records(mixed.stdout)

        failing_root = scratch / "failing"
        failing_config = project(failing_root, "_ = value;\n")
        failing = run(executable, ["check"], cwd=failing_root, expected=1)
        assert failing.stderr == ""
        failing_docs = records(failing.stdout)
        assert [doc["type"] for doc in failing_docs] == ["finding", "summary"]
        assert failing_docs[0]["rule"] == "discard"
        assert failing_docs[0]["line"] == 1
        assert failing_docs[-1]["result"] == "fail"

        # Literal config paths, strict delimiter placement, and malformed duplicate
        # option precedence are historical compatibility boundaries.
        for name in ("--help", "--", "-v"):
            literal_config = clean_root / name
            literal_config.write_text(clean_config.read_text())
            literal = run(executable, ["check", "--config", name], cwd=clean_root, expected=0)
            assert literal.stdout == clean.stdout and literal.stderr == ""
        for args, message, offending in (
            (["check", "-v", "-v=x"], "unknown check option or positional argument", "-v=x"),
            (["check", "--config", "cfg", "--config=cfg"], "unknown check option or positional argument", "--config=cfg"),
            (["scan", "path", "--"], "place '--' immediately after scan when using dash-prefixed paths", "--"),
            (["scan", "-"], "scan paths beginning with '-' require '--'", "-"),
        ):
            failure = one_error(run(executable, args, cwd=scratch, expected=2), "Usage")
            assert failure["message"] == message and failure["argument"] == offending
        clean_path = str(clean_root / "src/main.zig")
        many = run(executable, ["scan", *([clean_path] * 300)], cwd=scratch, expected=0)
        assert many.stdout == many.stderr == ""

        # The explicit config owns project scope. Running from a different clean Git
        # repository must still audit the failing project's source.
        scoped = run(
            executable,
            ["check", "--config", str(failing_config)],
            cwd=clean_root,
            expected=1,
        )
        assert scoped.stderr == ""
        scoped_docs = records(scoped.stdout)
        assert scoped_docs[0]["path"] == "src/main.zig"
        assert scoped_docs[0]["rule"] == "discard"

        missing_config = scratch / "missing-project/.zig-audit.json"
        missing = one_error(
            run(executable, ["check", "--config", str(missing_config)], cwd=clean_root, expected=2),
            "ConfigNotFound",
        )
        assert missing["path"] == str(missing_config)

        malformed = scratch / "malformed.json"
        malformed.write_text("{not-json}\n")
        invalid = one_error(
            run(executable, ["check", "--config", str(malformed)], cwd=clean_root, expected=2),
            "InvalidConfig",
        )
        assert invalid["path"] == str(malformed)

        # A package inside a larger Git worktree owns only its own relative
        # paths, even when invoked from a completely different working directory.
        mono = scratch / "monorepo"
        mono.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=mono, check=True)
        child = mono / "packages" / "child"
        nested = child / "nested"
        nested.mkdir(parents=True)
        (child / "src").mkdir()
        (child / "src" / "main.zig").write_text(
            "// zig-audit: acknowledge discard\n"
            "// reason: Nested acknowledgement belongs to the child package.\n"
            "_ = child_value;\n"
        )
        (child / "src" / "unchecked.zig").write_text("_ = unchecked;\n")
        (nested / "nested.zig").write_text("_ = nested_value;\n")
        (mono / "sibling.zig").write_text("_ = sibling_value;\n")
        nested_config = child / ".zig-audit.json"
        nested_config.write_text(json.dumps({
            "schema": 2,
            "source": "git",
            "minimum_ruleset": 3,
            "include": ["src", "nested"],
            "exclude": ["nested"],
        }) + "\n")
        nested_check = run(
            executable, ["check", "--config", str(nested_config)],
            cwd=clean_root, expected=1,
        )
        docs = records(nested_check.stdout)
        assert [doc["type"] for doc in docs] == ["finding", "summary"], docs
        assert docs[0]["path"] == "src/unchecked.zig"
        assert docs[0]["rule"] == "discard"
        assert docs[-1]["files_checked"] == 2 and docs[-1]["acknowledged"] == 1
        # This proves parent/sibling and excluded grandchild are never audited.
        (child / "src" / "unchecked.zig").write_text("const accepted = 1;\n")
        nested_ok = run(executable, ["check"], cwd=child, expected=0)
        nested_docs = records(nested_ok.stdout)
        assert nested_docs == [{
            "schema": "zig-audit.check/v1", "type": "summary",
            "result": "pass", "acknowledged": 1, "files_checked": 2,
        }]

        # An actual non-Git directory must still fail source discovery.
        with tempfile.TemporaryDirectory(prefix="zig-audit-nongit-") as outside:
            nongit_root = Path(outside)
            nongit_config = nongit_root / ".zig-audit.json"
            nongit_config.write_text(json.dumps({
                "schema": 2, "source": "git", "minimum_ruleset": 3,
                "include": ["src"],
            }) + "\n")
            discovery = one_error(
                run(executable, ["check", "--config", str(nongit_config)], cwd=clean_root, expected=2),
                "SourceDiscoveryFailed",
            )
            assert discovery["path"] == str(nongit_root)

        legacy_root = scratch / "legacy"
        legacy_config = project(legacy_root, "_ = value;\n", schema=1, baseline="reviewed.txt")
        (legacy_root / "reviewed.txt").write_text("src/main.zig|discard|_ = value;\n")
        legacy = run(
            executable,
            ["check", "--config", str(legacy_config)],
            cwd=clean_root,
            expected=0,
        )
        assert legacy.stderr == ""
        assert records(legacy.stdout) == [{
            "schema": "zig-audit.check/v1",
            "type": "summary",
            "result": "pass",
            "legacy_schema": 1,
        }]

        # Pause a legacy writer between writing its stage and publishing it.
        # A second accept must not unlink or replace that writer's file.
        stage = legacy_root / ".reviewed.txt.zig-audit.tmp"
        baseline = legacy_root / "reviewed.txt"
        with stage.open("xb") as writer:
            writer.write(b"still writing")
            writer.flush()
            baseline.unlink()
            run(executable, ["accept", "--config", str(legacy_config)], cwd=clean_root, expected=0)
            assert stage.exists() and os.path.samestat(stage.stat(), os.fstat(writer.fileno())), "accept replaced another writer's stage"
            assert stage.read_bytes() == b"still writing"
            assert baseline.read_text() == "src/main.zig|discard|_ = value;\n"

        # Two publishers may finish in either order, but only a complete census may win.
        other = legacy_root / "other.json"
        other.write_text(json.dumps({**json.loads(legacy_config.read_text()), "include": ["other.zig"]}))
        (legacy_root / "other.zig").write_text("_ = other;\n" * 512)
        before = set(legacy_root.iterdir())
        baseline.write_text("sentinel")
        with ThreadPoolExecutor(max_workers=2) as workers:
            def publish(config: Path) -> None:
                result = subprocess.run(
                    [executable, "accept", "--config", config], cwd=clean_root,
                    capture_output=True, text=True, check=True, timeout=10,
                )
                assert records(result.stdout)[0]["ok"]

            list(workers.map(publish, (legacy_config, other)))
        assert baseline.read_text() in ("src/main.zig|discard|_ = value;\n", "other.zig|discard|_ = other;\n" * 512)
        assert set(legacy_root.iterdir()) == before

        schema2_accept = run(
            executable,
            ["accept", "--config", str(clean_config)],
            cwd=failing_root,
            expected=2,
        )
        accept_error = one_error(schema2_accept, "SourceAcknowledgementsRequired")
        assert accept_error["path"] == str(clean_config)

        print("PASS zig-audit CLI contract")
    finally:
        shutil.rmtree(scratch)


if __name__ == "__main__":
    main()
