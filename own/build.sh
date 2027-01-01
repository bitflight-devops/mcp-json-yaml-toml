#!/bin/sh
# Builds the experiment beside this file, as scripts/build_core.sh of the repository does for Linux
set -eu
export PATH="$HOME/.blood/bin:$PATH" BLOOD_CPU=generic
cd "$(dirname "$0")/blood"
blood build --target x86_64-unknown-linux-musl -o ../jyt-core
