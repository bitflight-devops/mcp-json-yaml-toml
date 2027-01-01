#!/bin/sh
# The runner of the official tests gives only a file
exec "$(dirname "$0")/jyt-core" suite "$1"
