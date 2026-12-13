#!/usr/bin/env bash
# Push backend/ to a Hugging Face Docker Space. Needs HF_TOKEN (write) and HF_SPACE=user/space.
set -euo pipefail
: "${HF_TOKEN:?set HF_TOKEN}"; : "${HF_SPACE:?set HF_SPACE, e.g. arinsrini/verigraph-api}"
root="$(cd "$(dirname "$0")/../.." && pwd)"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
git clone --depth 1 "https://user:${HF_TOKEN}@huggingface.co/spaces/${HF_SPACE}" "$work/space"
rsync -a --delete --exclude '.git' --exclude '.venv' --exclude 'data/index' --exclude 'tests' \
  --exclude '__pycache__' "$root/backend/" "$work/space/"
cp "$root/deploy/hf-space/README.md" "$work/space/README.md"
cd "$work/space"
git add -A
git -c user.name="verigraph-deploy" -c user.email="deploy@users.noreply.huggingface.co" \
  commit -qm "Deploy $(git -C "$root" rev-parse --short HEAD)" || { echo "nothing to deploy"; exit 0; }
git push -q origin HEAD:main
echo "pushed to https://huggingface.co/spaces/${HF_SPACE}"
