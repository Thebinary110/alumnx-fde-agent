// Renders docs/design/*.svg to PNG (2x) and to one PDF, one sheet per A3 landscape page.
//   NODE_PATH=<folder that contains playwright-core> node docs/diagrams/render.cjs
const fs = require('fs');
const path = require('path');
const { chromium } = require('playwright-core');

const dir = path.resolve(__dirname, '..', 'design');
const sheets = fs.readdirSync(dir).filter((f) => f.endsWith('.svg')).sort();

(async () => {
  const browser = await chromium.launch({ headless: true, args: ['--no-sandbox'] });
  const page = await (await browser.newContext({ viewport: { width: 1680, height: 1188 }, deviceScaleFactor: 2 })).newPage();
  for (const file of sheets) {
    const svg = fs.readFileSync(path.join(dir, file), 'utf8');
    await page.setContent(`<html><body style="margin:0;background:#fff">${svg}</body></html>`);
    await page.screenshot({ path: path.join(dir, file.replace('.svg', '.png')), clip: { x: 0, y: 0, width: 1680, height: 1188 } });
    console.log('png', file.replace('.svg', '.png'));
  }
  const pages = sheets.map((f) => `<div class="sheet">${fs.readFileSync(path.join(dir, f), 'utf8')}</div>`).join('');
  await page.setContent(`<html><head><title>Alumnx assistant: agent design set</title><style>@page{size:420mm 297mm;margin:0}body{margin:0}.sheet{width:420mm;height:297mm;page-break-after:always;overflow:hidden}.sheet svg{width:420mm;height:297mm;display:block}</style></head><body>${pages}</body></html>`);
  await page.pdf({ path: path.join(dir, 'alumnx-assistant-design-set.pdf'), width: '420mm', height: '297mm', printBackground: true });
  console.log('pdf alumnx-assistant-design-set.pdf,', sheets.length, 'pages');
  await browser.close();
})().catch((e) => { console.error(e.message); process.exit(1); });
