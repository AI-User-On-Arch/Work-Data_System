'use strict';
// Playwright driver for shot.sh: sign in (cookie kept in the browser context),
// navigate to the hash route, wait for expected text, optionally verify absent
// text/selector, optional dark theme toggle + token check, screenshot, verify.
const fs = require('fs');
const { chromium } = require('playwright');

const base = process.env.WD_BASE;
const route = process.env.WD_ROUTE;
const out = process.env.WD_OUT;
const expectText = process.env.WD_EXPECT;
const email = process.env.WD_EMAIL;
const password = process.env.WD_PASSWORD;
const noLogin = process.env.WD_NO_LOGIN === '1';
const wantDark = process.env.WD_DARK === '1';
const wantPhone = process.env.WD_PHONE === '1';
const absentText = process.env.WD_ABSENT || '';
const absentSelector = process.env.WD_ABSENT_SELECTOR || '';

function fail(msg, code) {
  console.error(msg);
  process.exit(code);
}

(async () => {
  let browser;
  try {
    const exe = [
      process.env.CHROMIUM_PATH,
      chromium.executablePath(),
      '/usr/bin/chromium',
    ]
      .filter(Boolean)
      .find((p) => fs.existsSync(p));
    browser = await chromium.launch({
      executablePath: exe,
      args: ['--no-sandbox', '--disable-dev-shm-usage'],
    });
  } catch (err) {
    fail(`error: chromium launch failed: ${err.message}`, 3);
  }

  let exitCode = 0;
  try {
    const context = await browser.newContext({
      viewport: wantPhone ? { width: 390, height: 844 } : { width: 1440, height: 1000 },
    });

    // Sign in via the API; context.request shares cookies with the page.
    let authMode = 'anonymous';
    if (!noLogin) {
      authMode = 'none';
      try {
        const resp = await context.request.post(`${base}/api/auth/login`, {
          headers: { Origin: base, Referer: `${base}/` },
          data: { email, password },
          timeout: 15000,
        });
        if (resp.ok()) {
          let body = null;
          try {
            body = await resp.json();
          } catch {
            body = null;
          }
          if (!body || !body.user) {
            fail('error: login response missing user', 7);
          }
          authMode = 'signed-in';
        } else if (resp.status() === 404 || resp.status() === 405) {
          // Legacy build without auth: keep checking the route as before.
          console.error(`note: login endpoint unavailable (${resp.status()}); continuing without session`);
          authMode = 'legacy';
        } else {
          const text = await resp.text().catch(() => '');
          fail(`error: login failed: ${resp.status()} ${text.slice(0, 200)}`, 7);
        }
      } catch (err) {
        fail(`error: login request failed: ${err.message}`, 7);
      }
    }

    const page = await context.newPage();
    const browserErrors = [];
    page.on('console', (msg) => {
      if (msg.type() === 'error') {
        const loc = msg.location();
        browserErrors.push(`console: ${msg.text()}${loc && loc.url ? ` @ ${loc.url}` : ''}`);
      }
    });
    page.on('pageerror', (err) => {
      browserErrors.push(`pageerror: ${err.message}`);
    });
    page.on('requestfailed', (req) => {
      const failure = req.failure();
      browserErrors.push(`requestfailed: ${req.method()} ${req.url()} ${failure ? failure.errorText : ''}`.trim());
    });
    page.on('response', (resp) => {
      if (resp.status() >= 400) {
        browserErrors.push(`http ${resp.status()}: ${resp.request().method()} ${resp.url()}`);
      }
    });

    const url = `${base}/${route}`;
    try {
      await page.goto(url, { waitUntil: 'domcontentloaded', timeout: 20000 });
    } catch (err) {
      fail(`error: navigation failed: ${err.message}`, 3);
    }

    let found = false;
    try {
      await page.waitForFunction(
        (needle) => document.documentElement.outerHTML.includes(needle),
        expectText,
        { timeout: 12000 }
      );
      found = true;
    } catch {
      found = false;
    }

    const html = await page.content();
    if (!found && !html.includes(expectText)) {
      // Capture a screenshot anyway for debugging before failing.
      await page.screenshot({ path: out, timeout: 15000 }).catch(() => {});
      const booting = html.includes('Loading Work Data');
      const onLogin = html.includes('login-email') || html.includes('Sign in');
      const why = booting ? ' (stuck on boot screen)' : onLogin ? ' (login screen)' : '';
      fail(`error: expected text not found in DOM${why}: ${expectText}`, 5);
    }

    if (absentText && html.includes(absentText)) {
      await page.screenshot({ path: out, timeout: 15000 }).catch(() => {});
      fail(`error: forbidden text present in DOM: ${absentText}`, 5);
    }
    if (absentSelector) {
      const hit = await page.$(absentSelector);
      if (hit) {
        await page.screenshot({ path: out, timeout: 15000 }).catch(() => {});
        fail(`error: forbidden selector present in DOM: ${absentSelector}`, 5);
      }
    }

    // --phone: verify the adaptive phone shell at 390x844 (header + tabbar, no sidebar).
    let phoneLine = '';
    if (wantPhone) {
      try {
        await page.waitForSelector('.phone-tabbar .phone-tab', { timeout: 8000 });
      } catch (err) {
        await page.screenshot({ path: out, timeout: 15000 }).catch(() => {});
        fail(`error: phone tab bar not rendered: ${err.message}`, 5);
      }
      const shell = await page.evaluate(() => {
        const disp = (sel) => {
          const e = document.querySelector(sel);
          return e ? getComputedStyle(e).display : null;
        };
        const rect = (sel) => {
          const e = document.querySelector(sel);
          if (!e) return null;
          const r = e.getBoundingClientRect();
          return { x: r.x, y: r.y, w: r.width, h: r.height, bottom: r.bottom };
        };
        const tabs = Array.from(document.querySelectorAll('.phone-tabbar .phone-tab')).map((e) => ({
          text: e.textContent.trim(),
          active: e.classList.contains('active'),
          current: e.getAttribute('aria-current'),
          h: e.getBoundingClientRect().height,
        }));
        const head = document.querySelector('.phone-header');
        return {
          vw: window.innerWidth,
          vh: window.innerHeight,
          overflowX: document.documentElement.scrollWidth - window.innerWidth,
          sidebar: disp('.sidebar'),
          header: disp('.phone-header'),
          headerRect: rect('.phone-header'),
          headerText: head ? head.innerText.replace(/\s+/g, ' ').trim() : '',
          tabbar: disp('.phone-tabbar'),
          tabbarPos: document.querySelector('.phone-tabbar') ? getComputedStyle(document.querySelector('.phone-tabbar')).position : null,
          tabbarRect: rect('.phone-tabbar'),
          typesTab: !!document.querySelector('.phone-tabbar a[href="#/types"]'),
          tabs,
        };
      });
      // The member check user has no ADMIN nav: 3 bottom tabs, no Types.
      const tabNames = ['Now', 'All work', 'Schedule'];
      const tabsOk = shell.tabs.length === 3 && shell.tabs.map((t) => t.text).join('|') === tabNames.join('|') && !shell.typesTab && shell.tabs.every((t) => t.h >= 43.5) && shell.tabs.filter((t) => t.active).length === 1 && shell.tabs.some((t) => t.active && t.current === 'page');
      const headOk = shell.header === 'flex' && shell.headerRect && shell.headerRect.h >= 44 && shell.headerRect.y <= 1 && shell.headerRect.w <= shell.vw + 0.5 && /Work Data/.test(shell.headerText);
      const tabbarOk = shell.tabbar === 'flex' && shell.tabbarPos === 'fixed' && shell.tabbarRect && shell.tabbarRect.bottom <= shell.vh + 0.5 && shell.tabbarRect.bottom >= shell.vh - 1;
      const sidebarHidden = shell.sidebar === 'none';
      if (!sidebarHidden || !headOk || !tabbarOk || !tabsOk || shell.overflowX > 0) {
        await page.screenshot({ path: out, timeout: 15000 }).catch(() => {});
        fail(
          `error: phone shell mismatch: sidebar=${shell.sidebar} header=${shell.header} headRect=${JSON.stringify(shell.headerRect)} tabbar=${shell.tabbar}/${shell.tabbarPos} tabRect=${JSON.stringify(shell.tabbarRect)} tabs=${JSON.stringify(shell.tabs)} overflowX=${shell.overflowX} headerText="${shell.headerText}"`,
          5
        );
      }
      phoneLine = `\nphone: viewport=${shell.vw}x${shell.vh} sidebar=${shell.sidebar} header=${shell.header} h=${Math.round(shell.headerRect.h)} tabbar=${shell.tabbar}/${shell.tabbarPos} tabs=${shell.tabs.map((t) => t.text + (t.active ? '*' : '')).join('|')} overflowX=${shell.overflowX}`;
    }

    // --dark: click the desktop top bar theme toggle, verify Look B tokens applied.
    let themeLine = '';
    if (wantDark) {
      try {
        await page.waitForSelector('.desktop-topbar .theme-toggle', { timeout: 8000 });
        await page.click('.desktop-topbar .theme-toggle');
        await page.waitForFunction(
          () => document.documentElement.dataset.theme === 'dark',
          undefined,
          { timeout: 5000 }
        );
      } catch (err) {
        await page.screenshot({ path: out, timeout: 15000 }).catch(() => {});
        fail(`error: dark theme toggle failed: ${err.message}`, 5);
      }
      const theme = await page.evaluate(() => {
        const body = getComputedStyle(document.body);
        const card = document.querySelector('.stat-card, .card');
        const cardStyle = card ? getComputedStyle(card) : null;
        let stored = null;
        try {
          stored = window.localStorage.getItem('workdata.theme');
        } catch {
          stored = null;
        }
        const toggle = document.querySelector('.desktop-topbar .theme-toggle');
        return {
          attr: document.documentElement.dataset.theme,
          bg: body.backgroundColor,
          text: body.color,
          cardBg: cardStyle ? cardStyle.backgroundColor : null,
          cardText: cardStyle ? cardStyle.color : null,
          stored,
          pressed: toggle ? toggle.getAttribute('aria-pressed') : null,
        };
      });
      const expectedBg = 'rgb(20, 17, 14)'; // #14110E Look B page bg
      const expectedCard = 'rgb(31, 27, 23)'; // #1F1B17 Look B card
      if (theme.attr !== 'dark' || theme.bg !== expectedBg || theme.stored !== 'dark') {
        await page.screenshot({ path: out, timeout: 15000 }).catch(() => {});
        fail(
          `error: dark theme not applied: attr=${theme.attr} bg=${theme.bg} stored=${theme.stored}`,
          5
        );
      }
      if (!theme.cardBg) {
        await page.screenshot({ path: out, timeout: 15000 }).catch(() => {});
        fail('error: no card found for dark surface check', 5);
      }
      if (theme.cardBg !== expectedCard) {
        await page.screenshot({ path: out, timeout: 15000 }).catch(() => {});
        fail(`error: dark card surface mismatch: ${theme.cardBg}`, 5);
      }
      themeLine = `\ntheme: mode=dark attr=${theme.attr} bg=${theme.bg} text=${theme.text} card=${theme.cardBg} stored=${theme.stored} pressed=${theme.pressed}`;
    }

    try {
      await page.screenshot({ path: out, timeout: 15000 });
    } catch (err) {
      fail(`error: screenshot failed: ${err.message}`, 3);
    }

    let size = 0;
    try {
      size = fs.statSync(out).size;
    } catch {
      size = 0;
    }
    if (size < 15000) {
      fail(`error: screenshot too small: ${size} bytes`, 6);
    }
    const authFlag = authMode === 'signed-in' ? '1' : authMode === 'anonymous' ? 'anon' : '0';
    console.log(
      `metrics: route="${route}" bytes=${size} expected_ok=1 auth=${authFlag} browser_errors=${browserErrors.length}${phoneLine}${themeLine}`
    );
    for (const line of browserErrors) {
      console.log(`browser-error: ${line}`);
    }
  } catch (err) {
    console.error(`error: ${err.message}`);
    exitCode = 3;
  } finally {
    await browser.close().catch(() => {});
  }
  process.exit(exitCode);
})();
