// Dashboard smoke test: loads every page against the local Worker, fails on console/page errors,
// and checks the mobile layout. Usage: node ui_smoke.mjs <dashboardUrl> <apiUrl> <token> <screenshotDir>
import { createRequire } from "node:module";
const { chromium } = createRequire(import.meta.url)("playwright");

const [base, apiUrl, token, shots] = process.argv.slice(2);
const pages = ["overview", "research", "strategies", "simulator", "paper", "replay", "journal", "reports", "workflows", "settings"];
const browser = await chromium.launch();
const errors = [];
async function run(ctxOpts, tag) {
  const ctx = await browser.newContext(ctxOpts);
  await ctx.addInitScript(([u, t]) => { localStorage.setItem("ql_api", u); localStorage.setItem("ql_token", t); }, [apiUrl, token]);
  const page = await ctx.newPage();
  page.on("console", (m) => m.type() === "error" && errors.push(`${tag} console: ${m.text()}`));
  page.on("pageerror", (e) => errors.push(`${tag} pageerror: ${e.message}`));
  for (const p of pages) {
    await page.goto(`${base}/#/${p}`);
    await page.waitForFunction(() => !document.querySelector("#view")?.textContent.includes("Loading…"), null, { timeout: 15000 });
    const err = await page.$(".notice.error");
    if (err && p !== "strategies") errors.push(`${tag} ${p}: ${await err.textContent()}`);
    if (await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 2)) errors.push(`${tag} ${p}: horizontal page overflow`);
    await page.screenshot({ path: `${shots}/${tag}-${p}.png`, fullPage: tag === "desktop" });
  }
  return { ctx, page };
}
let page;
try {
({ page } = await run({ viewport: { width: 1400, height: 900 }, deviceScaleFactor: 1 }, "desktop"));

// interactive flows
await page.goto(`${base}/#/strategies`);
await page.waitForSelector("#list tr.click");
await page.click("#list tr.click");
await page.waitForSelector("#eq svg, #eq p", { timeout: 15000 });
await page.screenshot({ path: `${shots}/desktop-strategy-detail.png`, fullPage: true });
await page.goto(`${base}/#/simulator`);
await page.waitForSelector("#sf");
await page.fill("[name=risk]", "1.5");
await page.click("#sf button");
// blocked by the form (max=1) before the JS check; simulate() itself also throws above 1% (parity test)
if (!(await page.$eval("[name=risk]", (e) => e.validity.rangeOverflow)) || (await page.$("#out svg"))) errors.push("simulator accepted risk 1.5%");
await page.fill("[name=risk]", "0.5");
await page.fill("[name=dep]", "100");
await page.click("#sf button");
await page.waitForSelector("#out svg", { timeout: 15000 });
await page.screenshot({ path: `${shots}/desktop-simulator-result.png`, fullPage: true });
await page.goto(`${base}/#/replay`);
await page.waitForSelector("#rl");
if (await page.$("#rl tr.click")) {
  await page.click("#rl tr.click");
  await page.waitForSelector("#pc svg", { timeout: 15000 });
  await page.fill("#ps", "10");
  await page.dispatchEvent("#ps", "input");
  await page.screenshot({ path: `${shots}/desktop-replay-player.png`, fullPage: true });
} else errors.push("no replay record to open");
await page.goto(`${base}/#/settings`);
await page.waitForSelector("#qf");
await page.fill("[name=risk]", "0.75");
await page.fill("[name=note]", "ui smoke");
await page.click("#qf button");
await page.waitForFunction(() => document.querySelector("#toast")?.textContent.includes("Saved version"), null, { timeout: 10000 });
await page.goto(`${base}/#/journal`);
await page.waitForSelector("#jt table, #jt p");

} catch (e) {
  errors.push(`flow failed: ${e.message.split("\n")[0]}`);
  if (page) { errors.push(`view: ${(await page.textContent("#view")).slice(0, 600)}`); await page.screenshot({ path: `${shots}/failure.png`, fullPage: true }); }
}
await run({ viewport: { width: 390, height: 844 }, deviceScaleFactor: 1, isMobile: true, hasTouch: true }, "mobile");
await browser.close();
if (errors.length) { console.error(errors.join("\n")); process.exit(1); }
console.log(`ui smoke ok: ${pages.length} pages x 2 viewports + interactive flows`);
