#!/usr/bin/env bash
# Copies the skill for writing Blood into .agents/skills/blood, from the version that blood/package.blood pins.
set -euo pipefail

cd "$(dirname "$0")/.."
version=$(sed -n 's/^ *toolchain: "\(.*\)"$/\1/p' blood/package.blood)
source="blood-${version}"
new=$(mktemp -d)
trap 'rm -rf "${new}"' EXIT

curl -fsSL "https://codeload.github.com/anomalyco/blood/tar.gz/refs/tags/v${version}" |
    tar -xz -C "${new}" "${source}/skills/blood" "${source}/LICENSE"
mv "${new}/${source}/LICENSE" "${new}/${source}/skills/blood/LICENSE"
rm -rf .agents/skills/blood
mkdir -p .agents/skills
mv "${new}/${source}/skills/blood" .agents/skills/blood
