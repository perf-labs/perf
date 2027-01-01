#!/bin/bash
#
# The MIT License (MIT)
#
# Copyright (c) 2026 Kris Jusiak <kris@jusiak.net>
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in all
# copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.

set -euo pipefail

dry_run=0
args=()

for arg in "$@"; do
    case $arg in
        --dry-run) dry_run=1 ;;
        -*) echo "unknown option '$arg'" >&2; exit 1 ;;
        *) args+=("$arg") ;;
    esac
done

[ ${#args[@]} -eq 1 ] || {
    echo "usage: $0 [--dry-run] major|minor|patch" >&2
    exit 1
}

part=${args[0]}
case $part in
    major | minor | patch) ;;
    *)
        echo "invalid part '${args[0]}' (expected major|minor|patch)" >&2
        exit 1
        ;;
esac

script_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
cd "$script_dir/../.."

current=$(python -c 'import tomllib; print(tomllib.load(open("pyproject.toml", "rb"))["project"]["version"])') || {
    echo "could not read version from pyproject.toml" >&2
    exit 1
}
[[ $current =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || {
    echo "invalid version '$current' in pyproject.toml (expected X.Y.Z)" >&2
    exit 1
}

IFS=. read -r cur_major cur_minor cur_patch <<<"$current"
case $part in
    major)
        version="$((cur_major + 1)).0.0"
        ;;
    minor)
        version="$cur_major.$((cur_minor + 1)).0"
        ;;
    patch)
        version="$cur_major.$cur_minor.$((cur_patch + 1))"
        ;;
esac

work=$(mktemp -d)
readonly part current version script_dir work dry_run
released=0
cleaned=0
sudo_keepalive=
trap 'rm -rf "$work"' EXIT

say() {
    printf '==> %s\n' "$*"
}

die() {
    printf '\nFAIL: %s\n\n' "$1" >&2
    if [ -n "${2:-}" ]; then
        tail -n 200 "$2" >&2
    fi
    exit 1
}

run() {
    local name=$1 log=$2
    shift 2
    say "$name"
    "$@" >"$work/$log" 2>&1 || die "$name" "$work/$log"
}

repo_url() {
    local url
    url=$(git config --get remote.origin.url 2>/dev/null || true)
    case $url in
        git@github.com:*) url="https://github.com/${url#git@github.com:}" ;;
        ssh://git@github.com/*) url="https://github.com/${url#ssh://git@github.com/}" ;;
        git://github.com/*) url="https://github.com/${url#git://github.com/}" ;;
        https://github.com/* | http://github.com/*) ;;
        *) url="https://github.com/perf-labs/perf" ;;
    esac
    url=${url%.git}
    printf '%s' "${url%/}"
}

try_it_online() {
    grep -m 1 -o '\[!\[Try it online\]([^)]*)\]([^)]*)' README.md || true
}

authenticate_sudo() {
    [ "$(id -u)" -eq 0 ] && return 0
    command -v sudo >/dev/null 2>&1 || return 0

    say "sudo"
    sudo -v || die "sudo authentication"

    (
        while sleep 60; do
            sudo -n true 2>/dev/null || exit 0
        done
    ) &
    sudo_keepalive=$!
}

stop_sudo() {
    if [ -n "${sudo_keepalive:-}" ]; then
        kill "$sudo_keepalive" 2>/dev/null || true
        wait "$sudo_keepalive" 2>/dev/null || true
        sudo_keepalive=
    fi
}

snapshot_tree() {
    find . -mindepth 1 -path ./.git -prune -o -print0 | sort -z >"$work/tree.before"
}

