// 提取南理工「教务系统（师生端）」的学期理论课表 → JSON
// 需配合 fetch-schedule-jw.sh 使用：包装脚本会在本文件前面注入 config 常量。
//
// config = { space, out, pageUrlPart, url }
//   url: 课表页地址（xskb_list.do）
//
// 与学工系统不同，教务系统的课表单元格里藏着一个 div.kbcontent（display:none），
// 里面有「分组名 / 老师 / 周次(节次) / 教室」的完整明细 —— 这是唯一能拿到
// 教师与教室的来源，必须读它，不能只读可见的 div.kbcontent1。

(async () => {
  try {
    const task = await taskSpace(config.space);
    const tabs = await task.tabs();
    const okLabel = (x) => x && x.label && /^[A-Za-z][A-Za-z0-9_-]*$/.test(x.label);
    const tab = tabs.find((t) => okLabel(t) && (t.url || "").indexOf(config.pageUrlPart) >= 0)
      || tabs.find((t) => (t.url || "").indexOf(config.pageUrlPart) >= 0);
    if (!tab) {
      cliLog("ERR_NO_PAGE 未找到教务系统页面，请先运行 scripts/open-campus-app.sh 进入「教务系统（师生端）」");
      return;
    }
    const page = okLabel(tab) ? await task.page(tab.label) : (tab.page ? await task.adopt(tab.page) : null);
    if (!page) {
      cliLog("ERR_NO_LABELED_TAB 找到教务系统页面但无法寻址（缺少合法 label）");
      return;
    }

    if (config.url && (tab.url || "").indexOf("xskb_list.do") < 0) {
      await page.goto(config.url, { timeout: 25_000, waitUntil: "domcontentloaded" }).catch(() => undefined);
      await page.waitForTimeout(3_000);
    }

    const rows = await page.evaluate(() => {
      const out = [];
      for (const tb of document.querySelectorAll("table")) {
        if (!/星期一/.test(tb.innerText || "")) continue;
        for (const tr of tb.querySelectorAll("tr")) {
          const cells = [...tr.querySelectorAll("td,th")];
          if (!cells.length) continue;
          const label = (cells[0].innerText || "").replace(/\u00a0/g, " ").trim();
          const days = [];
          for (let i = 1; i < cells.length; i++) {
            const det = cells[i].querySelector("div.kbcontent") || cells[i].querySelector("div.kbcontent1");
            const entries = [];
            if (det) {
              for (const raw of (det.innerHTML || "").split(/-{5,}/)) {
                // 分隔符切完会残留 <br>，不清掉的话第 2 门课名字会变空被丢弃
                const e = raw.replace(/^\s*(<br\s*\/?>\s*)+/i, "").trim();
                if (!e) continue;
                const name = e.split("<br>")[0].replace(/<[^>]+>/g, "").replace(/\u00a0/g, " ").trim();
                if (!name) continue;
                const f = {};
                const re = /<font title="([^"]+)">([^<]*)<\/font>/g;
                let m;
                while ((m = re.exec(e))) f[m[1]] = m[2].trim();
                entries.push({
                  name: name,
                  group: f["分组名"] || "",
                  teacher: f["老师"] || "",
                  weeks: f["周次(节次)"] || "",
                  room: f["教室"] || "",
                });
              }
            }
            days.push(entries);
          }
          out.push({ label: label, days: days });
        }
        break;
      }
      return out;
    });

    if (!rows.length) {
      cliLog("ERR_NO_TABLE 没读到课表表格（页面可能在登录页或不是课表页）");
      return;
    }
    let n = 0;
    for (const r0 of rows) for (const d of r0.days) n += d.length;
    const tmpOut = config.out + ".tmp." + process.pid;
    fs.writeFileSync(tmpOut, JSON.stringify(rows, null, 1), "utf8");
    fs.renameSync(tmpOut, config.out);
    cliLog("DONE rows=" + rows.length + " entries=" + n + " out=" + config.out);
  } catch (e) {
    cliLog("ERR " + (e && e.message ? e.message : String(e)));
  }
})();
