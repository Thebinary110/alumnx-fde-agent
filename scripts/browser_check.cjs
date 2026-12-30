// Drives the running application in a real browser, as a learner and then as the admin: sign-in, a Knowledge
// Base question with its source, a follow-up, a question the Knowledge Base cannot answer, feedback, the usage
// panel, a resume upload with job cards, a request for one kind of job, memory in a new chat and after signing
// in again, phone widths, then the dashboard and the traces of the turns just made. Fails on any error in the
// browser console.
//
// Start the app with a model key, a jobs portal and the two accounts, then:
//
//   BASE=http://127.0.0.1:8000 OUT=/tmp/shots RESUME=eval/resumes/asha_rao_backend_3y.docx \
//   DEMO_EMAIL=... DEMO_PASSWORD=... ADMIN_EMAIL=... ADMIN_PASSWORD=... \
//   NODE_PATH=<folder that contains playwright-core> node scripts/browser_check.cjs
//
// The job checks expect the stand-in portal (eval/jobs_check.py --serve 8791), whose links are
// https://jobs.example.org/jNN. With PORTAL=live they expect the real Alumnx Jobs portal instead: its links,
// and for the React request whatever the portal finds that day. Run it against a database you can throw away:
// it creates chats and feedback.
const { chromium } = require('playwright-core');
const E = process.env;
const LIVE = E.PORTAL === 'live';
const PORTAL_LINK = LIVE ? /^https:\/\/alumnx\.com\/jobs\/[0-9a-f]+$/ : /^https:\/\/jobs\.example\.org\/j\d+$/;
const log = (...a) => console.log(...a);
let failures = 0;
const check = (ok, what, detail = '') => { failures += ok ? 0 : 1; log(`  [${ok ? 'ok  ' : 'FAIL'}] ${what}${detail ? ': ' + detail : ''}`); };
const flat = (s, n = 300) => s.replace(/\n+/g, ' / ').slice(0, n);

async function signIn(page, email, password) {
  await page.goto(E.BASE);
  await page.getByLabel('Email').fill(email);
  await page.getByLabel('Password').fill(password);
  await page.locator('form button.primary').click();
}
async function waitReply(page, before, ms = 200000) {
  await page.waitForFunction((n) => document.querySelectorAll('.usage-btn').length > n || document.querySelectorAll('.bubble.in.error').length > 0, before, { timeout: ms });
  const bubble = page.locator('.bubble.in').last();
  return { text: (await bubble.innerText()).trim(), sources: await bubble.locator('.source').allInnerTexts(),
           tag: await bubble.locator('.tag').allInnerTexts(), jobs: await bubble.locator('.job').count(),
           usage: (await bubble.locator('.usage-btn').allInnerTexts()).join(' '), bubble };
}
async function ask(page, text) {
  const before = await page.locator('.usage-btn').count();
  await page.getByRole('textbox', { name: 'Message', exact: true }).fill(text);
  const began = Date.now();
  await page.getByRole('button', { name: 'Send', exact: true }).click();
  const r = await waitReply(page, before);
  r.seconds = ((Date.now() - began) / 1000).toFixed(1);
  log(`     > ${text}\n       ${r.seconds} s | ${flat(r.text)}${r.sources.length ? ' | sources ' + JSON.stringify(r.sources) : ''}${r.tag.length ? ' | tag ' + JSON.stringify(r.tag) : ''}`);
  return r;
}

