"""Which commands an execute-mode chat may run: everything but what changes files, packages or git state, runs inline
code, starts another program in its place, or is on the server's deny list.

``judge`` answers as the request does: the 422 code of the request check, ``DENIED`` for the execute-mode rules (403),
None for a command that runs. No program is started."""
import json
import os
from pathlib import Path

import pytest

import flowgate
from flowgate.ai.prompt.blocks.blocks import chat_mode
from flowgate.delivery.report.self_check import policy as selfcheck
from flowgate.interaction.chat.session import command_policy as policy
from testkit.seed import interaction_chat

DENIED = "execute_mode_denied"
INLINE = "chat_command_inline_execution"
HELP = Path(flowgate.__file__).parent / "interaction" / "help" / "help_content"

RUNS = """
php -l index.php|php8.2 -l index.php|php -d memory_limit=1G -l index.php|php vendor/bin/phpunit --filter X|ruby x.rb
ruby -Ilib -w test/a_test.rb -verbose|java -version|javac A.java|zz-newlang run|perl -c x.pl|perl tool.pl -help
lua x.lua|Rscript x.R|julia x.jl|elixir x.exs|swift build|bun run dev -p 3000|bun test|python3.12 x.py|python3.12 -m pytest
sed -n 1,10p a.txt|sed -e s/i/x/ a.txt|awk {print} a.txt|sort -k2 a.txt|sort -rn a.txt|yq .a a.yml|xxd a.bin|md5 a.txt
composer validate|composer show|gem list|bundle exec rspec|bundle --version|conda list|conda env list|mix test|dart analyze
gofmt -l .|shfmt -d x.sh|clang-format a.c|rubocop|php-cs-fixer fix --dry-run|terraform fmt -check|terraform plan
fd main|jq . a.json|git status|git log|git diff|git branch|make|make build|npx tsc|npm run build|npm test|pytest -q
python x.py --fix|go test ./...|cargo build|find . -name x|cat a.txt
gofmt -w=false x|gofmt -w=0 x|gofmt -w=F x|gofmt -w -w=false x|gofmt -l x.go -w|gofmt -- -w|shfmt -w=0 x|clang-format -i=0 x
clang-format -- -i|terraform fmt -check=1|terraform fmt -write=0
gawk -- {print} -i inplace|gawk {print} -i inplace|gawk -f p.awk x -i inplace|gawk -f p.awk -- -i inplace|gawk -E p.awk -i inplace|gawk -v a=inplace {print} x
gawk -i lib {print} inplace|gawk -F : {print} -i inplace
"""
CHANGES = """
rm x|rmdir x|del x|erase x|mv a b|move a b|cp a b|copy a b|mkdir x|touch x|chmod 1 x|chown a x|chgrp a x|attrib x|icacls x
ln a b|tee x|patch x|dd of=x|truncate x|install a b|rsync a b|unzip a|zip a b|tar -tf a|cpio -i|gzip a|gunzip a|bzip2 a|xz a
zstd a|7z x a|shred a|split a|csplit a 1|unlink a|rename a b|mkfifo a|mknod a|mktemp|sponge a|dos2unix a|ed a|ex a|vi a
vim a|nvim a|emacs a|nano a|robocopy a b|xcopy a b|ren a b|rd a|md a|link a b|setfacl a|vim.basic a
sed -i s/a/b/ x|sed -i.bak s/a/b/ x|sed -Ei s/a/b/ x|sed s/a/b/ x -i|sed --in-place s/a/b/ x|perl -i x.pl a|perl -pi x.pl
ruby -i x.rb|sort -o x a|sort -no x a|sort --output=x a|awk -i inplace {print} x|gawk -i inplace {print} x|yq -i .a=1 x
yq --inplace .a=1 x|xxd -r a b
git add .|git commit -m x|git checkout main|git reset --hard|git push|git branch new|git diff --output=x|git-lfs pull|git-foo
composer install|composer update|composer require a/b|composer remove a/b|composer req a/b|composer -d sub install
gem install x|gem i x|bundle|bundle install|bundle update|pipenv install|pdm add x|conda install x|conda env create
nuget install x|luarocks install x|mix deps.get|mix do deps.get, compile|dart pub get|cpan X|cpanm X|pip3.12 install x
pip install x|npm install|npm ci|python -m pip install x|python3.12 -m pip install x
timeout 5 rm x|nohup x|nice x|ionice x|setsid x|stdbuf -o0 x|chrt 1 x|taskset 1 x|flock a x|unshare x|nsenter x|chroot . x
setarch x|setpriv x|runuser x|gosu a x|strace x|ltrace x|time x|watch x|script a|parallel x|busybox rm x|toybox rm x
coreutils --coreutils-prog=rm x|systemd-run x|at now|batch|crontab -r|socat - -|ld.so x|ld-linux-x86-64.so.2 ./x
dash -c x|ash x|ksh x|mksh x|csh x|tcsh x|yash x|rbash x|nu x|xonsh x|elvish x|bash5 x
fd x -x rm|fd x -X rm|fd x --exec rm|fd -Hx rm|fdfind x -x rm|find . -delete
tool publish|tool deploy|tool --fix|tool --write|tool --fix=all|make deploy|eslint --fix .
gofmt -w x|shfmt -w x|clang-format -i x|clang-format-17 -i x|autopep8 -i x|autopep8 -ri .|yapf -i x|yapf -ir .
rubocop -a|rubocop -A|rubocop --autocorrect|php-cs-fixer fix|terraform fmt|terraform apply
gofmt -w=1 x|gofmt -w=t x|gofmt -w=T x|gofmt -w=true x|gofmt -w=TRUE x|gofmt -w=True x|gofmt --w=1 x|gofmt -l -w=1 x
gofmt -w=false -w x|gofmt -r a -w x|shfmt -w=1 x|shfmt -write x|shfmt --write=T x|shfmt -i 2 -w x|clang-format -i=1 x
clang-format x --i=true|terraform fmt -check=false|terraform fmt -check -check=0|terraform fmt x -check
gawk -iinplace {print} x|gawk --include=inplace {print} x|gawk --include inplace {print} x|gawk --inc=inplace {print} x
gawk -bi inplace {print} x|gawk -F : -v a=1 -i inplace {print} x|gawk -W include=inplace {print} x|gawk -f inplace -f p x
gawk -i /usr/share/awk/inplace.awk {print} x|gawk -f p.awk -i inplace x
just x|task x|uvx x|pipx x|pnpx x|bunx x|corepack x|svn commit|hg commit|fossil commit
"""
INLINE_CODE = """
python -c 1|python3 -c 1|python3.12 -c 1|python3.13t -Bc 1|pypy3 -c 1|node -e 1|nodejs -e 1|node18 -p 1
php -r 1;|php8.2 -r 1;|php -nr 1;|php -B 1|php -R 1|php -E 1|php --run 1|php -d a=1 -B 1
perl -e 1|perl -E 1|perl5.36 -E 1|perl -ne 1|perl -pe 1|perl -pi -e 1|perl -Ilib -lne 1|ruby -e 1|ruby -ne 1|ruby3.2 -ne 1
lua -e 1|lua5.4 -e 1|Rscript -e 1|julia -e 1|julia --eval=1|elixir -e 1|erl -noshell -eval 1|groovy -e 1|scala -e 1
swift -e 1|osascript -e 1|bun -e 1|bun --eval 1|bun --cwd a -e 1|bun run -e 1
"""


