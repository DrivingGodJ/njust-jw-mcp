// 打开教务课表页并抓取 cookies（bkjw 的 JSESSIONID + MOD_AUTH_CAS）
// 浏览器里已持有 CASTGC，打开即自动 SSO，一般不
// 需要重新输密码；若 CASTGC 也过期，页面会停在登录页，此时需要人工登录。
(async () => {
  try {
    const task = await taskSpace(config.space);
    const tabs = await task.tabs();
    const okLabel = (x) => x && x.label && /^[A-Za-z][A-Za-z0-9_-]*$/.test(x.label);
    const pick = (config.label && tabs.find((t) => okLabel(t) && t.label === config.label))
      || tabs.find((t) => okLabel(t) && /bkjw\.njust\.edu\.cn/i.test(t.url || ""))
      || tabs.find((t) => okLabel(t) && /njust/i.test((t.title || "") + " " + (t.url || "")))
      || tabs.find(okLabel);
    const page = pick
      ? await task.page(pick.label)
      : (tabs.length && tabs[0].page ? await task.adopt(tabs[0].page) : await task.newPage());
    await page.goto(config.url, { timeout: 40000, waitUntil: 'domcontentloaded' }).catch((e) => cliLog('goto: ' + e.message));

    for (let i = 0; i < 20; i++) {
      await new Promise((r) => setTimeout(r, 500));
      const st = await page.evaluate(() => ({
        ready: /kbcontent|我的课表|学期理论课表/.test(document.body.innerHTML),
        needLogin: document.querySelectorAll('input[type=password]').length > 0,
      })).catch(() => ({}));
      if (st.ready || st.needLogin) break;
    }

    const info = await page.evaluate(() => ({
      href: location.href,
      title: document.title,
      hasPwd: document.querySelectorAll('input[type=password]').length,
      hasKb: /kbcontent/.test(document.body.innerHTML),
    }));

    if (info.hasPwd && !info.hasKb) {
      cliLog('NEED_LOGIN 页面停在登录页，CASTGC 已过期，需要人工登录一次');
      return;
    }

    const ua = await page.evaluate(() => navigator.userAgent).catch(() => '');
    const c = await page.cdp('Network.getAllCookies', {});
    // 保存所有 njust 域 cookie：bkjw 的用于直连课表，
    // ids.njust.edu.cn 的 CASTGC 是主钥匙（可续期换 ticket），ehall2 的用于门户
    const mine = ((c && c.cookies) || []).filter((x) => (x.domain || '').includes('njust.edu.cn'));
    if (!mine.length) {
      cliLog('NO_COOKIE 未取到 njust cookie');
      return;
    }
    const hasBkjw = mine.some((x) => (x.domain || '').includes('bkjw') && x.name === 'MOD_AUTH_CAS');
    if (!hasBkjw) {
      cliLog('WARN 没拿到 bkjw 的 MOD_AUTH_CAS，教务直连可能不可用');
    }

    const tmpOut = config.out + '.tmp.' + process.pid;
    fs.writeFileSync(tmpOut, JSON.stringify({
      capturedAt: new Date().toISOString(),
      href: info.href,
      title: info.title,
      ua,
      cookies: mine.map((x) => ({
        name: x.name, value: x.value, domain: x.domain, path: x.path,
        secure: x.secure, httpOnly: x.httpOnly, expires: x.expires,
      })),
    }, null, 2), { encoding: 'utf8', mode: 0o600 });
    fs.chmodSync(tmpOut, 0o600);
    fs.renameSync(tmpOut, config.out);

    cliLog('OK title=' + info.title + ' cookies=' + mine.map((x) => x.name + '(' + (x.value || '').length + ')').join(','));
  } catch (e) {
    cliLog('ERR ' + (e && e.message ? e.message : String(e)));
  }
})();
