// 南理工课表抓取（ego-browser nodejs 运行时）
// 需配合 fetch-schedule.sh 使用：包装脚本会在本文件前面注入 config 常量。
// 前置：已通过 open-campus-app.sh 打开「课程与考试信息」页（xg.njust.edu.cn/courseSchedule/course/list）
//
// config = { space, out, weeks, pageUrlPart }
//   weeks: 要抓的周次数组，如 [4,5]；不传则回退到 maxWeek（1..maxWeek）
//
// 注意：认证头只在内存中用于重放，绝不落盘、不打印。

(async () => {
  try {
    const task = await taskSpace(config.space);
    const tabs = await task.tabs();
    const okLabel = (x) => x && x.label && /^[A-Za-z][A-Za-z0-9_-]*$/.test(x.label);
    const tab = tabs.find((t) => okLabel(t) && (t.url || "").indexOf(config.pageUrlPart) >= 0)
      || tabs.find((t) => (t.url || "").indexOf(config.pageUrlPart) >= 0);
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

    await page.evaluate(() => {
      const btns = [...document.querySelectorAll("button")];
      const q = btns.find((b) => /查询/.test(b.innerText) && !/重置/.test(b.innerText));
      if (q) q.click();
      return !!q;
    });

    let req = null;
    for (let i = 0; i < 24 && !req; i++) {
      await new Promise((r) => setTimeout(r, 500));
      const evs = await page.events();
      for (const e of evs || []) {
        if (e && e.method === "Network.requestWillBeSent") {
          const r = e.params && e.params.request;
          if (r && r.url && r.url.indexOf("list-by-student") >= 0 && r.postData) req = r;
        }
      }
    }
    if (!req) {
      cliLog("ERR_NO_REQUEST 未捕获到课表接口请求（页面可能未登录或不在课表页）");
      return;
    }

    const url = req.url;
    const headers = req.headers;
    const baseBody = JSON.parse(req.postData);

    const weeks = (config.weeks && config.weeks.length)
      ? config.weeks
      : Array.from({ length: config.maxWeek || 21 }, (_, i) => i + 1);

    const maintPat = /系统维护|维护中|系统升级|正在维护|暂停服务|服务不可用|Service\s+(?:Temporarily\s+)?Unavailable|Bad\s*Gateway|Gateway\s*Time-?out|Internal\s*Server\s*Error|An\s+error\s+occurred|currently\s+unavailable|maintenance|upgrading/i;
    const all = [];
    for (const w of weeks) {
      const body = Object.assign({}, baseBody, { classWeek: w });
      const resObj = await page.evaluate(
        async (arg) => {
          const res = await fetch(arg.url, {
            method: "POST",
            headers: arg.headers,
            body: JSON.stringify(arg.body),
          });
          const t = await res.text();
          return { ok: res.ok, status: res.status, text: t };
        },
        { url: url, headers: headers, body: body }
      );
      if (resObj.status >= 500 || resObj.status === 429) {
        cliLog("ERR_MAINT HTTP=" + resObj.status);
        return;
      }
      if (resObj.status === 401 || resObj.status === 403) {
        cliLog("ERR_AUTH HTTP=" + resObj.status);
        return;
      }
      let j;
      try {
        j = JSON.parse(resObj.text);
      } catch (e) {
        if (maintPat.test(resObj.text || "")) {
          cliLog("ERR_MAINT non-json maintenance response");
        } else {
          cliLog("ERR_NON_JSON HTTP=" + resObj.status + " " + String(resObj.text || "").slice(0, 120));
        }
        return;
      }
      if (j && j.code !== undefined && j.code !== 0 && j.code !== "0" && j.code !== null) {
        const msg = String(j.message || j.msg || "");
        if (maintPat.test(msg)) {
          cliLog("ERR_MAINT code=" + j.code + " " + msg.slice(0, 80));
        } else {
          cliLog("ERR_AUTH code=" + j.code + " " + msg.slice(0, 80));
        }
        return;
      }
      const rows = (j && (j.data || j.rows || j.result || [])) || [];
      cliLog("W" + w + " = " + rows.length);
      for (const it of rows) all.push(Object.assign({}, it, { week: w }));
    }

    const seen = new Set();
    const out = [];
    for (const it of all) {
      const k = [it.week, it.weekday, it.classPeriod, it.courseName, it.teacherName, it.classroom].join("|");
      if (seen.has(k)) continue;
      seen.add(k);
      out.push(it);
    }

    if (!out.length) {
      cliLog("ERR_EMPTY 0 条课程，拒绝写盘（疑似维护或未登录）");
      return;
    }

    const tmpOut = config.out + ".tmp." + process.pid;
    fs.writeFileSync(tmpOut, JSON.stringify(out, null, 1), "utf8");
    fs.renameSync(tmpOut, config.out);
    cliLog("DONE raw=" + all.length + " unique=" + out.length + " out=" + config.out);
  } catch (e) {
    cliLog("ERR " + (e && e.message ? e.message : String(e)));
  }
})();
