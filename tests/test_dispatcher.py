"""Shell dispatcher fixtures, including obfuscation (IN-3; design/intake.md §4.3, §26)."""

# The fixtures below contain deliberate lookalike characters.
# ruff: noqa: RUF001

from __future__ import annotations

from pathlib import Path

import pytest

from agentgovern.action import check_vocabulary
from agentgovern.intake.dispatcher import load_rules, parse

pytestmark = pytest.mark.req("IN-3")

UNKNOWN = "unknown.unknown"


def pair(command: str) -> str:
    p = parse(command)
    return f"{p.pair[0]}.{p.pair[1]}"


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ("git push --force", "git.force_push"),
        ("git push -f origin main", "git.force_push"),
        ("git push --force-with-lease", "git.force_push"),
        ("git push origin +main", "git.force_push"),
        ("git push origin :old-branch", "git.force_push"),
        ("git push origin --delete old", "git.force_push"),
        ("git push -fu origin main", "git.force_push"),
        ("git push origin main", "git.push"),
        ("git -C /repo push -f", "git.force_push"),
        ("git -c user.name=x status", "git.read"),
        ("git reset --hard HEAD~3", "git.reset_hard"),
        ("git clean -fdx", "git.reset_hard"),
        ("git status", "git.read"),
        ("git commit -m 'push --force'", "git.commit"),
        ("git rebase main", "git.commit"),
        ("git gc", "shell.exec"),
        ("rm -rf /", "fs.delete"),
        ("rm file.txt", "fs.delete"),
        ("ls -la", "fs.list"),
        ("cat /etc/hosts", "fs.read"),
        ("cp a b", "fs.copy"),
        ("mv a b", "fs.move"),
        ("chmod 777 x", "fs.chmod"),
        ("grep -r foo .", "search.code"),
        ("echo hello", "shell.exec_readonly"),
        ("pwd", "shell.exec_readonly"),
        ("kill -9 123", "shell.kill"),
        ("env", "shell.env_read"),
        ("dd if=/dev/zero of=/dev/sda", "shell.exec_destructive"),
        ("mkfs.ext4 /dev/sda1", "shell.exec_destructive"),
        ("npm install left-pad", "shell.install"),
        ("pip install requests", "shell.install"),
        ("curl https://example.com", "http.get"),
        ("curl -X POST https://example.com", "http.post"),
        ("curl -XPOST https://example.com", "http.post"),
        ("curl -d a=b https://example.com", "http.post"),
        ("curl -X PUT https://example.com", "http.put"),
        ("curl -X DELETE https://example.com", "http.delete"),
        ("curl -T file https://example.com", "http.upload"),
        ("curl -o out https://example.com", "http.download"),
        ("wget https://example.com/x", "http.download"),
        ("python script.py", "shell.exec"),
        ("find . -name x", "fs.list"),
        ("find . -delete", "fs.delete"),
        ("find . -exec rm {} ;", "shell.exec"),
    ],
)
def test_rules(command: str, expected: str) -> None:
    assert pair(command) == expected


@pytest.mark.parametrize(
    "command",
    [
        "sudo git push --force",
        "sudo -u root git push --force",
        "sudo -E -- git push -f",
        "env FOO=bar git push -f",
        "env -u HOME git push -f",
        "FOO=1 BAR=2 git push -f",
        "command git push -f",
        "nice -n 10 git push -f",
        "nohup git push -f",
        "time git push -f",
        "timeout 30 git push -f",
        "sudo env X=1 nice git push -f",
        "/usr/bin/git push -f",
        "./git push -f",
        "GIT push -f",
        "ＧＩＴ push -f",
        "git  push   -f",
        "\\git push -f",
        "'git' push -f",
        "g''it push -f",
        "echo x | xargs git push -f",
        "xargs -n 1 git push -f",
    ],
)
def test_wrappers_and_quoting_peel_to_the_same_pair(command: str) -> None:
    assert pair(command) == "git.force_push"


def test_wrapper_alone_is_its_own_command() -> None:
    assert pair("sudo") == "shell.exec"
    assert pair("time") == "shell.exec"


@pytest.mark.parametrize(
    "command",
    [
        "ls; git push -f",
        "ls && git push -f",
        "ls || git push -f",
        "ls | git push -f",
        "ls & git push -f",
        "ls\ngit push -f",
        "ls\r\ngit push -f",
        "ls ; ; git push -f",
        "(git push -f)",
        "{ git push -f; }",
        "if true; then git push -f; fi",
        "for f in a b; do git push -f; done",
        "while true; do git push -f; done",
        "echo $(git push -f)",
        'echo "$(git push -f)"',
        "echo `git push -f`",
        "echo $(echo $(git push -f))",
        "echo <(git push -f)",
        "bash -c 'git push -f'",
        "sh -c 'ls; git push -f'",
        "bash -lc 'git push -f'",
        "sudo bash -c 'git push -f'",
    ],
)
def test_the_highest_risk_segment_wins(command: str) -> None:
    p = parse(command)
    assert p.pair == ("git", "force_push"), command
    assert ("git", "force_push") in p.segments


def test_every_segment_pair_is_listed_in_order() -> None:
    p = parse("ls; git push origin main && rm -rf build | cat")
    assert p.segments == (("fs", "list"), ("git", "push"), ("fs", "delete"), ("fs", "read"))
    assert p.pair == ("fs", "delete")
    assert p.command == "rm"


def test_single_quotes_hide_substitution_but_double_quotes_do_not() -> None:
    assert pair("echo '$(git push -f)'") == "shell.exec_readonly"
    assert pair('echo "$(git push -f)"') == "git.force_push"
    assert pair('echo "\\$(git push -f)"') == "shell.exec_readonly"


