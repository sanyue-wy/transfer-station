#!/usr/bin/env bash
# add-provider.sh — 按需把 ai-coding-welfare 公益站接入美国机 Magpie。
#
# 用法:
#   ./add-provider.sh --list            查看哪些站点已填 Key / 是否已接入（不显示 Key）
#   ./add-provider.sh agentrouter       只接入一个站点
#   ./add-provider.sh --all             接入 providers.env 里所有已填 Key 的站点
#
# 红线:
#   * Key 只从 providers.env（600）读取，不打印、不写日志、不进命令行参数；
#   * Key 为空直接跳过，绝不创建空 Provider / 假 Key；
#   * 修改 Magpie 前自动把 /opt/magpie-us/config 打成 root-only 备份。
#
# 说明: Magpie 0.1.4685 的 provider add 不接受 stdin/环境变量传 Key。
#   本脚本用 `sh -c` 从 stdin 读入 Key 再 exec，Key 不出现在宿主机
#   docker exec 的命令行里；容器内 magpie 进程的 argv 仍有极短窗口可见，
#   这是当前版本已知的残留风险（交付清单里已注明）。

set -uo pipefail

WELFARE_DIR="$HOME/us-ops/welfare"
ENV_FILE="$WELFARE_DIR/providers.env"
DISC_FILE="$WELFARE_DIR/models_discovered.txt"
BACKUP_DIR="/opt/magpie-us/backups"
MAGPIE=(sudo -n docker exec magpie-us magpie)

SITES=(agentrouter anyrouter wanjiadenghuo omniai primerelay codexrelay claudeagent docode happycode xingchi matrix)

declare -A KEY_VAR BASE_VAR DEFAULT_BASE
KEY_VAR[agentrouter]=AGENTROUTER_API_KEY
BASE_VAR[agentrouter]=AGENTROUTER_BASE_URL
DEFAULT_BASE[agentrouter]=https://agentrouter.org/v1
KEY_VAR[anyrouter]=ANYROUTER_API_KEY
BASE_VAR[anyrouter]=ANYROUTER_BASE_URL
DEFAULT_BASE[anyrouter]=https://anyrouter.top/v1
KEY_VAR[wanjiadenghuo]=WANJIADENGHUO_API_KEY
BASE_VAR[wanjiadenghuo]=WANJIADENGHUO_BASE_URL
DEFAULT_BASE[wanjiadenghuo]=https://wjapi.vip/v1
KEY_VAR[omniai]=OMNIAI_API_KEY
BASE_VAR[omniai]=OMNIAI_BASE_URL
DEFAULT_BASE[omniai]=""
KEY_VAR[primerelay]=PRIMERELAY_API_KEY
BASE_VAR[primerelay]=PRIMERELAY_BASE_URL
DEFAULT_BASE[primerelay]=https://primerelay.online/v1
KEY_VAR[codexrelay]=CODEXRELAY_API_KEY
BASE_VAR[codexrelay]=CODEXRELAY_BASE_URL
DEFAULT_BASE[codexrelay]=""
KEY_VAR[claudeagent]=CLAUDEAGENT_API_KEY
BASE_VAR[claudeagent]=CLAUDEAGENT_BASE_URL
DEFAULT_BASE[claudeagent]=https://claudeagent.com.cn/v1
KEY_VAR[docode]=DOCODE_API_KEY
BASE_VAR[docode]=DOCODE_BASE_URL
DEFAULT_BASE[docode]=https://api.docode.cc/v1
KEY_VAR[happycode]=HAPPYCODE_API_KEY
BASE_VAR[happycode]=HAPPYCODE_BASE_URL
DEFAULT_BASE[happycode]=""
KEY_VAR[xingchi]=XINGCHI_API_KEY
BASE_VAR[xingchi]=XINGCHI_BASE_URL
DEFAULT_BASE[xingchi]=""
KEY_VAR[matrix]=MATRIX_API_KEY
BASE_VAR[matrix]=MATRIX_BASE_URL
DEFAULT_BASE[matrix]=""

die() { printf '错误: %s\n' "$*" >&2; exit 1; }
note() { printf '  %s\n' "$*"; }
var_for() { printf '%s' "$(printf '%s' "$1" | tr 'a-z-' 'A-Z_')$2"; }
is_builtin() { local x; for x in "${SITES[@]}"; do [ "$x" = "$1" ] && return 0; done; return 1; }
custom_ids() {
  local name id
  grep -E '^[A-Z0-9_]+_API_KEY=' "$ENV_FILE" 2>/dev/null | cut -d= -f1 | while read -r name; do
    id=$(printf '%s' "${name%_API_KEY}" | tr 'A-Z_' 'a-z-')
    is_builtin "$id" || printf '%s\n' "$id"
  done
}

[ -f "$ENV_FILE" ] || die "缺少 $ENV_FILE"
[ "$(stat -c %a "$ENV_FILE")" = "600" ] || note "警告: $ENV_FILE 权限不是 600（建议 chmod 600）"

# shellcheck disable=SC1090
set -a; . "$ENV_FILE"; set +a

key_of() { local v=${KEY_VAR[$1]:-}; [ -n "$v" ] || v=$(var_for "$1" _API_KEY); printf '%s' "${!v:-}"; }
base_of() {
  local v=${BASE_VAR[$1]:-} b=""
  [ -n "$v" ] || v=$(var_for "$1" _BASE_URL)
  b="${!v:-}"
  [ -n "$b" ] || b="${DEFAULT_BASE[$1]:-}"
  printf '%s' "${b%/}"
}
provider_exists() { "${MAGPIE[@]}" provider "$1" >/dev/null 2>&1; }

