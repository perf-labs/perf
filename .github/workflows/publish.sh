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

usage() {
    cat <<EOF
usage: $0 [--dry-run]

Build, validate and publish this package to PyPI.

  --dry-run    build and validate, but do not upload
  -h, --help   show this help
EOF
}

dry_run=0

for arg in "$@"; do
    case $arg in
        --dry-run) dry_run=1 ;;
        -h | --help)
            usage
            exit 0
            ;;
        *)
            echo "unknown option '$arg'" >&2
            usage >&2
            exit 1
            ;;
    esac
done

script_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
cd "$script_dir/../.."

work=$(mktemp -d)

cleanup() {
    local status=$?
    rm -rf -- "$work"
    if [ "$status" -eq 0 ]; then
        say "clean"
        rm -rf -- dist build src/*.egg-info
    else
        say "keeping dist, build and src/*.egg-info for inspection"
    fi
}
trap cleanup EXIT

say() {
    printf '==> %s\n' "$*"
}

die() {
    printf '\nFAIL: %s\n\n' "$1" >&2
    if [ -n "${2:-}" ] && [ -f "$2" ]; then
        tail -n 200 "$2" >&2
    fi
    exit 1
}

if ! python -c 'import build, twine' >/dev/null 2>&1; then
    die "python -m build and python -m twine are required (pip install build twine)"
fi

project=$(
    python - <<'PY'
import tomllib

with open("pyproject.toml", "rb") as f:
    project = tomllib.load(f)["project"]
print(project["name"], project["version"])
PY
) || die "could not read pyproject.toml"

read -r name version <<<"$project"
[ -n "$name" ] && [ -n "$version" ] || die "could not determine package name/version"
[[ $name =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ ]] || die "invalid package name '$name'"
[[ $version =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || die "invalid version '$version' (expected X.Y.Z)"

preflight() {
    local branch head remote_main remote_tag tag_commit

    say "preflight"
    branch=$(git symbolic-ref --short -q HEAD || true)
    branch=${branch:-detached HEAD}
    if [ "$dry_run" -eq 0 ] && [ "$branch" != main ] && [ "$branch" != "detached HEAD" ]; then
        die "must be on main (currently on $branch)"
    fi

    if [ -n "$(git status --porcelain)" ]; then
        git status --short >&2
        die "working tree is not clean"
    fi

    head=$(git rev-parse HEAD) || die "git rev-parse HEAD"
    git rev-parse -q --verify "refs/tags/v$version" >/dev/null ||
        die "tag v$version does not exist"
    tag_commit=$(git rev-parse "v$version^{commit}") || die "invalid tag v$version"
    [ "$tag_commit" = "$head" ] ||
        die "tag v$version points to $tag_commit, not HEAD ($head)"

    if [ "$dry_run" -eq 1 ]; then
        say "dry-run: skipping remote main/tag checks"
    else
        git fetch --quiet origin main || die "git fetch origin main"
        remote_main=$(git rev-parse origin/main) || die "cannot resolve origin/main"
        [ "$head" = "$remote_main" ] ||
            die "HEAD ($head) is not origin/main ($remote_main); push or pull first"

        remote_tag=$(git ls-remote origin "refs/tags/v$version^{}" | awk 'NR == 1 { print $1 }') ||
            die "git ls-remote origin"
        if [ -z "$remote_tag" ]; then
            remote_tag=$(git ls-remote origin "refs/tags/v$version" | awk 'NR == 1 { print $1 }') ||
                die "git ls-remote origin"
        fi
        [ "$remote_tag" = "$head" ] ||
            die "origin tag v$version does not point to HEAD ($head)"
    fi

    say "releasing $name $version @ $(git rev-parse --short HEAD) on $branch"
}

check_registries() {
    say "registry preflight"
    python - "$name" "$version" <<'PY'
import json
import sys
import urllib.error
import urllib.request

name, version = sys.argv[1:]
url = f"https://pypi.org/pypi/{name}/json"
try:
    with urllib.request.urlopen(url, timeout=15) as response:
        data = json.load(response)
except urllib.error.HTTPError as exc:
    if exc.code == 404:
        print(f"PyPI: {name} is not registered yet")
        sys.exit(0)
    raise SystemExit(f"error: PyPI lookup failed: HTTP {exc.code}")
except OSError as exc:
    raise SystemExit(f"error: PyPI lookup failed: {exc}")

if version in data.get("releases", {}):
    raise SystemExit(
        f"error: PyPI already has {name} {version}; bump the version before publishing"
    )
print(f"PyPI: {name} {version} is available")
PY
}

check_proofs() {
    local proof
    say "proofs"
    : >"$work/proofs.log"
    for proof in proofs/x86_64/*.lean; do
        lean-runtime check "$proof" >>"$work/proofs.log" 2>&1 ||
            die "proofs" "$work/proofs.log"
    done
}

build_packages() {
    local expected
    local -a artifacts wheels sdists

    say "clean"
    rm -rf -- dist build src/*.egg-info

    say "build"
    python -m build --outdir dist >"$work/build.log" 2>&1 ||
        die "python -m build failed" "$work/build.log"

    mapfile -t artifacts < <(find dist -maxdepth 1 -type f -print | sort)
    mapfile -t wheels < <(find dist -maxdepth 1 -type f -name '*.whl' -print | sort)
    mapfile -t sdists < <(find dist -maxdepth 1 -type f -name '*.tar.gz' -print | sort)

    [ "${#artifacts[@]}" -eq 2 ] ||
        die "expected exactly two artifacts, found ${#artifacts[@]}: ${artifacts[*]:-none}"
    [ "${#wheels[@]}" -eq 1 ] || die "expected exactly one wheel, found ${#wheels[@]}"
    [ "${#sdists[@]}" -eq 1 ] || die "expected exactly one sdist, found ${#sdists[@]}"

    wheel=${wheels[0]}
    sdist=${sdists[0]}
    expected=${name,,}
    expected=${expected//-/_}
    expected=${expected//./_}-$version

    case $(basename "$sdist") in
        "$expected.tar.gz") ;;
        *) die "unexpected sdist name '$(basename "$sdist")' (expected $expected.tar.gz)" ;;
    esac
    case $(basename "$wheel") in
        "$expected"-*.whl) ;;
        *) die "unexpected wheel name '$(basename "$wheel")' (expected $expected-*.whl)" ;;
    esac

    say "twine check"
    python -m twine check --strict "$sdist" "$wheel" || die "twine check failed"

    say "artifact check"
    python - "$wheel" "$sdist" "$name" "$version" <<'PY'
import email
import sys
import tarfile
import zipfile

wheel_path, sdist_path, name, version = sys.argv[1:]


def expect_metadata(message, label):
    if message["Name"] != name:
        raise SystemExit(
            f"error: {label} name is {message['Name']!r}, expected {name!r}"
        )
    if message["Version"] != version:
        raise SystemExit(
            f"error: {label} version is {message['Version']!r}, expected {version!r}"
        )


with zipfile.ZipFile(wheel_path) as archive:
    names = archive.namelist()
    metadata = next(
        (entry for entry in names if entry.endswith(".dist-info/METADATA")), None
    )
    if metadata is None:
        raise SystemExit("error: wheel has no METADATA file")
    expect_metadata(email.message_from_bytes(archive.read(metadata)), "wheel")

    if "perf/__init__.py" not in names:
        raise SystemExit("error: wheel does not contain perf/__init__.py")
    if not any(
        entry.endswith("/LICENSE")
        or entry.endswith("/LICENSE.md")
        or entry == "LICENSE"
        or entry == "LICENSE.md"
        for entry in names
    ):
        raise SystemExit("error: wheel does not contain the license file")

    unexpected = [
        entry
        for entry in names
        if "__pycache__" in entry
        or entry.endswith(".pyc")
        or entry.startswith("tests/")
        or entry.startswith(".coverage")
        or entry.startswith(".perf/")
    ]
    if unexpected:
        raise SystemExit(
            "error: wheel contains unexpected files: " + ", ".join(unexpected[:5])
        )

with tarfile.open(sdist_path) as archive:
    pkg_info = next(
        (member for member in archive.getmembers() if member.name.endswith("/PKG-INFO")),
        None,
    )
    if pkg_info is None:
        raise SystemExit("error: sdist has no PKG-INFO file")
    handle = archive.extractfile(pkg_info)
    if handle is None:
        raise SystemExit("error: cannot read sdist PKG-INFO")
    expect_metadata(email.message_from_bytes(handle.read()), "sdist")

print(f"wheel: {wheel_path}")
print(f"sdist: {sdist_path}")
PY
}

twine_upload() {
    local repository=$1
    local args=(python -m twine upload --disable-progress-bar --repository "$repository")

    if [ -n "${CI:-}" ] || [ ! -t 0 ]; then
        args+=(--non-interactive)
    fi
    "${args[@]}" "$sdist" "$wheel"
}

verify_index() {
    local label=$1 base=$2

    say "verify $label"
    python - "$label" "$base" "$name" "$version" "$sdist" "$wheel" <<'PY'
import hashlib
import json
import sys
import time
import urllib.error
import urllib.request

label, base, name, version, *paths = sys.argv[1:]
expected = {}
for path in paths:
    with open(path, "rb") as f:
        expected[path.rsplit("/", 1)[-1]] = hashlib.sha256(f.read()).hexdigest()

url = f"{base}/pypi/{name}/{version}/json"
last_error = None
for _ in range(12):
    try:
        with urllib.request.urlopen(url, timeout=15) as response:
            data = json.load(response)
    except urllib.error.HTTPError as exc:
        if exc.code != 404:
            raise SystemExit(f"error: {label} lookup failed: HTTP {exc.code}")
        last_error = "HTTP 404"
    except OSError as exc:
        last_error = str(exc)
    else:
        published = {
            entry["filename"]: entry.get("digests", {}).get("sha256")
            for entry in data.get("urls", [])
        }
        missing = [filename for filename in expected if filename not in published]
        mismatched = [
            filename
            for filename, digest in expected.items()
            if filename in published and published[filename] != digest
        ]
        if not missing and not mismatched:
            print(f"{label}: verified {', '.join(expected)}")
            break
        problems = []
        if missing:
            problems.append("missing " + ", ".join(missing))
        if mismatched:
            problems.append("sha256 mismatch " + ", ".join(mismatched))
        last_error = "; ".join(problems)
    time.sleep(5)
else:
    raise SystemExit(
        f"error: {label} did not expose {name} {version}: {last_error or 'not found'}"
    )
PY
}

preflight
check_registries
check_proofs
build_packages

if [ "$dry_run" -eq 1 ]; then
    say "dry-run complete"
    exit 0
fi

say "upload PyPI"
twine_upload pypi || die "twine upload (PyPI)"
verify_index PyPI https://pypi.org
say "published $name $version"
