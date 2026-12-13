import { chromium } from "playwright";
const [url = "http://localhost:3000", out = "shots"] = process.argv.slice(2);
const b = await chromium.launch();
for (const [path, w, h, theme] of [["/evals", 1440, 900, "light"], ["/evals", 390, 844, "dark"], ["/corpus", 1440, 900, "dark"]]) {
  const ctx = await b.newContext({ viewport: { width: w, height: h }, deviceScaleFactor: w < 500 ? 2 : 1 });
  const p = await ctx.newPage(); const errs = [];
  p.on("pageerror", (e) => errs.push(String(e)));
  await p.addInitScript((t) => localStorage.setItem("theme", t), theme);
  await p.goto(url + path, { waitUntil: "networkidle" }); await p.waitForTimeout(600);
  const name = `${out}/page${path.replace("/", "-")}-${theme}-${w}.png`;
  await p.screenshot({ path: name, fullPage: true });
  console.log(name, await p.evaluate(() => document.documentElement.scrollWidth > innerWidth), errs.join("|"));
  await ctx.close();
}
await b.close();