(async () => {
  const browser = await chromium.launch({ headless: true, args: ['--no-sandbox'] });
  const context = await browser.newContext({ viewport: { width: 1280, height: 900 }, deviceScaleFactor: 1 });
  const page = await context.newPage();
  const problems = [];
  // "Am I signed in?" is answered 401 when nobody is: that one request is expected to fail, nothing else is.
  const expected = (m) => /status of 401/.test(m.text()) && /\/api\/auth\/me$/.test((m.location() || {}).url || '');
  page.on('console', (m) => { if (m.type() === 'error' && !expected(m)) problems.push(m.text().slice(0, 200) + ' @ ' + ((m.location() || {}).url || '')); });
  page.on('pageerror', (e) => problems.push('pageerror ' + String(e).slice(0, 200)));

  log('Learner');
  await signIn(page, E.DEMO_EMAIL, E.DEMO_PASSWORD);
  await page.locator('.welcome button.primary, [aria-label="Message"]').first().waitFor({ timeout: 20000 });
  if (await page.locator('.welcome button.primary').count()) await page.locator('.welcome button.primary').click();
  await page.getByRole('textbox', { name: 'Message', exact: true }).waitFor({ timeout: 20000 });
  check(true, 'signed in and a chat opened');

  let r = await ask(page, 'Hi, I am Priya. I have worked as a backend developer for three years.');
  check(!r.tag.length && r.text.length > 10, 'a greeting gets a normal reply, not a refusal');

  r = await ask(page, 'What is the fee for the AI FDE Accelerator?');
  check(/20,?060/.test(r.text) && r.sources.length > 0, 'a Knowledge Base question is answered with the fee and a source', r.usage);

  r = await ask(page, 'And what does the one for senior professionals cost?');
  check(/1,?25,?000/.test(r.text), 'a follow-up that only makes sense with the earlier turn is answered');

  r = await ask(page, 'What is the refund policy if I drop out in week two?');
  check(r.tag.join(' ').includes('Not in the Knowledge Base'), 'a question the Knowledge Base does not cover is refused, not invented');

  await page.locator('.feedback').nth(1).getByTitle('Happy', { exact: true }).click();
  await page.locator('.feedback').last().getByTitle('Not happy', { exact: true }).click();
  await page.waitForTimeout(800);
  check((await page.locator('.feedback button[aria-pressed="true"]').count()) === 2, 'two replies rated (Happy, Not happy)');

  await page.locator('.usage-btn').nth(1).click();
  const panel = page.getByRole('dialog');
  await panel.waitFor();
  await page.waitForTimeout(600);
  const panelText = flat(await panel.innerText(), 2400);
  log('     usage panel: ' + panelText.slice(0, 600));
  check(/Input tokens/.test(panelText) && /Searched the Knowledge Base/.test(panelText), 'the usage panel shows tokens, cost by stage and the steps taken');
  const timeline = await panel.locator('.wf-rows .wf-label').allInnerTexts();
  check(timeline.length >= 8 && timeline.includes('Answer guard') && timeline.includes('Writing the reply'),
    'the usage panel shows where the time went, step by step', timeline.length + ' steps');
  await page.screenshot({ path: E.OUT + '/1_chat_usage.png' });
  await panel.getByLabel('Close').click();

  const before = await page.locator('.usage-btn').count();
  await page.locator('input[type=file]').setInputFiles(E.RESUME);
  r = await waitReply(page, before);
  log('     after the resume: ' + flat(r.text, 900));
  check(!/section of the app|jobs (section|tab|page)/i.test(r.text.split('\n')[0] + r.text), 'the reply does not point to a part of the app that does not exist');
  log('     job cards shown: ' + r.jobs);
  check(r.jobs > 0, 'the resume upload brings back job cards');
  let resumeLinks = [];
  if (r.jobs > 0) {
    const links = await r.bubble.locator('.job-link').evaluateAll((as) => as.map((a) => a.href));
    resumeLinks = links;
    const fits = await r.bubble.locator('.fit strong').allInnerTexts();
    const firstTitle = await r.bubble.locator('.job h4').first().innerText();
    log('     first card: ' + firstTitle + ' | fits ' + fits.join(', ') + ' | links ' + links.join(' '));
    check(links.length === r.jobs && links.every((l) => PORTAL_LINK.test(l)), "every card carries the portal's own link");
    check(fits.length === r.jobs && fits.map(Number).every((f, i, a) => i === 0 || a[i - 1] >= f), 'cards are ordered by fit, best first');
    check(/AI Engineer|Forward Deployed|Backend|FDE/.test(firstTitle), 'the first card suits a backend developer who has built RAG and MCP');
    check((await r.bubble.locator('.why').count()) === r.jobs, 'every card says why it fits');
  }
  await page.waitForTimeout(400);
  await page.screenshot({ path: E.OUT + '/2_chat_resume.png' });

  r = await ask(page, 'Any frontend jobs in React?');
  const asked = await r.bubble.locator('.job h4').allInnerTexts();
  log('     cards after asking for React jobs: ' + JSON.stringify(asked));
  if (LIVE) {
    // Real postings: the portal finds the ones that mention React, which their titles need not say. What can be
    // checked is that the request changed what is shown, that the links are the portal's, and what the reply says.
    const askedLinks = await r.bubble.locator('.job-link').evaluateAll((as) => as.map((a) => a.href));
    log('     reply: ' + flat(r.text, 500));
    check(r.jobs > 0 && askedLinks.every((l) => PORTAL_LINK.test(l)), 'asking for React jobs shows postings from the portal with its links');
    check(askedLinks.join(' ') !== resumeLinks.join(' '), 'the request changed what is shown: not the resume matches again');
    check(/React/i.test(r.text), 'the reply speaks about React');
  } else {
    check(r.jobs > 0 && asked.every((t) => /React|Frontend|Software Engineer/i.test(t)), 'asking for React jobs shows React jobs and nothing in their place');
  }
  await page.screenshot({ path: E.OUT + '/2b_chat_jobs.png' });

  await page.waitForTimeout(9000);   // the labelling step also notes what it learnt about the user
  await page.getByLabel('New chat').click();
  await page.waitForTimeout(800);
  r = await ask(page, 'From what you know about me, which of your programs suits me?');
  check(/backend|three years|3 years|developer|resume/i.test(r.text) && /Accelerator/i.test(r.text), 'a new chat still knows who the user is (memory across conversations)');

  await page.getByLabel('Sign out').click();
  await page.getByLabel('Email').waitFor();
  await signIn(page, E.DEMO_EMAIL, E.DEMO_PASSWORD);
  await page.getByRole('textbox', { name: 'Message', exact: true }).waitFor({ timeout: 20000 });
  await page.waitForTimeout(1200);
  const listText = flat(await page.locator('.chat-list').innerText(), 240);
  log('     chats listed after signing in again: ' + listText);
  check(/Hi, I am Priya/i.test(listText), 'after signing out and in again the earlier conversations are listed');
  await page.locator('.chat-open', { hasText: 'Hi, I am Priya' }).first().click();
  await page.waitForTimeout(1500);
  const bubbles = await page.locator('.bubble').count();
  check(bubbles >= 10, 'the earlier conversation opens with its messages', bubbles + ' bubbles');
  r = await ask(page, 'Remind me, which program fee did I ask about first?');
  check(/accelerator/i.test(r.text), 'the conversation carries on after the new session');

  await page.setViewportSize({ width: 400, height: 820 });
  await page.waitForTimeout(600);
  let over = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  check(over <= 0, 'the chat does not scroll sideways on a phone', 'overflow ' + over + ' px');
  await page.screenshot({ path: E.OUT + '/3_chat_phone.png' });
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.waitForTimeout(400);
  await page.getByLabel('Sign out').click();

  log('Team (dashboard)');
  await page.getByLabel('Email').waitFor();
  await page.waitForTimeout(8000);     // the labelling step runs after the reply; give the last one time
  await signIn(page, E.ADMIN_EMAIL, E.ADMIN_PASSWORD);
  await page.getByLabel('Analytics dashboard').click();
  await page.locator('.dash').waitFor({ timeout: 20000 });
  await page.waitForTimeout(2500);
  const dash = (await page.locator('.dash').innerText()).replace(/\n+/g, ' | ');
  log('     dashboard: ' + dash.slice(0, 2600));
  check(/own meter/.test(dash), "the dashboard shows the key's own meter");
  check(!/Stand-in/.test(dash), 'the dashboard says a real model is configured');
  check(/Human/.test(dash) && /AI-evaluated/.test(dash), 'human feedback and AI-evaluated sentiment are shown apart');
  check(/refund/i.test(dash), 'the question the Knowledge Base could not answer is listed for the team');
  await page.screenshot({ path: E.OUT + '/4_dashboard.png', fullPage: true });

  log('Team (traces)');
  await page.getByRole('link', { name: 'Traces', exact: true }).click();
  await page.locator('.data.steps tbody tr').first().waitFor({ timeout: 20000 });
  await page.waitForTimeout(1500);
  const obs = (await page.locator('.dash').innerText()).replace(/\n+/g, ' | ');
  log('     traces: ' + obs.slice(0, 1800));
  check(/Typical reply time/.test(obs) && /Writing the reply/.test(obs) && /Answer guard/.test(obs),
    'the traces page shows reply times and how long each kind of step takes');
  const traced = await page.locator('.data.rows tbody tr').count();
  check(traced >= 6, 'the turns of this run each left a trace', traced + ' traces listed');
  await page.screenshot({ path: E.OUT + '/6_traces.png', fullPage: true });
  await page.locator('.data.rows tbody tr', { hasText: 'Resume uploaded' }).first().click();
  const tracePanel = page.locator('.trace-panel');
  await tracePanel.locator('.wf-rows li').first().waitFor({ timeout: 20000 });
  const steps = await tracePanel.locator('.wf-rows .wf-label').allInnerTexts();
  log('     resume trace: ' + steps.join(' > ').slice(0, 900));
  check(['Removing contact details', 'Reading the resume', 'Tool: find jobs', 'Ranking jobs', 'Answer guard'].every((n) => steps.includes(n)) && steps.some((n) => n.startsWith('Jobs portal:')),
    'the resume upload is one trace, from the file to the job cards', steps.length + ' steps');
  await tracePanel.locator('.wf-row', { hasText: 'Reading the resume' }).first().click();
  const reading = flat(await tracePanel.locator('.span-detail').innerText(), 700);
  check(/not kept/i.test(reading) && !/Asha Rao|asha\.rao|\+91/.test(reading), 'the step that read the resume kept none of its text', reading.slice(0, 200));
  await tracePanel.locator('.wf-row', { hasText: 'Writing the reply' }).first().click();
  const written = flat(await tracePanel.locator('.span-detail').innerText(), 700);
  check(/Model/.test(written) && /Tokens/.test(written) && /Messages sent/.test(written), 'a model step shows its model, tokens, cost and the messages it was sent');
  await page.screenshot({ path: E.OUT + '/7_trace.png' });
  await page.setViewportSize({ width: 400, height: 820 });
  await page.waitForTimeout(600);
  await page.screenshot({ path: E.OUT + '/8_trace_phone.png' });
  await tracePanel.getByLabel('Close').click();
  await page.waitForTimeout(400);
  over = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  check(over <= 0, 'the traces page does not scroll sideways on a phone', 'overflow ' + over + ' px');
  await page.getByRole('link', { name: 'Analytics', exact: true }).click();
  await page.locator('.tiles').waitFor({ timeout: 20000 });
  await page.waitForTimeout(600);
  over = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  check(over <= 0, 'the dashboard does not scroll sideways on a phone', 'overflow ' + over + ' px');
  await page.screenshot({ path: E.OUT + '/5_dashboard_phone.png', fullPage: true });

  log('Browser console');
  check(problems.length === 0, 'no errors in the browser console', problems.slice(0, 4).join(' ; '));
  await browser.close();
  log(failures ? `\n${failures} check(s) failed.` : '\nAll checks passed.');
  process.exit(failures ? 1 : 0);
})().catch((e) => { console.error('script error: ' + String(e).slice(0, 900)); process.exit(2); });