def commands(table: str) -> list[str]:
    return [command.strip() for line in table.strip().splitlines() for command in line.split("|")]


def request(command: str, execute: bool = True):
    program, *args = command.split()
    return policy.validate_request({"program": program, "args": args}, execute=execute)


def judge(command: str) -> "str | None":
    try:
        checked = request(command)
    except policy.CommandPolicyError as exc:
        return exc.code
    return DENIED if policy.execute_mode_refusal(checked) else None


def unlike(table: str, expected) -> dict:
    """The commands of ``table`` that are not answered with ``expected``."""
    return {command: answer for command in commands(table) if (answer := judge(command)) != expected}


def test_reads_tests_builds_and_unknown_programs_run():
    assert unlike(RUNS, None) == {}


def test_what_changes_files_packages_or_git_state_or_starts_another_program_is_refused():
    assert unlike(CHANGES, DENIED) == {}


def test_inline_code_is_refused_under_versioned_names_and_in_further_languages():
    assert unlike(INLINE_CODE, INLINE) == {}


@pytest.mark.parametrize("name", ["bash", "sh", "sudo", "env", "xargs", "curl", "docker", "apt"])
def test_a_blocked_program_keeps_its_own_code(name):
    assert judge(f"{name} x") == "chat_command_program_denied"


