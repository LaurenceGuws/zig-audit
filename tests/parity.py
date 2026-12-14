#!/usr/bin/env python3
"""Compare a reviewed pre-migration binary and the candidate in isolated fixtures."""
import itertools
import json
from pathlib import Path
import subprocess
import sys
import tempfile

BASELINE, CANDIDATE = [Path(arg).resolve() for arg in sys.argv[1:]]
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
        differences = []
        for argv in cases:
            old = invoke(BASELINE, argv, root)
            new = invoke(CANDIDATE, argv, root)
            if old[0] == 0 and old[2] == b"" and (b"Usage:" in old[1]):
                help_count += 1
                if new[0] != 0 or new[2] or b"Usage:" not in new[1]:
                    differences.append((argv, old, new))
            elif old != new:
                differences.append((argv, old, new))
            else:
                exact_count += 1
        print(f"Parity: {exact_count} byte-exact, {help_count} help comparisons, {len(differences)} differences")
        for item in differences[:30]:
            print(repr(item))
        if differences:
            raise SystemExit(1)


if __name__ == "__main__":
    main()
