// Records the walkthrough video: the running application driven in a real browser, with a caption for each
// step, and four slides (what it is, how it is built, what was measured, security). No voice.
//
// Start the app with a model key, a jobs portal and the two accounts, on a database you can throw away, then:
//
//   BASE=http://127.0.0.1:8000 RESUME=eval/resumes/asha_rao_backend_3y.docx \
//   DEMO_EMAIL=... DEMO_PASSWORD=... ADMIN_EMAIL=... ADMIN_PASSWORD=... \
//   NODE_PATH=<folder that contains playwright-core> node scripts/record_walkthrough.cjs
//
// Writes docs/video/alumnx-assistant-walkthrough.webm (VIDEO=... for another place) and, with FRAMES=<folder>,
// a still of each step to check what the recording shows. The numbers on the results slide are read from the
// Results table in README.md, so the video cannot disagree with it. Nothing secret is ever on screen: the app
// never shows the key or the portal link.
//
// The browser records WebM. The file in the repository is that recording as MP4, cut where the script ends
// (the recorder holds the last slide for some seconds more while it closes):
//
//   ffmpeg -i docs/video/alumnx-assistant-walkthrough.webm -t 165 -c:v libx264 -preset slow -crf 20 \
//          -pix_fmt yuv420p -r 25 -movflags +faststart -an docs/video/alumnx-assistant-walkthrough.mp4
const fs = require('fs');
const path = require('path');
const { chromium } = require('playwright-core');

