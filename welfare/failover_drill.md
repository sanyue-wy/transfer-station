# routing=order 故障切换演练

> 前提：至少 2 个有效公益站已接入并成功建组（`build-routes.sh`）。
> 目的：证明组首成员 402/429/5xx/连接失败时，请求会落到下一成员。
> 成本：每条 `max_tokens=1`，额度消耗可忽略；但请用 `local-pc` Key 调网关。

## 0. 准备

```bash
KEY=$(grep '^MAGPIE_KEY_LOCAL_PC=' ~/us-ops/credentials.env | cut -d= -f2-)
ask() {
  curl -sS -o /dev/null -w '%{http_code}\n' \
    http://100.92.132.78:3425/v1/chat/completions \
    -H "Authorization: Bearer $KEY" -H 'Content-Type: application/json' \
    -d '{"model":"group/claude","messages":[{"role":"user","content":"ping"}],"max_tokens":1}'
}
sudo -n docker exec magpie-us magpie groups
```

先跑一次 `ask`，确认基线是 `200`。组 ID 以 `magpie groups` 为准（通常
`Claude` → `group/claude`，`OpenAI` → `group/openai`）。

## A. 静态跳过（组首成员被主动关闭）

```bash
FIRST=agentrouter          # 换成 Claude 组实际首成员 id
sudo -n docker exec magpie-us magpie provider off "$FIRST"
ask                        # 期望 200：Magpie 不再把请求发给已关闭成员
sudo -n docker exec magpie-us magpie provider on  "$FIRST"
```

## B. 连接失败（组首成员地址指向死端口）

```bash
FIRST=agentrouter
OLD=$(sudo -n docker exec magpie-us magpie provider "$FIRST" | awk -F': *' '/^ *url/{print $2; exit}')
sudo -n docker exec magpie-us magpie provider set "$FIRST" url=http://127.0.0.1:9/v1
ask                        # 期望 200：连接失败后切到下一成员
sudo -n docker exec magpie-us magpie provider set "$FIRST" url="$OLD"
ask                        # 恢复后仍 200
```

> 若 `provider show` 的 url 行格式不同，先从 `magpie provider "$FIRST"` 里手抄原
> Base URL，演练后 `provider set "$FIRST" url=<原值>` 恢复。

## C. 判断标准

- `200`：切换成功（也可能是首成员本来就能用；A/B 里首成员已被破坏，所以 200 即切换）。
- 第一条 `200` 后建议看 `magpie usage --last 5m` 或 `magpie quota` 是否记录到第二成员。
- `400`：客户端错误，不参与切换；例如 AgentRouter 对不支持的语言直接 400。不要用它判断故障切换。

## D. 收尾

```bash
sudo -n docker exec magpie-us magpie provider on "$FIRST" 2>/dev/null || true
us-status --check-upstreams
```
