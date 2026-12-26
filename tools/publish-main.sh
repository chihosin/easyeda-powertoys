#!/usr/bin/env bash
# Publish only a verified archive. This job only checks out this script.
set -euo pipefail
tag=main-builds
[[ "$GITHUB_REPOSITORY" == chihosin/easyeda-powertoys && "$GITHUB_EVENT_NAME" == workflow_run && "$GITHUB_REF" == refs/heads/main ]]
# A retry of just this job still has the snapshot from the original attempt.
files=(main-*.zip)
[[ ${#files[@]} == 1 ]]
file=${files[0]}
LABEL=${file%.zip}
[[ "$LABEL" =~ ^main-$GITHUB_RUN_NUMBER-([1-9][0-9]*)-$SOURCE_SHA$ ]]
attempt=${BASH_REMATCH[1]}
(( attempt <= GITHUB_RUN_ATTEMPT ))
digest=$(sha256sum "$file" | cut -d' ' -f1)
check_head() {
    local tip
    tip=$(gh api "repos/$GH_REPO/commits/main" --jq .sha)
    if [[ "$tip" != "$SOURCE_SHA" ]]; then
        echo "Superseded by another main push."
        exit 0
    fi
}
check_head
if ! gh release view "$tag" --json tagName >/dev/null 2>&1; then
    gh release create "$tag" --target "$SOURCE_SHA" --prerelease --latest=false \
        --title "Main builds" --notes "Preparing the first Main build."
fi
gh release view "$tag" --json isPrerelease,isDraft | jq -e '.isPrerelease and (.isDraft | not)'
if ! gh release view "$tag" --json assets --jq '.assets[].name' | grep -Fx "$file"; then
    gh release upload "$tag" "$file"
fi
gh release download "$tag" --pattern "$file" --dir verify
cmp "$file" "verify/$file"
check_head
# Keep the index in a separate history. A normal push rejects concurrent writers.
publish_index() {
    git init -q -b channels index
    local here=$PWD
    cd index
    git remote add origin "https://github.com/$GH_REPO.git"
    git config credential.helper '!gh auth git-credential'
    if [[ -n "$(git ls-remote --heads origin refs/heads/channels)" ]]; then
        git fetch -q --depth=1 origin refs/heads/channels
        git reset --soft FETCH_HEAD
        git read-tree HEAD
        if git cat-file -e HEAD:main.json; then
            previous=$(git show HEAD:main.json | jq -er .id)
            [[ "$previous" =~ ^main-([1-9][0-9]*)-([1-9][0-9]*)-[0-9a-f]{40}$ ]]
            if (( BASH_REMATCH[1] > GITHUB_RUN_NUMBER ||
                  (BASH_REMATCH[1] == GITHUB_RUN_NUMBER && BASH_REMATCH[2] > attempt) )); then
                echo "A newer Main build is already published."
                exit 0
            fi
        fi
    fi
    jq -n --arg id "$LABEL" --arg sha256 "$digest" '{schema:1, $id, $sha256}' > main.json
    git add main.json
    if ! git diff --cached --quiet; then
        git -c user.name='github-actions[bot]' -c user.email='41898282+github-actions[bot]@users.noreply.github.com' \
            commit -qm "Publish $LABEL"
        check_head
        git push origin HEAD:refs/heads/channels
    fi
    cd "$here"
}
publish_index
# Keep the release marker available to 0.5.3 managers.
cat > notes.md <<EOF
Development builds from [main](https://github.com/$GH_REPO/tree/main). Use a stable release for production work.
The tag marks the start of this channel. Use the ZIP below for the linked commit. The automatic source archives refer to the original tag.

Current build [$LABEL](https://github.com/$GH_REPO/commit/$SOURCE_SHA) · [CI](https://github.com/$GH_REPO/actions/runs/$GITHUB_RUN_ID)

From a managed installation of 0.5.3 or later, run \`easyeda-powertoys upgrade --channel main\`.
Return with \`easyeda-powertoys upgrade --channel stable\`. Restart agent sessions after switching.

<!-- main: $LABEL $digest -->
EOF
gh release edit "$tag" --prerelease --latest=false --notes-file notes.md
# Keep five previous downloads available for clients that have just read the index.
gh release view "$tag" --json assets --jq '.assets[].name' |
    grep -E '^main-[0-9]+-[0-9]+-[0-9a-f]{40}\.zip$' | sort -t- -k2,2nr -k3,3nr |
    tail -n +7 | while read -r old; do
        if [[ "$old" != "$file" ]]; then gh release delete-asset "$tag" "$old" --yes; fi
    done
