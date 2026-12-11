// 「今月の開運日一覧」の画像（X の固定ポスト・月間まとめ用）を brand/monthly/ に書き出す。
//   cd affiliate-bot/tools/monthly_image && npm install && node render.js 2026-12 13
// 暦のデータは python -m bot.months が計算する。Playwright（Chromium）が必要。
const { chromium } = require('playwright');
const { execFileSync } = require('child_process');
const path = require('path');

(async () => {
  const [start, count = '1'] = process.argv.slice(2);
  if (!/^\d{4}-\d{2}$/.test(start || '')) { console.error('使い方: node render.js 2026-12 13'); process.exit(1); }
  const root = path.resolve(__dirname, '..', '..');
  const months = JSON.parse(execFileSync('python3', ['-m', 'bot.months', start, count], { cwd: root, encoding: 'utf8' }));
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1200, height: 675 }, deviceScaleFactor: 1 });
  const errors = [];
  page.on('console', m => m.type() === 'error' && errors.push(m.text()));
  page.on('requestfailed', q => errors.push('failed ' + q.url()));
  await page.goto('file://' + path.join(__dirname, 'monthly.html'));
  for (const m of months) {
    await page.evaluate(data => window.draw(data), m);
    await page.evaluate(() => document.fonts.ready);
    const name = `${m.year}-${String(m.month).padStart(2, '0')}.jpg`;
    await page.screenshot({ path: path.join(root, 'brand', 'monthly', name), type: 'jpeg', quality: 90, clip: { x: 0, y: 0, width: 1200, height: 675 } });
    console.log(name);
  }
  const loaded = await page.evaluate(() => [...document.fonts].filter(f => f.status === 'loaded').length);
  console.log('fonts loaded', loaded, 'errors', errors.length, errors.slice(0, 3));
  await browser.close();
  if (errors.length || !loaded) process.exit(1);
})();