cleanup_tree() {
    local path
    [ -f "$work/tree.before" ] || return 0

    say "cleanup"
    find . -mindepth 1 -path ./.git -prune -o -print0 | sort -z >"$work/tree.after"
    while IFS= read -r -d '' path; do
        [ -e "$path" ] || [ -L "$path" ] || continue
        if [ -d "$path" ]; then
            if [ -z "$(git ls-files -- "$path" 2>/dev/null)" ]; then
                rm -rf -- "$path" || say "warning: cannot remove $path"
            fi
            continue
        fi
        if [ -z "$(git ls-files -- "$path" 2>/dev/null)" ]; then
            rm -f -- "$path" || say "warning: cannot remove $path"
        fi
    done < <(comm -z -13 "$work/tree.before" "$work/tree.after")
}

cleanup() {
    [ "$cleaned" -eq 0 ] || return 0
    cleaned=1
    cleanup_tree
    rm -rf "$work"
}

preflight() {
    local branch prev_tag remote_tag

    say "preflight"
    branch=$(git symbolic-ref --short -q HEAD || echo "detached HEAD")
    say "releasing v$version ($part bump from $current) from $branch @ $(git rev-parse --short HEAD)"
    if [ "$dry_run" -eq 1 ]; then
        say "dry-run: keeping the commit and tag local (no push or GitHub release)"
    fi

    if [ -n "$(git status --porcelain)" ]; then
        git status --short >&2
        die "working tree is not clean; commit or stash changes first"
    fi

    if git rev-parse -q --verify "refs/tags/v$version" >/dev/null; then
        die "tag v$version already exists; pick a new version or delete the tag"
    fi

    if [ "$dry_run" -eq 0 ]; then
        git fetch --quiet origin main || die "git fetch origin main"

        remote_tag=$(git ls-remote origin "refs/tags/v$version") || die "git ls-remote origin"
        if [ -n "$remote_tag" ]; then
            die "tag v$version already exists on origin"
        fi

        if ! git merge-base --is-ancestor FETCH_HEAD HEAD; then
            die "HEAD does not contain origin/main; rebase onto origin/main before releasing"
        fi

        if ! gh auth status >"$work/gh-auth" 2>&1; then
            die "gh is not authenticated; run 'gh auth login'" "$work/gh-auth"
        fi
    fi

    prev_tag=$(git describe --tags --abbrev=0) || die "git describe --tags --abbrev=0"
    git log "$prev_tag"..HEAD --pretty=format:'- %s (%h)' >"$work/changelog"
}

collect_examples() {
    python - "$version" "$(repo_url)" "$work/examples.json" "$work/examples" <<'PY'
import json
import sys
from pathlib import Path

version, repo, results_path, output_path = sys.argv[1:5]
try:
    with Path(results_path).open(encoding="utf-8") as file:
        results = json.load(file)
except (OSError, json.JSONDecodeError) as error:
    raise SystemExit(f"cannot read examples lit results: {error}") from error

labels = {
    "PASS": "pass",
    "FLAKYPASS": "pass",
    "UNSUPPORTED": "unsupported",
    "XFAIL": "expected failure",
}
statuses = {}
for test in results.get("tests", []):
    code = test.get("code", "")
    rel = test.get("name", "").split(" :: ", 1)[-1]
    statuses[f"examples/{rel}"] = labels.get(code, "fail" if code else "unknown")

suffixes = {".c", ".cpp", ".rs", ".s"}
examples = sorted(
    str(path)
    for path in Path("examples").rglob("*")
    if path.is_file() and not path.is_symlink() and path.suffix in suffixes
)
lines = []
for example in examples:
    status = statuses.get(example, "unknown")
    lines.append(f"- [{example}]({repo}/blob/v{version}/{example}): {status}")
Path(output_path).write_text(
    "\n".join(lines) + ("\n" if lines else ""), encoding="utf-8"
)
PY
}

