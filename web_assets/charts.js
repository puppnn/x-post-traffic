/* X 推文流量工作台 — 纯 SVG 可视化模块（零依赖，仅使用 DOM/textContent） */

(function (global) {
  "use strict";

  var SVG_NS = "http://www.w3.org/2000/svg";

  function isKnownNumber(v) {
    return typeof v === "number" && Number.isFinite(v);
  }

  function svgEl(tag, attrs, text) {
    var el = document.createElementNS(SVG_NS, tag);
    if (attrs) {
      Object.keys(attrs).forEach(function (key) {
        if (attrs[key] !== undefined && attrs[key] !== null) {
          el.setAttribute(key, String(attrs[key]));
        }
      });
    }
    if (text !== undefined && text !== null) {
      el.textContent = String(text);
    }
    return el;
  }

  function clearNode(node) {
    while (node.firstChild) {
      node.removeChild(node.firstChild);
    }
  }

  function niceMax(val) {
    if (!isKnownNumber(val) || val <= 0) {
      return 10;
    }
    var exp = Math.floor(Math.log10(val));
    var base = Math.pow(10, exp);
    var frac = val / base;
    var niceFrac;
    if (frac <= 1) niceFrac = 1;
    else if (frac <= 1.2) niceFrac = 1.2;
    else if (frac <= 1.5) niceFrac = 1.5;
    else if (frac <= 2) niceFrac = 2;
    else if (frac <= 2.5) niceFrac = 2.5;
    else if (frac <= 3) niceFrac = 3;
    else if (frac <= 4) niceFrac = 4;
    else if (frac <= 5) niceFrac = 5;
    else if (frac <= 6) niceFrac = 6;
    else if (frac <= 8) niceFrac = 8;
    else niceFrac = 10;
    return niceFrac * base;
  }

  function formatCompactAxis(n) {
    if (!isKnownNumber(n)) return "";
    if (n === 0) return "0";
    if (n >= 100000000) return (n / 100000000).toFixed(n % 100000000 === 0 ? 0 : 1) + "亿";
    if (n >= 10000) return (n / 10000).toFixed(n % 10000 === 0 ? 0 : 1) + "万";
    if (n >= 1000) return (n / 1000).toFixed(n % 1000 === 0 ? 0 : 1) + "k";
    return String(Math.round(n));
  }

  function snippetText(text, maxLen) {
    if (!text) return "（无文本正文）";
    var clean = String(text).replace(/\s+/g, " ").trim();
    if (clean.length <= maxLen) return clean;
    return clean.slice(0, maxLen) + "…";
  }

  function attachInteractive(el, tooltipText, onSelect, onHover, onLeave) {
    el.setAttribute("tabindex", "0");
    el.setAttribute("role", "button");
    el.setAttribute("aria-label", tooltipText.replace(/\n/g, "，"));

    el.addEventListener("mouseenter", function (ev) {
      if (onHover) onHover(ev, tooltipText);
    });
    el.addEventListener("mousemove", function (ev) {
      if (onHover) onHover(ev, tooltipText);
    });
    el.addEventListener("mouseleave", function () {
      if (onLeave) onLeave();
    });
    el.addEventListener("focus", function () {
      if (onHover) {
        var rect = el.getBoundingClientRect();
        onHover({ clientX: rect.left + rect.width / 2, clientY: rect.top }, tooltipText);
      }
    });
    el.addEventListener("blur", function () {
      if (onLeave) onLeave();
    });
    if (onSelect) {
      el.addEventListener("click", function () {
        onSelect();
      });
      el.addEventListener("keydown", function (ev) {
        if (ev.key === "Enter" || ev.key === " ") {
          ev.preventDefault();
          onSelect();
        }
      });
    }
  }

  /**
   * 单帖浏览量柱状图（按发布时间从旧到新排列）
   * - 未知浏览量不画成 0，以虚线斜纹占位标注“未知”
   * - 已确认的 0 浏览以基线点和“0”标注
   * - 标注中位数参考线（及严格均值参考线，如有）
   */
  function renderViewsBarChart(container, opts) {
    clearNode(container);
    var posts = Array.isArray(opts.posts) ? opts.posts.slice() : [];
    if (posts.length === 0) {
      var empty = document.createElement("div");
      empty.className = "chart-empty";
      empty.textContent = "当前筛选条件下暂无可展示的帖子。";
      container.appendChild(empty);
      return { knownCount: 0, unknownCount: 0 };
    }

    // 按发布时间升序（左旧右新）
    posts.sort(function (a, b) {
      var ta = Date.parse(a.published_at || "");
      var tb = Date.parse(b.published_at || "");
      if (Number.isNaN(ta) && Number.isNaN(tb)) return 0;
      if (Number.isNaN(ta)) return -1;
      if (Number.isNaN(tb)) return 1;
      return ta - tb;
    });

    var knownVals = [];
    var unknownCount = 0;
    posts.forEach(function (p) {
      if (isKnownNumber(p.views)) {
        knownVals.push(p.views);
      } else {
        unknownCount += 1;
      }
    });

    if (knownVals.length === 0) {
      var noKnown = document.createElement("div");
      noKnown.className = "chart-empty";
      noKnown.textContent = "所选 " + posts.length + " 条帖子均缺少有效浏览量，无法绘制浏览量柱状图（未知不按 0 处理）。";
      container.appendChild(noKnown);
      return { knownCount: 0, unknownCount: unknownCount };
    }

    var rawMax = Math.max.apply(null, knownVals);
    if (isKnownNumber(opts.medianViews) && opts.medianViews > rawMax) rawMax = opts.medianViews;
    if (isKnownNumber(opts.meanViews) && opts.meanViews > rawMax) rawMax = opts.meanViews;
    var yMax = niceMax(rawMax * 1.08);

    var margin = { top: 24, right: 20, bottom: 42, left: 54 };
    var minSlot = posts.length > 25 ? 20 : 34;
    var width = Math.max(500, margin.left + margin.right + posts.length * minSlot);
    var height = 250;
    var plotW = width - margin.left - margin.right;
    var plotH = height - margin.top - margin.bottom;

    var svg = svgEl("svg", {
      class: "chart-svg",
      viewBox: "0 0 " + width + " " + height,
      width: width,
      height: height,
      role: "img",
      "aria-label": "单帖浏览量柱状图"
    });

    // 斜纹图案，用于“未知浏览量”占位
    var patternId = "unknown-hatch-" + Math.random().toString(36).slice(2, 8);
    var defs = svgEl("defs");
    var pat = svgEl("pattern", {
      id: patternId,
      width: 6,
      height: 6,
      patternUnits: "userSpaceOnUse",
      patternTransform: "rotate(45)"
    });
    pat.appendChild(svgEl("rect", { width: 6, height: 6, fill: "#f8fafc" }));
    pat.appendChild(svgEl("line", { x1: 0, y1: 0, x2: 0, y2: 6, stroke: "#cbd5e1", "stroke-width": 2 }));
    defs.appendChild(pat);
    svg.appendChild(defs);

    function yScale(v) {
      return margin.top + plotH - (v / yMax) * plotH;
    }

    // 网格与 Y 轴刻度
    var ticks = 4;
    for (var i = 0; i <= ticks; i++) {
      var val = (yMax / ticks) * i;
      var y = yScale(val);
      svg.appendChild(svgEl("line", {
        x1: margin.left,
        y1: y,
        x2: width - margin.right,
        y2: y,
        stroke: i === 0 ? "#cbd5e1" : "#eef2f6",
        "stroke-width": 1
      }));
      svg.appendChild(svgEl("text", {
        x: margin.left - 8,
        y: y + 4,
        "text-anchor": "end",
        fill: "#64748b",
        "font-size": 11
      }, formatCompactAxis(val)));
    }

    var slotW = plotW / posts.length;
    var barW = Math.max(8, Math.min(34, slotW * 0.64));
    var labelStep = Math.max(1, Math.ceil(posts.length / 8));

    posts.forEach(function (post, idx) {
      var cx = margin.left + idx * slotW + slotW / 2;
      var bx = cx - barW / 2;
      var isNew = opts.isNewPost ? opts.isNewPost(post) : false;
      var isVerified = opts.isVerified && opts.isVerified(post);
      var dateStr = opts.formatShortDate ? opts.formatShortDate(post.published_at) : (post.published_at || "");

      var tipLines = [
        "发布时间：" + (dateStr || "未知"),
        "浏览量：" + (isKnownNumber(post.views) ? opts.formatNumber(post.views) : "未知（未计入 0）"),
        "状态：" + (isVerified ? "已核实原创" : "未核实") + (isNew ? " · 新帖 <24h" : ""),
        "正文：" + snippetText(post.text, 64)
      ];
      var tip = tipLines.join("\n");

      var g = svgEl("g", { class: "chart-bar-hit" });

      if (!isKnownNumber(post.views)) {
        // 未知浏览量：不画成 0，用虚线斜纹框标注“未知”
        var ph = Math.min(plotH * 0.32, 46);
        var py = margin.top + plotH - ph;
        g.appendChild(svgEl("rect", {
          x: bx,
          y: py,
          width: barW,
          height: ph,
          rx: 3,
          fill: "url(#" + patternId + ")",
          stroke: "#94a3b8",
          "stroke-width": 1,
          "stroke-dasharray": "3 2"
        }));
        g.appendChild(svgEl("text", {
          x: cx,
          y: py - 4,
          "text-anchor": "middle",
          fill: "#b45309",
          "font-size": 10,
          "font-weight": 600
        }, "未知"));
      } else if (post.views === 0) {
        // 已确认的 0 浏览
        var zeroY = margin.top + plotH - 3;
        g.appendChild(svgEl("rect", {
          x: bx,
          y: zeroY,
          width: barW,
          height: 3,
          rx: 1.5,
          fill: isNew ? "#d97706" : "#2563eb"
        }));
        g.appendChild(svgEl("text", {
          x: cx,
          y: zeroY - 5,
          "text-anchor": "middle",
          fill: "#475569",
          "font-size": 10,
          "font-weight": 600
        }, "0"));
      } else {
        var topY = yScale(post.views);
        var bh = Math.max(2, margin.top + plotH - topY);
        var fillColor = "#2563eb";
        var strokeColor = "none";
        var strokeDash = null;

        if (!isVerified) {
          fillColor = "#cbd5e1";
          strokeColor = "#64748b";
          strokeDash = "3 2";
        } else if (isNew) {
          fillColor = "#f59e0b";
        }

        g.appendChild(svgEl("rect", {
          x: bx,
          y: topY,
          width: barW,
          height: bh,
          rx: 3,
          fill: fillColor,
          stroke: strokeColor,
          "stroke-width": strokeColor === "none" ? 0 : 1.2,
          "stroke-dasharray": strokeDash
        }));

        if (isNew) {
          g.appendChild(svgEl("circle", {
            cx: cx,
            cy: Math.max(margin.top - 8, topY - 7),
            r: 3,
            fill: "#d97706"
          }));
        }
      }

      attachInteractive(
        g,
        tip,
        opts.onSelectPost ? function () { opts.onSelectPost(post); } : null,
        opts.onHover,
        opts.onLeave
      );
      svg.appendChild(g);

      // X 轴稀疏刻度
      if (idx % labelStep === 0 || idx === posts.length - 1) {
        var shortTick = dateStr ? dateStr.slice(5, 10) : "#" + (idx + 1);
        svg.appendChild(svgEl("text", {
          x: cx,
          y: height - 18,
          "text-anchor": "middle",
          fill: "#64748b",
          "font-size": 10.5
        }, shortTick));
      }
    });

    // 参考线（中位数 & 严格均值）
    var refLines = [];
    if (isKnownNumber(opts.medianViews)) {
      refLines.push({
        label: "中位 " + formatCompactAxis(opts.medianViews),
        val: opts.medianViews,
        color: "#0f766e",
        dash: "5 4"
      });
    }
    if (isKnownNumber(opts.meanViews)) {
      refLines.push({
        label: "均值 " + formatCompactAxis(opts.meanViews),
        val: opts.meanViews,
        color: "#1d4ed8",
        dash: "2 3"
      });
    }

    var usedLabelYs = [];
    refLines.forEach(function (ref) {
      var ry = yScale(ref.val);
      svg.appendChild(svgEl("line", {
        x1: margin.left,
        y1: ry,
        x2: width - margin.right,
        y2: ry,
        stroke: ref.color,
        "stroke-width": 1.4,
        "stroke-dasharray": ref.dash,
        "pointer-events": "none"
      }));

      var labelY = ry - 4;
      if (labelY < margin.top + 8) labelY = ry + 12;
      usedLabelYs.forEach(function (prevY) {
        if (Math.abs(labelY - prevY) < 13) {
          labelY = prevY + 13;
        }
      });
      usedLabelYs.push(labelY);

      svg.appendChild(svgEl("text", {
        x: width - margin.right - 2,
        y: labelY,
        "text-anchor": "end",
        fill: ref.color,
        "font-size": 10.5,
        "font-weight": 600,
        "pointer-events": "none"
      }, ref.label));
    });

    svg.appendChild(svgEl("text", {
      x: margin.left + plotW / 2,
      y: height - 3,
      "text-anchor": "middle",
      fill: "#94a3b8",
      "font-size": 10.5
    }, "按发布时间排序（旧 → 新）"));

    container.appendChild(svg);
    return { knownCount: knownVals.length, unknownCount: unknownCount };
  }

  /**
   * 浏览量 vs 公开互动比率散点图
   * 公开互动比率 = (点赞 + 转发 + 回复) / 浏览量
   * 仅绘制 views > 0 且 likes/reposts/replies 均已知的帖子
   */
  function renderEngagementScatterChart(container, opts) {
    clearNode(container);
    var posts = Array.isArray(opts.posts) ? opts.posts : [];
    var points = [];
    var excludedCount = 0;

    posts.forEach(function (p) {
      if (
        isKnownNumber(p.views) &&
        p.views > 0 &&
        isKnownNumber(p.likes) &&
        isKnownNumber(p.reposts) &&
        isKnownNumber(p.replies)
      ) {
        var eng = (p.likes + p.reposts + p.replies) / p.views;
        points.push({ post: p, views: p.views, rate: eng });
      } else {
        excludedCount += 1;
      }
    });

    if (points.length === 0) {
      var empty = document.createElement("div");
      empty.className = "chart-empty";
      empty.textContent = "当前样本中无同时具备有效浏览量（>0）与完整公开互动数（赞/转/评）的帖子，暂不绘制散点图。";
      container.appendChild(empty);
      return { plottedCount: 0, excludedCount: excludedCount };
    }

    var maxX = Math.max.apply(null, points.map(function (d) { return d.views; }));
    var maxY = Math.max.apply(null, points.map(function (d) { return d.rate; }));
    var xDomainMax = niceMax(maxX * 1.1);
    var yDomainMax = maxY > 0 ? niceMax(maxY * 1.15 * 1000) / 1000 : 0.01;

    var width = 500;
    var height = 250;
    var margin = { top: 20, right: 20, bottom: 42, left: 56 };
    var plotW = width - margin.left - margin.right;
    var plotH = height - margin.top - margin.bottom;

    function xScale(v) {
      return margin.left + (v / xDomainMax) * plotW;
    }

    function yScale(v) {
      return margin.top + plotH - (v / yDomainMax) * plotH;
    }

    var svg = svgEl("svg", {
      class: "chart-svg",
      viewBox: "0 0 " + width + " " + height,
      width: width,
      height: height,
      role: "img",
      "aria-label": "浏览量与公开互动比率散点图"
    });

    // Y 网格线
    var yTicks = 4;
    for (var yi = 0; yi <= yTicks; yi++) {
      var yv = (yDomainMax / yTicks) * yi;
      var yy = yScale(yv);
      svg.appendChild(svgEl("line", {
        x1: margin.left,
        y1: yy,
        x2: width - margin.right,
        y2: yy,
        stroke: yi === 0 ? "#cbd5e1" : "#eef2f6",
        "stroke-width": 1
      }));
      svg.appendChild(svgEl("text", {
        x: margin.left - 8,
        y: yy + 4,
        "text-anchor": "end",
        fill: "#64748b",
        "font-size": 10.5
      }, (yv * 100).toFixed(yv * 100 >= 10 ? 1 : 2) + "%"));
    }

    // X 网格线
    var xTicks = 4;
    for (var xi = 0; xi <= xTicks; xi++) {
      var xv = (xDomainMax / xTicks) * xi;
      var xx = xScale(xv);
      svg.appendChild(svgEl("line", {
        x1: xx,
        y1: margin.top,
        x2: xx,
        y2: margin.top + plotH,
        stroke: xi === 0 ? "#cbd5e1" : "#f1f5f9",
        "stroke-width": 1
      }));
      svg.appendChild(svgEl("text", {
        x: xx,
        y: height - 18,
        "text-anchor": "middle",
        fill: "#64748b",
        "font-size": 10.5
      }, formatCompactAxis(xv)));
    }

    // 散点
    points.forEach(function (pt) {
      var p = pt.post;
      var isNew = opts.isNewPost ? opts.isNewPost(p) : false;
      var isVerified = opts.isVerified && opts.isVerified(p);
      var cx = xScale(pt.views);
      var cy = yScale(pt.rate);

      var fill = "#2563eb";
      var stroke = "#ffffff";
      if (!isVerified) {
        fill = "#ffffff";
        stroke = "#64748b";
      } else if (isNew) {
        fill = "#f59e0b";
        stroke = "#ffffff";
      }

      var dot = svgEl("circle", {
        class: "chart-dot-hit",
        cx: cx,
        cy: cy,
        r: 5.5,
        fill: fill,
        "fill-opacity": isVerified ? 0.88 : 1,
        stroke: stroke,
        "stroke-width": isVerified ? 1.5 : 2
      });

      var dateStr = opts.formatShortDate ? opts.formatShortDate(p.published_at) : (p.published_at || "");
      var tip = [
        "发布时间：" + (dateStr || "未知"),
        "浏览量：" + opts.formatNumber(pt.views),
        "公开互动比率：" + opts.formatPercent(pt.rate),
        "赞/转/评：" + opts.formatNumber(p.likes) + " / " + opts.formatNumber(p.reposts) + " / " + opts.formatNumber(p.replies),
        "状态：" + (isVerified ? "已核实原创" : "未核实") + (isNew ? " · 新帖 <24h" : ""),
        "正文：" + snippetText(p.text, 56)
      ].join("\n");

      attachInteractive(
        dot,
        tip,
        opts.onSelectPost ? function () { opts.onSelectPost(p); } : null,
        opts.onHover,
        opts.onLeave
      );
      svg.appendChild(dot);
    });

    svg.appendChild(svgEl("text", {
      x: margin.left + plotW / 2,
      y: height - 3,
      "text-anchor": "middle",
      fill: "#94a3b8",
      "font-size": 10.5
    }, "单帖累计浏览量（仅统计浏览量 > 0）"));

    container.appendChild(svg);
    return { plottedCount: points.length, excludedCount: excludedCount };
  }

  /**
   * 多账号严格均值横向对比柱状图
   * 仅对 complete === true 且 average_views 为有效数值的账号绘制柱条
   */
  function renderAccountComparisonChart(container, opts) {
    clearNode(container);
    var accounts = Array.isArray(opts.accounts) ? opts.accounts : [];
    if (accounts.length === 0) return;

    function getStrictMean(acc) {
      var r = acc && acc.result;
      if (!r || r.complete !== true) return null;
      if (isKnownNumber(r.average_views)) return r.average_views;
      if (r.analysis && isKnownNumber(r.analysis.average_views)) return r.analysis.average_views;
      return null;
    }

    var completeVals = [];
    accounts.forEach(function (acc) {
      var v = getStrictMean(acc);
      if (isKnownNumber(v)) {
        completeVals.push(v);
      }
    });

    if (completeVals.length === 0) {
      var empty = document.createElement("div");
      empty.className = "chart-empty";
      empty.textContent = "当前批次暂无完成严格核实的账号均值，待有完整账号后将显示横向对比图。";
      container.appendChild(empty);
      return;
    }

    var rawMax = Math.max.apply(null, completeVals);
    var xMax = niceMax(rawMax * 1.12);

    var rowH = 32;
    var margin = { top: 14, right: 86, bottom: 26, left: 136 };
    var width = 760;
    var height = margin.top + margin.bottom + accounts.length * rowH;
    var plotW = width - margin.left - margin.right;

    function xScale(v) {
      return margin.left + (v / xMax) * plotW;
    }

    var svg = svgEl("svg", {
      class: "chart-svg",
      viewBox: "0 0 " + width + " " + height,
      width: width,
      height: height,
      role: "img",
      "aria-label": "多账号原创帖平均浏览量横向对比图"
    });

    // 纵向参考网格
    var ticks = 4;
    for (var i = 0; i <= ticks; i++) {
      var tv = (xMax / ticks) * i;
      var tx = xScale(tv);
      svg.appendChild(svgEl("line", {
        x1: tx,
        y1: margin.top,
        x2: tx,
        y2: height - margin.bottom,
        stroke: i === 0 ? "#cbd5e1" : "#eef2f6",
        "stroke-width": 1
      }));
      svg.appendChild(svgEl("text", {
        x: tx,
        y: height - 8,
        "text-anchor": "middle",
        fill: "#64748b",
        "font-size": 10.5
      }, formatCompactAxis(tv)));
    }

    accounts.forEach(function (acc, idx) {
      var y = margin.top + idx * rowH;
      var cy = y + rowH / 2;
      var nameLabel = "@" + acc.username;
      if (nameLabel.length > 18) nameLabel = nameLabel.slice(0, 17) + "…";

      svg.appendChild(svgEl("text", {
        x: margin.left - 10,
        y: cy + 4,
        "text-anchor": "end",
        fill: "#0f172a",
        "font-size": 12,
        "font-weight": 600
      }, nameLabel));

      var strictVal = getStrictMean(acc);
      var isComplete = isKnownNumber(strictVal);

      if (isComplete) {
        var bw = strictVal === 0 ? 4 : Math.max(4, xScale(strictVal) - margin.left);
        var bar = svgEl("rect", {
          class: "chart-bar-hit",
          x: margin.left,
          y: y + 6,
          width: bw,
          height: rowH - 12,
          rx: 4,
          fill: "#2563eb"
        });
        var tip = [
          "@" + acc.username,
          "最近 " + opts.targetCount + " 条原创帖严格均值：" + opts.formatMean(strictVal),
          "点击定位到该账号明细"
        ].join("\n");
        attachInteractive(
          bar,
          tip,
          opts.onSelectAccount ? function () { opts.onSelectAccount(acc.username); } : null,
          opts.onHover,
          opts.onLeave
        );
        svg.appendChild(bar);
        svg.appendChild(svgEl("text", {
          x: margin.left + bw + 8,
          y: cy + 4,
          fill: "#0f172a",
          "font-size": 11.5,
          "font-weight": 600
        }, opts.formatMean(strictVal)));
      } else {
        svg.appendChild(svgEl("text", {
          x: margin.left + 6,
          y: cy + 4,
          fill: "#b45309",
          "font-size": 11.5
        }, "— 不完整（不以 0 或部分均值替代）"));
      }
    });

    container.appendChild(svg);
  }

  global.XTrafficCharts = {
    renderViewsBarChart: renderViewsBarChart,
    renderEngagementScatterChart: renderEngagementScatterChart,
    renderAccountComparisonChart: renderAccountComparisonChart
  };
})(window);
