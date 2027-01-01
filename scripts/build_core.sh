#!/bin/sh
# Builds jyt-core where the package and its tests look for it.
#
# Builds for this system, or for the target that the first argument names. Blood has no compiler that
# runs on an Intel Mac, so a Mac with Apple silicon builds for it: x86_64-apple-darwin.
set -eu

target=${1:-}
cd "$(dirname "$0")/../blood"
program=../packages/mcp_json_yaml_toml/binaries/jyt-core
mkdir -p "$(dirname "${program}")"

case "$(uname -s)" in
    # Needs no C library from the system, so one file runs on every distribution
    Linux) target=${target:-$(uname -m)-unknown-linux-musl} ;;
    MINGW*) program=${program}.exe ;;
    *) ;;
esac

# Without this, the program needs a processor as new as the one that builds it
export BLOOD_CPU=generic
if [ -n "${target}" ]; then
    blood build --target "${target}" -o "${program}"
else
    blood build -o "${program}"
fi

example=$(mktemp -d)
echo 'a = 1' >"${example}/a.toml"
outline=$("${program}" outline "${example}/a.toml" --key a)
rm -r "${example}"
[ "${outline}" = '{"text":".a  number, 1x: 1\n","page":1,"pages":1,"notes":[],"schema_named":null}' ] || {
    echo "jyt-core gave a wrong outline: ${outline}" >&2
    exit 1
}

# The machine that builds has the Visual C++ runtime. Not every computer with Windows does
runtime=$(grep -aoiE 'vcruntime[0-9_]*\.dll|ucrtbase\.dll|api-ms-win-crt-[a-z0-9-]*' "${program}" | sort -u)
[ -z "${runtime}" ] || {
    echo "jyt-core does not start without: ${runtime}" >&2
    exit 1
}
