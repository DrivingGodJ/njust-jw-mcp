#!/bin/zsh
# 抓「智慧团委」的模块级 me 令牌 → ~/.config/njust/zhtw-menu.json
#
# 为什么要这一步：zhtw 的每个功能页在菜单里都带一个自己的 `me`（base64 uuid），
# 接口必须带 `?.me=<模块的 me>` 才被认，只用登录会话会一律返回
# {"code":-99,"msg":"您没有权限操作！"}。
# `me` 是「用户+模块」维度的长期令牌（换 SESSION 后仍可用），所以抓一次就够，
# 只有在改密码 / 权限调整 / 换了账号之后才需要重跑。
#
# 用法: scripts/capture-zhtw.sh [任务空间名]
#      首选 scripts/refresh-zhtw-menu.py（纯 HTTP，无需浏览器）；
#      本脚本仅在 /zhtw/ctx 改版或需要浏览器兜底时使用。
#      默认「南理工课表同步」（需该空间里已登录校园门户）
# 依赖: ego lite 运行中 + 已登录「智慧团委」

set -u

source "$(cd "$(dirname "$0")" && pwd)/_common.sh"

SPACE="${1:-$NJUST_EGO_SPACE}"
OUT="$HOME/.config/njust/zhtw-menu.json"
JS="$(/usr/bin/mktemp /tmp/zhtw-capture-XXXXXX.js)"
trap '/bin/rm -f "$JS"' EXIT

if [ ! -x "$EGO" ]; then
  echo "找不到 ego-browser：$EGO" >&2
  exit 3
fi

{
  echo "const config = {"
  echo "  space: $(printf '%s' "$SPACE" | njust_json_str)"
  echo "};"
  /bin/cat <<'JSEOF'
const run = async () => {
  const t = await taskSpace(config.space);
  const tabs = await t.tabs();
  const okLabel = (x) => x && x.label && /^[A-Za-z][A-Za-z0-9_-]*$/.test(x.label);
  const pick = tabs.find((x) => okLabel(x) && /zhtw\.njust\.edu\.cn/i.test(x.url || ""))
    || tabs.find((x) => okLabel(x) && /njust/i.test((x.title || "") + " " + (x.url || "")))
    || tabs.find(okLabel);
  const p = pick
    ? await t.page(pick.label)
    : (tabs.length && tabs[0].page ? await t.adopt(tabs[0].page) : await t.newPage());
  await p.goto('https://zhtw.njust.edu.cn/zhtw/admin');
  await new Promise(r => setTimeout(r, 3500));
  const r = await p.evaluate(() => {
    const el = document.querySelector('#app');
    const app = el && el.__vue_app__;
    if (!app) return { err: 'no-vue-app（页面没加载完或未登录）' };
    const pinia = app.config.globalProperties && app.config.globalProperties.$pinia;
    if (!pinia) return { err: 'no-pinia' };
    const env = pinia._s.get('EnvStore');
    if (!env) return { err: 'no-EnvStore' };
    const menus = env.originalMenus || env.menus || [];
    const modules = {};
    const walk = (arr) => (arr || []).forEach(m => {
      const u = m.url || '';
      const mt = u.match(/[?&]\.?me=([A-Za-z0-9+/=]+)/);
      const key = (m.moduleEntityName || '').replace(/^zhtw\./, '');
      if (key && mt) modules[key] = mt[1];
      walk(m.children);
    });
    walk(menus);
    const info = env.userInfo || {};
    return { userName: info.name || '', userId: info.id || '', menuCount: menus.length, modules };
  });
  console.log('ZHTWJSON ' + JSON.stringify(r));
};
run().catch(e => console.log('ZHTWJSON ' + JSON.stringify({ err: String((e && e.message) || e) })));
JSEOF
} > "$JS"

out="$("$EGO" nodejs < "$JS" 2>&1)"
line="$(printf '%s\n' "$out" | /usr/bin/grep '^ZHTWJSON ' | /usr/bin/tail -1)"

if [ -z "$line" ]; then
  echo "抓取失败（没有拿到数据）：" >&2
  printf '%s\n' "$out" | /usr/bin/tail -5 >&2
  exit 3
fi

printf '%s' "${line#ZHTWJSON }" | /usr/bin/python3 -c '
import json, sys, os, datetime
d = json.load(sys.stdin)
if d.get("err"):
    sys.stderr.write("抓取失败：%s\n" % d["err"]); sys.exit(2)
mods = d.get("modules") or {}
if not mods:
    sys.stderr.write("没抓到任何模块令牌（多半是未登录，或该账号菜单为空）\n"); sys.exit(2)
out = os.path.expanduser("~/.config/njust/zhtw-menu.json")
os.makedirs(os.path.dirname(out), exist_ok=True)
payload = {
    "capturedAt": datetime.datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
    "userId": d.get("userId") or "",
    "userName": d.get("userName") or "",
    "note": "me 是「用户+模块」维度的长期令牌，跨会话稳定；仅在改密/权限变更后需要重新抓取",
    "modules": mods,
}
with open(out, "w", encoding="utf-8") as f:
    json.dump(payload, f, ensure_ascii=False, indent=1)
os.chmod(out, 0o600)
print("已写入 %s（%d 个模块，用户：%s）" % (out, len(mods), payload["userName"] or "?"))
for k in sorted(mods):
    print("  %-12s %s" % (k, mods[k]))
' && echo "完成。现在可以运行 scripts/fetch-zhtw.py clubs 了。"
