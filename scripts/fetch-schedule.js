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
    const tab = tabs.find((t) => (t.url || "").indexOf(config.pageUrlPart) >= 0);
    if (!tab) {
      cliLog("ERR_NO_PAGE 未找到课表页，请先运行 scripts/open-campus-app.sh 进入「课程与考试信息」");
      return;
    }
    const page = await task.page(tab.label);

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

    const all = [];
    for (const w of weeks) {
      const body = Object.assign({}, baseBody, { classWeek: w });
      const j = await page.evaluate(
        async (arg) => {
          const res = await fetch(arg.url, {
            method: "POST",
            headers: arg.headers,
            body: JSON.stringify(arg.body),
          });
          const t = await res.text();
          try {
            return JSON.parse(t);
          } catch (e) {
            return { __raw: String(t).slice(0, 200) };
          }
        },
        { url: url, headers: headers, body: body }
      );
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

    fs.writeFileSync(config.out, JSON.stringify(out, null, 1), "utf8");
    cliLog("DONE raw=" + all.length + " unique=" + out.length + " out=" + config.out);
  } catch (e) {
    cliLog("ERR " + (e && e.message ? e.message : String(e)));
  }
})();
