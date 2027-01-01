#!/bin/sh
# Builds the program with the copied rules, as ./jyt-core
set -eu
export PATH="$HOME/.blood/bin:$PATH" BLOOD_CPU=generic
cd "$(dirname "$0")/core"
blood pkg lock && blood build --target x86_64-unknown-linux-musl -o ../jyt-core
