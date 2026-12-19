#!/usr/bin/env bash
set -euo pipefail

python prepare_webhooks.py
python update.py
python compare_data.py

commit_if_changed() {
    local fname="$1"
    local message="$2"

    git add -- "$fname"
    if ! git diff --cached --quiet -- "$fname"; then
        git commit -m "$message" -- "$fname"
    fi
}

commit_if_changed data/android.json "fixup! 🤖 Update JSON data for Android"
commit_if_changed data/ios.json "fixup! 🍏 Update JSON data for iOS"
commit_if_changed data/mobile_data.json "fixup! 🗃️ Update JSON data snapshot"

git push
