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
  await sleep(2000);
};
// 等到页面上真的有内容为止，最多等 ms 毫秒；出现验证就提前返回。
const until = async (fn, ms) => {
  for (const end = Date.now() + ms; Date.now() < end; await sleep(700)) {
    if (await page.evaluate(fn).catch(() => false)) { await sleep(800); return true; }
    if (await blocked().catch(() => false)) return false;
  }
  return false;
};
const hasFans = () => /粉丝/.test(document.querySelector('[data-e2e="user-info"]')?.innerText || "");
const hasCols = () => !!document.querySelector('a[href*="/collection/"]');
const hasVideos = () => !!document.querySelector('a[href*="/video/"]');
const hasEps = () => [...document.querySelectorAll('a[href*="/video/"]')].some((a) => /^第\s*\d+\s*集/.test(a.innerText.trim()));
const blocked = () => page.evaluate(() => !!document.body && (!!document.querySelector('#captcha_container iframe, .captcha_verify_container, #captcha-verify-image') || /请完成下列验证|验证码中间页/.test(document.title + document.body.innerText.slice(0, 300))));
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
  window.scrollTo(0, document.scrollingElement?.scrollHeight || 0);
  document.querySelectorAll('.route-scroll-container, [class*="scroll"]').forEach((el) => { if (el.scrollHeight > el.clientHeight + 50) el.scrollTop = el.scrollHeight; });
});
class Blocked extends Error {}
const stopIfBlocked = async (where) => {
  if (await blocked()) {
    await fs.writeFile(WORK + "/BLOCKED.txt", where, "utf8");
    throw new Blocked(where);
  }
};

// 没加载出来就再试一次；碰到验证不重试。
const retry = async (fn) => {
  try { return await fn(); } catch (e) { if (e instanceof Blocked) throw e; await sleep(5000); return fn(); }
};

// 作者主页：粉丝数、合集列表、最近发的作品。同一个作者一天只读一次。
const readProfile = async (url, deep) => {
  const key = url.split("/").pop().replace(/[^\w-]/g, "").slice(-40);
  const file = `${WORK}/prof/${key}.json`;
  if (await exists(file)) return JSON.parse(await fs.readFile(file, "utf8"));
  await go(url + "?showSubTab=compilation");
  const loaded = await until(hasFans, 20000);
  await stopIfBlocked("作者主页 " + url);
  if (!loaded) throw new Error("作者主页没加载出来");
  await until(hasCols, 8000);  // 有的作者没有合集，等不到也正常
  const p = await page.evaluate(() => ({
    head: (document.querySelector('[data-e2e="user-info"]') || document.body).innerText.replace(/\n+/g, " | ").slice(0, 420),
    cols: [...document.querySelectorAll('a[href*="/collection/"]')].map((a) => ({ href: a.href.split("?")[0], text: a.innerText.replace(/\s+/g, " ").slice(0, 120) })),
  }));
  await go(url);
  await until(hasVideos, 20000);
  await stopIfBlocked("作者主页 " + url);
  for (let i = 0; i < (deep ? 5 : 1); i++) { await scrollDown(); await sleep(1200); }
  p.works = await listVideos(deep ? 70 : 30);
  if (!p.works.length) throw new Error("作者的作品没加载出来");
  await fs.writeFile(file, JSON.stringify(p, null, 1), "utf8");
  return p;
};

