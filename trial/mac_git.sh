#!/bin/bash
# Shows what Git says if the server of a repository on this computer fails and leaves a program behind
W=$(mktemp -d); export HOME=$W GIT_CONFIG_NOSYSTEM=1
cd "$W" && git init -q r && cd r && git config user.name t && git config user.email t@example.org && echo a > a && git add a && git commit -qm x
cat > "$W/.gitconfig" <<X
[uploadpack]
	allowFilter = true
	packObjectsHook = "(cd '$W' && (for i in \`seq 100\`; do echo >> alive; sleep 0.05; done) > /dev/null 2>&1 & sleep 0.2; echo no route >&2; false) &&"
X
cd "$W" && git init -q --bare t
for i in 1 2 3 4; do git --git-dir=t fetch -q --depth=1 --filter=blob:none "file://$W/r" HEAD 2>&1; echo "=> $?"; done
echo "--- files that are there only for a moment after a commit:"
for i in 1 2 3 4 5; do
    rm -rf "$W/p" && git init -q "$W/p" && cd "$W/p" && echo a > a && git add a && git -c user.name=t -c user.email=t@example.org commit -qm x
    find .git -type f | sort > "$W/now"; sleep 1; find .git -type f | sort > "$W/later"; diff "$W/now" "$W/later"
done
echo "--- the same with maintenance.auto=false:"
for i in 1 2 3 4 5; do
    rm -rf "$W/p" && git init -q "$W/p" && cd "$W/p" && echo a > a && git add a && git -c maintenance.auto=false -c user.name=t -c user.email=t@example.org commit -qm x
    find .git -type f | sort > "$W/now"; sleep 1; find .git -type f | sort > "$W/later"; diff "$W/now" "$W/later"
done
true