def test_edit_mode_keeps_its_fixed_list_and_the_inline_rules_it_had():
    with pytest.raises(policy.CommandPolicyError) as refused:
        request("curl x", execute=False)

    assert refused.value.code == "chat_command_program_denied"
    for command in ("perl -ne 1", "python3.12 -c 1", "bun -e 1", "timeout 5 rm x", "sed -i s/a/b/ x", "zz-newlang"):
        assert request(command, execute=False).program == command.split()[0]


@pytest.mark.skipif(os.name == "nt", reason="the fake programs are POSIX scripts")
def test_a_link_is_judged_by_the_file_it_leads_to(store, tmp_path):
    for name in ("rm", "dash", "just", "busybox", "node", "python3.12", "php8.2"):
        interaction_chat.fake_program(tmp_path, name)
    for name, target in {"remove": "rm", "newsh": "dash", "runner": "just", "ls": "busybox", "js": "node",
                         "python": "python3.12", "php": "php8.2"}.items():
        interaction_chat.link_program(tmp_path, name, target)

    def refused(command: str) -> bool:
        checked = request(command)
        assert policy.execute_mode_refusal(checked) is None, command
        resolved, _cwd, _path = policy.resolve(checked, tmp_path, execute=True)
        assert Path(resolved.executable).parent == (tmp_path / ".venv" / "bin").resolve(), command
        return policy.resolved_refusal(checked, resolved) is not None

    answers = {command: refused(command) for command in (
        "remove x", "newsh x", "runner x", "js -e 1", "js x.js", "ls", "python x.py --fix", "php -l index.php")}
    assert answers == {"remove x": True, "newsh x": True, "runner x": True, "js -e 1": True, "js x.js": False,
                       "ls": False, "python x.py --fix": False, "php -l index.php": False}


def test_the_screen_is_told_the_names_the_rules_refuse():
    view = policy.execute_mode_view()

    groups = {group["id"]: group["names"] for group in view["execute_groups"]}
    shown = [name for names in groups.values() for name in names]
    assert list(groups) == ["execute_files", "execute_run"]
    assert {"cp", "tee", "vim"} <= set(groups["execute_files"]) and {"dash", "timeout"} <= set(groups["execute_run"])
    assert len(shown) == len(set(shown)) and not set(shown) & selfcheck.DENIED
    assert [name for name in shown if judge(name) != DENIED] == []
    marks = view["execute_marks"]
    assert {name for name, mark in marks.items() if mark == "always_blocked"} == set(selfcheck.DENY_GROUPS["files"])
    assert {name: mark for name, mark in marks.items() if mark != "always_blocked"} == {
        "git": "read_only", "make": "always_runs", "npx": "always_runs"}


def test_the_guidance_no_longer_refuses_unknown_programs():
    texts = {"note": chat_mode.EXECUTE_MODE_NOTE}
    for locale in ("ko", "en", "ja"):
        page = json.loads((HELP / locale / "conversation" / "commands.json").read_text(encoding="utf-8"))
        texts[locale] = page["errors"]

    for name, text in texts.items():
        assert "chat_command_execute_mode_denied" in text and "sed -i" in text, name
        for old in ("unknown programs", "알 수 없는 프로그램", "未知のプログラム"):
            assert old not in text, name


def test_the_guidance_names_what_runs_although_it_is_on_the_deny_list():
    said = {"note": ("run although they are on it", "the administrator unblocked"),
            "ko": ("금지 목록에 있어도", "관리자가 목록에서 푼"),
            "en": ("run although they are on that list", "the administrator unblocked"),
            "ja": ("禁止リストにあっても", "管理者がリストで解除した")}
    texts = {"note": chat_mode.EXECUTE_MODE_NOTE}
    for locale in ("ko", "en", "ja"):
        page = json.loads((HELP / locale / "conversation" / "commands.json").read_text(encoding="utf-8"))
        texts[locale] = page["errors"]

    for name, words in said.items():
        assert [word for word in (*words, "npx", "make") if word not in texts[name]] == [], name
