/**
 * 三端共用：使用手册 Markdown 渲染 + 目录锚点跳转
 * 锚点算法须与 handbook_kb.handbook_toc 一致：标题空白 →「-」
 */
(function (global) {
  const escapeHtml = (s) =>
    String(s ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");

  function anchorFromTitle(title) {
    return String(title || "")
      .trim()
      .replace(/\s+/g, "-")
      .slice(0, 120) || "sec";
  }

  function inlineMd(s) {
    let t = escapeHtml(s);
    t = t.replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>");
    t = t.replace(/`([^`]+)`/g, "<code>$1</code>");
    // [text](url) — 仅 http(s) 与相对路径
    t = t.replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+|\/[^)\s]*|[^)\s]+\.md)\)/g, (_, text, url) => {
      const safe = String(url).replace(/"/g, "");
      return `<a href="${safe}" target="_blank" rel="noopener">${text}</a>`;
    });
    return t;
  }

  function muxEmbed(playbackId, ratio, title) {
    const id = String(playbackId || "").replace(/[^A-Za-z0-9_-]/g, "");
    if (!id) return "";
    const r = String(ratio || "16/9").replace(/[^0-9./]/g, "") || "16/9";
    const cap = title ? `<div class="hb-video-cap">${escapeHtml(title)}</div>` : "";
    return `<figure class="hb-video">
      ${cap}
      <iframe
        src="https://player.mux.com/${id}"
        style="width:100%;border:none;aspect-ratio:${r};"
        allow="accelerometer; gyroscope; autoplay; encrypted-media; picture-in-picture;"
        allowfullscreen
        loading="lazy"
        title="${escapeHtml(title || "演示视频")}"
      ></iframe>
    </figure>`;
  }

  function renderFragment(lines) {
    const out = [];
    let inCode = false;
    const code = [];
    let tableRows = [];
    let listBuf = [];
    let listOrdered = false;
    let muxBuf = null; // { id, ratio, titleLines: [] }

    const flushList = () => {
      if (!listBuf.length) return;
      const tag = listOrdered ? "ol" : "ul";
      out.push(`<${tag}>${listBuf.map((x) => `<li>${x}</li>`).join("")}</${tag}>`);
      listBuf = [];
    };
    const flushTable = () => {
      if (!tableRows.length) return;
      out.push('<div class="table-wrap"><table class="data hb-table">');
      tableRows.forEach((row, ri) => {
        if (ri === 1 && row.every((c) => /^[\s\-:|]+$/.test(String(c)))) return;
        const tag = ri === 0 ? "th" : "td";
        out.push(
          "<tr>" + row.map((c) => `<${tag}>${inlineMd(String(c).trim())}</${tag}>`).join("") + "</tr>"
        );
      });
      out.push("</table></div>");
      tableRows = [];
    };
    const flushMux = () => {
      if (!muxBuf) return;
      const title = muxBuf.titleLines.join(" ").trim();
      out.push(muxEmbed(muxBuf.id, muxBuf.ratio, title));
      muxBuf = null;
    };

    for (const line of lines) {
      // :::mux PLAYBACK_ID | 16/9
      // 标题可选
      // :::
      const muxOpen = /^:::\s*mux\s+([A-Za-z0-9_-]+)\s*(?:\|\s*([0-9./]+))?\s*$/i.exec(line.trim());
      if (muxOpen) {
        flushList();
        flushTable();
        flushMux();
        muxBuf = { id: muxOpen[1], ratio: muxOpen[2] || "16/9", titleLines: [] };
        continue;
      }
      if (muxBuf) {
        if (line.trim() === ":::") {
          flushMux();
          continue;
        }
        if (line.trim()) muxBuf.titleLines.push(line.trim());
        continue;
      }

      if (line.trim().startsWith("```")) {
        if (inCode) {
          flushList();
          flushTable();
          out.push(`<pre><code>${escapeHtml(code.join("\n"))}</code></pre>`);
          code.length = 0;
          inCode = false;
        } else {
          flushList();
          flushTable();
          inCode = true;
        }
        continue;
      }
      if (inCode) {
        code.push(line);
        continue;
      }

      if (line.trim().startsWith("|") && line.includes("|")) {
        flushList();
        tableRows.push(
          line
            .trim()
            .replace(/^\|/, "")
            .replace(/\|$/, "")
            .split("|")
        );
        continue;
      }
      flushTable();

      const ul = /^[-*]\s+(.+)$/.exec(line);
      const ol = /^(\d+)[.)、]\s+(.+)$/.exec(line);
      if (ul) {
        if (listBuf.length && listOrdered) flushList();
        listOrdered = false;
        listBuf.push(inlineMd(ul[1]));
        continue;
      }
      if (ol) {
        if (listBuf.length && !listOrdered) flushList();
        listOrdered = true;
        listBuf.push(inlineMd(ol[2]));
        continue;
      }
      flushList();

      if (line.startsWith("# ")) {
        out.push(`<h1>${escapeHtml(line.slice(2).trim())}</h1>`);
      } else if (line.startsWith("> ")) {
        const body = line.slice(2).trim();
        const isMedia = /📷|🎬|待补充/.test(body);
        out.push(`<p class="callout ${isMedia ? "media-slot" : ""}">${inlineMd(body)}</p>`);
      } else if (line.trim() === "---") {
        out.push("<hr class='hb-hr'/>");
      } else if (line.trim()) {
        out.push(`<p>${inlineMd(line.trim())}</p>`);
      }
    }
    flushList();
    flushTable();
    flushMux();
    if (inCode && code.length) {
      out.push(`<pre><code>${escapeHtml(code.join("\n"))}</code></pre>`);
    }
    return out.join("\n");
  }

  /**
   * @param {string} src
   * @param {{ wrapSection?: (innerHtml: string, meta: object) => string }} [opts]
   */
  function renderMarkdown(src, opts = {}) {
    const wrap =
      opts.wrapSection ||
      ((inner, meta) => `<section class="hb-sec" data-hb-anchor="${escapeHtml(meta.anchor)}">${inner}</section>`);

    const lines = String(src || "").replace(/\r\n/g, "\n").split("\n");
    const sections = [];
    let preamble = [];
    let cur = null;
    const pushCur = () => {
      if (cur) sections.push(cur);
      cur = null;
    };
    for (const line of lines) {
      if (line.startsWith("## ") || line.startsWith("### ")) {
        pushCur();
        const level = line.startsWith("### ") ? 3 : 2;
        const title = line.replace(/^#+\s+/, "").trim();
        cur = { level, title, lines: [] };
        continue;
      }
      if (line.startsWith("# ")) {
        pushCur();
        preamble.push(line);
        continue;
      }
      if (cur) cur.lines.push(line);
      else preamble.push(line);
    }
    pushCur();

    const parts = [];
    if (preamble.some((l) => l.trim())) {
      const anchor = "preamble";
      const inner = `<div class="hb-sec-inner">${renderFragment(preamble)}</div>`;
      parts.push(
        wrap(inner, {
          anchor,
          title: "前言",
          level: 1,
          text: preamble.join("\n").slice(0, 1200),
          index: -1,
        })
      );
    }
    sections.forEach((sec, i) => {
      const anchor = anchorFromTitle(sec.title);
      const heading =
        sec.level === 3
          ? `<h3 id="hb-${escapeHtml(anchor)}">${escapeHtml(sec.title)}</h3>`
          : `<h2 id="hb-${escapeHtml(anchor)}">${escapeHtml(sec.title)}</h2>`;
      const inner = `${heading}<div class="hb-sec-inner">${renderFragment(sec.lines)}</div>`;
      parts.push(
        wrap(inner, {
          anchor,
          title: sec.title,
          level: sec.level,
          text: sec.lines.join("\n").trim().slice(0, 1600),
          index: i,
        })
      );
    });
    return parts.join("\n");
  }

  function bindToc(tocRoot, bodyRoot) {
    if (!tocRoot || !bodyRoot) return;
    tocRoot.querySelectorAll('a[href^="#"]').forEach((a) => {
      a.addEventListener("click", (e) => {
        e.preventDefault();
        const href = a.getAttribute("href") || "";
        const id = decodeURIComponent(href.replace(/^#/, ""));
        if (!id) return;
        const el = document.getElementById(id);
        if (!el) return;
        const elRect = el.getBoundingClientRect();
        const bodyRect = bodyRoot.getBoundingClientRect();
        bodyRoot.scrollTop += elRect.top - bodyRect.top - 12;
        el.classList.add("hb-flash");
        setTimeout(() => el.classList.remove("hb-flash"), 1200);
        try {
          history.replaceState(null, "", `#${id}`);
        } catch (_) {
          /* ignore */
        }
      });
    });
  }

  function renderTocHtml(toc) {
    return (toc || [])
      .map(
        (t) =>
          `<li class="lv${t.level}"><a href="#hb-${escapeHtml(t.anchor)}">${escapeHtml(
            t.title
          )}</a></li>`
      )
      .join("");
  }

  global.AAHandbook = {
    escapeHtml,
    anchorFromTitle,
    renderFragment,
    renderMarkdown,
    bindToc,
    renderTocHtml,
  };
})(window);
