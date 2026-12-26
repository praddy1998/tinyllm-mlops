const { chromium } = require('playwright');
(async () => {
  const b = await chromium.launch({args: ['--allow-file-access-from-files']});
  const c = await b.newContext({viewport: {width: 1280, height: 720}, recordVideo: {dir: 'video', size: {width: 1280, height: 720}}});
  const p = await c.newPage();
  const t0 = Date.now();
  await p.goto('file://' + __dirname + '/index.html');
  await p.waitForFunction(() => window.ready);
  await p.waitForTimeout(800);
  const start = (Date.now() - t0) / 1000;
  await p.evaluate(() => window.player.play());
  await p.waitForFunction(() => window.done, null, {timeout: 200000, polling: 500});
  await p.waitForTimeout(2500);
  await c.close(); await b.close();
  console.log('start', start);
})();
