// 剧探更新助手 · 读抖音页面的部分（由 tools/assistant.py 调用，不要单独运行）
// 只读公开页面上的文字：作者主页、合集页、搜索结果。不点赞、不关注、不评论、不下载。
// 遇到抖音的验证页面就立刻停下，等你自己在 Ego 浏览器里通过。
const fs = await import("node:fs/promises");
const WORK = "__WORK__";
const NAME = "剧探 更新助手";
const jobs = JSON.parse(await fs.readFile(WORK + "/jobs.json", "utf8"));
const hit = (await listTaskSpaces()).find((x) => x.name === NAME);
const task = hit ? await taskSpace(hit.id) : await taskSpace(NAME);
const page = task.page("p1");
const exists = async (p) => { try { await fs.access(p); return true; } catch { return false; } };
const sleep = (ms) => page.waitForTimeout(ms + Math.floor(Math.random() * 800));
const go = async (u) => {
  try { await page.goto(u, { timeout: 20000 }); } catch (e) { if (!/Timeout/.test(String(e.name) + e.message)) throw e; }
  await sleep(5500);
};
const blocked = () => page.evaluate(() => !!document.querySelector('#captcha_container iframe, .captcha_verify_container, #captcha-verify-image') || /请完成下列验证|验证码中间页/.test(document.title + document.body.innerText.slice(0, 300)));
const listVideos = (max) => page.evaluate((max) => {
  const seen = new Set();
  return [...document.querySelectorAll('a[href*="/video/"]')].map((a) => {
    const h = a.href.split("?")[0];
    if (seen.has(h)) return null;
    seen.add(h);
    return { href: h, text: a.innerText.replace(/\s+/g, " ").trim().slice(0, 260) };
  }).filter(Boolean).slice(0, max);
}, max);
const scrollDown = () => page.evaluate(() => {
  window.scrollTo(0, document.scrollingElement.scrollHeight);
  document.querySelectorAll('.route-scroll-container, [class*="scroll"]').forEach((el) => { if (el.scrollHeight > el.clientHeight + 50) el.scrollTop = el.scrollHeight; });
});
class Blocked extends Error {}
const stopIfBlocked = async (where) => {
  if (await blocked()) {
    await fs.writeFile(WORK + "/BLOCKED.txt", where, "utf8");
    throw new Blocked(where);
  }
};

// 作者主页：粉丝数、合集列表、最近发的作品。同一个作者一天只读一次。
const readProfile = async (url, deep) => {
  const key = url.split("/").pop().replace(/[^\w-]/g, "").slice(-40);
  const file = `${WORK}/prof/${key}.json`;
  if (await exists(file)) return JSON.parse(await fs.readFile(file, "utf8"));
  await go(url + "?showSubTab=compilation");
  await stopIfBlocked("作者主页 " + url);
  const p = await page.evaluate(() => ({
    head: (document.querySelector('[data-e2e="user-info"]') || document.body).innerText.replace(/\n+/g, " | ").slice(0, 420),
    cols: [...document.querySelectorAll('a[href*="/collection/"]')].map((a) => ({ href: a.href.split("?")[0], text: a.innerText.replace(/\s+/g, " ").slice(0, 120) })),
  }));
  await go(url);
  await stopIfBlocked("作者主页 " + url);
  for (let i = 0; i < (deep ? 5 : 1); i++) { await scrollDown(); await sleep(1200); }
  p.works = await listVideos(deep ? 70 : 30);
  await fs.writeFile(file, JSON.stringify(p, null, 1), "utf8");
  return p;
};

let n = 0, stopped = "";
try {
  for (const job of jobs.dramas) {
    n++;
    const file = `${WORK}/out/${job.id}.json`;
    if (await exists(file)) { console.log(`[${n}/${jobs.dramas.length}] ${job.title}：今天已经读过，跳过`); continue; }
    const out = { id: job.id };
    try {
      out.profile = await readProfile(job.profile, !job.col);
      if (job.col) {
        await go(job.col);
        await stopIfBlocked("合集页 " + job.col);
        for (let i = 0; i < 12; i++) {
          const more = await page.evaluate(() => { const b = [...document.querySelectorAll("button, div, span")].find((e) => e.children.length === 0 && e.textContent.trim() === "点击加载更多"); if (!b) return false; b.scrollIntoView({ block: "center" }); b.click(); return true; });
          if (!more) break;
          await sleep(1500);
        }
        out.eps = await page.evaluate(() => {
          const seen = new Set();
          return [...document.querySelectorAll('a[href*="/video/"]')].map((a) => {
            const t = a.innerText.replace(/\s+/g, " ").trim();
            const m = t.match(/^第\s*(\d+)\s*集\s*\|?\s*(.*)$/);
            if (!m) return null;
            const href = a.href.split("?")[0];
            if (seen.has(href)) return null;
            seen.add(href);
            let box = a.parentElement, extra = "";
            for (let k = 0; k < 5 && box; k++) {
              const bt = box.innerText.replace(/\s+/g, " ").trim();
              if (bt.length > t.length + 2) { extra = bt.slice(bt.indexOf(t) >= 0 ? bt.indexOf(t) + t.length : 0).trim().slice(0, 40); break; }
              box = box.parentElement;
            }
            return { n: +m[1], title: m[2].slice(0, 200), href, extra };
          }).filter(Boolean);
        });
      }
    } catch (e) {
      if (e instanceof Blocked) throw e;
      out.error = String(e.message || e).slice(0, 200);
    }
    await fs.writeFile(file, JSON.stringify(out, null, 1), "utf8");
    console.log(`[${n}/${jobs.dramas.length}] ${job.title}：${out.error ? "没读成（" + out.error + "）" : "读好了" + (out.eps ? `，合集里 ${out.eps.length} 条` : "")}`);
    await sleep(3500);
  }
  // 顺便搜几个固定的词，看看有没有新剧冒出来
  let q = 0;
  for (const query of jobs.queries) {
    q++;
    const file = `${WORK}/search/${q}.json`;
    if (await exists(file)) continue;
    await go("https://www.douyin.com/search/" + encodeURIComponent(query) + "?type=video");
    await stopIfBlocked("搜索「" + query + "」");
    for (let i = 0; i < 3; i++) { await scrollDown(); await sleep(1500); }
    const vids = await listVideos(80);
    await fs.writeFile(file, JSON.stringify({ q: query, vids }, null, 1), "utf8");
    console.log(`搜索 ${q}/${jobs.queries.length}「${query}」：${vids.length} 条结果`);
    await sleep(12000);
  }
} catch (e) {
  if (!(e instanceof Blocked)) throw e;
  stopped = e.message;
}
if (stopped) {
  console.log("BLOCKED " + stopped);
} else {
  await task.finish({ keep: [] });
  console.log("DONE");
}
