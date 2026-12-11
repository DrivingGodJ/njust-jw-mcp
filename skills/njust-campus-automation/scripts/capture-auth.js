// 捕获南理工课表接口的认证头并落盘
// 配合 capture-auth.sh 使用：包装脚本会在本文件前面注入 config = { space, out }
//
// 关键：page.events() 可能返回累计事件（含上一次捕获的旧请求），
// 所以先取基线数量，点击「查询」后只认新增的请求，并取最后一条（最新 token）。

(async () => {
  try {
    const task = await taskSpace(config.space);
    const tabs = await task.tabs();
    const okLabel = (x) => x && x.label && /^[A-Za-z][A-Za-z0-9_-]*$/.test(x.label);
    const tab = tabs.find((t) => okLabel(t) && (t.url || "").indexOf("courseSchedule") >= 0)
      || tabs.find((t) => (t.url || "").indexOf("courseSchedule") >= 0);
    if (!tab) {
      cliLog("ERR_NO_PAGE 未找到课表页，请先运行 scripts/open-campus-app.sh 进入「课程与考试信息」");
      return;
    }
    const page = okLabel(tab) ? await task.page(tab.label) : (tab.page ? await task.adopt(tab.page) : null);
    if (!page) {
      cliLog("ERR_NO_LABELED_TAB 找到课表页但无法寻址（缺少合法 label）");
      return;
    }
    await page.cdp("Network.enable", {});

    // 只认课表接口：examSchedule/list-by-student 里也含 "list-by-student"，
    // 两者混淆过一次（考试页捕获会把考试数据写进课表缓存），必须显式排除。
    const pick = (evs) => {
      const hits = [];
      for (const e of evs || []) {
        if (e && e.method === "Network.requestWillBeSent") {
          const r = e.params && e.params.request;
          if (!r || !r.url || !r.postData) continue;
          if (r.url.indexOf("examSchedule") >= 0) continue;
          if (!/\/schedule\/list-by-student/.test(r.url)) continue;
          hits.push(r);
        }
      }
      return hits;
    };

    const baseline = pick(await page.events()).length;

    // 先跳到课表页：该页加载就会自动请求一次课表接口，比找按钮点更稳
    await page.goto("https://xg.njust.edu.cn/courseSchedule/course/list");
    await new Promise((r) => setTimeout(r, 4000));

    if (pick(await page.events()).length <= baseline) {
      await page.evaluate(() => {
        const btns = [...document.querySelectorAll("button")];
        const q = btns.find((b) => /查询/.test(b.innerText) && !/重置/.test(b.innerText));
        if (q) q.click();
        return !!q;
      });
    }

    let req = null;
    for (let i = 0; i < 20 && !req; i++) {
      await new Promise((r) => setTimeout(r, 500));
      const hits = pick(await page.events());
      if (hits.length > baseline) req = hits[hits.length - 1];
    }
    if (!req) {
      cliLog("ERR_NO_REQUEST 未捕获到新的课表接口请求（页面可能未登录或不在课表页）");
      return;
    }

    let cookies = [];
    try {
      const c = await page.cdp("Network.getCookies", { urls: ["https://xg.njust.edu.cn/"] });
      cookies = (c && c.cookies) || [];
    } catch (e) {}

    const out = {
      capturedAt: new Date().toISOString(),
      space: config.space,
      tabUrl: tab.url,
      url: req.url,
      headers: req.headers,
      postData: req.postData,
      cookies: cookies.map((c) => ({
        name: c.name,
        value: c.value,
        domain: c.domain,
        path: c.path,
        expires: c.expires,
        httpOnly: c.httpOnly,
        secure: c.secure,
      })),
    };
    const tmpOut = config.out + ".tmp." + process.pid;
    fs.writeFileSync(tmpOut, JSON.stringify(out, null, 2), { encoding: "utf8", mode: 0o600 });
    fs.chmodSync(tmpOut, 0o600);
    fs.renameSync(tmpOut, config.out);
    cliLog("OK baseline=" + baseline + " keys=" + Object.keys(req.headers || {}).join(","));
    cliLog("cookies=" + cookies.length);
  } catch (e) {
    cliLog("ERR " + (e && e.message ? e.message : String(e)));
  }
})();
