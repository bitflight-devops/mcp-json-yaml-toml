#!/bin/bash
# Shows which files of a repository are there only for a moment after a commit
W=$(mktemp -d); export HOME=$W GIT_CONFIG_NOSYSTEM=1
for auto in true false; do
    echo "--- maintenance.auto=$auto"
    for i in $(seq 40); do
        rm -rf "$W/p" && git init -q "$W/p" && cd "$W/p" && echo a > a && git add a
        git -c maintenance.auto=$auto -c user.name=t -c user.email=t@example.org commit -qm x
        for j in 1 2 3 4 5; do find .git -type f; done | sort -u > "$W/now"
        sleep 0.3; find .git -type f | sort > "$W/later"; diff "$W/now" "$W/later"
    done | sort | uniq -c
done
true