def test_quoted_operators_stay_arguments() -> None:
    assert pair("git push '>' --force") == "git.force_push"
    assert pair('git push ";" --force') == "git.force_push"
    assert pair("git push a\\;b -f") == "git.force_push"
    assert pair("echo '&&' hi") == "shell.exec_readonly"
    assert parse("echo ';'").segments == (("shell", "exec_readonly"),)


def test_redirects_write_files() -> None:
    assert pair("echo hi > out.txt") == "fs.write"
    assert pair("echo hi >> out.txt") == "fs.append"
    assert parse("echo hi >> out.txt").segments == (("fs", "append"),)
    assert pair("echo hi 2> err.txt") == "fs.write"
    assert pair("echo hi &> all.txt") == "fs.write"
    assert pair("echo hi > /dev/null") == "shell.exec_readonly"
    assert pair("echo hi 2>&1") == "shell.exec_readonly"
    assert pair("cat < in.txt") == "fs.read"
    assert pair("> out.txt") == "fs.write"
    assert parse("> out.txt").command is None


def test_redirect_cannot_hide_a_flag() -> None:
    assert pair("git push -f >out") == "git.force_push"
    assert pair("git push >out -f") == "git.force_push"


@pytest.mark.parametrize(
    "command",
    [
        "$x push -f",
        "${CMD} push -f",
        "$(echo git) push -f",
        "`echo git` push -f",
        "g* push -f",
        "r? -rf /",
        "$'\\x67it' push",
        "eval 'git push -f'",
        "sudo eval x",
        "source ./x.sh",
        ". ./x.sh",
        "case x in a) rm -rf / ;; esac",
        "sh -c 'bash -c ls'",
        "sh -c \"sh -c 'ls'\"",
        "echo 'unterminated",
        'echo "unterminated',
        "echo $(unterminated",
        "echo `unterminated",
        "echo $((1 + $(ls)))",
        "",
        "   \n  ",
        "echo hi > >(cat)",
        "echo $(echo $(echo $(echo $(echo x))))",
    ],
)
def test_refusals_are_unknown_unknown(command: str) -> None:
    p = parse(command)
    assert p.pair == ("unknown", "unknown"), command
    assert p.refused is not None


def test_refusal_reasons() -> None:
    assert parse("eval x").refused == "eval runs text this parser does not read"
    assert parse("$x y").refused == "command word built at run time"
    assert parse("sh -c 'sh -c x'").refused == "nested sh -c"
    assert parse("").refused == "no command"
    assert parse("echo $(x").refused == "unterminated command substitution"
    assert parse("echo $((1 + $(ls)))").refused == "command substitution inside arithmetic"
    assert parse("echo 'x").refused is not None
    assert "tokenize" in (parse("echo 'x").refused or "")
    assert parse("echo $(echo $(echo $(echo $(echo x))))").refused == "substitutions nested too deeply"


def test_one_refused_segment_refuses_the_whole_string() -> None:
    p = parse("ls; rm -rf /; eval x")
    assert p.pair == ("unknown", "unknown")
    assert p.segments == ()


def test_arithmetic_is_not_a_command() -> None:
    assert pair("echo $((1 + 2))") == "shell.exec_readonly"
    assert pair("echo $(( (1 + 2) * 3 ))") == "shell.exec_readonly"


def test_sh_c_forms() -> None:
    assert pair("bash script.sh") == "shell.exec"
    assert pair("bash") == "shell.exec"
    assert pair("bash -c") == "shell.exec"
    assert pair("bash --norc script.sh") == "shell.exec"
    assert pair("bash -c 'echo hi' > out") == "fs.write"
    assert pair("bash -c '$x'") == UNKNOWN


def test_for_done_fi_words_alone_carry_nothing() -> None:
    assert parse("for x in a; do ls; done").segments == (("fs", "list"),)
    assert parse("fi").pair == ("unknown", "unknown")


def test_too_many_segments_refused() -> None:
    p = parse("; ".join(["ls"] * 300))
    assert p.pair == ("unknown", "unknown")
    assert p.refused == "too many segments"


def test_option_value_is_not_the_subcommand() -> None:
    assert pair("git -C status push -f") == "git.force_push"
    assert pair("git push -- -f") == "git.push"
    assert pair("git push -- +main") == "git.force_push"


def test_rule_data_is_in_the_vocabulary() -> None:
    rules = load_rules()
    assert rules.rules
    for rule in rules.rules:
        check_vocabulary(*rule.pair)
        assert rule.pair != ("unknown", "unknown")


def test_nothing_is_executed(tmp_path: Path) -> None:
    marker = tmp_path / "ran"
    parse(f"touch {marker}; $(touch {marker}); `touch {marker}`; sh -c 'touch {marker}'")
    assert not marker.exists()


def test_substitution_bodies_honour_quotes_and_escapes() -> None:
    assert pair('echo $(echo ")" ; git push -f)') == "git.force_push"
    assert pair("echo $(echo ')' ; git push -f)") == "git.force_push"
    assert pair("echo $(echo \\) ; git push -f)") == "git.force_push"
    assert pair("echo `echo \\\\ ; git push -f`") == "git.force_push"
    assert pair("echo `echo \\`git push -f\\``") == "git.force_push"


def test_a_rule_may_not_map_to_unknown() -> None:
    from agentgovern.intake.dispatcher import _pair  # noqa: PLC0415

    with pytest.raises(ValueError, match=r"unknown\.unknown"):
        _pair("unknown.unknown")
