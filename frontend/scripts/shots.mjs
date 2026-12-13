// node scripts/shots.mjs http://localhost:3000 shots   (RM=1 for reduced motion)
import { chromium } from "playwright";
import { mkdirSync } from "node:fs";
const [url = "http://localhost:3000", out = "shots", only = ""] = process.argv.slice(2);
mkdirSync(out, { recursive: true });
const sizes = [[1440, 900], [390, 844]];
const browser = await chromium.launch();
for (const theme of ["light", "dark"]) for (const [w, h] of sizes) {
  const ctx = await browser.newContext({ viewport: { width: w, height: h }, deviceScaleFactor: w < 500 ? 2 : 1, colorScheme: theme,
    reducedMotion: process.env.RM ? "reduce" : "no-preference" });
  const page = await ctx.newPage(); const errors = [];
  page.on("console", (m) => m.type() === "error" && errors.push(m.text()));
  page.on("pageerror", (e) => errors.push(String(e)));
  await page.addInitScript((t) => localStorage.setItem("theme", t), theme);
  await page.goto(url, { waitUntil: "networkidle" });
  await page.waitForTimeout(900);
  const tag = `${theme}-${w}`;
  if (!only || only === "idle") await page.screenshot({ path: `${out}/${tag}-idle.png` });
  // flagship
  await page.locator(".starter").first().click();
  await page.waitForSelector("text=Route set", { timeout: 15000 }).catch(() => {});
  await page.waitForTimeout(1500);
  await page.screenshot({ path: `${out}/${tag}-proven.png` });
  if (w > 500) await page.screenshot({ path: `${out}/${tag}-proven-full.png`, fullPage: true });
  // chaos
  await page.locator(".lever input").check();
  await page.locator("textarea").fill("Which consensus algorithm does the datastore behind Kubernetes use, and who designed it?");
  await page.locator("button[type=submit]").click();
  await page.waitForSelector("text=Fabricated for the demo", { timeout: 15000 }).catch(() => {});
  await page.waitForTimeout(1500);
  await page.screenshot({ path: `${out}/${tag}-chaos.png`, fullPage: w < 500 });
  const m = await page.evaluate(() => ({ overflow: document.documentElement.scrollWidth > innerWidth }));
  console.log(tag, JSON.stringify(m), errors.length ? `errors: ${errors.join(" | ")}` : "");
  await ctx.close();
}
await browser.close();