// 合集页：每一集的集数、标题、链接、点赞
const readCol = async (url) => {
  await go(url);
  const loaded = await until(hasEps, 25000);
  await stopIfBlocked("合集页 " + url);
  if (!loaded) throw new Error("合集页没加载出来");
  for (let i = 0; i < 12; i++) {
    const more = await page.evaluate(() => { const b = [...document.querySelectorAll("button, div, span")].find((e) => e.children.length === 0 && e.textContent.trim() === "点击加载更多"); if (!b) return false; b.scrollIntoView({ block: "center" }); b.click(); return true; });
    if (!more) break;
    await sleep(1500);
  }
  return await page.evaluate(() => {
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
};

let n = 0, stopped = "";
try {
  for (const job of jobs.dramas) {
    n++;
    const file = `${WORK}/out/${job.id}.json`;
    if (await exists(file) && !JSON.parse(await fs.readFile(file, "utf8")).error) { console.log(`[${n}/${jobs.dramas.length}] ${job.title}：今天已经读过，跳过`); continue; }
    const out = { id: job.id };
    try {
      out.profile = await retry(() => readProfile(job.profile, !job.col));
      if (job.col) {
        // 合集被作者删掉或换掉时页面会跳走：记下来，改按主页作品更新
        try { out.eps = await retry(() => readCol(job.col)); } catch (e) { if (e instanceof Blocked) throw e; out.colGone = true; }
      }
    } catch (e) {
      if (e instanceof Blocked) throw e;
      out.error = String(e.message || e).slice(0, 200);
    }
    await fs.writeFile(file, JSON.stringify(out, null, 1), "utf8");
    console.log(`[${n}/${jobs.dramas.length}] ${job.title}：${out.error ? "没读成（" + out.error + "）" : "读好了" + (out.colGone ? "，合集打不开，按主页作品算" : "") + (out.eps ? `，合集里 ${out.eps.length} 条` : "")}`);
    await sleep(3500);
  }
  // 顺便搜几个固定的词，看看有没有新剧冒出来
  let q = 0;
  for (const query of jobs.queries || []) {
    q++;
    const file = `${WORK}/search/${q}.json`;
    if (await exists(file)) continue;
    await go("https://www.douyin.com/search/" + encodeURIComponent(query) + "?type=video");
    await until(hasVideos, 20000);
    await stopIfBlocked("搜索「" + query + "」");
    for (let i = 0; i < 3; i++) { await scrollDown(); await sleep(1500); }
    const vids = await listVideos(80);
    await fs.writeFile(file, JSON.stringify({ q: query, vids }, null, 1), "utf8");
    console.log(`搜索 ${q}/${jobs.queries.length}「${query}」：${vids.length} 条结果`);
    await sleep(12000);
  }
  // 搜到的新剧：打开视频找到作者，再读主页和这部剧的合集
  let c = 0;
  for (const cand of jobs.cands || []) {
    c++;
    const file = `${WORK}/cand/${cand.id}.json`;
    if (await exists(file)) continue;
    const out = { id: cand.id };
    try {
      await go(cand.video);
      await until(() => [...document.querySelectorAll('a[href*="/user/"]')].some((a) => !/\/self/.test(a.href)), 20000);
      await stopIfBlocked("新剧 " + cand.video);
      out.profileUrl = await page.evaluate(() => [...document.querySelectorAll('a[href*="/user/"]')].filter((a) => !a.innerText.trim().startsWith("@")).map((a) => a.href.split("?")[0]).find((h) => !h.endsWith("/self")) || "");
      if (!out.profileUrl) throw new Error("没找到作者主页");
      out.profile = await retry(() => readProfile(out.profileUrl, true));
      const flat = (t) => t.replace(/[^\p{L}\p{N}]/gu, "").toLowerCase();
      out.col = out.profile.cols.map((x) => ({ href: x.href, text: x.text, name: (x.text.match(/《([^》]{1,30})》/)?.[1] || x.text.replace(/\s*[\d.]+[万亿]?\s*播放.*$/, "")).replace(/[：:]?\s*第[一二三四五六七八九十\d]+季.*$/, "").trim() }))
        .find((x) => flat(x.name).length >= 2 && flat(cand.text).includes(flat(x.name))) || null;
      if (out.col) out.eps = await retry(() => readCol(out.col.href));
    } catch (e) {
      if (e instanceof Blocked) throw e;
      out.error = String(e.message || e).slice(0, 200);
    }
    await fs.writeFile(file, JSON.stringify(out, null, 1), "utf8");
    console.log(`核对新剧 ${c}/${jobs.cands.length} ${cand.author}：${out.error ? "没读成（" + out.error + "）" : out.col ? out.col.name : "没有合集，按主页作品算"}`);
    await sleep(6000);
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
