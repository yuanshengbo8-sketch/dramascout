// 剧探更新助手 · 读抖音页面的部分（由 tools/assistant.py 调用，不要单独运行）
// 只读公开页面上的文字：作者主页、合集页、搜索结果。不点赞、不关注、不评论、不下载。
// 遇到抖音的验证页面就立刻停下，把浏览器里的这个任务交到你手上，等你自己在 Ego 浏览器里通过。
//
// 一次只读几分钟的一小段，由 assistant.py 一段一段地叫：
//     ego-browser nodejs --session <每段一个新名字> --timeout-ms <时限>  < 这个文件
// 这么做是因为 Ego 要等脚本跑完才把屏幕输出交回来，不带 --session 的脚本中途也停不掉。
// 切成小段以后，卡住了最多耽误一段，助手随时能把它停下。所以这里不靠屏幕输出传话，全写在文件里：
//   chunk.json         这一段要读什么（assistant.py 写）
//   progress.log       读到哪儿了，一行一条（assistant.py 会实时显示出来）
//   current.json       正在读哪一个（这一段要是卡死了，助手靠它知道卡在谁身上）
//   chunk-result.json  这一段的结果：more 时间到了、还有没读的 / done 都读完了 / blocked 遇到验证
//                      / user 浏览器里的任务在你手上 / giveup 连着好几个都打不开
const fs = await import("node:fs/promises");
const WORK = "__WORK__";
const NAME = "剧探 更新助手";
const GIVE_UP_AFTER = 5;  // 连续这么多个都打不开：多半是断网、抖音打不开或者登录掉了，再读下去也是白等
const MORE_CLICKS = 40;   // 长合集要点「点击加载更多」才列全，最多点这么多次；还没列全就算这部剧这次没读成
// 你在浏览器里接管或者结束了这个任务以后，Ego 对每个操作都报这样的错。这时必须马上停手，不能重试。
const USER_STOP = /Control of this task space is with the user|no longer assigned to the agent/;
const userStop = (e) => USER_STOP.test(String((e && e.message) || e));
class Blocked extends Error {}
class GiveUp extends Error {}
class Gone extends Error {}  // 合集在抖音上确实没了（不是「这次没读成」）
class TooLong extends Error {}  // 合集太长，「加载更多」点够了次数还没列全：再试一遍也一样
class Layout extends Error {}  // 合集页打开了，但找不到合集自己的那一列：多半是抖音改了页面的样子，不是网络的事
const result = { state: "error", note: "", bad: 0 };
const say = (line) => fs.appendFile(WORK + "/progress.log", line + "\n", "utf8");

