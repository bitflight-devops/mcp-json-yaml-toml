#!/bin/sh
# Packs the MCPB bundle that installs one version of the package: pack_bundle.sh VERSION FILE
set -eu

version=$1
file=$2
folder=$(mktemp -d)
trap 'rm -rf "${folder}"' EXIT

cd "$(dirname "$0")/../bundle"
cp icon.png pyproject.toml server.py "${folder}"
jq --arg version "${version}" '.version = $version' manifest.json >"${folder}/manifest.json"
uv add --quiet --frozen --project "${folder}" "mcp-json-yaml-toml==${version}"
npx -y @anthropic-ai/mcpb pack "${folder}" "${file}"
