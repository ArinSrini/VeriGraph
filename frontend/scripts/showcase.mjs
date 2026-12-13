// Regenerates the README images in docs/screens from the running app (API + console).
//   node scripts/showcase.mjs [http://localhost:3000] [../docs/screens]
// Uses a production build (`next build && next start`) so no dev overlays show, and the real
// models (`make api PROFILE=ml`) so the scores on screen are DeBERTa's.
import { chromium } from "playwright";
import { mkdirSync } from "node:fs";
import { fileURLToPath } from "node:url";

const [url = "http://localhost:3000", out = "../docs/screens"] = process.argv.slice(2);
const fixture = fileURLToPath(new URL("./fixtures/orbitline-runbook.md", import.meta.url));
mkdirSync(out, { recursive: true });
const browser = await chromium.launch();

async function open(theme, w = 1440, h = 900, path = "/") {
  const ctx = await browser.newContext({ viewport: { width: w, height: h }, deviceScaleFactor: w < 500 ? 2 : 1, colorScheme: theme });
  await ctx.addInitScript((t) => localStorage.setItem("theme", t), theme);
  const page = await ctx.newPage();
  page.on("pageerror", (e) => console.log("pageerror:", String(e).slice(0, 200)));
  await page.goto(url + path, { waitUntil: "networkidle" });
  if (path === "/") await page.waitForFunction(() => !document.querySelector(".wake"), null, { timeout: 60_000 });
  await page.waitForTimeout(600);
  return { ctx, page };
}

async function ask(page, q, { chaos = false } = {}) {
  if (chaos) await page.locator(".lever input").check();
  await page.locator("textarea#q").fill(q);
  await page.locator("textarea#q").press("Enter");
  await page.waitForSelector('.proof[aria-busy="false"]', { timeout: 60_000 });
  await page.waitForTimeout(1600); // route lamps and train graph settle
}

const shot = (page, name, opts = {}) => page.screenshot({ path: `${out}/${name}.png`, ...opts }).then(() => console.log("wrote", name));

// 1. hero: a three-hop answer, every sentence proven
{
  const { ctx, page } = await open("light");
  await page.locator(".starter").first().click();
  await page.waitForSelector('.proof[aria-busy="false"]', { timeout: 60_000 });
  await page.waitForTimeout(1600);
  await shot(page, "console-proven");
  await ctx.close();
}
// 2. chaos at night: a fabricated claim struck and re-routed
{
  const { ctx, page } = await open("dark");
  await ask(page, "Which consensus algorithm does the datastore behind Kubernetes use, and who designed it?", { chaos: true });
  await shot(page, "console-chaos-night");
  await ctx.close();
}
// 3. a conversation: the first turn folded, the follow-up read in context
{
  const { ctx, page } = await open("light");
  await ask(page, "Which consensus algorithm does etcd use?");
  await ask(page, "and who designed it?");
  await shot(page, "console-followup");
  await ctx.close();
}
// 4. your documents, then a question answered from them, and the register
{
  const { ctx, page } = await open("dark", 1440, 900, "/corpus");
  await page.locator("#yours input[type=file]").setInputFiles(fixture);
  await page.waitForSelector('.jobs li[data-state="done"]', { timeout: 120_000 });
  await page.locator("#yours").evaluate((el) => window.scrollTo(0, el.getBoundingClientRect().top + scrollY - 80));
  await page.waitForTimeout(500);
  await shot(page, "documents");
  await page.getByRole("link", { name: "Ask about them →" }).click();
  await page.waitForURL(url + "/");
  await page.waitForFunction(() => !document.querySelector(".wake"), null, { timeout: 60_000 });
  await page.waitForTimeout(800);
  await ask(page, "Where does Orbitline store invoices, and who designed it?");
  await ask(page, "How many times does it retry failed payments?");
  await shot(page, "console-mine-night");
  await page.locator(".convo-bar__history").click();
  await page.waitForTimeout(500);
  await shot(page, "register-night");
  await ctx.close();
}
// 5. the inspection report
{
  const { ctx, page } = await open("light", 1440, 900, "/evals");
  await shot(page, "inspection", { fullPage: true, clip: { x: 0, y: 0, width: 1440, height: 1320 } });
  await ctx.close();
}
// 6. phones: a proof by day, a follow-up by night, side by side
{
  const a = await open("light", 390, 844);
  await a.page.locator(".starter").first().click();
  await a.page.waitForSelector('.proof[aria-busy="false"]', { timeout: 60_000 });
  await a.page.waitForTimeout(1200);
  const day = await a.page.screenshot();
  await a.ctx.close();
  const b = await open("dark", 390, 844);
  await ask(b.page, "Which consensus algorithm does etcd use?");
  await ask(b.page, "and who designed it?");
  await b.page.locator(".proof .readas").evaluate((el) => window.scrollTo(0, el.getBoundingClientRect().top + scrollY - 260));
  await b.page.waitForTimeout(400);
  const night = await b.page.screenshot();
  await b.ctx.close();
  const ctx = await browser.newContext({ viewport: { width: 810, height: 874 }, deviceScaleFactor: 1 });
  const page = await ctx.newPage();
  const img = (buf) => `data:image/png;base64,${buf.toString("base64")}`;
  await page.setContent(`<body style="margin:0;background:#dfe3d9;display:flex;gap:10px;padding:15px 10px;box-sizing:border-box;height:874px">
    <img src="${img(day)}" style="width:390px;height:844px;border-radius:4px">
    <img src="${img(night)}" style="width:390px;height:844px;border-radius:4px"></body>`);
  await page.waitForTimeout(300);
  await shot(page, "phone");
  await ctx.close();
}
await browser.close();