execute_system() {
    run "system info" system-info perf system info
    run "system info -e cpu,core,L1d" system-info-columns \
        perf system info -e cpu,core,L1d
    grep -q 'cpu.*core.*L1d' "$work/system-info-columns" ||
        die "system info -e cpu,core,L1d" "$work/system-info-columns"
    run "system tune latency --dry-run" system-tune-latency \
        perf system tune --profile=latency --profile.aslr=true --profile.cpu_frequency=max --dry-run
    run "system tune throughput --dry-run" system-tune-throughput \
        perf system tune --profile=throughput --dry-run
    run "system tune" system-tune perf system tune
    run "system status" system-status perf system status
    say "system test"
    if ! perf system test >"$work/system-test" 2>&1; then
        printf 'WARN: system test failed (allowed)\n' | tee -a "$work/system-test" >&2
    fi
}

execute_notebooks() {
    local notebook
    : >"$work/notebooks"
    while IFS= read -r -d '' notebook; do
        say "notebook $notebook"
        if ! python -m papermill "$notebook" "$notebook" >"$work/notebook" 2>&1; then
            die "notebook $notebook" "$work/notebook"
        fi
        printf -- '- [%s](%s/blob/v%s/%s): pass\n' \
            "$notebook" "$(repo_url)" "$version" "$notebook" >>"$work/notebooks"
    done < <(find studies -name '*.ipynb' -not -path '*/.ipynb_checkpoints/*' -print0 | sort -z)
}

write_report() {
    local pytest_summary coverage_summary repo tree blob

    pytest_summary=$(tail -n 1 "$work/pytest" 2>/dev/null || true)
    coverage_summary=$(awk '/^TOTAL/ { print $NF; exit }' "$work/coverage" 2>/dev/null || true)
    repo=$(repo_url)
    tree="$repo/tree/v$version"
    blob="$repo/blob/v$version"

    {
        printf '### checks\n\n- ruff check: pass\n- ruff format: pass\n- pylint: pass\n- pip-audit: pass\n\n'
        printf '### tests\n\n- [pytest](%s/tests): %s\n' \
            "$tree" "${pytest_summary:-n/a}"
        printf -- '- [coverage](%s/tests/README.md): %s\n' \
            "$blob" "${coverage_summary:-n/a}"
        printf -- '- [lit](%s/tests/x86_64): pass\n\n' "$tree"
        printf '### examples\n\n'
        if [ -s "$work/examples" ]; then
            cat "$work/examples"
        else
            echo "n/a"
        fi
        printf '\n### notebooks\n\n'
        if [ -s "$work/notebooks" ]; then
            cat "$work/notebooks"
        else
            echo "n/a"
        fi
        printf '\n---\n'
        printf '\n### perf system info\n\n'
        cat "$work/system-info" 2>/dev/null || true
        printf '\n### perf system status\n\n'
        cat "$work/system-status" 2>/dev/null || true
        printf '\n### perf system test\n\n'
        cat "$work/system-test" 2>/dev/null || true
        printf '\n### audit\n\n'
        cat "$work/audit" 2>/dev/null || true
        printf '\n### licenses\n\n'
        cat "$work/license" 2>/dev/null || true
    } >"$work/report"
}

commit_release() {
    say "commit v$version"
    sed -i -E "s/^version = \"[^\"]*\"/version = \"$version\"/" pyproject.toml
    if ! grep -qx "version = \"$version\"" pyproject.toml; then
        die "could not set version = \"$version\" in pyproject.toml"
    fi

    git add -A -- studies
    if git diff --quiet HEAD -- pyproject.toml studies; then
        die "nothing to release; pyproject.toml and studies are unchanged"
    fi

    { printf ':arrow_up: v%s\n\n' "$version"; cat "$work/report"; } >"$work/message"
    git commit -F "$work/message" pyproject.toml studies || die "git commit"
    git tag -a "v$version" -m ":arrow_up: v$version" || die "git tag v$version"
}

