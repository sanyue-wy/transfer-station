#!/usr/bin/env bash
# add-provider.sh — 按需把 ai-coding-welfare 公益站接入美国机 Magpie。
#
# 用法:
#   ./add-provider.sh --list            查看哪些站点已填 Key / 是否已接入（不显示 Key）
#   ./add-provider.sh agentrouter       只接入一个站点
#   ./add-provider.sh --all             接入 providers.env 里所有已填 Key 的站点
#
# 红线:
#   * Key 从私有 providers.env 或受控 --create-only 的 stdin 读取；不输出到宿主 argv；
#   * Key 为空直接跳过，绝不创建空 Provider / 假 Key；
#   * 修改 Magpie 前自动把 /opt/magpie-us/config 打成 root-only 备份。
#
# 说明: 保留已存在的 OpenAI add url/key 拼写，不推断生产版本或更新能力。
#   stdin 桥接不把 Key 放入宿主 docker argv；容器内 magpie argv 仍短暂可见。
#   不支持 proto/models/已有 Key 或 URL 替换，不删除后重建。

set +x
set -uo pipefail
umask 077

WELFARE_DIR="${WELFARE_DIR:-$HOME/us-ops/welfare}"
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

key_of() { local v=${KEY_VAR[$1]:-}; [ -n "$v" ] || v=$(var_for "$1" _API_KEY); printf '%s' "${!v:-}"; }
base_of() {
  local v=${BASE_VAR[$1]:-} b=""
  [ -n "$v" ] || v=$(var_for "$1" _BASE_URL)
  b="${!v:-}"
  [ -n "$b" ] || b="${DEFAULT_BASE[$1]:-}"
  printf '%s' "${b%/}"
}
provider_exists() {
  local reply rc
  reply=$("${MAGPIE[@]}" provider "$1" 2>&1); rc=$?
  [ "$rc" = 0 ] && return 0
  if [ "$rc" = 1 ] && [[ "${reply,,}" =~ ^[[:space:]]*no\ provider[[:space:]]*$ ]]; then
    return 1
  fi
  return 2  # permission/timeout/unknown output is NOT absence
}

backup_magpie() {
  local ts f
  ts=$(date -u +%Y%m%d-%H%M%S) || die "无法生成备份时间"
  sudo -n mkdir -m 700 -p "$BACKUP_DIR" >/dev/null 2>&1 || die "无法创建备份目录"
  [ "$(sudo -n stat -c '%a:%u' "$BACKUP_DIR" 2>/dev/null)" = '700:0' ] || die "备份目录必须已是 root 私有目录"
  f=$(sudo -n mktemp "$BACKUP_DIR/config-$ts-XXXXXXXX.tar.gz" 2>/dev/null) || die "无法分配唯一备份"
  # Retain incomplete archives too. Verify gzip EOF and compare every member
  # against the frozen source; any difference stops before the Provider write.
  sudo -n tar -C /opt/magpie-us -czf "$f" config >/dev/null 2>&1 &&
    sudo -n gzip -t "$f" >/dev/null 2>&1 &&
    sudo -n tar -C /opt/magpie-us -dzf "$f" >/dev/null 2>&1 &&
    [ "$(sudo -n stat -c '%a:%u' "$f" 2>/dev/null)" = '600:0' ] || die "配置备份未验证，已中止；保留备份供检查"
  note "原生配置备份已验证（全部保留）"
}

# Server-only narrow modes do not source a draft env file or discover models.
# The server validates URL/DNS/proto/models and journals before invoking these.
if [ "${1-}" = '--backup-only' ]; then
  [ "$#" = 1 ] || die "参数非法"
  backup_magpie
  exit 0
fi
if [ "${1-}" = '--create-only' ]; then
  [ "$#" = 3 ] && [[ "$2" =~ ^[a-z0-9][a-z0-9_-]{1,31}$ ]] || die "参数非法"
  id=$2; base=$3
  [[ "$base" == https://* ]] || die "Base URL 非法"
  IFS= read -r key || die "缺少 stdin Key"
  [ "${#key}" -ge 8 ] && [ "${#key}" -le 8192 ] || die "Key 非法"
  provider_exists "$id"; presence=$?
  [ "$presence" = 1 ] || die "Provider 已存在或状态未知，拒绝重复创建"
  backup_magpie
  if ! printf '%s\n' "$key" | sudo -n docker exec -i magpie-us sh -c '
      IFS= read -r k || exit 3
      [ -n "$k" ] || exit 3
      exec magpie provider add "$1" url="$2" key="$k"
    ' sh "$id" "$base" >/dev/null 2>&1; then
    die "Provider 创建未确认；禁止自动重试"
  fi
  unset key
  provider_exists "$id" || die "Provider 创建读回未确认；禁止自动重试"
  note "Provider 创建已读回确认"
  exit 0
fi

[ -f "$ENV_FILE" ] && [ ! -L "$ENV_FILE" ] || die "缺少常规 env 文件"
[ "$(stat -c %a "$ENV_FILE")" = 600 ] || die "env 权限必须为 600"
# Historical manual mode only; server modes above never evaluate env text.
# shellcheck disable=SC1090
set -a; . "$ENV_FILE"; set +a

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
  provider_exists "$id"; presence=$?
  if [ "$presence" = 0 ]; then
    note "跳过 $id: Magpie 中已存在（未替换 Key/URL）"
    return 0
  fi
  [ "$presence" = 1 ] || { note "Provider 状态未知，拒绝创建"; return 1; }

  printf '接入 %-14s %s\n' "$id" "$base"
  # Key 经 stdin 进入容器内 shell，再 exec 给 magpie；不出现在宿主机 docker exec argv。
  if printf '%s\n' "$key" | sudo -n docker exec -i magpie-us sh -c '
      IFS= read -r k || exit 3
      [ -n "$k" ] || exit 3
      exec magpie provider add "$1" url="$2" key="$k"
    ' sh "$id" "$base" >/dev/null 2>&1; then
    provider_exists "$id" || { note "Provider 读回未确认，禁止自动重试"; return 1; }
    note "$id 已接入"
    record_models "$id"
  else
    note "$id 接入未确认，禁止自动重试"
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
    provider_exists "$id"; presence=$?
    case "$presence" in 0) p="已接入";; 1) p="未接入";; *) p="未知";; esac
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
  provider_exists "$id"; presence=$?
  [ "$presence" != 2 ] || die "Provider 查询失败，未做任何写入"
  [ "$presence" = 0 ] || will_change=1
done
[ "$will_change" = 1 ] && backup_magpie

rc=0
for id in "${targets[@]}"; do add_one "$id" || rc=1; done
echo
note "完成。下一步: ~/us-ops/welfare/build-routes.sh"
exit "$rc"
