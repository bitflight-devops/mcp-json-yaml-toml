#!/bin/sh
# Builds jyt-core for this system, where the package and its tests look for it.
set -eu

cd "$(dirname "$0")/../blood"
program=../packages/mcp_json_yaml_toml/binaries/jyt-core
mkdir -p "$(dirname "${program}")"

# Without this, the program needs a processor as new as the one that builds it
export BLOOD_CPU=generic
if [ "$(uname -s)" = Linux ]; then
    # Needs no C library from the system, so one file runs on every distribution
    blood build --target "$(uname -m)-unknown-linux-musl" -o "${program}"
else
    blood build -o "${program}"
fi

outline=$(echo '[[{"a":1}],[]]' | "${program}" outline)
[ "${outline}" = '{"text":".  object, 1x, 7 chars\n.a  number, 1x, 1 chars, values: 1","deeper":null}' ] || {
    echo "jyt-core gave a wrong outline: ${outline}" >&2
    exit 1
}
