/* X 推文流量工作台 — 主应用逻辑（按 docs/UI-CONTRACT.md 接入，无外部依赖） */

(function () {
  "use strict";

  var SESSION_STORAGE_KEY = "x_traffic_session_token_v2";
  var POLL_INTERVAL_MS = 1000;

  var state = {
    token: "",
    config: {
      version: "2.0.0",
      default_count: 10,
      max_count: 200,
      default_output_root: "",
      active_job_id: null
    },
    jobs: [],
    activeJobId: null,
    selectedJobId: null,
    selectedJob: null,
    lastRenderedJobFingerprint: "",
    pollTimer: null,
    pollInFlight: false,
    jobLoadSeq: 0,
    previewTimer: null,
    previewSeq: 0,
    lastPreview: null,
    previewDetailOpen: false,
    railTab: "queue",
    compareOpen: false,
    accountSearch: "",
    accountStatusFilter: "all",
    accountSort: "default",
    expandedAccounts: new Set(),
    expandedAnalysis: new Set(),
    accountViewPrefs: new Map(),
    shutdownRequiresCancel: false,
    isShutDown: false
  };

  var dom = {};

  function $(id) {
    return document.getElementById(id);
  }

  function clearNode(node) {
    while (node && node.firstChild) {
      node.removeChild(node.firstChild);
    }
  }

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function isKnownNumber(v) {
    return typeof v === "number" && Number.isFinite(v);
  }

  function batchLabel(job) {
    return "抓取批次 · " + formatIsoDateTime(job.created_at).slice(0, 16);
  }

  function isJobActiveStatus(status) {
    return status === "queued" || status === "running";
  }

  function isSafeHttpUrl(raw) {
    if (typeof raw !== "string") return false;
    var trimmed = raw.trim();
    return /^https?:\/\/[^\s]+$/i.test(trimmed);
  }

  function cssEscape(str) {
    if (window.CSS && typeof window.CSS.escape === "function") {
      return window.CSS.escape(str);
    }
    return String(str).replace(/["\\]/g, "\\$&");
  }

  function formatInt(n) {
    if (!isKnownNumber(n)) return "—";
    return Math.round(n).toLocaleString("zh-CN");
  }

  function formatMean(n) {
    if (!isKnownNumber(n)) return "—";
    var isWhole = Math.abs(n - Math.round(n)) < 0.005;
    return n.toLocaleString("zh-CN", {
      minimumFractionDigits: isWhole ? 0 : 1,
      maximumFractionDigits: 1
    });
  }

  function formatRate(ratio) {
    if (!isKnownNumber(ratio)) return "—";
    return (ratio * 100).toFixed(2) + "%";
  }

  function formatDays(days) {
    if (!isKnownNumber(days)) return "—";
    return days.toFixed(1) + " 天";
  }

  function formatIsoDateTime(iso) {
    if (!iso || typeof iso !== "string") return "—";
    var m = iso.match(/^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2})/);
    if (m) return m[1] + " " + m[2];
    var d = new Date(iso);
    if (Number.isNaN(d.getTime())) return iso;
    var pad = function (x) { return x < 10 ? "0" + x : String(x); };
    return (
      d.getFullYear() + "-" + pad(d.getMonth() + 1) + "-" + pad(d.getDate()) +
      " " + pad(d.getHours()) + ":" + pad(d.getMinutes())
    );
  }

  function getPostAgeHours(post) {
    if (!post || !post.published_at || !post.fetched_at) return null;
    var pub = Date.parse(post.published_at);
    var fet = Date.parse(post.fetched_at);
    if (Number.isNaN(pub) || Number.isNaN(fet)) return null;
    return (fet - pub) / 3600000;
  }

  function isNewPost(post) {
    var hours = getPostAgeHours(post);
    return hours !== null && hours < 24;
  }

  function computePostEngagementRate(post) {
    if (
      !post ||
      !isKnownNumber(post.views) ||
      post.views <= 0 ||
      !isKnownNumber(post.likes) ||
      !isKnownNumber(post.reposts) ||
      !isKnownNumber(post.replies)
    ) {
      return null;
    }
    return (post.likes + post.reposts + post.replies) / post.views;
  }

  function computeMedian(nums) {
    if (!nums.length) return null;
    var sorted = nums.slice().sort(function (a, b) { return a - b; });
    var mid = Math.floor(sorted.length / 2);
    if (sorted.length % 2 === 1) return sorted[mid];
    return (sorted[mid - 1] + sorted[mid]) / 2;
  }

  function statusMeta(status) {
    switch (status) {
      case "completed":
        return { label: "已完成", cls: "badge-success" };
      case "running":
        return { label: "进行中", cls: "badge-running" };
      case "queued":
        return { label: "排队中", cls: "badge-neutral" };
      case "partial":
        return { label: "部分完成", cls: "badge-warning" };
      case "failed":
        return { label: "失败", cls: "badge-danger" };
      case "cancelled":
        return { label: "已取消", cls: "badge-neutral" };
      default:
        return { label: status || "未知", cls: "badge-neutral" };
    }
  }

  function accountBadgeMeta(acc) {
    if (!acc) return { label: "未知", cls: "badge-neutral" };
    if (getReferenceAverage(acc.result) !== null) {
      return { label: "待核实", cls: "badge-warning" };
    }
    if (hasStrictCompleteMean(acc) && needsFollowers(acc.result)) {
      return { label: "均值已核实", cls: "badge-success" };
    }
    if (acc.status === "completed") {
      if (acc.result && acc.result.complete === true && isKnownNumber(acc.result.average_views)) {
        return { label: "已核实完整", cls: "badge-success" };
      }
      return { label: "不完整", cls: "badge-warning" };
    }
    if (acc.status === "partial") {
      return { label: "不完整", cls: "badge-warning" };
    }
    return statusMeta(acc.status);
  }

  function phaseLabel(phase) {
    switch (phase) {
      case "discover": return "发现原创帖";
      case "browser": return "浏览器核实";
      case "verify": return "核实原帖";
      case "done": return "处理结束";
      default: return phase || "";
    }
  }

  function sourceMeta(source) {
    switch (source) {
      case "x_original":
        return { label: "原帖直采", cls: "badge-success" };
      case "mirror":
        return { label: "镜像快照", cls: "badge-neutral" };
      case "x_profile":
        return { label: "主页快照", cls: "badge-neutral" };
      case "x_browser_profile":
        return { label: "浏览器 · X 主页", cls: "badge-neutral" };
      case "x_browser_detail":
        return { label: "浏览器 · X 原帖", cls: "badge-neutral" };
      default:
        return { label: source || "未知来源", cls: "badge-neutral" };
    }
  }

  function getStrictAverageViews(result) {
    if (!result || result.complete !== true) return null;
    if (isKnownNumber(result.average_views)) return result.average_views;
    if (result.analysis && isKnownNumber(result.analysis.average_views)) return result.analysis.average_views;
    return null;
  }

  function hasStrictCompleteMean(acc) {
    return acc ? isKnownNumber(getStrictAverageViews(acc.result)) : false;
  }

  // Reference values are display-only. Never substitute them in the strict helper.
  function getReferenceAverage(result) {
    if (!result || getStrictAverageViews(result) !== null) return null;
    var value = result.reference_average_views;
    return isKnownNumber(value) && value >= 0 ? value : null;
  }

  function referenceExplanation(n) {
    return "镜像参考值按镜像识别的最近 " + n + " 条候选原创帖计算，未经 X 核实，不是正式均值。";
  }

  function referenceMetric(value) {
    var wrap = el("span", "reference-metric");
    wrap.appendChild(el("strong", "mean-value-reference", formatMean(value)));
    wrap.appendChild(el("span", "reference-label", "镜像参考 · 未核实"));
    return wrap;
  }

  function isNativePost(post) {
    if (post.classification_verified !== true || post.is_quote || post.is_repost || post.is_reply) return false;
    if (post.source === "x_original") return true;
    if (post.native_profile_complete !== true) return false;
    return (post.source === "x_profile" && post.verification_method === "x_profile_native") ||
      (post.source === "x_browser_profile" && post.verification_method === "browser_profile_native") ||
      (post.source === "x_browser_detail" && post.verification_method === "browser_detail_native");
  }

  function followerSourceLabel(source) {
    switch (source) {
      case "x_profile": return "X 主页";
      case "x_post": return "X 原帖作者资料";
      case "x_browser_profile": return "浏览器 · X 主页";
      case "x_browser_detail": return "浏览器 · X 原帖作者资料";
      case "mirror": return "镜像快照";
      default: return "";
    }
  }

  function hasMirrorCount(post) {
    return Number.isSafeInteger(post.mirror_views) && post.mirror_views >= 0;
  }

  function getFollowers(result) {
    var count = result && result.followers_count;
    return Number.isSafeInteger(count) && count >= 0 ? count : null;
  }

  function needsFollowers(result) {
    return result && "followers_count" in result && getFollowers(result) === null;
  }

  function followersLabel(result) {
    var count = getFollowers(result);
    if (count !== null) return formatInt(count);
    return result && "followers_count" in result ? "未获取" : "—";
  }

  function runningUsers(job) {
    if (!job) return [];
    if (Array.isArray(job.running_usernames)) return job.running_usernames;
    return job.current_username ? [job.current_username] : [];
  }

  function hasRetryableAccounts(job) {
    if (!job || isJobActiveStatus(job.status)) return false;
    var accounts = Array.isArray(job.accounts) ? job.accounts : [];
    if (accounts.length > 0) {
      return accounts.some(function (acc) {
        return !hasStrictCompleteMean(acc) || needsFollowers(acc.result);
      });
    }
    return job.status === "partial" || job.status === "failed" || job.status === "cancelled";
  }

  function getAccountPrefs(key) {
    if (!state.accountViewPrefs.has(key)) {
      state.accountViewPrefs.set(key, {
        ageMode: "all",       // all | over24h
        sourceMode: "all",    // all | verified
        postSort: "default",  // default | views_desc | views_asc | eng_desc
        postQuery: ""
      });
    }
    return state.accountViewPrefs.get(key);
  }

  /* ==================== 会话令牌与鉴权 ==================== */

  function initSessionToken() {
    var rawHash = window.location.hash || "";
    var tokenFromHash = "";
    if (rawHash.length > 1) {
      try {
        var params = new URLSearchParams(rawHash.slice(1));
        tokenFromHash = params.get("token") || "";
      } catch (_e) {
        var m = rawHash.match(/(?:^#|&)token=([^&]+)/);
        if (m) tokenFromHash = decodeURIComponent(m[1]);
      }
    }

    if (tokenFromHash) {
      state.token = tokenFromHash;
      try {
        window.sessionStorage.setItem(SESSION_STORAGE_KEY, tokenFromHash);
      } catch (_e) {
        // 忽略受限存储
      }
      try {
        window.history.replaceState(null, "", window.location.pathname + window.location.search);
      } catch (_e) {
        // 忽略 replaceState 异常
      }
      return true;
    }

    try {
      var saved = window.sessionStorage.getItem(SESSION_STORAGE_KEY);
      if (saved) {
        state.token = saved;
        return true;
      }
    } catch (_e) {
      // 忽略
    }

    return false;
  }

  function authHeaders(extra) {
    var headers = Object.assign({ Accept: "application/json" }, extra || {});
    if (state.token) {
      headers["X-Session-Token"] = state.token;
    }
    return headers;
  }

  function apiRequest(path, options) {
    var opts = options || {};
    var headers = authHeaders(opts.headers);
    var fetchOpts = {
      method: opts.method || "GET",
      headers: headers,
      cache: "no-store"
    };
    if (opts.body !== undefined) {
      headers["Content-Type"] = "application/json";
      fetchOpts.body = JSON.stringify(opts.body);
    }

    return fetch(path, fetchOpts)
      .then(function (res) {
        return res.text().then(function (text) {
          var data = null;
          if (text) {
            try {
              data = JSON.parse(text);
            } catch (_e) {
              data = null;
            }
          }
          if (!res.ok) {
            var msg = (data && data.error) ? data.error : ("请求失败（HTTP " + res.status + "）");
            var err = new Error(msg);
            err.status = res.status;
            err.data = data;
            throw err;
          }
          return data || {};
        });
      })
      .catch(function (err) {
        if (err && typeof err.status === "number") {
          if (err.status === 401 || err.status === 403) {
            stopPolling();
            showGlobalAlert("会话鉴权失败，请通过本地客户端重新打开工作台页面。");
            updateLiveStatusPill("is-error", "鉴权失效");
          }
          throw err;
        }
        var netErr = new Error("无法连接到本地服务，请确认工具仍在运行。");
        netErr.status = 0;
        throw netErr;
      });
  }

  function parseFilenameFromDisposition(disposition, fallbackName) {
    if (!disposition) return fallbackName;
    var utf8Match = disposition.match(/filename\*\s*=\s*UTF-8''([^;]+)/i);
    if (utf8Match && utf8Match[1]) {
      try {
        return decodeURIComponent(utf8Match[1].trim());
      } catch (_e) {
        // 回退
      }
    }
    var basicMatch = disposition.match(/filename\s*=\s*"?([^";]+)"?/i);
    if (basicMatch && basicMatch[1]) {
      return basicMatch[1].trim();
    }
    return fallbackName;
  }

  function downloadJobExport(jobId, format) {
    if (!jobId || !format) return;
    var url = "/api/jobs/" + encodeURIComponent(jobId) + "/export?format=" + encodeURIComponent(format);
    fetch(url, {
      method: "GET",
      headers: state.token ? { "X-Session-Token": state.token } : {},
      cache: "no-store"
    })
      .then(function (res) {
        if (!res.ok) {
          return res.text().then(function (txt) {
            var msg = "导出失败（HTTP " + res.status + "）";
            try {
              var parsed = JSON.parse(txt);
              if (parsed && parsed.error) msg = parsed.error;
            } catch (_e) {
              // 保留默认提示
            }
            throw new Error(msg);
          });
        }
        var disp = res.headers.get("Content-Disposition");
        var filename = parseFilenameFromDisposition(disp, jobId + "_" + format);
        return res.blob().then(function (blob) {
          var blobUrl = URL.createObjectURL(blob);
          var link = document.createElement("a");
          link.href = blobUrl;
          link.download = filename;
          document.body.appendChild(link);
          link.click();
          document.body.removeChild(link);
          window.setTimeout(function () {
            URL.revokeObjectURL(blobUrl);
          }, 1500);
          showToast("已开始下载 " + filename, "success");
        });
      })
      .catch(function (err) {
        showToast(err.message || "导出文件失败", "error");
      });
  }

  /* ==================== 提示与全局反馈 ==================== */

  function showGlobalAlert(message) {
    dom.globalAlertText.textContent = message;
    dom.globalAlert.classList.remove("hidden");
  }

  function hideGlobalAlert() {
    dom.globalAlert.classList.add("hidden");
  }

  function showToast(message, type) {
    var node = el("div", "toast" + (type ? " is-" + type : ""), message);
    dom.toastContainer.appendChild(node);
    window.setTimeout(function () {
      if (node.parentNode) node.parentNode.removeChild(node);
    }, 3400);
  }

  function updateLiveStatusPill(cls, text) {
    dom.liveStatusPill.className = "live-status-pill " + cls;
    dom.liveStatusText.textContent = text;
  }

  function showChartTooltip(ev, text) {
    if (!dom.chartTooltip) return;
    dom.chartTooltip.textContent = text;
    dom.chartTooltip.classList.remove("hidden");

    var pad = 14;
    var rect = dom.chartTooltip.getBoundingClientRect();
    var x = (ev && typeof ev.clientX === "number" ? ev.clientX : 0) + pad;
    var y = (ev && typeof ev.clientY === "number" ? ev.clientY : 0) + pad;

    if (x + rect.width > window.innerWidth - 10) {
      x = Math.max(10, x - rect.width - pad * 2);
    }
    if (y + rect.height > window.innerHeight - 10) {
      y = Math.max(10, y - rect.height - pad * 2);
    }

    dom.chartTooltip.style.left = x + "px";
    dom.chartTooltip.style.top = y + "px";
  }

  function hideChartTooltip() {
    if (dom.chartTooltip) {
      dom.chartTooltip.classList.add("hidden");
    }
  }

  /* ==================== 输入设置、TXT 导入与预检 ==================== */

  function updateLineCounter() {
    var lines = dom.profilesInput.value
      .split(/\r?\n/)
      .map(function (s) { return s.trim(); })
      .filter(Boolean);
    dom.inputLineCount.textContent = lines.length + " 行";
  }

  function syncCountUI(value) {
    var maxN = state.config.max_count || 200;
    var parsed = parseInt(value, 10);
    if (!Number.isFinite(parsed)) parsed = state.config.default_count || 10;
    if (parsed < 1) parsed = 1;
    if (parsed > maxN) parsed = maxN;

    dom.countInput.value = String(parsed);
    dom.captionN.textContent = String(parsed);

    var pills = document.querySelectorAll(".quick-pill");
    pills.forEach(function (btn) {
      var btnCount = parseInt(btn.getAttribute("data-count"), 10);
      btn.classList.toggle("is-active", btnCount === parsed);
    });
  }

  function getSelectedCount() {
    var maxN = state.config.max_count || 200;
    var parsed = parseInt(dom.countInput.value, 10);
    if (!Number.isFinite(parsed) || parsed < 1 || parsed > maxN) {
      return null;
    }
    return parsed;
  }

  function schedulePreview() {
    if (state.previewTimer) {
      window.clearTimeout(state.previewTimer);
      state.previewTimer = null;
    }
    var text = dom.profilesInput.value.trim();
    if (!text) {
      state.lastPreview = null;
      state.previewDetailOpen = false;
      dom.previewBox.classList.add("hidden");
      updateStartButtonState();
      return;
    }
    state.previewTimer = window.setTimeout(function () {
      runPreview(false);
    }, 400);
  }

  function runPreview(openDetailsOnIssues) {
    var raw = dom.profilesInput.value;
    if (!raw.trim()) {
      state.lastPreview = null;
      dom.previewBox.classList.add("hidden");
      updateStartButtonState();
      if (openDetailsOnIssues) {
        showToast("请先输入或导入至少一个 X 主页或用户名", "warning");
      }
      return Promise.resolve(null);
    }

    var seq = ++state.previewSeq;
    return apiRequest("/api/preview", {
      method: "POST",
      body: { profiles: raw }
    })
      .then(function (data) {
        if (seq !== state.previewSeq) return data;
        state.lastPreview = data;
        if (openDetailsOnIssues && ((data.invalid && data.invalid.length > 0) || (data.duplicates && data.duplicates.length > 0))) {
          state.previewDetailOpen = true;
        }
        renderPreview(data);
        updateStartButtonState();
        return data;
      })
      .catch(function (err) {
        if (openDetailsOnIssues) {
          showToast(err.message || "预检失败", "error");
        }
        return null;
      });
  }

  function renderPreview(data) {
    if (!data) {
      dom.previewBox.classList.add("hidden");
      return;
    }
    var validList = Array.isArray(data.valid) ? data.valid : [];
    var dupList = Array.isArray(data.duplicates) ? data.duplicates : [];
    var invalidList = Array.isArray(data.invalid) ? data.invalid : [];

    dom.previewBox.classList.remove("hidden");
    dom.previewValidCount.textContent = String(validList.length);

    dom.previewDupChip.classList.toggle("hidden", dupList.length === 0);
    dom.previewDupCount.textContent = String(dupList.length);

    dom.previewInvalidChip.classList.toggle("hidden", invalidList.length === 0);
    dom.previewInvalidCount.textContent = String(invalidList.length);

    var hasIssues = dupList.length > 0 || invalidList.length > 0;
    dom.btnTogglePreviewDetail.classList.toggle("hidden", !hasIssues);
    dom.btnTogglePreviewDetail.textContent = state.previewDetailOpen ? "收起详情" : "查看详情";

    if (invalidList.length > 0 && validList.length > 0) {
      dom.previewNote.textContent = "存在无效行，提交时会自动跳过无效项并抓取其余 " + validList.length + " 个有效账号。";
      dom.previewNote.classList.remove("hidden");
    } else if (validList.length === 0 && invalidList.length > 0) {
      dom.previewNote.textContent = "当前没有可提交的有效账号，请修正输入格式。";
      dom.previewNote.classList.remove("hidden");
    } else if (dupList.length > 0) {
      dom.previewNote.textContent = "已自动去重 " + dupList.length + " 个重复账号。";
      dom.previewNote.classList.remove("hidden");
    } else {
      dom.previewNote.classList.add("hidden");
    }

    clearNode(dom.previewDetail);
    if (hasIssues && state.previewDetailOpen) {
      dom.previewDetail.classList.remove("hidden");
      invalidList.forEach(function (item) {
        var row = el("div", "preview-detail-item is-invalid");
        row.appendChild(el("span", "preview-detail-line", item.line || "（空行）"));
        row.appendChild(el("span", "preview-detail-reason", item.error || "格式无效"));
        dom.previewDetail.appendChild(row);
      });
      dupList.forEach(function (username) {
        var row = el("div", "preview-detail-item is-dup");
        row.appendChild(el("span", "preview-detail-line", "@" + username));
        row.appendChild(el("span", "preview-detail-reason", "重复已去重"));
        dom.previewDetail.appendChild(row);
      });
    } else {
      dom.previewDetail.classList.add("hidden");
    }
  }

  function handleTxtFile(file) {
    if (!file) return;
    if (file.size > 2 * 1024 * 1024) {
      showToast("文件超过 2MB，请拆分后再导入", "warning");
      return;
    }
    var reader = new FileReader();
    reader.onload = function (ev) {
      var content = typeof ev.target.result === "string" ? ev.target.result : "";
      var trimmed = content.trim();
      if (!trimmed) {
        showToast("所选文件为空", "warning");
        return;
      }
      var current = dom.profilesInput.value.trim();
      dom.profilesInput.value = current ? (current + "\n" + trimmed) : trimmed;
      updateLineCounter();
      showToast("已本地读取 " + file.name, "success");
      runPreview(true);
    };
    reader.onerror = function () {
      showToast("读取本地文件失败", "error");
    };
    reader.readAsText(file, "UTF-8");
  }

  function updateStartButtonState() {
    var hasActive = Boolean(state.activeJobId);
    var hasText = Boolean(dom.profilesInput.value.trim());
    var validCount = state.lastPreview && Array.isArray(state.lastPreview.valid)
      ? state.lastPreview.valid.length
      : null;

    if (hasActive) {
      dom.btnStartJob.disabled = true;
      dom.btnStartJob.textContent = "已有批次运行中";
      dom.startBlockedHint.textContent = "一次只允许运行一个活动批次，请等待完成或先取消当前任务。";
      dom.startBlockedHint.classList.remove("hidden");
      return;
    }

    dom.startBlockedHint.classList.add("hidden");

    if (!hasText) {
      dom.btnStartJob.disabled = true;
      dom.btnStartJob.textContent = "开始抓取";
      return;
    }

    if (validCount === 0) {
      dom.btnStartJob.disabled = true;
      dom.btnStartJob.textContent = "无有效账号";
      return;
    }

    dom.btnStartJob.disabled = false;
    dom.btnStartJob.textContent = validCount !== null
      ? ("开始抓取（" + validCount + " 个账号）")
      : "开始抓取";
  }

  function submitNewJob() {
    if (state.activeJobId) {
      showToast("当前已有活动任务在运行中", "warning");
      return;
    }
    var profiles = dom.profilesInput.value.trim();
    if (!profiles) {
      showToast("请先输入或导入账号", "warning");
      return;
    }
    var count = getSelectedCount();
    if (count === null) {
      showToast("条数 N 必须为 1 到 " + (state.config.max_count || 200) + " 之间的整数", "warning");
      return;
    }
    var outputRoot = dom.outputRootInput.value.trim();

    dom.btnStartJob.disabled = true;
    dom.btnStartJob.textContent = "正在创建任务…";

    apiRequest("/api/jobs", {
      method: "POST",
      body: {
        profiles: profiles,
        count: count,
        capture_mode: dom.captureMode.value,
        account_concurrency: Number(dom.accountConcurrency.value),
        browser_fallback: dom.browserFallback.checked,
        output_root: outputRoot
      }
    })
      .then(function (data) {
        var job = data.job;
        if (!job) throw new Error("服务端未返回任务信息");
        state.activeJobId = isJobActiveStatus(job.status) ? job.id : null;
        ++state.jobLoadSeq;
        upsertJobInList(job);
        switchRailTab("queue");
        showJob(job);
        if (state.activeJobId) {
          startPolling();
        }
        refreshHistoryList();
      })
      .catch(function (err) {
        showToast(err.message || "创建任务失败", "error");
        if (err.status === 409) {
          loadConfigAndJobs();
        }
      })
      .finally(function () {
        updateStartButtonState();
      });
  }

  /* ==================== 任务轮询、取消、重试与目录 ==================== */

  function upsertJobInList(job) {
    if (!job || !job.id) return;
    var idx = state.jobs.findIndex(function (j) { return j.id === job.id; });
    if (idx >= 0) {
      state.jobs[idx] = Object.assign({}, state.jobs[idx], job);
    } else {
      state.jobs.unshift(job);
    }
  }

  function startPolling() {
    stopPolling();
    if (!state.activeJobId || state.isShutDown) return;
    state.pollTimer = window.setTimeout(pollActiveJob, POLL_INTERVAL_MS);
  }

  function stopPolling() {
    if (state.pollTimer) {
      window.clearTimeout(state.pollTimer);
      state.pollTimer = null;
    }
  }

  function pollActiveJob() {
    if (!state.activeJobId || state.isShutDown) {
      stopPolling();
      return;
    }
    if (state.pollInFlight) return;
    state.pollInFlight = true;

    var targetId = state.activeJobId;
    apiRequest("/api/jobs/" + encodeURIComponent(targetId))
      .then(function (data) {
        var job = data.job;
        if (!job) return;
        upsertJobInList(job);

        var stillActive = isJobActiveStatus(job.status);
        if (!stillActive) {
          state.activeJobId = null;
          stopPolling();
          if (state.selectedJobId !== job.id) {
            showToast(batchLabel(job) + " · " + statusMeta(job.status).label, job.status === "completed" ? "success" : "warning");
          }
          refreshHistoryList();
        }

        if (state.selectedJobId === job.id) {
          state.selectedJob = job;
          renderJobWorkspaceIfChanged();
        }
        renderQueuePanel();
        renderHistoryList();
        renderTopLiveStatus();
        updateStartButtonState();
      })
      .catch(function (_err) {
        // 瞬时网络异常时保留重试机会，401/403 已在 apiRequest 中停止轮询
      })
      .finally(function () {
        state.pollInFlight = false;
        if (state.activeJobId && !state.isShutDown) {
          state.pollTimer = window.setTimeout(pollActiveJob, POLL_INTERVAL_MS);
        }
      });
  }

  function selectJob(jobId) {
    if (!jobId) return;
    state.selectedJobId = jobId;
    state.compareOpen = false;
    var seq = ++state.jobLoadSeq;

    renderHistoryList();
    return apiRequest("/api/jobs/" + encodeURIComponent(jobId))
      .then(function (data) {
        if (seq !== state.jobLoadSeq) return;
        var job = data.job;
        if (!job) return;
        upsertJobInList(job);

        if (isJobActiveStatus(job.status)) {
          state.activeJobId = job.id;
          if (!state.pollTimer) startPolling();
        }
        showJob(job);
      })
      .catch(function (err) {
        showToast(err.message || "加载批次详情失败", "error");
      });
  }

  function showJob(job) {
    // A previous search or an active-only filter can hide a new batch entirely.
    if (!state.selectedJob || state.selectedJob.id !== job.id) {
      state.accountSearch = dom.accountSearchInput.value = "";
      state.accountStatusFilter = dom.accountStatusFilter.value = "all";
      state.compareOpen = false;
    }
    state.selectedJobId = job.id;
    state.selectedJob = job;
    state.lastRenderedJobFingerprint = "";
    renderAll();
    // Opening a batch after an expanded account can otherwise leave the first rows above the viewport.
    window.scrollTo(0, 0);
  }

  function refreshHistoryList() {
    return apiRequest("/api/jobs")
      .then(function (data) {
        state.jobs = Array.isArray(data.jobs) ? data.jobs : [];
        var runningJob = state.jobs.find(function (j) { return isJobActiveStatus(j.status); });
        if (runningJob && !state.activeJobId) {
          state.activeJobId = runningJob.id;
          startPolling();
        }
        renderHistoryList();
        renderTopLiveStatus();
        updateStartButtonState();
      })
      .catch(function (err) {
        showToast(err.message || "刷新历史列表失败", "error");
      });
  }

  function cancelJob(jobId) {
    if (!jobId) return;
    dom.btnJobCancel.disabled = true;
    dom.btnQueueCancel.disabled = true;
    apiRequest("/api/jobs/" + encodeURIComponent(jobId) + "/cancel", {
      method: "POST",
      body: {}
    })
      .then(function (data) {
        var job = data.job;
        if (job) {
          upsertJobInList(job);
          if (state.selectedJobId === job.id) {
            state.selectedJob = job;
            state.lastRenderedJobFingerprint = "";
          }
          if (!isJobActiveStatus(job.status) && state.activeJobId === job.id) {
            state.activeJobId = null;
            stopPolling();
          }
        }
        showToast("已请求取消任务，已抓取的部分结果将被保留", "warning");
        renderAll();
      })
      .catch(function (err) {
        showToast(err.message || "取消任务失败", "error");
      })
      .finally(function () {
        dom.btnJobCancel.disabled = false;
        dom.btnQueueCancel.disabled = false;
      });
  }

  function retryJob(jobId) {
    if (!jobId) return;
    if (state.activeJobId) {
      showToast("当前已有活动任务，暂不能发起重试", "warning");
      return;
    }
    dom.btnJobRetry.disabled = true;
    dom.btnQueueRetry.disabled = true;
    apiRequest("/api/jobs/" + encodeURIComponent(jobId) + "/retry", {
      method: "POST",
      body: { browser_fallback: dom.browserFallback.checked }
    })
      .then(function (data) {
        var newJob = data.job;
        if (!newJob) throw new Error("未返回新的重试任务");
        state.activeJobId = isJobActiveStatus(newJob.status) ? newJob.id : null;
        ++state.jobLoadSeq;
        upsertJobInList(newJob);
        switchRailTab("queue");
        showJob(newJob);
        if (state.activeJobId) {
          startPolling();
        }
        refreshHistoryList();
      })
      .catch(function (err) {
        showToast(err.message || "发起重试失败", "error");
        if (err.status === 409) {
          loadConfigAndJobs();
        }
      })
      .finally(function () {
        dom.btnJobRetry.disabled = false;
        dom.btnQueueRetry.disabled = false;
      });
  }

  function openJobFolder(jobId) {
    if (!jobId) return;
    apiRequest("/api/open-folder", {
      method: "POST",
      body: { job_id: jobId }
    })
      .then(function () {
        showToast("已打开本地保存目录", "success");
      })
      .catch(function (err) {
        showToast(err.message || "打开目录失败", "error");
      });
  }

  function chooseOutputFolder() {
    dom.btnChooseFolder.disabled = true;
    apiRequest("/api/choose-folder", {
      method: "POST",
      body: {}
    })
      .then(function (data) {
        if (!data.cancelled && data.path) {
          dom.outputRootInput.value = data.path;
          showToast("已更新保存目录", "success");
        }
      })
      .catch(function (err) {
        showToast(err.message || "选择目录失败", "error");
      })
      .finally(function () {
        dom.btnChooseFolder.disabled = false;
      });
  }

  /* ==================== 退出确认 ==================== */

  function openShutdownModal(forceActiveWarning) {
    var hasActive = Boolean(forceActiveWarning || state.activeJobId);
    state.shutdownRequiresCancel = hasActive;
    dom.shutdownActiveWarning.classList.toggle("hidden", !hasActive);
    dom.btnShutdownConfirm.textContent = hasActive ? "取消任务并退出" : "确认退出";
    dom.shutdownModal.classList.remove("hidden");
  }

  function closeShutdownModal() {
    dom.shutdownModal.classList.add("hidden");
  }

  function confirmShutdown() {
    dom.btnShutdownConfirm.disabled = true;
    apiRequest("/api/shutdown", {
      method: "POST",
      body: { cancel_active: state.shutdownRequiresCancel }
    })
      .then(function () {
        state.isShutDown = true;
        state.activeJobId = null;
        stopPolling();
        closeShutdownModal();
        dom.shutdownDoneOverlay.classList.remove("hidden");
        updateLiveStatusPill("is-idle", "已退出");
        try {
          window.close();
        } catch (_e) {
          // 浏览器可能禁止脚本关闭标签页，已展示退出遮罩提示
        }
      })
      .catch(function (err) {
        if (err.status === 409) {
          openShutdownModal(true);
          showToast(err.message || "存在活动任务，请确认取消后再退出", "warning");
        } else {
          showToast(err.message || "退出服务失败", "error");
        }
      })
      .finally(function () {
        dom.btnShutdownConfirm.disabled = false;
      });
  }

  /* ==================== 渲染：顶栏、队列、历史 ==================== */

  function switchRailTab(tab) {
    state.railTab = tab;
    var isQueue = tab === "queue";
    dom.tabQueue.classList.toggle("is-active", isQueue);
    dom.tabQueue.setAttribute("aria-selected", String(isQueue));
    dom.tabHistory.classList.toggle("is-active", !isQueue);
    dom.tabHistory.setAttribute("aria-selected", String(!isQueue));
    dom.panelQueue.classList.toggle("hidden", !isQueue);
    dom.panelHistory.classList.toggle("hidden", isQueue);
  }

  function renderTopLiveStatus() {
    var count = state.jobs.length;
    dom.historyCountPill.textContent = String(count);
    dom.historyBadge.textContent = String(count);

    if (state.isShutDown) {
      updateLiveStatusPill("is-idle", "已退出");
      return;
    }

    if (state.activeJobId) {
      var activeJob = state.jobs.find(function (j) { return j.id === state.activeJobId; }) || state.selectedJob;
      var done = activeJob && isKnownNumber(activeJob.completed_accounts) ? activeJob.completed_accounts : 0;
      var total = activeJob && isKnownNumber(activeJob.total_accounts) ? activeJob.total_accounts : 0;
      var activeCount = runningUsers(activeJob).length;
      var cur = activeCount > 1 ? " · " + activeCount + " 个并发" : "";
      updateLiveStatusPill("is-running", "抓取中 " + done + "/" + total + cur);
    } else {
      updateLiveStatusPill("is-idle", "本地就绪");
    }
  }

  function computeJobPercent(job) {
    if (!job || !job.total_accounts) return 0;
    if (!isJobActiveStatus(job.status)) return 100;
    var base = job.completed_accounts || 0;
    var accounts = Array.isArray(job.accounts) ? job.accounts : [];
    var frac = accounts.reduce(function (sum, acc) {
      if (acc.status !== "running" || !acc.progress || !(acc.progress.total > 0)) return sum;
      return sum + Math.min(0.95, (acc.progress.current || 0) / acc.progress.total);
    }, 0);
    return Math.max(2, Math.min(99, Math.round(((base + frac) / job.total_accounts) * 100)));
  }

  function renderQueuePanel() {
    var job = state.selectedJob;
    clearNode(dom.queueList);

    if (!job) {
      dom.queueSummary.classList.add("hidden");
      dom.queueEmpty.classList.remove("hidden");
      dom.queueBadge.classList.add("hidden");
      return;
    }

    dom.queueEmpty.classList.add("hidden");
    dom.queueSummary.classList.remove("hidden");

    var accounts = Array.isArray(job.accounts) ? job.accounts : [];
    dom.queueBadge.textContent = String(accounts.length);
    dom.queueBadge.classList.remove("hidden");

    dom.queueJobLabel.textContent = batchLabel(job);
    var st = statusMeta(job.status);
    dom.queueStatusBadge.className = "badge " + st.cls;
    dom.queueStatusBadge.textContent = st.label;

    var isActive = isJobActiveStatus(job.status);
    dom.btnQueueCancel.classList.toggle("hidden", !isActive);
    dom.btnQueueRetry.classList.toggle("hidden", !hasRetryableAccounts(job));
    dom.btnQueueRetry.disabled = Boolean(state.activeJobId);

    dom.queueMessage.textContent = job.message || ("已完成 " + (job.completed_accounts || 0) + " / " + (job.total_accounts || accounts.length) + " 个账号");
    dom.queueProgressBar.style.width = computeJobPercent(job) + "%";

    accounts.forEach(function (acc) {
      var item = el("div", "queue-item" + (acc.status === "running" ? " is-running" : ""));
      item.setAttribute("role", "button");
      item.setAttribute("tabindex", "0");

      var top = el("div", "queue-item-top");
      top.appendChild(el("span", "queue-username", "@" + acc.username));
      var badgeMeta = accountBadgeMeta(acc);
      top.appendChild(el("span", "badge " + badgeMeta.cls, badgeMeta.label));
      item.appendChild(top);

      if (acc.result) {
        var metrics = el("div", "queue-metrics num");
        var reference = getReferenceAverage(acc.result);
        metrics.appendChild(reference !== null ? referenceMetric(reference)
          : el("span", "", "平均浏览 " + formatMean(getStrictAverageViews(acc.result))));
        var mirrored = acc.result.followers_source === "mirror" && getFollowers(acc.result) !== null;
        metrics.appendChild(el("span", "", "粉丝 " + followersLabel(acc.result) + (mirrored ? "（镜像）" : "")));
        item.appendChild(metrics);
      }

      var sub = el("div", "queue-sub");
      var progText = "";
      if (acc.progress && acc.progress.total > 0) {
        progText = phaseLabel(acc.progress.phase) + " " + (acc.progress.current || 0) + "/" + acc.progress.total;
      } else if (acc.result && acc.result.analysis) {
        progText = "核实 " + (acc.result.analysis.verified_count || 0) + "/" + (acc.result.requested_count || job.count);
      }
      sub.appendChild(el("span", "", acc.message || progText || "等待中"));
      if (progText && acc.message) {
        sub.appendChild(el("span", "num", progText));
      }
      if (!acc.result || (!hasStrictCompleteMean(acc) && getReferenceAverage(acc.result) === null)) item.appendChild(sub);

      if (acc.error) {
        item.appendChild(el("div", "queue-error", acc.error));
      }

      var focusAccount = function () {
        focusAndExpandAccount(job.id, acc.username);
      };
      item.addEventListener("click", focusAccount);
      item.addEventListener("keydown", function (ev) {
        if (ev.key === "Enter" || ev.key === " ") {
          ev.preventDefault();
          focusAccount();
        }
      });

      dom.queueList.appendChild(item);
    });
  }

  function renderHistoryList() {
    clearNode(dom.historyList);
    if (!state.jobs.length) {
      dom.historyEmpty.classList.remove("hidden");
      return;
    }
    dom.historyEmpty.classList.add("hidden");

    state.jobs.forEach(function (job) {
      var btn = el("button", "history-item" + (job.id === state.selectedJobId ? " is-selected" : ""));
      btn.type = "button";

      var top = el("div", "history-item-top");
      top.appendChild(el("span", "history-item-title", batchLabel(job)));
      var st = statusMeta(job.status);
      top.appendChild(el("span", "badge " + st.cls, st.label));
      btn.appendChild(top);

      var meta = el("div", "history-item-meta");
      meta.appendChild(el("span", "", formatIsoDateTime(job.created_at)));
      meta.appendChild(el("span", "", "最近 " + (job.count || 10) + " 条"));
      meta.appendChild(el("span", "", (job.completed_accounts || 0) + "/" + (job.total_accounts || 0) + " 账号"));
      btn.appendChild(meta);

      btn.addEventListener("click", function () {
        selectJob(job.id);
      });

      dom.historyList.appendChild(btn);
    });
  }

  /* ==================== 渲染：右侧主工作区 ==================== */

  function renderJobWorkspaceIfChanged() {
    var job = state.selectedJob;
    if (!job) {
      dom.emptyWorkspace.classList.remove("hidden");
      dom.jobWorkspace.classList.add("hidden");
      return;
    }
    var fp = "";
    try {
      fp = JSON.stringify(job);
    } catch (_e) {
      fp = String(Date.now());
    }
    if (fp === state.lastRenderedJobFingerprint) {
      return;
    }
    state.lastRenderedJobFingerprint = fp;
    renderJobWorkspace();
  }

  function renderJobWorkspace() {
    var job = state.selectedJob;
    if (!job) {
      dom.emptyWorkspace.classList.remove("hidden");
      dom.jobWorkspace.classList.add("hidden");
      return;
    }

    dom.emptyWorkspace.classList.add("hidden");
    dom.jobWorkspace.classList.remove("hidden");

    var n = job.count || 10;
    var accounts = Array.isArray(job.accounts) ? job.accounts : [];

    dom.jobTitle.textContent = job.retry_of ? "重试批次 · " + formatIsoDateTime(job.created_at) : batchLabel(job);
    var st = statusMeta(job.status);
    dom.jobStatusBadge.className = "badge " + st.cls;
    dom.jobStatusBadge.textContent = st.label;

    dom.jobCountPill.textContent = "最近 " + n + " 条原创帖 · " + (job.capture_mode === "average" ? "轻量模式" : "完整模式");
    dom.jobCreatedAt.textContent = "创建于 " + formatIsoDateTime(job.created_at);
    dom.jobAccountsProgress.textContent = "账号进度 " + (job.completed_accounts || 0) + " / " + (job.total_accounts || accounts.length);
    dom.jobOutputDir.textContent = job.output_dir || "—";
    dom.jobOutputDir.title = job.output_dir || "";

    var isActive = isJobActiveStatus(job.status);
    dom.btnJobCancel.classList.toggle("hidden", !isActive);
    dom.btnJobRetry.classList.toggle("hidden", !hasRetryableAccounts(job));
    dom.btnJobRetry.disabled = Boolean(state.activeJobId);

    if (isActive) {
      dom.jobLiveBanner.classList.remove("hidden");
      var running = runningUsers(job);
      dom.jobLiveMessage.textContent = running.length > 0
        ? "正在抓取 @" + running.join("、@")
        : job.message || "正在采集与核实原帖…";
      dom.jobProgressBar.style.width = computeJobPercent(job) + "%";
    } else {
      dom.jobLiveBanner.classList.add("hidden");
    }

    // 动态同步 N 到表头与脚注
    dom.footnoteN.textContent = String(n);
    var hasReference = accounts.some(function (acc) { return getReferenceAverage(acc.result) !== null; });
    dom.colMeanHeader.textContent = "最近 " + n + " 条原创帖平均浏览量" + (hasReference ? "（含镜像参考）" : "");
    var referenceNote = $("reference-note");
    referenceNote.classList.toggle("hidden", !hasReference);
    referenceNote.textContent = hasReference ? referenceExplanation(n) +
      (isActive ? "" : " 可点“重试缺失项”重新核实。") : "";

    // 多账号对比入口（>=2 账号显示）
    var canCompare = accounts.length >= 2 && job.capture_mode !== "average";
    dom.btnToggleCompare.classList.toggle("hidden", !canCompare);
    if (!canCompare) {
      state.compareOpen = false;
    }
    dom.btnToggleCompare.textContent = state.compareOpen ? "收起多账号对比" : "多账号对比";
    renderCompareSection(job);

    renderSummaryTable(job);
  }

  function renderCompareSection(job) {
    var accounts = Array.isArray(job.accounts) ? job.accounts : [];
    if (!state.compareOpen || accounts.length < 2 || job.capture_mode === "average") {
      dom.compareSection.classList.add("hidden");
      return;
    }
    dom.compareSection.classList.remove("hidden");

    if (window.XTrafficCharts) {
      window.XTrafficCharts.renderAccountComparisonChart(dom.compareChartHost, {
        accounts: accounts,
        targetCount: job.count || 10,
        formatMean: formatMean,
        onSelectAccount: function (username) {
          focusAndExpandAccount(job.id, username);
        },
        onHover: showChartTooltip,
        onLeave: hideChartTooltip
      });
    }

    clearNode(dom.compareTableHost);
    var table = el("table", "compare-table");
    var thead = el("thead");
    var hr = el("tr");
    ["账号", "状态", "严格均值 (" + (job.count || 10) + "条)", "样本/目标", "核实率", "浏览中位数", "互动比率中位数", "覆盖天数"].forEach(function (label, idx) {
      hr.appendChild(el("th", idx >= 2 ? "num" : "", label));
    });
    thead.appendChild(hr);
    table.appendChild(thead);

    var tbody = el("tbody");
    accounts.forEach(function (acc) {
      var tr = el("tr");
      tr.appendChild(el("td", "", "@" + acc.username));
      var badgeTd = el("td");
      var bm = accountBadgeMeta(acc);
      badgeTd.appendChild(el("span", "badge " + bm.cls, bm.label));
      tr.appendChild(badgeTd);

      var r = acc.result;
      var a = r && r.analysis ? r.analysis : null;
      if (getReferenceAverage(r) !== null) {
        var posts = Array.isArray(r.posts) ? r.posts : [];
        a = computeDescriptiveStats(posts.filter(isNativePost));
        a.sample_count = posts.length;
      }
      var strictVal = getStrictAverageViews(r);
      var strictText = isKnownNumber(strictVal) ? formatMean(strictVal) : "— / 不完整";
      tr.appendChild(el("td", "num", strictText));

      var sampleStr = a ? ((a.sample_count || 0) + " / " + (r.requested_count || job.count || 10)) : "—";
      tr.appendChild(el("td", "num", sampleStr));

      var verifyStr = (a && a.sample_count > 0)
        ? Math.round(((a.verified_count || 0) / a.sample_count) * 100) + "%"
        : "—";
      tr.appendChild(el("td", "num", verifyStr));
      tr.appendChild(el("td", "num", a && isKnownNumber(a.views_median) ? formatInt(a.views_median) : "—"));
      tr.appendChild(el("td", "num", a && isKnownNumber(a.engagement_rate_median) ? formatRate(a.engagement_rate_median) : "—"));
      tr.appendChild(el("td", "num", a && isKnownNumber(a.coverage_days) ? formatDays(a.coverage_days) : "—"));

      tbody.appendChild(tr);
    });
    table.appendChild(tbody);
    dom.compareTableHost.appendChild(table);
  }

  function getFilteredSortedAccounts(job) {
    var accounts = Array.isArray(job.accounts) ? job.accounts.slice() : [];
    var q = state.accountSearch.trim().toLowerCase();

    var filtered = accounts.filter(function (acc) {
      if (q && String(acc.username || "").toLowerCase().indexOf(q) === -1) {
        return false;
      }
      if (state.accountStatusFilter === "complete") {
        return hasStrictCompleteMean(acc);
      }
      if (state.accountStatusFilter === "reference") {
        return getReferenceAverage(acc.result) !== null;
      }
      if (state.accountStatusFilter === "incomplete") {
        return !isJobActiveStatus(acc.status) && (!hasStrictCompleteMean(acc) || needsFollowers(acc.result));
      }
      if (state.accountStatusFilter === "missing_followers") {
        return needsFollowers(acc.result);
      }
      if (state.accountStatusFilter === "active") {
        return isJobActiveStatus(acc.status);
      }
      return true;
    });

    if (/^(avg|followers)_(desc|asc)$/.test(state.accountSort)) {
      var dir = state.accountSort.endsWith("_desc") ? -1 : 1;
      var metric = state.accountSort.startsWith("followers_") ? getFollowers : getStrictAverageViews;
      filtered.sort(function (a, b) {
        var aVal = metric(a.result);
        var bVal = metric(b.result);
        if (metric === getStrictAverageViews && aVal === null && bVal === null) {
          aVal = getReferenceAverage(a.result);
          bVal = getReferenceAverage(b.result);
        }
        var aOk = isKnownNumber(aVal);
        var bOk = isKnownNumber(bVal);
        if (aOk && !bOk) return -1;
        if (!aOk && bOk) return 1;
        if (!aOk && !bOk) return 0;
        return (aVal - bVal) * dir;
      });
    } else if (state.accountSort === "name_asc") {
      filtered.sort(function (a, b) {
        return String(a.username || "").localeCompare(String(b.username || ""), "en", { sensitivity: "base" });
      });
    }

    return filtered;
  }

  function renderSummaryTable(job) {
    var totalCount = Array.isArray(job.accounts) ? job.accounts.length : 0;
    var rows = getFilteredSortedAccounts(job);
    var n = job.count || 10;

    if (rows.length !== totalCount) {
      dom.resultsFilterSummary.textContent = "显示 " + rows.length + " / " + totalCount + " 个账号";
    } else {
      dom.resultsFilterSummary.textContent = "共 " + totalCount + " 个账号";
    }

    clearNode(dom.summaryTbody);
    dom.tableEmptyFilter.classList.toggle("hidden", rows.length > 0 || totalCount === 0);

    rows.forEach(function (acc) {
      var key = job.id + "::" + acc.username;
      var isExpanded = state.expandedAccounts.has(key);

      var tr = el("tr", "account-row" + (isExpanded ? " is-expanded" : ""));
      tr.setAttribute("data-account-key", key);
      tr.setAttribute("tabindex", "0");
      tr.setAttribute("aria-expanded", String(isExpanded));

      // 列 1：账号（名称 + 文字徽章 + 精简进度/完整性提示）
      var tdAccount = el("td");
      var cellInner = el("div", "account-cell-inner");
      cellInner.appendChild(el("span", "expand-chevron", "▸"));

      var identity = el("div", "account-identity");
      var nameLine = el("div", "account-name-line");
      nameLine.appendChild(el("span", "account-handle", "@" + acc.username));
      var bm = accountBadgeMeta(acc);
      nameLine.appendChild(el("span", "badge " + bm.cls, bm.label));
      identity.appendChild(nameLine);

      var subText = buildAccountSubline(acc, n);
      if (subText) {
        identity.appendChild(el("div", "account-subline", subText));
      }

      cellInner.appendChild(identity);
      tdAccount.appendChild(cellInner);
      tr.appendChild(tdAccount);

      // 正式均值优先，参考值单独标注，二者都没有时显示未取得原因。
      var tdMean = el("td", "mean-cell");
      tdMean.appendChild(el("span", "compact-metric-label", "最近 " + n + " 条原创帖平均浏览量"));
      var strictMeanVal = getStrictAverageViews(acc.result);
      var reference = getReferenceAverage(acc.result);
      if (isKnownNumber(strictMeanVal)) {
        tdMean.appendChild(el("span", "mean-value-strict", formatMean(strictMeanVal)));
      } else if (reference !== null) {
        tdMean.appendChild(referenceMetric(reference));
      } else {
        var missWrap = el("div", "mean-value-missing");
        missWrap.appendChild(el("span", "mean-dash", "—"));
        if (isJobActiveStatus(acc.status)) {
          missWrap.appendChild(el("span", "badge badge-running", acc.status === "queued" ? "排队中" : "抓取中"));
        } else if (acc.status === "failed") {
          missWrap.appendChild(el("span", "badge badge-danger", "获取失败"));
        } else if (acc.status === "cancelled") {
          missWrap.appendChild(el("span", "badge badge-neutral", "已取消"));
        } else {
          missWrap.appendChild(el("span", "badge badge-warning", "不完整"));
        }
        tdMean.appendChild(missWrap);
      }
      tr.appendChild(tdMean);

      var tdFollowers = el("td", "followers-cell");
      tdFollowers.appendChild(el("span", "compact-metric-label", "粉丝数"));
      var followers = getFollowers(acc.result);
      var followersValue = el("span", followers === null ? "followers-missing" : "followers-value", followersLabel(acc.result));
      tdFollowers.appendChild(followersValue);
      if (followers !== null) {
        var source = acc.result.followers_source;
        if (source === "mirror") tdFollowers.appendChild(el("span", "followers-source", "镜像"));
        if (followerSourceLabel(source)) followersValue.title = "来自 " + followerSourceLabel(source);
      }
      tr.appendChild(tdFollowers);

      var toggleRow = function () {
        if (state.expandedAccounts.has(key)) {
          state.expandedAccounts.delete(key);
        } else {
          state.expandedAccounts.add(key);
        }
        renderSummaryTable(job);
      };

      tr.addEventListener("click", toggleRow);
      tr.addEventListener("keydown", function (ev) {
        if (ev.key === "Enter" || ev.key === " ") {
          ev.preventDefault();
          toggleRow();
        }
      });

      dom.summaryTbody.appendChild(tr);

      // 展开行：详情 + 可折叠高级分析 + 帖子明细
      if (isExpanded) {
        var detailTr = el("tr", "detail-row");
        var detailTd = el("td");
        detailTd.colSpan = 3;
        detailTd.appendChild(buildAccountDetailPanel(job, acc, key));
        detailTr.appendChild(detailTd);
        dom.summaryTbody.appendChild(detailTr);
      }
    });
  }

  function buildAccountSubline(acc, targetN) {
    if (isJobActiveStatus(acc.status)) {
      var parts = [];
      if (acc.progress && acc.progress.total > 0) {
        parts.push(phaseLabel(acc.progress.phase) + " " + (acc.progress.current || 0) + "/" + acc.progress.total);
      }
      if (acc.message) parts.push(acc.message);
      return parts.join(" · ");
    }
    if (acc.error) return acc.error;
    if (acc.result && acc.result.analysis) {
      var a = acc.result.analysis;
      var req = acc.result.requested_count || targetN;
      if (hasStrictCompleteMean(acc)) {
        return "已核实 " + (a.verified_count || 0) + "/" + req + " 条原创帖";
      }
      if (getReferenceAverage(acc.result) !== null) {
        return "候选原创帖 " + req + " 条 · X 已核实 " + (a.verified_count || 0) + "/" + req;
      }
      return "实际样本 " + (a.sample_count || 0) + "/" + req + " 条 · 原帖核实 " + (a.verified_count || 0) + " 条 · 已知浏览 " + (a.known_views_count || 0) + " 条";
    }
    return acc.message || "";
  }

  function focusAndExpandAccount(jobId, username) {
    if (!state.selectedJob || state.selectedJob.id !== jobId) return;
    var key = jobId + "::" + username;
    state.expandedAccounts.add(key);
    renderSummaryTable(state.selectedJob);

    var selector = 'tr[data-account-key="' + cssEscape(key) + '"]';
    var targetRow = dom.summaryTbody.querySelector(selector);
    if (!targetRow && (state.accountSearch || state.accountStatusFilter !== "all")) {
      state.accountSearch = "";
      state.accountStatusFilter = "all";
      dom.accountSearchInput.value = "";
      dom.accountStatusFilter.value = "all";
      renderSummaryTable(state.selectedJob);
      targetRow = dom.summaryTbody.querySelector(selector);
    }
    if (targetRow && targetRow.scrollIntoView) {
      targetRow.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }
  }

  /* ==================== 展开详情面板：高级分析与帖子明细 ==================== */

  function filterAccountPosts(posts, prefs) {
    var list = Array.isArray(posts) ? posts : [];
    var excludedByAge = 0;
    var excludedBySource = 0;

    var filtered = list.filter(function (post) {
      if (prefs.ageMode === "over24h" && isNewPost(post)) {
        excludedByAge += 1;
        return false;
      }
      if (prefs.sourceMode === "verified" && !isNativePost(post)) {
        excludedBySource += 1;
        return false;
      }
      return true;
    });

    return {
      posts: filtered,
      excludedByAge: excludedByAge,
      excludedBySource: excludedBySource,
      isFiltered: prefs.ageMode !== "all" || prefs.sourceMode !== "all"
    };
  }

  function computeDescriptiveStats(posts) {
    var knownViews = [];
    var verifiedCount = 0;
    var newCount = 0;
    var likesTotal = 0;
    var likesAny = false;
    var repostsTotal = 0;
    var repostsAny = false;
    var repliesTotal = 0;
    var repliesAny = false;
    var rates = [];
    var timestamps = [];

    posts.forEach(function (p) {
      if (isNativePost(p)) verifiedCount += 1;
      if (isNewPost(p)) newCount += 1;
      if (isKnownNumber(p.views)) knownViews.push(p.views);
      if (isKnownNumber(p.likes)) { likesTotal += p.likes; likesAny = true; }
      if (isKnownNumber(p.reposts)) { repostsTotal += p.reposts; repostsAny = true; }
      if (isKnownNumber(p.replies)) { repliesTotal += p.replies; repliesAny = true; }
      var r = computePostEngagementRate(p);
      if (isKnownNumber(r)) rates.push(r);
      var ts = Date.parse(p.published_at || "");
      if (!Number.isNaN(ts)) timestamps.push(ts);
    });

    var viewsTotal = knownViews.length > 0
      ? knownViews.reduce(function (s, v) { return s + v; }, 0)
      : null;
    var viewsMax = knownViews.length > 0 ? Math.max.apply(null, knownViews) : null;
    var viewsMedian = computeMedian(knownViews);
    var engMedian = computeMedian(rates);
    var coverageDays = timestamps.length >= 2
      ? (Math.max.apply(null, timestamps) - Math.min.apply(null, timestamps)) / 86400000
      : (timestamps.length === 1 ? 0 : null);

    return {
      sample_count: posts.length,
      verified_count: verifiedCount,
      known_views_count: knownViews.length,
      views_total: viewsTotal,
      views_median: viewsMedian,
      views_max: viewsMax,
      new_posts_count: newCount,
      coverage_days: coverageDays,
      engagement_rate_median: engMedian,
      engagement_rate_sample_count: rates.length,
      likes_total: likesAny ? likesTotal : null,
      reposts_total: repostsAny ? repostsTotal : null,
      replies_total: repliesAny ? repliesTotal : null
    };
  }

  function buildAccountDetailPanel(job, acc, key) {
    var panel = el("div", "detail-panel");
    var result = acc.result;
    var reqN = (result && result.requested_count) || job.count || 10;

    // 1. 账号详情顶栏
    var header = el("div", "detail-header");
    var metaList = el("div", "detail-meta-list");
    metaList.appendChild(el("strong", "", "@" + acc.username));
    if (isSafeHttpUrl(acc.profile_url)) {
      var profLink = el("a", "", "访问 X 主页 ↗");
      profLink.href = acc.profile_url;
      profLink.target = "_blank";
      profLink.rel = "noopener noreferrer";
      metaList.appendChild(profLink);
    }
    if (result && result.started_at) {
      metaList.appendChild(el("span", "", "抓取时间：" + formatIsoDateTime(result.finished_at || result.started_at)));
    }
    if (result && getFollowers(result) !== null && followerSourceLabel(result.followers_source)) {
      metaList.appendChild(el("span", "", "粉丝数来源 · " + followerSourceLabel(result.followers_source)));
    }
    if (result && result.browser_name) {
      metaList.appendChild(el("span", "", "核实浏览器 · " + result.browser_name));
    }
    if (result && result.output_dir) {
      metaList.appendChild(el("span", "mono-path", result.output_dir));
    }
    header.appendChild(metaList);

    var actions = el("div", "detail-header-actions");
    var collapseBtn = el("button", "btn btn-ghost btn-xs", "收起明细");
    collapseBtn.type = "button";
    collapseBtn.addEventListener("click", function () {
      state.expandedAccounts.delete(key);
      renderSummaryTable(job);
    });
    actions.appendChild(collapseBtn);
    header.appendChild(actions);
    panel.appendChild(header);

    // 2. 错误 / 警告 / 不完整说明
    if (acc.error) {
      panel.appendChild(el("div", "callout callout-danger", "抓取错误：" + acc.error));
    }

    if (result && Array.isArray(result.warnings) && result.warnings.length > 0) {
      var warnBox = el("div", "callout callout-warning");
      warnBox.appendChild(el("strong", "", "采集提示："));
      var ul = el("ul");
      result.warnings.forEach(function (w) {
        ul.appendChild(el("li", "", w));
      });
      warnBox.appendChild(ul);
      panel.appendChild(warnBox);
    }

    if (!result) {
      var waitMsg = isJobActiveStatus(acc.status)
        ? "该账号正在队列或抓取流程中，完成后将自动展示最近 " + reqN + " 条原创主帖明细与分析。"
        : "该账号尚未产生可展示的帖子结果。";
      panel.appendChild(el("div", "callout callout-info", waitMsg));
      return panel;
    }

    var allPosts = Array.isArray(result.posts) ? result.posts : [];
    var analysis = result.analysis || null;

    var reference = getReferenceAverage(result);
    if (!hasStrictCompleteMean(acc)) {
      var sampleCnt = analysis ? analysis.sample_count : allPosts.length;
      var verCnt = analysis ? analysis.verified_count : allPosts.filter(isNativePost).length;
      var knownCnt = analysis ? analysis.known_views_count : allPosts.filter(function (p) { return isKnownNumber(p.views); }).length;
      var reason = reference !== null
        ? referenceExplanation(reqN) + " 参考均值 " + formatMean(reference) + "，仅使用下方 " + reqN + " 条镜像浏览量。X 数据与镜像快照可能不同。"
        : "尚未取得完整的 " + reqN + " 条已核实原创帖浏览量。缺失不补零，也不改用更早的帖子。";
      var verifiedViews = allPosts.filter(function (post) { return isNativePost(post) && isKnownNumber(post.views); }).length;
      reason += " 已取得 " + sampleCnt + " 条候选帖，X 已核实原创身份 " + verCnt + " 条，" +
        (reference !== null ? "X 浏览量已核实 " + verifiedViews : "已知浏览 " + knownCnt) + " 条。";
      panel.appendChild(el("div", "callout callout-warning", reason));
    }

    if ((result.capture_mode || job.capture_mode || "full") === "average") {
      var browserVerified = allPosts.filter(function (post) {
        return (post.source === "x_browser_profile" || post.source === "x_browser_detail") && isNativePost(post);
      }).length;
      panel.appendChild(el("div", "callout callout-info", "轻量模式未保存正文、互动或原始网页。" +
        (browserVerified ? "浏览器已核实 " + browserVerified + " 条原创帖。" : "") +
        "镜像浏览量不计入正式均值。"));
      var table = el("table", "summary-table average-post-table");
      var head = el("thead");
      var hr = el("tr");
      var includeMirror = reference !== null || allPosts.some(function (post) {
        return hasMirrorCount(post) && !isNativePost(post);
      });
      var columns = includeMirror ? ["镜像浏览量（未核实）", "X 浏览量", "核实来源", "发布时间", "原帖"]
        : ["发布时间", "浏览量", "核实来源", "原帖"];
      columns.forEach(function (text) { hr.appendChild(el("th", "", text)); });
      head.appendChild(hr); table.appendChild(head);
      var body = el("tbody");
      allPosts.forEach(function (post) {
        var row = el("tr");
        var timeCell = el("td", "", formatIsoDateTime(post.published_at));
        if (includeMirror) {
          row.appendChild(el("td", "num mirror-count", hasMirrorCount(post) ? formatInt(post.mirror_views) : "—"));
        } else {
          row.appendChild(timeCell);
        }
        row.appendChild(el("td", "num", formatInt(includeMirror && !isNativePost(post) ? null : post.views)));
        var source = "未核实";
        if (isNativePost(post)) {
          source = (post.source === "x_profile" ? "X 主页" : post.source === "x_original" ? "X 原帖" : sourceMeta(post.source).label) +
            (isKnownNumber(post.views) ? " · 已核实" : " · 浏览量未知");
        } else if (hasMirrorCount(post) || (post.source === "mirror" && isKnownNumber(post.views))) {
          source = "镜像参考 · 未核实";
        }
        var sourceCell = el("td", "", source);
        if (post.verification_error) sourceCell.appendChild(el("div", "field-hint", post.verification_error));
        row.appendChild(sourceCell);
        if (includeMirror) row.appendChild(timeCell);
        var linkCell = el("td");
        if (isSafeHttpUrl(post.url)) {
          var link = el("a", "", "打开 ↗"); link.href = post.url; link.target = "_blank"; link.rel = "noopener noreferrer"; linkCell.appendChild(link);
        }
        row.appendChild(linkCell); body.appendChild(row);
      });
      table.appendChild(body);
      var wrap = el("div", "table-scroll"); wrap.appendChild(table); panel.appendChild(wrap);
      return panel;
    }

    // Keep mirror counts in the detail cards, away from chart and statistics inputs.
    if (reference !== null) {
      allPosts = allPosts.map(function (post) {
        return isNativePost(post) ? post : Object.assign({}, post, { views: null, classification_verified: false });
      });
    }
    var prefs = getAccountPrefs(key);
    var scoped = filterAccountPosts(allPosts, prefs);

    // 3. 可折叠高级分析面板（默认折叠）
    var advOpen = state.expandedAnalysis.has(key);
    var advBox = el("div", "advanced-box");

    var advToggle = el("button", "advanced-toggle-bar");
    advToggle.type = "button";
    advToggle.setAttribute("aria-expanded", String(advOpen));

    var advLeft = el("div", "advanced-toggle-left");
    advLeft.appendChild(el("span", "", advOpen ? "▾" : "▸"));
    advLeft.appendChild(el("span", "", "高级分析与可视化"));
    advLeft.appendChild(el("span", "advanced-toggle-hint", "单帖浏览柱状图、互动比率散点图、中位数与核实统计"));
    advToggle.appendChild(advLeft);
    advToggle.appendChild(el("span", "link-btn", advOpen ? "收起分析" : "展开分析"));

    advToggle.addEventListener("click", function () {
      if (state.expandedAnalysis.has(key)) {
        state.expandedAnalysis.delete(key);
      } else {
        state.expandedAnalysis.add(key);
      }
      renderSummaryTable(job);
    });
    advBox.appendChild(advToggle);

    if (advOpen) {
      advBox.appendChild(buildAdvancedAnalysisBody(job, acc, key, result, allPosts, scoped, prefs));
    }
    panel.appendChild(advBox);

    // 4. 帖子明细列表
    panel.appendChild(buildPostsDetailSection(job, key, allPosts, scoped, prefs, reqN, reference !== null));

    return panel;
  }

  function buildAdvancedAnalysisBody(job, acc, key, result, allPosts, scoped, prefs) {
    var body = el("div", "advanced-body");
    var referenceOnly = getReferenceAverage(result) !== null;
    body.appendChild(el("p", "sub-section-note", referenceOnly
      ? "以下浏览量统计与图表只使用 X 已核实的数据，镜像数值仅在明细中列出。"
      : "以下为当前候选样本已知值的描述统计，可按来源筛选。未核实值不计入正式均值。"));
    var analysis = result.analysis || {};
    var stats = scoped.isFiltered || referenceOnly ? computeDescriptiveStats(scoped.posts) : {
      sample_count: isKnownNumber(analysis.sample_count) ? analysis.sample_count : allPosts.length,
      verified_count: isKnownNumber(analysis.verified_count) ? analysis.verified_count : 0,
      known_views_count: isKnownNumber(analysis.known_views_count) ? analysis.known_views_count : 0,
      views_total: isKnownNumber(analysis.views_total) ? analysis.views_total : null,
      views_median: isKnownNumber(analysis.views_median) ? analysis.views_median : null,
      views_max: isKnownNumber(analysis.views_max) ? analysis.views_max : null,
      new_posts_count: isKnownNumber(analysis.new_posts_count) ? analysis.new_posts_count : 0,
      coverage_days: isKnownNumber(analysis.coverage_days) ? analysis.coverage_days : null,
      engagement_rate_median: isKnownNumber(analysis.engagement_rate_median) ? analysis.engagement_rate_median : null,
      likes_total: isKnownNumber(analysis.likes_total) ? analysis.likes_total : null,
      reposts_total: isKnownNumber(analysis.reposts_total) ? analysis.reposts_total : null,
      replies_total: isKnownNumber(analysis.replies_total) ? analysis.replies_total : null
    };

    // 筛选口径切换条（同步作用于高级统计、图表与下方明细）
    var filterBar = el("div", "advanced-filters");

    var ageGroup = el("div", "filter-group");
    ageGroup.appendChild(el("span", "", "帖龄口径："));
    var ageSeg = el("div", "segmented");
    [
      { val: "all", label: "全部样本（默认）" },
      { val: "over24h", label: "仅发布满 24h" }
    ].forEach(function (opt) {
      var b = el("button", "segmented-btn" + (prefs.ageMode === opt.val ? " is-active" : ""), opt.label);
      b.type = "button";
      b.addEventListener("click", function () {
        prefs.ageMode = opt.val;
        renderSummaryTable(job);
      });
      ageSeg.appendChild(b);
    });
    ageGroup.appendChild(ageSeg);
    filterBar.appendChild(ageGroup);

    var srcGroup = el("div", "filter-group");
    srcGroup.appendChild(el("span", "", "来源核实："));
    var srcSeg = el("div", "segmented");
    [
      { val: "all", label: "全部抓取" },
      { val: "verified", label: "仅已核实原帖" }
    ].forEach(function (opt) {
      var b = el("button", "segmented-btn" + (prefs.sourceMode === opt.val ? " is-active" : ""), opt.label);
      b.type = "button";
      b.addEventListener("click", function () {
        prefs.sourceMode = opt.val;
        renderSummaryTable(job);
      });
      srcSeg.appendChild(b);
    });
    srcGroup.appendChild(srcSeg);
    filterBar.appendChild(srcGroup);

    // 来源分布统计
    var srcCounts = new Map();
    scoped.posts.forEach(function (p) {
      var label = sourceMeta(p.source).label;
      srcCounts.set(label, (srcCounts.get(label) || 0) + 1);
    });
    var srcSummaryText = Array.from(srcCounts, function (entry) {
      return entry[0] + " " + entry[1] + " 条";
    }).join(" / ") || "无符合筛选的帖子";
    filterBar.appendChild(el("span", "field-hint num", srcSummaryText));
    body.appendChild(filterBar);

    if (scoped.isFiltered) {
      var exclParts = [];
      if (scoped.excludedByAge > 0) exclParts.push("排除 " + scoped.excludedByAge + " 条新帖(<24h)");
      if (scoped.excludedBySource > 0) exclParts.push("排除 " + scoped.excludedBySource + " 条未核实帖子");
      var noteText = "当前高级视图与明细已按筛选口径展示（剩余 " + scoped.posts.length + "/" + allPosts.length + " 条" + (exclParts.length ? "，" + exclParts.join("、") : "") + "）。此筛选不替代首页最近 " + (result.requested_count || job.count || 10) + " 条严格均值。";
      body.appendChild(el("div", "callout callout-info", noteText));
    }

    // KPI 指标卡
    var kpiGrid = el("div", "kpi-grid");

    var strictMeanNum = getStrictAverageViews(result);
    var strictMeanText = isKnownNumber(strictMeanNum) ? formatMean(strictMeanNum) : "— / 不完整";
    kpiGrid.appendChild(makeKpiCard(
      "完整样本均值（总和 ÷ " + (result.requested_count || job.count || 10) + "）",
      strictMeanText,
      isKnownNumber(strictMeanNum) ? "全量核实通过" : "不以缺数均值替代"
    ));

    kpiGrid.appendChild(makeKpiCard(
      "单帖浏览中位数",
      isKnownNumber(stats.views_median) ? formatInt(stats.views_median) : "—",
      "有效浏览样本 n=" + stats.known_views_count
    ));

    var topShare = (isKnownNumber(stats.views_max) && isKnownNumber(stats.views_total) && stats.views_total > 0)
      ? ("最高占合计 " + ((stats.views_max / stats.views_total) * 100).toFixed(1) + "%")
      : ("最高单帖 " + (isKnownNumber(stats.views_max) ? formatInt(stats.views_max) : "—"));
    kpiGrid.appendChild(makeKpiCard(
      "浏览量合计 / 最高",
      isKnownNumber(stats.views_total) ? formatInt(stats.views_total) : "—",
      topShare
    ));

    var verRate = stats.sample_count > 0
      ? Math.round((stats.verified_count / stats.sample_count) * 100) + "%"
      : "—";
    kpiGrid.appendChild(makeKpiCard(
      "原帖核实率",
      verRate,
      "核实 " + stats.verified_count + "/" + stats.sample_count + " · 已知浏览 " + stats.known_views_count
    ));

    kpiGrid.appendChild(makeKpiCard(
      "公开互动比率中位数",
      isKnownNumber(stats.engagement_rate_median) ? formatRate(stats.engagement_rate_median) : "—",
      "(赞+转+评)/浏览，非后台互动率"
    ));

    kpiGrid.appendChild(makeKpiCard(
      "覆盖跨度 / 新帖(<24h)",
      formatDays(stats.coverage_days),
      "新帖 " + stats.new_posts_count + " 条（默认保留）"
    ));

    var engTotals = (isKnownNumber(stats.likes_total) ? formatInt(stats.likes_total) : "—") +
      " / " + (isKnownNumber(stats.reposts_total) ? formatInt(stats.reposts_total) : "—") +
      " / " + (isKnownNumber(stats.replies_total) ? formatInt(stats.replies_total) : "—");
    kpiGrid.appendChild(makeKpiCard(
      "公开互动合计（赞/转/评）",
      engTotals,
      "样本条数 n=" + stats.sample_count
    ));

    body.appendChild(kpiGrid);

    // SVG 图表区
    var chartsGrid = el("div", "charts-grid");

    // 图 1：单帖浏览量柱状图
    var barCard = el("div", "chart-card");
    var barHead = el("div", "chart-card-head");
    var barTitleWrap = el("div");
    barTitleWrap.appendChild(el("h4", "chart-title", "单帖浏览量分布（按发布时间）"));
    barTitleWrap.appendChild(el("p", "chart-subtitle", "展示各帖累计浏览量，非同一帖子的时间增长曲线；未知值不画为 0。"));
    barHead.appendChild(barTitleWrap);
    barCard.appendChild(barHead);

    var barLegend = el("div", "chart-legend");
    barLegend.appendChild(makeLegendItem("#2563eb", "已核实原创", false));
    barLegend.appendChild(makeLegendItem("#f59e0b", "新帖 (<24h)", false));
    barLegend.appendChild(makeLegendItem("#cbd5e1", "未核实", false));
    barLegend.appendChild(makeUnknownLegendItem("浏览量未知"));
    barCard.appendChild(barLegend);

    var barHost = el("div", "chart-host");
    barCard.appendChild(barHost);

    var barResult = window.XTrafficCharts ? window.XTrafficCharts.renderViewsBarChart(barHost, {
      posts: scoped.posts,
      medianViews: stats.views_median,
      meanViews: (!scoped.isFiltered && isKnownNumber(strictMeanNum)) ? strictMeanNum : null,
      isVerified: isNativePost,
      formatNumber: formatInt,
      formatShortDate: formatIsoDateTime,
      isNewPost: isNewPost,
      onSelectPost: function (post) {
        highlightPostCard(key, post.post_id);
      },
      onHover: showChartTooltip,
      onLeave: hideChartTooltip
    }) : { knownCount: 0, unknownCount: 0 };

    barCard.appendChild(el(
      "div",
      "chart-footnote",
      "已知浏览 " + barResult.knownCount + " 条，未知 " + barResult.unknownCount + " 条。点击柱条可定位到对应帖子全文。"
    ));
    chartsGrid.appendChild(barCard);

    // 图 2：浏览量 vs 公开互动比率散点图
    var scatterCard = el("div", "chart-card");
    var scatterHead = el("div", "chart-card-head");
    var scatterTitleWrap = el("div");
    scatterTitleWrap.appendChild(el("h4", "chart-title", "浏览量 vs 公开互动比率"));
    scatterTitleWrap.appendChild(el("p", "chart-subtitle", "公开互动比率 = (点赞 + 转发 + 回复) / 浏览量；浏览未知或为 0 时不计入。"));
    scatterHead.appendChild(scatterTitleWrap);
    scatterCard.appendChild(scatterHead);

    var scatterLegend = el("div", "chart-legend");
    scatterLegend.appendChild(makeLegendItem("#2563eb", "已核实原创", true));
    scatterLegend.appendChild(makeLegendItem("#f59e0b", "新帖 (<24h)", true));
    scatterLegend.appendChild(makeLegendItem("#64748b", "未核实（空心）", true));
    scatterCard.appendChild(scatterLegend);

    var scatterHost = el("div", "chart-host");
    scatterCard.appendChild(scatterHost);

    var scatterResult = window.XTrafficCharts ? window.XTrafficCharts.renderEngagementScatterChart(scatterHost, {
      posts: scoped.posts,
      formatNumber: formatInt,
      formatPercent: formatRate,
      isVerified: isNativePost,
      formatShortDate: formatIsoDateTime,
      isNewPost: isNewPost,
      onSelectPost: function (post) {
        highlightPostCard(key, post.post_id);
      },
      onHover: showChartTooltip,
      onLeave: hideChartTooltip
    }) : { plottedCount: 0, excludedCount: 0 };

    scatterCard.appendChild(el(
      "div",
      "chart-footnote",
      "已绘制 " + scatterResult.plottedCount + " 条" +
      (scatterResult.excludedCount > 0 ? ("，已排除 " + scatterResult.excludedCount + " 条浏览为 0/未知或互动缺失的帖子。") : "。") +
      "点击散点可定位到对应帖子。"
    ));
    chartsGrid.appendChild(scatterCard);

    body.appendChild(chartsGrid);
    return body;
  }

  function makeKpiCard(label, value, sub) {
    var card = el("div", "kpi-card");
    card.appendChild(el("div", "kpi-label", label));
    card.appendChild(el("div", "kpi-value", value));
    if (sub) card.appendChild(el("div", "kpi-sub", sub));
    return card;
  }

  function makeLegendItem(color, label, isCircle) {
    var item = el("span", "legend-item");
    var swatch = el("span", "legend-swatch" + (isCircle ? " is-circle" : ""));
    swatch.style.backgroundColor = color;
    item.appendChild(swatch);
    item.appendChild(document.createTextNode(label));
    return item;
  }

  function makeUnknownLegendItem(label) {
    var item = el("span", "legend-item");
    item.appendChild(el("span", "legend-swatch is-unknown"));
    item.appendChild(document.createTextNode(label));
    return item;
  }

  function buildPostsDetailSection(job, key, allPosts, scoped, prefs, reqN, hasReference) {
    var wrap = el("div");

    var head = el("div", "posts-section-head");
    var titleBlock = el("div");
    titleBlock.appendChild(el("h4", "sub-section-title", "最近 " + reqN + " 条" +
      (hasReference ? "候选原创帖" : "原创主帖") + "明细（实际 " + allPosts.length + " 条）"));
    if (scoped.isFiltered) {
      var resetWrap = el("div", "sub-section-note");
      resetWrap.appendChild(document.createTextNode("当前已启用高级口径筛选，显示 " + scoped.posts.length + " 条 "));
      var resetBtn = el("button", "link-btn", "恢复全部样本");
      resetBtn.type = "button";
      resetBtn.addEventListener("click", function () {
        prefs.ageMode = "all";
        prefs.sourceMode = "all";
        renderSummaryTable(job);
      });
      resetWrap.appendChild(resetBtn);
      titleBlock.appendChild(resetWrap);
    }
    head.appendChild(titleBlock);

    var controls = el("div", "posts-controls");
    var search = el("input", "input input-sm posts-search");
    search.type = "search";
    search.placeholder = "搜索正文关键词…";
    search.value = prefs.postQuery;
    search.setAttribute("aria-label", "搜索帖子正文");
    search.addEventListener("input", function () {
      prefs.postQuery = search.value;
      renderPostCardsInto(listEl, key, scoped.posts, prefs, hasReference);
    });
    controls.appendChild(search);

    var sortSel = el("select", "select select-sm");
    sortSel.setAttribute("aria-label", "帖子排序方式");
    [
      { val: "default", label: "默认时间倒序" },
      { val: "views_desc", label: "浏览量：高 → 低" },
      { val: "views_asc", label: "浏览量：低 → 高" },
      { val: "eng_desc", label: "公开互动比率：高 → 低" }
    ].forEach(function (o) {
      var opt = el("option", "", o.label);
      opt.value = o.val;
      if (prefs.postSort === o.val) opt.selected = true;
      sortSel.appendChild(opt);
    });
    sortSel.addEventListener("change", function () {
      prefs.postSort = sortSel.value;
      renderPostCardsInto(listEl, key, scoped.posts, prefs, hasReference);
    });
    controls.appendChild(sortSel);
    head.appendChild(controls);
    wrap.appendChild(head);

    var listEl = el("div", "posts-list");
    listEl.style.marginTop = "10px";
    renderPostCardsInto(listEl, key, scoped.posts, prefs, hasReference);
    wrap.appendChild(listEl);

    return wrap;
  }

  function renderPostCardsInto(container, accountKey, scopedPosts, prefs, hasReference) {
    clearNode(container);
    var q = (prefs.postQuery || "").trim().toLowerCase();

    var list = scopedPosts.map(function (p, i) {
      return { post: p, origIndex: i + 1 };
    });

    if (q) {
      list = list.filter(function (item) {
        return String(item.post.text || "").toLowerCase().indexOf(q) !== -1;
      });
    }

    if (prefs.postSort === "views_desc" || prefs.postSort === "views_asc") {
      var dir = prefs.postSort === "views_desc" ? -1 : 1;
      list.sort(function (a, b) {
        var av = isKnownNumber(a.post.views);
        var bv = isKnownNumber(b.post.views);
        if (av && !bv) return -1;
        if (!av && bv) return 1;
        if (!av && !bv) return 0;
        return (a.post.views - b.post.views) * dir;
      });
    } else if (prefs.postSort === "eng_desc") {
      list.sort(function (a, b) {
        var ar = computePostEngagementRate(a.post);
        var br = computePostEngagementRate(b.post);
        var aOk = isKnownNumber(ar);
        var bOk = isKnownNumber(br);
        if (aOk && !bOk) return -1;
        if (!aOk && bOk) return 1;
        if (!aOk && !bOk) return 0;
        return br - ar;
      });
    }

    if (list.length === 0) {
      container.appendChild(el("div", "mini-empty", "当前条件下暂无匹配的帖子记录。"));
      return;
    }

    list.forEach(function (item) {
      var p = item.post;
      var card = el("article", "post-card");
      card.setAttribute("data-post-dom-id", accountKey + "::" + (p.post_id || item.origIndex));

      // 顶部元信息
      var top = el("div", "post-card-top");
      var left = el("div", "post-meta-left");
      left.appendChild(el("span", "post-index", "#" + item.origIndex));
      left.appendChild(el("span", "post-time", formatIsoDateTime(p.published_at)));

      var ageHours = getPostAgeHours(p);
      if (ageHours !== null && ageHours < 24) {
        var hrsLabel = ageHours >= 1 ? ("约 " + Math.round(ageHours) + "h") : "<1h";
        left.appendChild(el("span", "badge badge-warning", "新帖 " + hrsLabel));
      }

      var src = sourceMeta(p.source);
      left.appendChild(el("span", "badge " + src.cls, src.label));

      if (isNativePost(p)) {
        left.appendChild(el("span", "badge badge-success", "已核实原创"));
      } else {
        left.appendChild(el("span", "badge badge-warning", "未核实"));
      }

      if (p.is_repost) left.appendChild(el("span", "badge badge-danger", "转发标记"));
      if (p.is_quote) left.appendChild(el("span", "badge badge-warning", "引用标记"));
      if (p.is_reply) left.appendChild(el("span", "badge badge-warning", "回复标记"));

      top.appendChild(left);

      if (isSafeHttpUrl(p.url)) {
        var link = el("a", "post-link", "查看原帖 ↗");
        link.href = p.url;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        top.appendChild(link);
      }
      card.appendChild(top);

      // 核实错误说明（若有）
      if (p.verification_error) {
        card.appendChild(el("div", "post-verify-error", "核实异常：" + p.verification_error));
      }

      // 完整正文（严格使用 textContent，杜绝 XSS）
      var hasText = typeof p.text === "string" && p.text.trim().length > 0;
      var textNode = el("p", "post-text" + (hasText ? "" : " is-empty"), hasText ? p.text : "（无文字正文，可能为纯图片/视频帖）");
      card.appendChild(textNode);

      // 单帖公开指标栏
      var metrics = el("div", "post-metrics");
      var viewsKnown = isKnownNumber(p.views) && (!hasReference || isNativePost(p));
      metrics.appendChild(makeMetricItem(
        hasReference ? "X 浏览量" : p.source === "mirror" ? "镜像浏览量" : "浏览",
        viewsKnown ? formatInt(p.views) : "未知",
        viewsKnown ? "is-views" : "is-unknown"
      ));
      if (hasMirrorCount(p) && (hasReference || !viewsKnown)) {
        metrics.appendChild(makeMetricItem("镜像参考 · 未核实", formatInt(p.mirror_views), "mirror-count"));
      }
      metrics.appendChild(makeMetricItem("点赞", isKnownNumber(p.likes) ? formatInt(p.likes) : "—"));
      metrics.appendChild(makeMetricItem("转发", isKnownNumber(p.reposts) ? formatInt(p.reposts) : "—"));
      metrics.appendChild(makeMetricItem("回复", isKnownNumber(p.replies) ? formatInt(p.replies) : "—"));
      if (isKnownNumber(p.quotes)) {
        metrics.appendChild(makeMetricItem("引用", formatInt(p.quotes)));
      }
      if (isKnownNumber(p.bookmarks)) {
        metrics.appendChild(makeMetricItem("收藏", formatInt(p.bookmarks)));
      }
      var engRate = computePostEngagementRate(p);
      metrics.appendChild(makeMetricItem("公开互动比率", isKnownNumber(engRate) ? formatRate(engRate) : "—"));
      card.appendChild(metrics);

      container.appendChild(card);
    });
  }

  function makeMetricItem(label, value, extraCls) {
    var span = el("span", "metric-item" + (extraCls ? " " + extraCls : ""));
    span.appendChild(document.createTextNode(label));
    span.appendChild(el("strong", "", value));
    return span;
  }

  function highlightPostCard(accountKey, postId) {
    if (!postId) return;
    var selector = '[data-post-dom-id="' + cssEscape(accountKey + "::" + postId) + '"]';
    var card = dom.summaryTbody.querySelector(selector);
    if (!card) return;
    card.scrollIntoView({ behavior: "smooth", block: "center" });
    card.classList.add("is-highlighted");
    window.setTimeout(function () {
      card.classList.remove("is-highlighted");
    }, 1800);
  }

  /* ==================== 总渲染与启动初始化 ==================== */

  function renderAll() {
    renderTopLiveStatus();
    renderQueuePanel();
    renderHistoryList();
    renderJobWorkspace();
    updateStartButtonState();
  }

  function loadConfigAndJobs() {
    return Promise.all([
      apiRequest("/api/config"),
      apiRequest("/api/jobs")
    ])
      .then(function (results) {
        var cfg = results[0] || {};
        var jobsData = results[1] || {};

        state.config = Object.assign(state.config, cfg);
        state.jobs = Array.isArray(jobsData.jobs) ? jobsData.jobs : [];

        var ver = String(state.config.version || "2.0.0");
        dom.appVersion.textContent = ver.charAt(0).toLowerCase() === "v" ? ver : ("v" + ver);

        var maxN = state.config.max_count || 200;
        dom.countInput.max = String(maxN);
        dom.countRangeHint.textContent = "1 – " + maxN + " 条";
        syncCountUI(state.config.default_count || 10);
        dom.accountConcurrency.value = String(cfg.default_account_concurrency || 2);
        if (!dom.browserFallback.dataset.touched) dom.browserFallback.checked = cfg.default_browser_fallback !== false;
        updateBrowserHint();

        if (state.config.default_output_root && !dom.outputRootInput.value) {
          dom.outputRootInput.value = state.config.default_output_root;
        }

        state.activeJobId = state.config.active_job_id || null;
        if (!state.activeJobId) {
          var running = state.jobs.find(function (j) { return isJobActiveStatus(j.status); });
          if (running) state.activeJobId = running.id;
        }

        renderTopLiveStatus();
        renderHistoryList();
        updateStartButtonState();

        if (state.activeJobId) {
          switchRailTab("queue");
          return selectJob(state.activeJobId).then(function () {
            startPolling();
          });
        }
        if (state.jobs.length > 0 && !state.selectedJobId) {
          return selectJob(state.jobs[0].id);
        }
        renderAll();
      })
      .catch(function (err) {
        showGlobalAlert(err.message || "初始化连接失败，请确认本地工具正在运行。");
        updateLiveStatusPill("is-error", "连接异常");
      });
  }

  function updateBrowserHint() {
    var enabled = dom.browserFallback.checked;
    var missingDriver = state.config.browser_available === false;
    var browser = state.config.browser_hint;
    dom.browserHint.classList.toggle("is-unavailable", enabled && (missingDriver || browser === null));
    if (!enabled) {
      dom.browserHint.textContent = "仅从静态页面核实。X 需动态加载时，可能只有镜像参考值。";
    } else if (missingDriver) {
      dom.browserHint.textContent = "缺少浏览器核实组件，请按部署说明补齐。仍可使用静态抓取。";
    } else if (browser === null) {
      dom.browserHint.textContent = "未检测到兼容浏览器。请确认本机已有 Chrome 或 Edge，再重开工作台。";
    } else {
      dom.browserHint.textContent = (browser ? "已检测到 " + browser + "。" : "自动查找本机浏览器。") +
        "核实用的临时窗口默认最小化，结束后自动关闭。";
    }
  }

  function bindEvents() {
    dom.browserFallback.addEventListener("change", function () {
      dom.browserFallback.dataset.touched = "true";
      updateBrowserHint();
    });
    $("btn-go-setup").addEventListener("click", function () {
      $("setup-heading").scrollIntoView({ block: "start" });
      dom.profilesInput.focus({ preventScroll: true });
    });
    dom.btnGlobalAlertClose.addEventListener("click", hideGlobalAlert);

    // 点击顶栏活动状态胶囊可返回进行中的批次
    dom.liveStatusPill.addEventListener("click", function () {
      if (state.activeJobId && state.selectedJobId !== state.activeJobId) {
        switchRailTab("queue");
        selectJob(state.activeJobId);
      }
    });

    // 顶栏历史快捷切换
    dom.btnTopHistory.addEventListener("click", function () {
      switchRailTab("history");
      dom.tabHistory.scrollIntoView({ behavior: "smooth", block: "nearest" });
    });

    // 退出工具
    dom.btnShutdown.addEventListener("click", function () {
      openShutdownModal(false);
    });
    dom.btnShutdownCancel.addEventListener("click", closeShutdownModal);
    dom.btnShutdownConfirm.addEventListener("click", confirmShutdown);
    dom.shutdownModal.addEventListener("click", function (ev) {
      if (ev.target === dom.shutdownModal) closeShutdownModal();
    });

    // 账号输入与防抖预检
    dom.profilesInput.addEventListener("input", function () {
      updateLineCounter();
      state.lastPreview = null;
      updateStartButtonState();
      schedulePreview();
    });

    dom.btnImportTxt.addEventListener("click", function () {
      dom.txtFileInput.click();
    });
    dom.txtFileInput.addEventListener("change", function () {
      var file = dom.txtFileInput.files && dom.txtFileInput.files[0];
      if (file) handleTxtFile(file);
      dom.txtFileInput.value = "";
    });

    // 拖拽本地 TXT 到输入框
    ["dragenter", "dragover"].forEach(function (evName) {
      dom.dropzoneWrap.addEventListener(evName, function (ev) {
        ev.preventDefault();
        dom.dropzoneWrap.classList.add("is-dragover");
      });
    });
    ["dragleave", "drop"].forEach(function (evName) {
      dom.dropzoneWrap.addEventListener(evName, function (ev) {
        ev.preventDefault();
        dom.dropzoneWrap.classList.remove("is-dragover");
      });
    });
    dom.dropzoneWrap.addEventListener("drop", function (ev) {
      var file = ev.dataTransfer && ev.dataTransfer.files && ev.dataTransfer.files[0];
      if (file) handleTxtFile(file);
    });

    dom.btnClearInput.addEventListener("click", function () {
      dom.profilesInput.value = "";
      state.lastPreview = null;
      state.previewDetailOpen = false;
      updateLineCounter();
      dom.previewBox.classList.add("hidden");
      updateStartButtonState();
      dom.profilesInput.focus();
    });

    dom.btnTogglePreviewDetail.addEventListener("click", function () {
      state.previewDetailOpen = !state.previewDetailOpen;
      renderPreview(state.lastPreview);
    });

    dom.btnPreviewManual.addEventListener("click", function () {
      runPreview(true);
    });

    // N 快捷选项与输入框
    document.querySelectorAll(".quick-pill").forEach(function (btn) {
      btn.addEventListener("click", function () {
        syncCountUI(btn.getAttribute("data-count"));
      });
    });
    dom.countInput.addEventListener("input", function () {
      var val = parseInt(dom.countInput.value, 10);
      if (Number.isFinite(val) && val >= 1) {
        dom.captionN.textContent = String(val);
        document.querySelectorAll(".quick-pill").forEach(function (btn) {
          btn.classList.toggle("is-active", parseInt(btn.getAttribute("data-count"), 10) === val);
        });
      }
    });
    dom.countInput.addEventListener("blur", function () {
      syncCountUI(dom.countInput.value);
    });

    dom.btnChooseFolder.addEventListener("click", chooseOutputFolder);
    dom.btnStartJob.addEventListener("click", submitNewJob);

    // 队列 / 历史切换
    dom.tabQueue.addEventListener("click", function () { switchRailTab("queue"); });
    dom.tabHistory.addEventListener("click", function () { switchRailTab("history"); });
    dom.btnRefreshHistory.addEventListener("click", refreshHistoryList);

    // 取消 / 重试 / 打开目录
    dom.btnQueueCancel.addEventListener("click", function () {
      if (state.selectedJob) cancelJob(state.selectedJob.id);
    });
    dom.btnJobCancel.addEventListener("click", function () {
      if (state.selectedJob) cancelJob(state.selectedJob.id);
    });
    dom.btnQueueRetry.addEventListener("click", function () {
      if (state.selectedJob) retryJob(state.selectedJob.id);
    });
    dom.btnJobRetry.addEventListener("click", function () {
      if (state.selectedJob) retryJob(state.selectedJob.id);
    });
    dom.btnOpenFolder.addEventListener("click", function () {
      if (state.selectedJob) openJobFolder(state.selectedJob.id);
    });

    // 导出下拉菜单
    dom.btnExportToggle.addEventListener("click", function (ev) {
      ev.stopPropagation();
      var open = dom.exportMenu.classList.toggle("hidden") === false;
      dom.btnExportToggle.setAttribute("aria-expanded", String(open));
    });
    dom.exportMenu.querySelectorAll(".dropdown-item").forEach(function (btn) {
      btn.addEventListener("click", function () {
        var fmt = btn.getAttribute("data-format");
        dom.exportMenu.classList.add("hidden");
        dom.btnExportToggle.setAttribute("aria-expanded", "false");
        if (state.selectedJob && fmt) {
          downloadJobExport(state.selectedJob.id, fmt);
        }
      });
    });
    document.addEventListener("click", function (ev) {
      if (!dom.exportDropdown.contains(ev.target)) {
        dom.exportMenu.classList.add("hidden");
        dom.btnExportToggle.setAttribute("aria-expanded", "false");
      }
    });

    // 表格筛选、排序与多账号对比
    dom.accountSearchInput.addEventListener("input", function () {
      state.accountSearch = dom.accountSearchInput.value;
      if (state.selectedJob) renderSummaryTable(state.selectedJob);
    });
    dom.accountStatusFilter.addEventListener("change", function () {
      state.accountStatusFilter = dom.accountStatusFilter.value;
      if (state.selectedJob) renderSummaryTable(state.selectedJob);
    });
    dom.accountSortSelect.addEventListener("change", function () {
      state.accountSort = dom.accountSortSelect.value;
      if (state.selectedJob) renderSummaryTable(state.selectedJob);
    });
    dom.btnToggleCompare.addEventListener("click", function () {
      state.compareOpen = !state.compareOpen;
      if (state.selectedJob) {
        dom.btnToggleCompare.textContent = state.compareOpen ? "收起多账号对比" : "多账号对比";
        renderCompareSection(state.selectedJob);
      }
    });
    dom.btnCloseCompare.addEventListener("click", function () {
      state.compareOpen = false;
      dom.btnToggleCompare.textContent = "多账号对比";
      if (state.selectedJob) renderCompareSection(state.selectedJob);
    });

    // Esc 关闭弹窗与菜单
    document.addEventListener("keydown", function (ev) {
      if (ev.key === "Escape") {
        dom.exportMenu.classList.add("hidden");
        dom.btnExportToggle.setAttribute("aria-expanded", "false");
        closeShutdownModal();
        hideChartTooltip();
      }
    });
  }

  function cacheDom() {
    dom.appVersion = $("app-version");
    dom.liveStatusPill = $("live-status-pill");
    dom.liveStatusText = $("live-status-text");
    dom.btnTopHistory = $("btn-top-history");
    dom.historyCountPill = $("history-count-pill");
    dom.btnShutdown = $("btn-shutdown");

    dom.globalAlert = $("global-alert");
    dom.globalAlertText = $("global-alert-text");
    dom.btnGlobalAlertClose = $("btn-global-alert-close");

    dom.txtFileInput = $("txt-file-input");
    dom.btnImportTxt = $("btn-import-txt");
    dom.btnClearInput = $("btn-clear-input");
    dom.inputLineCount = $("input-line-count");
    dom.dropzoneWrap = $("dropzone-wrap");
    dom.profilesInput = $("profiles-input");

    dom.previewBox = $("preview-box");
    dom.previewValidCount = $("preview-valid-count");
    dom.previewDupChip = $("preview-dup-chip");
    dom.previewDupCount = $("preview-dup-count");
    dom.previewInvalidChip = $("preview-invalid-chip");
    dom.previewInvalidCount = $("preview-invalid-count");
    dom.btnTogglePreviewDetail = $("btn-toggle-preview-detail");
    dom.previewNote = $("preview-note");
    dom.previewDetail = $("preview-detail");

    dom.countRangeHint = $("count-range-hint");
    dom.countInput = $("count-input");
    dom.captureMode = $("capture-mode-select");
    dom.accountConcurrency = $("account-concurrency");
    dom.browserFallback = $("browser-fallback");
    dom.browserHint = $("browser-fallback-hint");
    dom.captionN = $("caption-n");
    dom.outputRootInput = $("output-root-input");
    dom.btnChooseFolder = $("btn-choose-folder");
    dom.btnPreviewManual = $("btn-preview-manual");
    dom.btnStartJob = $("btn-start-job");
    dom.startBlockedHint = $("start-blocked-hint");

    dom.tabQueue = $("tab-queue");
    dom.tabHistory = $("tab-history");
    dom.queueBadge = $("queue-badge");
    dom.historyBadge = $("history-badge");
    dom.panelQueue = $("panel-queue");
    dom.panelHistory = $("panel-history");

    dom.queueSummary = $("queue-summary");
    dom.queueJobLabel = $("queue-job-label");
    dom.queueStatusBadge = $("queue-status-badge");
    dom.btnQueueCancel = $("btn-queue-cancel");
    dom.btnQueueRetry = $("btn-queue-retry");
    dom.queueMessage = $("queue-message");
    dom.queueProgressBar = $("queue-progress-bar");
    dom.queueList = $("queue-list");
    dom.queueEmpty = $("queue-empty");

    dom.btnRefreshHistory = $("btn-refresh-history");
    dom.historyList = $("history-list");
    dom.historyEmpty = $("history-empty");

    dom.emptyWorkspace = $("empty-workspace");
    dom.jobWorkspace = $("job-workspace");
    dom.jobTitle = $("job-title");
    dom.jobStatusBadge = $("job-status-badge");
    dom.jobCountPill = $("job-count-pill");
    dom.jobCreatedAt = $("job-created-at");
    dom.jobAccountsProgress = $("job-accounts-progress");
    dom.jobOutputDir = $("job-output-dir");
    dom.btnJobCancel = $("btn-job-cancel");
    dom.btnJobRetry = $("btn-job-retry");
    dom.btnOpenFolder = $("btn-open-folder");
    dom.exportDropdown = $("export-dropdown");
    dom.btnExportToggle = $("btn-export-toggle");
    dom.exportMenu = $("export-menu");
    dom.jobLiveBanner = $("job-live-banner");
    dom.jobLiveMessage = $("job-live-message");
    dom.jobProgressBar = $("job-progress-bar");

    dom.resultsFilterSummary = $("results-filter-summary");
    dom.accountSearchInput = $("account-search-input");
    dom.accountStatusFilter = $("account-status-filter");
    dom.accountSortSelect = $("account-sort-select");
    dom.btnToggleCompare = $("btn-toggle-compare");
    dom.btnCloseCompare = $("btn-close-compare");
    dom.compareSection = $("compare-section");
    dom.compareChartHost = $("compare-chart-host");
    dom.compareTableHost = $("compare-table-host");

    dom.colMeanHeader = $("col-mean-header");
    dom.summaryTbody = $("summary-tbody");
    dom.tableEmptyFilter = $("table-empty-filter");
    dom.footnoteN = $("footnote-n");

    dom.chartTooltip = $("chart-tooltip");
    dom.toastContainer = $("toast-container");

    dom.shutdownModal = $("shutdown-modal");
    dom.shutdownActiveWarning = $("shutdown-active-warning");
    dom.btnShutdownCancel = $("btn-shutdown-cancel");
    dom.btnShutdownConfirm = $("btn-shutdown-confirm");
    dom.shutdownDoneOverlay = $("shutdown-done-overlay");
  }

  function bootstrap() {
    cacheDom();
    bindEvents();
    updateLineCounter();
    updateStartButtonState();

    var hasToken = initSessionToken();
    if (!hasToken) {
      showGlobalAlert("未检测到会话令牌（#token），若接口鉴权失败请重新通过本机工具启动。");
    }
    loadConfigAndJobs();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", bootstrap);
  } else {
    bootstrap();
  }
})();
