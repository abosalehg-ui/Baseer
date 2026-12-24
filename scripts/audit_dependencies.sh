#!/usr/bin/env bash
# يفحص تبعيات CI المقفولة ويعكس النتيجة في issue واحدة:
# ثغرات ← تُفتح أو تُحدَّث، نظيف ← تُغلق، والفحص نفسه لم يكتمل ← يفشل التشغيل.
# يتطلّب: pip-audit، gh، وGH_TOKEN وGH_REPO وRUN_URL.
set -euo pipefail

title="ثغرات معروفة في التبعيات (pip-audit)"
report="$(mktemp)"
errors="$(mktemp)"
trap 'rm -f "$report" "$errors"' EXIT

status=0
pip-audit -r requirements-ci.lock --format markdown --desc off >"$report" 2>"$errors" || status=$?
cat "$errors" "$report"

# pip-audit يخرج بـ1 للثغرات وللأعطال معاً؛ الجدول لا يُطبع إلا مع ثغرات
if [ "$status" -ne 0 ] && ! grep -q '^Name |' "$report"; then
  echo "::error::لم يكتمل فحص الثغرات"
  exit 1
fi

issue="$(gh issue list --state open --limit 200 --json number,title \
  --jq "map(select(.title == \"$title\")) | .[0].number // empty")"

if [ "$status" -eq 0 ]; then
  if [ -n "$issue" ]; then
    gh issue close "$issue" --comment "لا ثغرات معروفة في آخر فحص: $RUN_URL"
  fi
  exit 0
fi

{
  echo
  echo "الحل عادةً رفع الإصدار في \`requirements.txt\` و\`requirements-ci.txt\` ثم توليد \`requirements-ci.lock\`."
  echo "خانة Fix Versions الفارغة تعني أن الإصلاح لم يُنشر بعد."
  echo
  echo "آخر فحص: $RUN_URL"
} >>"$report"

if [ -n "$issue" ]; then
  gh issue edit "$issue" --body-file "$report"
else
  gh issue create --title "$title" --body-file "$report"
fi