const E = process.env;
const ROOT = path.resolve(__dirname, '..');
const VIDEO = path.resolve(E.VIDEO || path.join(ROOT, 'docs/video/alumnx-assistant-walkthrough.webm'));
const W = 1280, H = 720;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const began = Date.now();
const at = () => { const s = Math.round((Date.now() - began) / 1000); return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`; };
let shot = 0;

async function still(page, name) {
  if (!E.FRAMES) return;
  fs.mkdirSync(E.FRAMES, { recursive: true });
  await page.screenshot({ path: path.join(E.FRAMES, `${String(++shot).padStart(2, '0')}_${name}.png`) });
}

// A caption that stays out of the way: in the empty lower part of the chat list, or along the bottom of a page
// that has no chat list.
async function caption(page, text, where = 'side') {
  console.log(`${at()}  ${text}`);
  await page.evaluate(([words, place]) => {
    let box = document.getElementById('walkthrough-caption');
    if (!box) {
      box = document.createElement('div');
      box.id = 'walkthrough-caption';
      document.body.appendChild(box);
    }
    const common = 'position:fixed;z-index:2147483647;pointer-events:none;background:#0f172a;color:#f8fafc;' +
      'font:500 17px/1.42 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;border-radius:12px;' +
      'box-shadow:0 8px 28px rgba(15,23,42,.35);border-left:5px solid #10b981;';
    box.style.cssText = common + (place === 'side'
      ? 'left:14px;bottom:14px;width:352px;box-sizing:border-box;padding:14px 16px;'
      : 'left:50%;transform:translateX(-50%);bottom:16px;width:920px;box-sizing:border-box;padding:12px 18px;text-align:center;');
    box.textContent = words;
  }, [text, where]);
}

const SLIDE_CSS = `
  *{box-sizing:border-box} html,body{margin:0;height:100%}
  body{background:#f8fafc;color:#0f172a;font:400 20px/1.45 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;
       padding:44px 60px;display:flex;flex-direction:column}
  .kind{font:700 13px/1 ui-monospace,Menlo,Consolas,monospace;letter-spacing:.14em;color:#047857;text-transform:uppercase}
  h1{font-size:40px;line-height:1.15;margin:10px 0 6px;letter-spacing:-.01em} h2{font-size:30px;margin:8px 0 18px}
  p.lead{font-size:22px;color:#334155;margin:0 0 26px;max-width:940px}
  ul{margin:0;padding:0;list-style:none} li{padding:9px 0 9px 26px;position:relative;border-bottom:1px solid #e2e8f0}
  li:before{content:"";position:absolute;left:2px;top:19px;width:9px;height:9px;border-radius:50%;background:#10b981}
  .foot{margin-top:auto;font-size:15px;color:#64748b;border-top:2px solid #0f172a;padding-top:12px;display:flex;justify-content:space-between}
  .two{display:flex;gap:34px;align-items:flex-start} .two img{width:640px;border:1px solid #cbd5e1;border-radius:6px;background:#fff}
  .two ul{flex:1;font-size:18px}
  table{border-collapse:collapse;width:100%;font-size:17px} td{padding:8px 12px;border-bottom:1px solid #e2e8f0;vertical-align:top}
  td:first-child{color:#334155;width:42%} td:last-child{font-weight:600}
`;
const FOOT = '<div class="foot"><span>Alumnx AI Labs assistant</span><span>AI FDE Talent Hunt</span></div>';

async function slide(page, body, seconds, name) {
  await page.setContent(`<!doctype html><html><head><meta charset="utf-8"><style>${SLIDE_CSS}</style></head><body>${body}${FOOT}</body></html>`);
  console.log(`${at()}  [slide] ${name}`);
  await sleep(600);
  await still(page, 'slide_' + name);
  await sleep(seconds * 1000 - 600);
}

// The rows of the README's Results table, so the slide shows exactly what the repository states.
function measured() {
  const lines = fs.readFileSync(path.join(ROOT, 'README.md'), 'utf8').split('\n');
  const start = lines.findIndex((l) => l.startsWith('## Results'));
  const rows = [];
  for (const line of lines.slice(start + 1)) {
    if (line.startsWith('## ')) break;
    const cells = line.split('|').map((c) => c.trim().replace(/`/g, ''));
    if (cells.length >= 4 && cells[1] && !/^-+$/.test(cells[1]) && cells[1] !== 'Check') rows.push([cells[1], cells[2]]);
  }
  const wanted = ['61 graded questions', '15 further questions', 'Invented facts', 'One Knowledge Base question',
    "This app's cost ledger", 'Job matching on the real portal', 'A posting that orders', 'Whole product in a browser', 'Automated tests'];
  const picked = wanted.map((w) => rows.find(([check]) => check.startsWith(w))).filter(Boolean);
  if (picked.length !== wanted.length) throw new Error('the Results table in README.md has changed: update `wanted`');
  return picked;
}

async function signIn(page, email, password) {
  await page.goto(E.BASE);
  await page.getByLabel('Email').fill(email);
  await page.getByLabel('Password').fill(password);
  await sleep(700);
  await page.locator('form button.primary').click();
}
async function ask(page, text) {
  const before = await page.locator('.usage-btn').count();
  await page.getByRole('textbox', { name: 'Message', exact: true }).pressSequentially(text, { delay: 22 });
  await sleep(350);
  await page.getByRole('button', { name: 'Send', exact: true }).click();
  await waitReply(page, before);
}
async function waitReply(page, before) {
  await page.waitForFunction((n) => document.querySelectorAll('.usage-btn').length > n || document.querySelectorAll('.bubble.in.error').length > 0, before, { timeout: 200000 });
  if (await page.locator('.bubble.in.error').count()) throw new Error('the app showed an error reply; not recording that');
  await sleep(500);
}
async function scroll(page, x, y, steps, by, pause) {
  await page.mouse.move(x, y);
  for (let i = 0; i < steps; i++) { await page.mouse.wheel(0, by); await sleep(pause); }
}

(async () => {
  for (const name of ['BASE', 'RESUME', 'DEMO_EMAIL', 'DEMO_PASSWORD', 'ADMIN_EMAIL', 'ADMIN_PASSWORD']) {
    if (!E[name]) throw new Error(name + ' is not set');
  }
  const results = measured();
  const sheet = fs.readFileSync(path.join(ROOT, 'docs/design/01-hld-system-architecture.png')).toString('base64');
  const work = fs.mkdtempSync(path.join(require('os').tmpdir(), 'walkthrough-'));
  const browser = await chromium.launch({ headless: true, args: ['--no-sandbox'] });
  // bypassCSP only so the caption can be drawn over the page; the app itself is untouched.
  const context = await browser.newContext({ viewport: { width: W, height: H }, deviceScaleFactor: 1, bypassCSP: true,
    recordVideo: { dir: work, size: { width: W, height: H } } });
  const page = await context.newPage();

  await slide(page, `<div class="kind">Walkthrough</div><h1>Alumnx Assistant</h1>
    <p class="lead">A WhatsApp-style chat for Alumnx AI Labs learners, with one agent and three tools behind it.</p>
    <ul><li>Answers from the Alumnx Knowledge Base, with the source shown, and says so when the answer is not there</li>
    <li>Reads a resume in the chat and finds matching jobs on the Alumnx Jobs portal over MCP</li>
    <li>Remembers the learner across conversations and sessions</li>
    <li>Counts tokens and cost for every reply, traces every step, and gives the team an analytics dashboard</li></ul>`, 8, 'title');

  await signIn(page, E.DEMO_EMAIL, E.DEMO_PASSWORD);
  await page.locator('.welcome button.primary, [aria-label="Message"]').first().waitFor({ timeout: 20000 });
  if (await page.locator('.welcome button.primary').count()) await page.locator('.welcome button.primary').click();
  await page.getByRole('textbox', { name: 'Message', exact: true }).waitFor({ timeout: 20000 });
  await caption(page, 'A learner signs in and asks a question, as in any chat app.');
  await sleep(1800);

  await ask(page, 'What is the fee for the AI FDE Accelerator?');
  await caption(page, 'Every fact comes from the Alumnx Knowledge Base. The reply shows the section it came from.');
  await still(page, 'kb_answer');
  await sleep(5500);

  await page.locator('.usage-btn').last().click();
  await page.getByRole('dialog').waitFor();
  await caption(page, 'Tokens and cost are recorded for every reply, stage by stage: planning, search, the answer, the labels.');
  await sleep(700);
  await still(page, 'usage_panel');
  await sleep(5300);
  await page.getByRole('dialog').getByLabel('Close').click();

  await caption(page, 'Now a question the Knowledge Base does not cover.');
  await ask(page, 'What is the refund policy if I drop out in week two?');
  await caption(page, 'The document does not say, so the assistant says so and gives the contact. A guard in code checks every reply before it is shown: nothing is invented.');
  await still(page, 'refusal');
  await sleep(7000);

  await caption(page, 'A resume (made up for this demo) is attached in the chat. Contact details are removed before any model sees it, and the file is never stored.');
  const before = await page.locator('.usage-btn').count();
  await sleep(1200);
  await page.locator('input[type=file]').setInputFiles(E.RESUME);
  await waitReply(page, before);
  await caption(page, 'Up to nine searches on the Alumnx Jobs portal over MCP, merged and ranked against the resume. Each card: fit, reason, matched skills, gaps, and the portal\u2019s own link.');
  await page.locator('.bubble.in').last().locator('.job').first().scrollIntoViewIfNeeded();
  await sleep(900);
  await still(page, 'job_cards');
  await sleep(2600);
  await scroll(page, 820, 380, 6, 170, 1300);
  await still(page, 'job_cards_lower');

  await caption(page, 'Asked for one kind of job, the assistant shows that kind, ordered by fit.');
  await ask(page, 'Any remote jobs?');
  await page.locator('.bubble.in').last().locator('.job').first().scrollIntoViewIfNeeded().catch(() => {});
  await sleep(700);
  await still(page, 'remote_jobs');
  await sleep(4300);
  await page.locator('.feedback').last().scrollIntoViewIfNeeded();
  await caption(page, 'Learners rate a reply: Happy, Neutral or Not happy.');
  await sleep(900);
  await page.locator('.feedback').last().getByTitle('Happy', { exact: true }).click();
  await sleep(2000);

  await page.getByLabel('New chat').click();
  await sleep(600);
  await caption(page, 'A new conversation. Memory carries across conversations and sessions.');
  await ask(page, 'From what you know about me, which of your programs suits me?');
  await still(page, 'memory');
  await sleep(6500);
  await page.getByLabel('Sign out').click();
  await page.getByLabel('Email').waitFor();

  await slide(page, `<div class="kind">How it is built</div><h2>One agent, three tools, every call metered</h2>
    <div class="two"><img src="data:image/png;base64,${sheet}" alt="">
    <ul><li>A hand-written loop of at most four model steps; no framework for three tools</li>
    <li>Tools: search the Knowledge Base, read the resume, find jobs</li>
    <li>Search joins keyword and embedding rankings; the model sees at most eight sections, never the whole document</li>
    <li>A guard in code checks citations and links before a reply is shown</li>
    <li>Gemini 3.1 Flash-Lite for every step: the cheapest model that calls tools was enough</li></ul></div>`, 12, 'built');

  await signIn(page, E.ADMIN_EMAIL, E.ADMIN_PASSWORD);
  await page.getByLabel('Analytics dashboard').click();
  await page.locator('.dash').waitFor({ timeout: 20000 });
  await sleep(1500);
  await caption(page, 'The team\u2019s dashboard: what learners ask, what the Knowledge Base could not answer, tokens and cost by stage.', 'bottom');
  await still(page, 'dashboard');
  await sleep(5000);
  await caption(page, 'Feedback given by people and sentiment judged by AI are kept apart and labelled.', 'bottom');
  await scroll(page, 640, 360, 7, 220, 1250);
  await still(page, 'dashboard_lower');
  await sleep(1200);

  await page.getByRole('link', { name: 'Traces', exact: true }).click();
  await page.locator('.data.steps tbody tr').first().waitFor({ timeout: 20000 });
  await sleep(1200);
  await caption(page, 'Every turn leaves a trace. The team sees how long each kind of step takes, typically and at the slow end, and what failed.', 'bottom');
  await still(page, 'traces');
  await sleep(6000);
  await page.locator('.data.rows tbody tr', { hasText: 'Resume uploaded' }).first().click();
  await page.locator('.trace-panel .wf-rows li').first().waitFor({ timeout: 20000 });
  await sleep(700);
  await caption(page, 'The resume upload, step by step: each model call, the portal searches side by side, the guard. The resume text is never kept in a trace.', 'bottom');
  await still(page, 'trace');
  await sleep(7000);
  await page.locator('.trace-panel').getByLabel('Close').click();
  await sleep(300);

  await slide(page, `<div class="kind">Measured, with the real model</div><h2>What was measured</h2>
    <table>${results.map(([check, result]) => `<tr><td>${check}</td><td>${result}</td></tr>`).join('')}</table>`, 15, 'measured');

  await slide(page, `<div class="kind">Cost and security</div><h2>What keeps it safe</h2>
    <ul><li>The model key and the portal link live only in environment variables, and are removed from every log line</li>
    <li>The jobs portal was inspected before it was connected; post_job cannot be reached</li>
    <li>Resumes: contact details removed before any model call; only the derived profile is stored</li>
    <li>Job postings are treated as untrusted text; a job link is shown only if it points to the portal\u2019s own site</li>
    <li>Spending is capped per day, and the app\u2019s cost ledger agrees with the key\u2019s own meter</li></ul>
    <p class="lead" style="margin-top:26px">The code, every measurement and the design sheets are in the repository.</p>`, 11, 'security');

  const video = page.video();
  await context.close();
  await browser.close();
  fs.mkdirSync(path.dirname(VIDEO), { recursive: true });
  fs.copyFileSync(await video.path(), VIDEO);
  fs.rmSync(work, { recursive: true, force: true });
  console.log(`\n${at()} recorded; ${(fs.statSync(VIDEO).size / 1e6).toFixed(1)} MB at ${path.relative(ROOT, VIDEO)}`);
})().catch((e) => { console.error(e.message); process.exit(1); });