push_release() {
    local remote_main remote_tag

    say "push v$version"
    if ! git push --atomic origin HEAD:main "v$version"; then
        printf 'release commit %s and tag v%s are only local; retry with:\n  git push --atomic origin HEAD:main v%s\n' \
            "$(git rev-parse --short HEAD)" "$version" "$version" >&2
        die "git push --atomic origin HEAD:main v$version"
    fi

    remote_main=$(git ls-remote origin refs/heads/main | awk '{ print $1 }') ||
        die "git ls-remote origin refs/heads/main"
    if [ "$remote_main" != "$(git rev-parse HEAD)" ]; then
        die "origin/main was not updated to $(git rev-parse --short HEAD)"
    fi

    remote_tag=$(git ls-remote origin "refs/tags/v$version" | awk '{ print $1 }') ||
        die "git ls-remote origin refs/tags/v$version"
    if [ -z "$remote_tag" ]; then
        die "tag v$version was not pushed to origin"
    fi

    say "pushed $(git rev-parse --short HEAD) to origin/main"
}

github_release() {
    local repo tree blob online

    say "github release v$version"
    repo=$(repo_url)
    tree="$repo/tree/v$version"
    blob="$repo/blob/v$version"
    online=$(try_it_online)
    {
        if [ -n "$online" ]; then
            printf '%s\n\n' "$online"
        fi
        printf '### install\n\n'
        printf '```sh\npip install perf-labs==%s\n```\n\n' "$version"
        printf '### docs\n\n'
        printf -- '- [Overview](%s/README.md) · [CLI](%s/bin/README.md) · [API](%s/src/README.md) · [Lib](%s/lib) · [Tutorial](%s/TUTORIAL.md) · [Skills](%s/skills/README.md)\n\n' \
            "$tree" "$tree" "$blob" "$tree" "$blob" "$blob"
        printf '### changes\n\n'
        if [ -s "$work/changelog" ]; then
            cat "$work/changelog"
        else
            echo "n/a"
        fi
        printf '\n\n'
        cat "$work/report"
    } >"$work/notes"
    if ! gh release create "v$version" --title "v$version" --verify-tag --notes-file "$work/notes"; then
        printf 'commit and tag are pushed; create the release with:\n  gh release create v%s --title v%s --notes-file <notes>\n' \
            "$version" "$version" >&2
        die "gh release create v$version"
    fi
}

rollback() {
    local status=$?
    stop_sudo
    if [ "$status" -ne 0 ] && [ "${released:-0}" -eq 0 ]; then
        git checkout -- pyproject.toml studies 2>/dev/null || true
    fi
    cleanup
}

preflight
trap rollback EXIT

authenticate_sudo
snapshot_tree

run "ruff check" ruff-check python -m ruff check src tests bin
run "ruff format" ruff-format python -m ruff format --check src tests bin
run "pylint" pylint python -m pylint src tests bin/perf-* bin/x86_64/perf-system-test
run "pytest" pytest python -m pytest --cov -q
run "coverage" coverage python -m coverage report
run "coverage json" coverage-json python -m coverage json --fail-under=90
run "lit" lit lit -v -j2 --timeout 600 tests/x86_64
run "examples" examples lit -v -j2 --timeout 600 -o "$work/examples.json" examples
collect_examples
execute_system
say "audit"
if ! "$script_dir/audit.sh" >"$work/audit" 2>"$work/audit-log"; then
    cat "$work/audit" >&2
    die "audit" "$work/audit-log"
fi
say "license"
"$script_dir/license.sh" >"$work/license" 2>"$work/license-log" ||
    die "license" "$work/license-log"
say "notebooks"
execute_notebooks
write_report
commit_release
cleanup_tree
run "publish --dry-run" publish-dry-run "$script_dir/publish.sh" --dry-run

if [ "$dry_run" -eq 1 ]; then
    released=1
    cleanup
    say "dry-run complete: commit $(git rev-parse --short HEAD) and tag v$version are local"
    printf 'push with:\n  git push --atomic origin HEAD:main v%s\n' "$version"
    exit 0
fi

push_release
released=1
github_release
cleanup
say "released v$version"
