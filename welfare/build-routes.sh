#!/usr/bin/env bash
# build-routes.sh — 用已接入的公益站构建 Magpie routing=order 故障切换组。
#
# 用法:
#   ./build-routes.sh            查看计划并建组（已存在的同名组会被替换）
#   ./build-routes.sh --dry-run  只看计划，不改 Magpie
#
# 红线:
#   * 只用 routing=order；严禁 smart。
#   * 只收录 Magpie 里真实存在、且能列出模型的 provider/model。
#   * Claude 组排除 万家灯火 与 Claude Agent 官转；
#     OpenAI 组不放国产 Flash；claudeagent 免费组单独成组，手动切换。
#   * 修改前自动备份 /opt/magpie-us/config（root-only）。

set -uo pipefail

WELFARE_DIR="$HOME/us-ops/welfare"
ENV_FILE="$WELFARE_DIR/providers.env"
DISC_FILE="$WELFARE_DIR/models_discovered.txt"
BACKUP_DIR="/opt/magpie-us/backups"
MAGPIE=(sudo -n docker exec magpie-us magpie)
DRY=0
[ "${1:-}" = "--dry-run" ] && DRY=1

die() { printf '错误: %s\n' "$*" >&2; exit 1; }
note() { printf '  %s\n' "$*"; }

[ -f "$ENV_FILE" ] || die "缺少 $ENV_FILE"

CATALOG=$("${MAGPIE[@]}" models 2>/dev/null | sed 's/\x1b\[[0-9;]*m//g' || true)
[ -n "$CATALOG" ] || die "无法读取 Magpie 模型目录（先运行 add-provider.sh 接入至少一个站点）"

models_of() { # site regex-without-slashes
  printf '%s\n' "$CATALOG" \
    | awk -v p="$1/" '$1 ~ ("^" p) {print $1}' \
    | grep -Ei "/$2" || true
}

# --- 计划 ----------------------------------------------------------------
declare -A PLAN
GROUP_ORDER=(Claude OpenAI free-fallback)

plan_claude() {
  local s out
  for s in agentrouter anyrouter docode; do
    out=$(models_of "$s" 'claude')
    [ -n "$out" ] && PLAN[Claude]+="$out"$'\n'
  done
}
plan_openai() {
  local s out
  for s in wanjiadenghuo omniai agentrouter anyrouter primerelay codexrelay docode; do
    out=$(models_of "$s" 'gpt|o[134]|codex')
    [ -n "$out" ] && PLAN[OpenAI]+="$out"$'\n'
  done
}
plan_free() {
  local s out
  for s in claudeagent; do
    out=$(models_of "$s" 'deepseek|glm|minimax')
    [ -n "$out" ] && PLAN[free-fallback]+="$out"$'\n'
  done
}
plan_claude; plan_openai; plan_free

echo "===== 路由组计划（routing=order，顺序即故障切换顺序）"
for g in "${GROUP_ORDER[@]}"; do
  members=$(printf '%s' "${PLAN[$g]:-}" | sed '/^$/d')
  echo
  echo "[$g]"
  if [ -z "$members" ]; then
    echo "  （无可用成员，不建组）"
  else
    printf '%s\n' "$members" | nl -ba -w2 -s'. '
  fi
done
echo

if [ "$DRY" = 1 ]; then
  note "--dry-run：未修改 Magpie。"
  exit 0
fi

# 只有确实要建组才备份
any=0
for g in "${GROUP_ORDER[@]}"; do [ -n "${PLAN[$g]:-}" ] && any=1; done
[ "$any" = 1 ] || { note "没有可建的组。先填 Key 并运行 add-provider.sh。"; exit 0; }

ts=$(date -u +%Y%m%d-%H%M%S)
bk="$BACKUP_DIR/config-$ts.tar.gz"
sudo -n mkdir -p "$BACKUP_DIR" || die "无法创建 $BACKUP_DIR"
sudo -n tar -C /opt/magpie-us -czf "$bk" config 2>/dev/null || die "备份失败，已中止"
sudo -n chmod 600 "$bk"
note "已备份 Magpie 配置: $bk (root-only)"

echo
echo "===== 建组"
rc=0
for g in "${GROUP_ORDER[@]}"; do
  members=$(printf '%s' "${PLAN[$g]:-}" | sed '/^$/d')
  [ -n "$members" ] || { echo "跳过 $g（无可用成员）"; continue; }
  csv=$(printf '%s\n' "$members" | paste -sd, -)
  if "${MAGPIE[@]}" group add "$g" "models=$csv" routing=order; then
    echo "✓ $g"
  else
    echo "✗ $g 建组失败"; rc=1
  fi
done

echo
echo "===== 当前组"
"${MAGPIE[@]}" groups 2>&1 | sed 's/\x1b\[[0-9;]*m//g'
echo
cat <<'DRILL'
===== 故障切换演练（至少 2 个有效站点建组后执行；会消耗极小额度）
把关卡 Key 读进变量，避免明文出现在命令里：
  KEY=$(grep '^MAGPIE_KEY_LOCAL_PC=' ~/us-ops/credentials.env | cut -d= -f2-)
  ask() { curl -sS -o /dev/null -w '%{http_code}\n' \
    http://100.92.132.78:3425/v1/chat/completions \
    -H "Authorization: Bearer $KEY" -H 'Content-Type: application/json' \
    -d '{"model":"group/claude","messages":[{"role":"user","content":"ping"}],"max_tokens":1}'; }

A) 静态跳过：关闭组首成员，确认请求仍 200，然后恢复
  sudo -n docker exec magpie-us magpie provider off <首成员id>
  ask        # 期望 200（落到下一成员）
  sudo -n docker exec magpie-us magpie provider on  <首成员id>

B) 连接失败切换：把组首成员 Base URL 临时指向死地址
  sudo -n docker exec magpie-us magpie provider set <首成员id> url=http://127.0.0.1:9/v1
  ask        # 期望 200（402/429/5xx/连接失败才会切换）
  sudo -n docker exec magpie-us magpie provider set <首成员id> url=<原BaseURL>

注意：400 是客户端错误，routing=order 很可能不会切换（例如 AgentRouter 对
非中/英/法/德/俄内容直接 400 拦截）。排障时别把 400 误判成“切换失效”。
DRILL
exit "$rc"
