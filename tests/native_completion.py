"""Opt-in real-shell smoke test for the product's generated registrations."""
import errno
import fcntl
import json
import os
from pathlib import Path
import pty
import select
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import termios
import time

EXE = Path(sys.argv[1]).resolve()
REPO = Path(__file__).resolve().parents[1]
PROMPT = b"ZA_PRODUCT_PROMPT> "
VERSION = b'{"schema":"zig-audit.version/v1",'
SUMMARY = b'{"schema":"zig-audit.check/v1","type":"summary",'
ACK = b'{"schema":"zig-audit.check/v1","type":"acknowledgement",'


def read_until(fd, marker, timeout=10):
    deadline = time.monotonic() + timeout
    data = bytearray()
    scan = 0
    while marker not in data:
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not select.select([fd], [], [], remaining)[0]:
            raise AssertionError((marker, bytes(data[-2000:])))
        try:
            chunk = os.read(fd, 65536)
        except OSError as exc:
            if exc.errno != errno.EIO:
                raise
            raise AssertionError(("PTY closed", bytes(data[-2000:]))) from exc
        if not chunk:
            raise AssertionError(("PTY EOF", bytes(data[-2000:])))
        data.extend(chunk)
        if len(data) > 1024 * 1024:
            raise AssertionError("PTY output budget exceeded")
        while (index := data.find(b"\x1b[6n", scan)) >= 0:
            os.write(fd, b"\x1b[1;1R")
            scan = index + 4
    return bytes(data)


def shell_config(name, script, env, directory):
    path = str(script)
    # Fixture-generated paths contain no shell metacharacters. Each shell
    # gets an isolated config directory and an explicitly sourced script.
    if name == "bash":
        rc = directory / "bashrc"
        rc.write_text("source '" + path + "'\nbind 'set enable-bracketed-paste off'\n")
        return ["--noprofile", "--rcfile", str(rc), "-i"], None
    if name == "zsh":
        return ["-f", "-i"], (
            "autoload -Uz compinit; compinit -D -i; bindkey -e; "
            "unsetopt PROMPT_SP AUTO_LIST; source '" + path + "'"
        )
    if name == "fish":
        env["TERM"] = "dumb"
        init = (
            "set -g fish_greeting ''; set -g fish_autosuggestion_enabled 0; "
            "function fish_prompt; printf 'ZA_PRODUCT_PROMPT> '; end; "
            "function fish_right_prompt; end; source '" + path + "'"
        )
        return ["--no-config", "--private", "-i", "-C", init], None
    if name == "nu":
        init = (
            "source " + json.dumps(path) + "; "
            '$env.config.completions.external.completer = {|place| '
            'if $place.command.0? == "zig-audit" { cli-mod complete zig-audit $place } else { null }}; '
            '$env.PROMPT_COMMAND = {|| "ZA_PRODUCT_PROMPT> "}; '
            '$env.PROMPT_COMMAND_RIGHT = {|| ""}; $env.PROMPT_INDICATOR = ""; '
            '$env.config.show_banner = false'
        )
        return ["--no-config-file", "--no-history", "--config-home", str(directory / "nu-config"), "-e", init], None
    if name == "pwsh":
        init = (
            ". '" + path + "'; Import-Module PSReadLine; "
            "$PSNativeCommandArgumentPassing='Standard'; "
            "Set-PSReadLineOption -HistorySaveStyle SaveNothing -PredictionSource None "
            "-EditMode Emacs -BellStyle None -HistorySavePath '" + str(directory / "pwsh-history") + "'; "
            "Set-PSReadLineKeyHandler -Key Tab -Function Complete; "
            "function prompt { 'ZA_PRODUCT_PROMPT> ' }"
        )
        return ["-NoLogo", "-NoProfile", "-NoExit", "-Command", init], None
    raise AssertionError(name)


def smoke(name, root, directory):
    executable = shutil.which(name)
    assert executable, f"required shell not installed: {name}"
    directory.mkdir()
    script = directory / ("registration.ps1" if name == "pwsh" else "registration." + name)
    script.write_bytes(subprocess.check_output([EXE, "completion", name], cwd=root, timeout=5))
    env = os.environ.copy()
    for key in ("ENV", "BASH_ENV", "PROMPT_COMMAND", "BASHOPTS", "SHELLOPTS", "ZDOTDIR"):
        env.pop(key, None)
    env.update(
        PATH=str(EXE.parent) + ":" + env.get("PATH", ""),
        HOME=str(directory), XDG_CONFIG_HOME=str(directory / "config"),
        XDG_DATA_HOME=str(directory / "data"), XDG_CACHE_HOME=str(directory / "cache"),
        PS1=PROMPT.decode(), PS2="ZA_MORE> ", HISTFILE="/dev/null", INPUTRC="/dev/null",
        TERM="xterm-256color", LC_ALL="C.UTF-8", NO_COLOR="1", POWERSHELL_TELEMETRY_OPTOUT="1",
    )
    flags, setup = shell_config(name, script, env, directory)
    pid, fd = pty.fork()
    if pid == 0:
        os.chdir(root)
        os.execve(executable, [executable, *flags], env)
    try:
        fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", 28, 160, 0, 0))
        read_until(fd, PROMPT)
        if setup:
            os.write(fd, (setup + "\r").encode())
            read_until(fd, PROMPT)
        for line, marker in ((b"zig-audit vers", VERSION), (b"zig-audit check --verb", SUMMARY)):
            if name == "nu":
                # Reedline processes terminal queries during completion. Wait
                # for the actual inserted text before sending Enter.
                os.write(fd, line + b"\t")
                read_until(fd, b"zig-audit version" if marker == VERSION else b"zig-audit check --verbose")
                os.write(fd, b"\r")
            else:
                os.write(fd, line + b"\t\r")
            output = read_until(fd, marker)
            tail = output.split(marker, 1)[1]
            if PROMPT not in tail:
                output += read_until(fd, PROMPT)
            raw = output.split(marker, 1)[1].splitlines()[0]
            document = json.loads(marker + raw)
            if marker == VERSION:
                assert document["stable_ruleset"] == 3, document
            else:
                assert ACK in output, output
                assert document["result"] == "pass" and document["acknowledged"] == 1, document
        print(f"{name}: 2/2 native product completions PASS", flush=True)
    finally:
        try:
            os.kill(pid, signal.SIGHUP)
        except ProcessLookupError:
            pass
        os.close(fd)
        os.waitpid(pid, 0)


def main():
    cache = REPO / ".zig-cache"
    cache.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="native-completion-", dir=cache) as temporary:
        directory = Path(temporary)
        root = directory / "project"
        root.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=root, check=True)
        (root / "src").mkdir()
        (root / "src/main.zig").write_text(
            "// zig-audit: acknowledge discard\n"
            "// reason: Intentional fixture for verbose native completion.\n"
            "_ = value;\n"
        )
        (root / ".zig-audit.json").write_text(json.dumps({
            "schema": 2, "source": "git", "minimum_ruleset": 3, "include": ["src"],
        }))
        for name in ("bash", "fish", "zsh", "nu", "pwsh"):
            smoke(name, root, directory / name)
        print("Native product completion: 10/10 PASS")


if __name__ == "__main__":
    main()
