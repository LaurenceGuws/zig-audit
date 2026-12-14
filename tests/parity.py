#!/usr/bin/env python3
"""Compare a reviewed pre-migration binary and the candidate in isolated fixtures."""
import argparse
import itertools
import json
from pathlib import Path
import subprocess
import tempfile

parser = argparse.ArgumentParser()
parser.add_argument("baseline", type=Path)
parser.add_argument("candidate", type=Path)
parser.add_argument("--version-change", nargs=2, metavar=("OLD", "NEW"))
options = parser.parse_args()
BASELINE, CANDIDATE = options.baseline.resolve(), options.candidate.resolve()
REPO = Path(__file__).resolve().parents[1]


def invoke(executable, argv, cwd):
    result = subprocess.run([executable, *argv], cwd=cwd, capture_output=True, timeout=5)
    return result.returncode, result.stdout, result.stderr


def main():
    cache = REPO / ".zig-cache"
    cache.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="parser-parity-", dir=cache) as directory:
        root = Path(directory)
        subprocess.run(["git", "init", "-q"], cwd=root, check=True)
        (root / "src").mkdir()
        (root / "src/main.zig").write_text("const value = 1;\n")
        config = json.dumps({
            "schema": 2, "source": "git", "minimum_ruleset": 3,
            "include": ["src"],
        }) + "\n"
        (root / ".zig-audit.json").write_text(config)
        (root / "cfg").write_text(config)
        (root / "--help").write_text(config)
        (root / "-v").write_text(config)
        (root / "--").write_text(config)
        (root / "a.zig").write_text("_ = value;\n")
        (root / "-generated.zig").write_text("_ = generated;\n")
        (root / "-").write_text("const value = 1;\n")
        cases = [
            (), ("-h",), ("--help",), ("help",), ("help", "bogus"),
            ("help", "bogus", "extra"), ("-h", "extra"), ("--help", "check"),
            ("bogus",), ("-V",), ("-",), ("--",),
        ]
        for head in ("version", "--version", "-v"):
            for tail in ((), ("-h",), ("--help",), ("extra",), ("-h", "extra"), ("--",)):
                cases.append((head, *tail))
        for topic in ("check", "scan", "accept", "version"):
            cases.extend([("help", topic), ("help", topic, "extra")])
        matrices = {
            "check": ("-v", "--verbose", "--config", "cfg", "--help", "--", "--config=cfg", "-v=x", ""),
            "accept": ("--config", "cfg", "--help", "--", "--config=cfg", "-v", ""),
            "scan": ("a.zig", "-generated.zig", "-", "--", "--help", "-h", "missing.zig", ""),
        }
        for command, words in matrices.items():
            for length in range(4):
                cases.extend((command, *tail) for tail in itertools.product(words, repeat=length))
        # Exercise literal config tokens that are otherwise reserved syntax.
        cases.extend((command, "--config", name) for command in ("check", "accept") for name in ("--help", "--", "-v"))
        cases = list(dict.fromkeys(cases))
        help_count = 0
        exact_count = 0
        version_count = 0
        differences = []
        for argv in cases:
            old = invoke(BASELINE, argv, root)
            new = invoke(CANDIDATE, argv, root)
            if old[0] == 0 and old[2] == b"" and (b"Usage:" in old[1]):
                help_count += 1
                if new[0] != 0 or new[2] or b"Usage:" not in new[1]:
                    differences.append((argv, old, new))
            elif (options.version_change and old[0] == new[0] == 0 and
                  old[2] == new[2] == b"" and old[1].startswith(b'{"schema":"zig-audit.version/v1",')):
                before = json.dumps(options.version_change[0], ensure_ascii=True).encode()
                after = json.dumps(options.version_change[1], ensure_ascii=True).encode()
                old_field = b'"version":' + before
                if old[1].count(old_field) != 1 or new[1] != old[1].replace(old_field, b'"version":' + after, 1):
                    differences.append((argv, old, new))
                else:
                    version_count += 1
            elif old != new:
                differences.append((argv, old, new))
            else:
                exact_count += 1
        print(f"Parity: {exact_count} byte-exact, {help_count} help comparisons, {version_count} expected version changes, {len(differences)} unexpected differences")
        for item in differences[:30]:
            print(repr(item))
        if differences:
            raise SystemExit(1)


if __name__ == "__main__":
    main()