try {
  const chunk = JSON.parse(await fs.readFile(WORK + "/chunk.json", "utf8"));
  result.run = chunk.run;
  result.bad = chunk.bad || 0;
  const began = Date.now();
  const outOfTime = () => Date.now() - began > chunk.budgetMs;  // 这一段的时间用完了，不再开始读新的
  let jobEnd = Infinity;  // 正在读的这一个，最晚读到什么时候
  const late = () => Date.now() > jobEnd;
  const todo = (chunk.dramas || []).length + (chunk.queries || []).length + (chunk.cands || []).length;

  const entry = (await listTaskSpaces()).find((x) => x.name === NAME);
  if (entry && entry.ownership === "agentDelegatedToUser" && !chunk.takeBack) {
    // 任务在你手上：上次遇到验证时交给你了，或者你在浏览器里接管了它。没人在电脑前的时候不擅自拿回来。
    result.state = "user";
    result.note = entry.ownership;
  } else if (!entry && !todo) {
    result.state = "done";  // 没有要读的，浏览器里也没有留下的任务：什么都不用做
  } else {
    const task = !entry ? await createTaskSpace(NAME)
      : entry.ownership === "user" ? await claimTaskSpace(entry.id)                     // 已经结束、只是还留着页面的任务：认领回来接着用
      : entry.ownership === "agentDelegatedToUser" ? await takeOverTaskSpace(entry.id)  // 交给过你（比如过验证），现在接回来
      : await useTaskSpace(entry.id);                                                   // 上一段留下的，接着用
    // 用自己开的那个标签页（新建任务时自带的 p1）。p1 被关掉了就用自己开的别的页，一个都没有才新开；
    // 自己多开出来的顺手关掉，免得越开越多。你在这个任务里打开的页面（openedBy 是 unknown）不用也不关。
    const own = (await task.tabs()).filter((t) => t.label && t.openedBy !== "unknown");
    const pick = own.find((t) => t.label === "p1") || own[0];
    const page = pick ? task.page(pick.label) : await task.newPage();
    for (const t of own) {
      if (t !== pick) try { await task.page(t.label).close(); } catch { /* 关不掉就留着，不影响读 */ }
    }

    const sleep = (ms) => page.waitForTimeout(ms + Math.floor(Math.random() * 800));
    const go = async (u) => {
      if (late()) throw new Error("这一个读得太久，先跳过");
      try { await page.goto(u, { timeout: 20000 }); } catch (e) {
        // 超时分两种：新页面已经换上来、只是图片之类还没加载完（照常往下读）；
        // 新页面根本没打开、屏幕上还是上一个页面（必须算没读成，不然会把上一个页面的内容当成这一个的）。
        if (!/Timeout/.test(String(e.name) + e.message) || e.committed === false) throw e;
      }
      await sleep(2000);
    };
    // 打开一个页面，并确认浏览器真的到了这一页。没到就算没读成：宁可这一个不更新，也不能读串。分两步：
    // 1. 先回到空白页。这样等会儿页面上有内容，就一定是这一次打开的，不会是上一部剧留在屏幕上的；
    // 2. 再看网址里有没有该有的那一段（marks 里对上一个就行）。
    // marks 取网址里那一串编号（作者、合集、视频各自的编号），不拿整个网址比，免得抖音在后面加减参数就对不上。
    const idOf = (u, kind) => (u.match(new RegExp("/" + kind + "/([\\w-]+)")) || [])[1] || "";
    const where = () => page.evaluate(() => location.href);
    // 两个页面之间要歇几秒，验证也可能在这几秒里跳出来：离开当前页面之前先看一眼，不能一翻页就把它翻过去了。
    // 只有刚新建、或者刚从你手上接回来的任务，第一次打开页面不看——屏幕上留着的是你处理过的旧页面，看了会永远停在那儿。
    let leftover = !entry || entry.ownership !== "agent";
    const open = async (u, ...marks) => {
      if (late()) throw new Error("这一个读得太久，先跳过");
      if (!leftover && await blocked().catch(quiet)) await stopIfBlocked("打开 " + u + " 之前");
      leftover = false;
      await page.goto("about:blank", { timeout: 10000 }).catch(quiet);
      if ((await where()) !== "about:blank") throw new Error("页面没有打开（浏览器离不开上一个页面）");
      await go(u);
      const now = await where();
      if (marks.some((m) => now.includes(m))) return;
      await stopIfBlocked("打开 " + u);  // 被带到验证页面去了：这不算「没读成」，要停下来等人
      throw new Error(now === "about:blank" ? "页面没有打开" : "页面没有打开（被带到了别的页面）");
    };
    const quiet = (e) => { if (userStop(e)) throw e; return false; };
    // 等到页面上真的有内容为止，最多等 ms 毫秒；出现验证就提前返回。
    const until = async (fn, ms) => {
      for (const end = Math.min(Date.now() + ms, jobEnd); Date.now() < end; await sleep(700)) {
        if (await page.evaluate(fn).catch(quiet)) { await sleep(800); return true; }
        if (await blocked().catch(quiet)) return false;
      }
      return false;
    };
    const hasFans = () => /粉丝/.test(document.querySelector('[data-e2e="user-info"]')?.innerText || "");
    const hasCols = () => !!document.querySelector('a[href*="/collection/"]');
    const hasVideos = () => !!document.querySelector('a[href*="/video/"]');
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
    const stopIfBlocked = async (where) => {
      if (await blocked()) {
        await fs.writeFile(WORK + "/BLOCKED.txt", where, "utf8");
        throw new Blocked(where);
      }
    };
    const stop = (e) => e instanceof Blocked || userStop(e);  // 这两种情况要整个停下，不是「这一个没读成」

    // 没加载出来就再试一次；碰到验证、任务被你接管、或者这一个已经读得太久，就不重试。
    const retry = async (fn) => {
      try { return await fn(); } catch (e) { if (stop(e) || late()) throw e; await sleep(5000); return fn(); }
    };

    // 作者主页：粉丝数、合集列表、最近发的作品。同一个作者一天只读一次。
    const readProfile = async (url, deep) => {
      const key = url.split("/").pop().replace(/[^\w-]/g, "").slice(-40);
      const file = `${WORK}/prof/${key}.json`;
      try {
        const old = JSON.parse(await fs.readFile(file, "utf8"));
        // 今天读过了就用那一份。只有一种情况要重读：那一份只翻了一屏（给有合集的剧用的），现在要的是翻得深的
        //（没有合集的剧、搜到的新剧全靠主页上的作品，一屏不够）。
        if (old.deep || !deep) return old;
      } catch { /* 今天还没读过 */ }
      const who = idOf(url, "user");
      await open(url + "?showSubTab=compilation", who);
      const loaded = await until(hasFans, 20000);
      await stopIfBlocked("作者主页 " + url);
      if (!loaded) throw new Error("作者主页没加载出来");
      await until(hasCols, 8000);  // 有的作者没有合集，等不到也正常
      await stopIfBlocked("作者主页 " + url);  // 等的这几秒里也可能跳出验证
      const p = await page.evaluate(() => ({
        head: (document.querySelector('[data-e2e="user-info"]') || document.body).innerText.replace(/\n+/g, " | ").slice(0, 420),
        cols: [...document.querySelectorAll('a[href*="/collection/"]')].map((a) => ({ href: a.href.split("?")[0], text: a.innerText.replace(/\s+/g, " ").slice(0, 120) })),
      }));
      await open(url, who);
      await until(hasVideos, 20000);
      await stopIfBlocked("作者主页 " + url);
      for (let i = 0; i < (deep ? 5 : 1); i++) {
        await stopIfBlocked("作者主页 " + url);
        await scrollDown();
        await sleep(1200);
      }
      await stopIfBlocked("作者主页 " + url);  // 往下翻的时候也可能跳出验证：被它盖住以后读到的不能要
      p.works = await listVideos(deep ? 70 : 30);
      if (!p.works.length) throw new Error("作者的作品没加载出来");
      p.deep = !!deep;
      await fs.writeFile(file, JSON.stringify(p, null, 1), "utf8");
      return p;
    };

    // 合集页：每一集的集数、标题、链接、点赞。这一页有几处容易读错，所以写得很小心：
    // - 抖音打开合集网址以后，会自己跳到合集里某一集的播放页（网址变成 /video/…），旁边列着整个合集：这是正常的。
    //   这时页面源码里带着合集的编号，靠它确认打开的就是这个合集。
    // - 合集没了（或者它的第一集被删了）时不这么跳：页面先写着「你要观看的视频不存在」，过几秒抖音会把页面
    //   带到「精选」里一个不相干的视频上。所以要趁早认出「没了」，而且绝不能把后来那个页面当成这部剧来读。
    //   只有抖音明说「不存在」才算合集没了。页面空着、没加载出来，只算这部剧这次没读成，下次再读。
    // - 页面上除了合集自己的那一列（aweme-mix），还有一栏「相关推荐」（aweme-relate），里面别的片子也写着「第 N 集」。
    //   集数只在合集自己那一列里读。
    const lookAtCol = (id) => page.evaluate((id) => {
      const href = location.href;
      const isEp = (a) => /^第\s*\d+\s*集/.test(a.innerText.trim());
      return {
        href,
        here: href.includes(id),
        mine: href.includes(id) || (/\/video\/\d+/.test(href) && document.documentElement.innerHTML.includes(id)),
        gone: /你要观看的视频不存在/.test(document.body ? document.body.innerText.slice(0, 3000) : "") || /video_404/.test(href),
        eps: [...document.querySelectorAll('[data-e2e="aweme-mix"] a[href*="/video/"]')].some(isEp),
        elsewhere: [...document.querySelectorAll('a[href*="/video/"]')].some(isEp),
      };
    }, id);
    // 主页上写着这个合集「更新至 12 集」：合集页上应该列出这么多条。没写就是 0，不拿它比。
    const sizeOf = (cols, url) => {
      const c = (cols || []).find((x) => idOf(x.href, "collection") === idOf(url, "collection"));
      return +((c && c.text.match(/更新至\s*(\d+)\s*集/)) || [])[1] || 0;
    };
    const countEps = () => page.evaluate(() => new Set([...document.querySelectorAll('[data-e2e="aweme-mix"] a[href*="/video/"]')]
      .filter((a) => /^第\s*\d+\s*集/.test(a.innerText.trim())).map((a) => a.href.split("?")[0])).size);
    const readCol = async (url, size) => {
      const id = idOf(url, "collection");
      await open(url, id, "/video/", "video_404");
      let at = { href: "", here: false, mine: false, gone: false, eps: false, elsewhere: false };
      let loaded = false;
      for (const end = Math.min(Date.now() + 25000, jobEnd); ; await sleep(700)) {
        at = (await lookAtCol(id).catch(quiet)) || at;  // 页面正在跳转的那一下读不了，等下一轮
        // 先看是不是验证：被验证拦住的时候，页面上写什么都不作数，不能据此说人家的合集没了
        if (await blocked().catch(quiet)) break;  // 出现验证：不等了，下面那句会停下来
        if (at.gone) throw new Gone("合集在抖音上打不开了");
        if (at.mine && at.eps) { loaded = true; await sleep(800); break; }
        if (Date.now() >= end) break;
      }
      await stopIfBlocked("合集页 " + url);
      if (!at.mine) throw new Error("打开的不是这个合集的页面");
      if (!loaded) {
        if (at.elsewhere) throw new Layout("合集页上没找到合集自己的那一列（可能是抖音改了页面的样子）");
        throw new Error("合集页没加载出来");
      }
      // 长的合集要点「点击加载更多」才列全。先在合集自己那一列里找这个按钮，那里没有再在整个页面上找。
      // 每次点之前先看一眼有没有验证（验证跳出来以后不能再在页面上点东西）。点够了次数按钮还在，就是没列全：
      // 算这部剧这次没读成——只读到一半的话，后面那些集会被当成「不在合集里了」。
      // 按钮不见了、列出来的却比主页上写的少：可能是下一批还在加载，等一等再看（最多十几秒；还是少就算了——
      // 主页上的数字不一定准，有的集作者自己隐藏了）。
      let listed = false, waits = 0;
      for (let i = 0; i <= MORE_CLICKS; i++) {
        if (late()) throw new Error("这一个读得太久，先跳过");
        await stopIfBlocked("合集页 " + url);
        const more = await page.evaluate((click) => {
          const leaf = (e) => e.children.length === 0 && e.textContent.trim() === "点击加载更多";
          const own = document.querySelector('[data-e2e="aweme-mix"]');
          const b = (own && [...own.querySelectorAll("button, div, span")].find(leaf)) || [...document.querySelectorAll("button, div, span")].find(leaf);
          if (!b) return false;
          if (click) {
            b.scrollIntoView({ block: "center" });
            b.click();
          }
          return true;
        }, i < MORE_CLICKS);
        if (!more) {
          if (size && waits < 15 && (await countEps()) < size) { waits++; i--; await sleep(1000); continue; }
          listed = true;
          break;
        }
        await sleep(1500);
      }
      await stopIfBlocked("合集页 " + url);
      if (!listed) throw new TooLong(`合集太长，点了 ${MORE_CLICKS} 次「加载更多」还没列全`);
      // 读的同时再确认一次这一页还是这个合集（点「加载更多」的这几秒里页面万一被带走了，读到的就不能要）
      const got = await page.evaluate((id) => {
        const href = location.href;
        const seen = new Set();
        const eps = [...document.querySelectorAll('[data-e2e="aweme-mix"] a[href*="/video/"]')].map((a) => {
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
        return { mine: href.includes(id) || (/\/video\/\d+/.test(href) && document.documentElement.innerHTML.includes(id)), eps };
      }, id);
      await stopIfBlocked("合集页 " + url);  // 读的那一下要是已经被验证盖住了，读到的不能要
      if (!got.mine) throw new Error("打开的不是这个合集的页面");
      if (!got.eps.length) throw new Error("合集页没加载出来");
      return got.eps;
    };

    // 合集页没读出来就再试一次。验证、任务被你接管、已经读得太久、合集明确没了、长得列不全：不重试。
    const readColTwice = async (url, cols) => {
      const size = sizeOf(cols, url);
      try { return await readCol(url, size); } catch (e) {
        if (stop(e) || late() || e instanceof Gone || e instanceof TooLong) throw e;
        await sleep(5000);
        return readCol(url, size);
      }
    };

    // 读一个（一部剧 / 一个搜索词 / 一部新剧）。读成读不成都把结果写进文件，这一轮不会再读第二遍。
    // soft：读不成也不说明「现在上不了抖音」，不往「连着打不开」里数。上次就没读成的剧（它自己的页面有毛病）、
    // 搜索和核对新剧（只是顺带做的，搜索页坏了不该让已经读好的几十部剧都「不算数」）都是这样。
    const one = async (file, out, read, line, soft = false) => {
      jobEnd = Date.now() + chunk.jobMs;
      await fs.writeFile(WORK + "/current.json", JSON.stringify({ run: chunk.run, file, stub: out }), "utf8");
      try { await read(out); } catch (e) {
        if (stop(e)) throw e;
        out.error = String(e.message || e).split("\n")[0].slice(0, 200);
        if (e instanceof Layout) out.layout = true;
      }
      jobEnd = Infinity;
      out.run = chunk.run;
      await fs.writeFile(file, JSON.stringify(out, null, 1), "utf8");
      await fs.rm(WORK + "/current.json", { force: true });
      await say(line(out));
      // 连着打不开才说明断网或者登录掉了。上次就没读成的、页面打开了只是样子变了的，不往里数（也不把数清零）。
      if (!out.error) result.bad = 0;
      else if (!soft && !out.layout) result.bad += 1;
      if (result.bad >= GIVE_UP_AFTER) throw new GiveUp(`连续 ${result.bad} 个页面都没打开`);
    };

    let more = false;
    try {
      for (const job of chunk.dramas || []) {
        if (outOfTime()) { more = true; break; }
        await one(`${WORK}/out/${job.id}.json`, { id: job.id }, async (out) => {
          out.profile = await retry(() => readProfile(job.profile, !job.col));
          if (job.col) {
            // 合集确实没了：记下来，改按主页作品更新。别的情况（页面没打开、认不出是不是它、读得太久）
            // 只算这部剧这次没读成，下次再读——不能因为一次没读出来就说人家的合集失效了。
            try { out.eps = await readColTwice(job.col, out.profile.cols); } catch (e) { if (!(e instanceof Gone)) throw e; out.colGone = true; }
          }
        }, (out) => `[${job.n}/${job.total}] ${job.title}：${out.error ? "没读成（" + out.error + "）" : "读好了" + (out.colGone ? "，合集打不开，按主页作品算" : "") + (out.eps ? `，合集里 ${out.eps.length} 条` : "")}`, !!job.shaky);
        await sleep(3500);
      }
      // 顺便搜几个固定的词，看看有没有新剧冒出来
      for (const job of more ? [] : chunk.queries || []) {
        if (outOfTime()) { more = true; break; }
        await one(`${WORK}/search/${job.q}.json`, { q: job.text, vids: [] }, async (out) => {
          await open("https://www.douyin.com/search/" + encodeURIComponent(job.text) + "?type=video", "/search/");
          await until(hasVideos, 20000);
          await stopIfBlocked("搜索「" + job.text + "」");
          for (let i = 0; i < 3; i++) {
            await stopIfBlocked("搜索「" + job.text + "」");
            await scrollDown();
            await sleep(1500);
          }
          await stopIfBlocked("搜索「" + job.text + "」");
          out.vids = await listVideos(80);
          if (!out.vids.length) throw new Error("搜索结果没加载出来");
        }, (out) => `搜索 ${job.q}/${job.total}「${job.text}」：${out.error ? "没搜成（" + out.error + "）" : out.vids.length + " 条结果"}`, true);
        await sleep(12000);
      }
      // 搜到的新剧：打开视频找到作者，再读主页和这部剧的合集
      for (const cand of more ? [] : chunk.cands || []) {
        if (outOfTime()) { more = true; break; }
        await one(`${WORK}/cand/${cand.id}.json`, { id: cand.id }, async (out) => {
          await open(cand.video, cand.id);
          await until(() => [...document.querySelectorAll('a[href*="/user/"]')].some((a) => !/\/self/.test(a.href)), 20000);
          await stopIfBlocked("新剧 " + cand.video);
          // 等的这几秒里页面可能被带走了（视频删了，抖音会跳到精选里一个不相干的视频上）：那上面的作者不是这部剧的作者
          if (!(await where()).includes("/video/" + cand.id)) throw new Error("这条视频打不开了（页面被带到了别处）");
          out.profileUrl = await page.evaluate(() => [...document.querySelectorAll('a[href*="/user/"]')].filter((a) => !a.innerText.trim().startsWith("@")).map((a) => a.href.split("?")[0]).find((h) => !h.endsWith("/self")) || "");
          if (!out.profileUrl) throw new Error("没找到作者主页");
          out.profile = await retry(() => readProfile(out.profileUrl, true));
          const flat = (t) => t.replace(/[^\p{L}\p{N}]/gu, "").toLowerCase();
          out.col = out.profile.cols.map((x) => ({ href: x.href, text: x.text, name: (x.text.match(/《([^》]{1,30})》/)?.[1] || x.text.replace(/\s*[\d.]+[万亿]?\s*播放.*$/, "")).replace(/[：:]?\s*第[一二三四五六七八九十\d]+季.*$/, "").trim() }))
            .find((x) => flat(x.name).length >= 2 && flat(cand.text).includes(flat(x.name))) || null;
          if (out.col) {
            // 合集确实没了：记下来，由 assistant.py 判它不能进（不能把一个打不开的合集链接放到网站上）
            try { out.eps = await readColTwice(out.col.href, out.profile.cols); } catch (e) { if (!(e instanceof Gone)) throw e; out.colGone = true; }
          }
        }, (out) => `核对新剧 ${cand.n}/${cand.total} ${cand.author}：${out.error ? "没读成（" + out.error + "）" : out.colGone ? "合集打不开了" : out.col ? out.col.name : "没有合集，按主页作品算"}`, true);
        await sleep(6000);
      }
      if (more) {
        result.state = "more";
      } else {
        if (chunk.finish) await task.finish({ keep: [] });  // 全部读完：关掉自己开的标签页，结束浏览器里的这个任务
        result.state = "done";
      }
    } catch (e) {
      if (e instanceof Blocked) {
        result.state = "blocked";
        result.note = e.message;
        // 先把「遇到验证」写下来，再把任务交给你：万一交的时候卡住或者断了，助手也知道该停，不会接着往下翻页。
        await fs.writeFile(WORK + "/chunk-result.json", JSON.stringify(result), "utf8").catch(() => {});
        try {
          await Promise.race([task.handOff(), new Promise((r) => setTimeout(r, 20000))]);
        } catch { /* 交不出去也没关系，报告里会写明要做什么 */ }
      } else if (e instanceof GiveUp) {
        result.state = "giveup";
        result.note = e.message;
      } else {
        throw e;
      }
    }
  }
} catch (e) {
  if (userStop(e)) {
    result.state = "user";
    result.note = "taken";
  } else {
    result.state = "error";
    result.note = String((e && e.message) || e).split("\n")[0].slice(0, 300);
    console.log("ERROR " + result.note);
  }
}
if (result.state !== "error") await fs.rm(WORK + "/current.json", { force: true }).catch(() => {});
await fs.writeFile(WORK + "/chunk-result.json", JSON.stringify(result), "utf8").catch(() => {});
// 用 process.exit 收尾：把这一段专用的运行环境关掉（不留在浏览器里占地方），并把返回码交给 ego-browser 命令。
process.exit(result.state === "error" ? 1 : 0);