backup_magpie() {
  local ts f
  ts=$(date -u +%Y%m%d-%H%M%S)
  f="$BACKUP_DIR/config-$ts.tar.gz"
  sudo -n mkdir -p "$BACKUP_DIR" || die "无法创建 $BACKUP_DIR"
  sudo -n tar -C /opt/magpie-us -czf "$f" config 2>/dev/null || die "Magpie 配置备份失败，已中止"
  sudo -n chmod 600 "$f"
  note "已备份 Magpie 配置: $f (root-only)"
}

discover_models() {
  local id=$1 tmp
  tmp=$(mktemp)
  # 先强制刷新该站点的模型列表（失败也不阻塞；随后从目录里读已暴露的模型）
  "${MAGPIE[@]}" provider models "$id" >/dev/null 2>&1 || true
  if "${MAGPIE[@]}" models >"$tmp" 2>/dev/null; then
    # `magpie models` 每行一个 provider/model（可能带说明列）
    awk -v p="$id/" '$1 ~ ("^" p) {print $1}' "$tmp" | sed 's/\x1b\[[0-9;]*m//g' | sort -u
  fi
  rm -f "$tmp"
}

record_models() {
  local id=$1 found
  found=$(discover_models "$id")
  [ -n "$found" ] || { note "未能拉取 $id 的模型列表（Key 可能无效或站点不可达），稍后可手动: magpie provider models $id"; return 0; }
  {
    [ -f "$DISC_FILE" ] && cat "$DISC_FILE"
    printf '%s\n' "$found"
  } | awk 'NF && !seen[$0]++' >"$DISC_FILE.tmp" && mv "$DISC_FILE.tmp" "$DISC_FILE"
  note "已发现 $(printf '%s\n' "$found" | wc -l) 个模型 → $DISC_FILE"
}

add_one() {
  local id=$1 key base
  key=$(key_of "$id")
  base=$(base_of "$id")

  if [ -z "$key" ]; then
    note "跳过 $id: 未配置 Key"
    return 0
  fi
  case "$key" in TODO*|CHANGE*|xxx*|"sk-xxx"*) note "跳过 $id: 看起来是占位符，不是真实 Key"; return 0;; esac
  if [ "${#key}" -lt 8 ]; then
    note "跳过 $id: Key 长度异常（<8），疑似占位符"
    return 0
  fi
  if [ -z "$base" ]; then
    note "跳过 $id: 未配置 Base URL（请从该站控制台复制到 ${BASE_VAR[$id]}）"
    return 0
  fi
  if provider_exists "$id"; then
    note "跳过 $id: Magpie 中已存在，刷新模型列表"
    record_models "$id"
    return 0
  fi

  printf '接入 %-14s %s\n' "$id" "$base"
  # Key 经 stdin 进入容器内 shell，再 exec 给 magpie；不出现在宿主机 docker exec argv。
  if printf '%s\n' "$key" | sudo -n docker exec -i magpie-us sh -c '
      IFS= read -r k || exit 3
      [ -n "$k" ] || exit 3
      exec magpie provider add "$1" url="$2" key="$k"
    ' sh "$id" "$base"; then
    note "✓ $id 已接入"
    record_models "$id"
  else
    note "✗ $id 接入失败（Key/Base URL/站点状态都可能是原因；不会写入空 Provider）"
    return 1
  fi
}

MODE="${1:-}"
[ -n "$MODE" ] || die "用法: $0 --list | --all | <站点名>"

if [ "$MODE" = "--list" ]; then
  printf '%-14s %-8s %-9s %s\n' SITE KEY PROVIDER BASE
  all_ids=("${SITES[@]}")
  while read -r cid; do [ -n "$cid" ] && all_ids+=("$cid"); done < <(custom_ids)
  for id in "${all_ids[@]}"; do
    key=$(key_of "$id"); base=$(base_of "$id")
    k="空"; p="未接入"
    [ -n "$key" ] && k="已填"
    provider_exists "$id" && p="已接入"
    printf '%-14s %-8s %-9s %s\n' "$id" "$k" "$p" "${base:-<未配置>}"
  done
  exit 0
fi

if [ "$MODE" = "--all" ]; then
  targets=()
  for id in "${SITES[@]}"; do
    [ -n "$(key_of "$id")" ] && targets+=("$id")
  done
  while read -r cid; do
    [ -n "$cid" ] && [ -n "$(key_of "$cid")" ] && targets+=("$cid")
  done < <(custom_ids)
  [ "${#targets[@]}" -gt 0 ] || { note "providers.env 里还没有任何 Key，先注册并填写。"; exit 0; }
else
  if ! is_builtin "$MODE"; then
    [ -n "$(key_of "$MODE")" ] || die "未知站点: $MODE（内置: ${SITES[*]}；自定义站点需先在 providers.env 里写 $(var_for "$MODE" _API_KEY)）"
  fi
  targets=("$MODE")
fi

# 只在实际会改动时备份
will_change=0
for id in "${targets[@]}"; do
  [ -n "$(key_of "$id")" ] || continue
  [ -n "$(base_of "$id")" ] || continue
  provider_exists "$id" || { will_change=1; break; }
done
[ "$will_change" = 1 ] && backup_magpie

rc=0
for id in "${targets[@]}"; do add_one "$id" || rc=1; done
echo
note "完成。下一步: ~/us-ops/welfare/build-routes.sh"
exit "$rc"
