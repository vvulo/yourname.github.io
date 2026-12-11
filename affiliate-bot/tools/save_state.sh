#!/usr/bin/env bash
# 変更があればコミットして push する。push が競合したら取り込み直して数回やり直す。
#   tools/save_state.sh "コミットメッセージ" パス...
# X の更新用トークンは使うたびに替わるので、state/x_token.json を確実に残すことが大事。
set -u
msg="$1"; shift
git config user.name "affiliate-bot"
git config user.email "affiliate-bot@users.noreply.github.com"
for path in "$@"; do
  git add -- "$path" 2>/dev/null || true   # まだ無いファイル（未連携の時のトークンなど）は飛ばす
done
if git diff --cached --quiet; then
  echo "変更なし"
  exit 0
fi
git commit -q -m "$msg"
for i in 1 2 3 4 5; do
  if git push; then
    exit 0
  fi
  # 競合したら、ボットが作ったファイル（こちら側）を優先して積み直す
  git pull --rebase --autostash -X theirs || git rebase --abort || true
  sleep $((i * 3))
done
echo "push できませんでした" >&2
exit 1
