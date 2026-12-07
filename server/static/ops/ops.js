(() => {
  const I18N = {
    zh: {
      title: "doubleh Orbit · 运维台",
      theme: "深色",
      themeLight: "浅色",
      downloadBackup: "下载热备 (.db)",
      kpiUsers: "用户 / 活跃会话",
      kpiGate: "注册门禁",
      kpiFinops: "本月算力 / 硬顶",
      kpiVault: "SQLite 库体积 / 版本",
      cardAccessTitle: "门禁、邀请码与成员",
      cardAccessSub: "控制公网注册门禁、发放一次性邀请码及管理成员状态",
      modeInvite: "仅邀请码",
      modeClosed: "关闭注册",
      modeOpen: "开放注册",
      modeBootstrap: "待首发认领",
      inviteLabelPh: "备注（如：旅伴 / 家人）",
      genInvite: "生成邀请码",
      membersTitle: "账号列表",
      cardLlmTitle: "全局模型网关与 FinOps 总闸",
      cardLlmSub: "在线热更新 API Key（掩码回显）与全站月度算力熔断上限",
      llmProvider: "网关类型",
      llmModel: "默认模型",
      llmBase: "Base URL",
      llmProxy: "HTTP 代理（留空走系统默认；填 DIRECT 强制直连）",
      llmKey: "API Key（留空不改）",
      llmBudget: "全站月度硬顶 (¥)",
      saveLlm: "保存模型配置",
      testLlm: "连通性测试",
      clearKey: "清除 Key",
      finopsModels: "按模型消耗统计",
      cardVaultTitle: "数据保险箱与系统体检",
      cardVaultSub: "WAL 模式 SQLite 在线热备（不断服、零锁表）与核心表体检",
      downloadBackupBtn: "一键下载一致性热备 (.db)",
      pruneSessions: "清理过期会话",
      refresh: "刷新状态",
      cardBridgeTitle: "生态桥接与推送审计",
      cardBridgeSub: "管理 Prism ↔ Orbit 本机回环桥接密钥与全站 Webhook 投递记录",
      bridgeKeyLabel: "当前桥接密钥：",
      rotateBridge: "轮换密钥",
      testBridge: "发送联调事件",
      notifAuditTitle: "全站推送审计（近 20 条）",
      noInvites: "暂无邀请码，点击上方一键生成",
      noUsers: "空库待认领：首个注册账号将自动成为 Owner",
      noModels: "暂无模型调用流水",
      noNotifs: "暂无推送记录",
      copyLink: "复制链接",
      revoke: "撤销",
      owner: "管理员",
      disabled: "已停用",
      disable: "停用",
      enable: "启用",
      resetPw: "改密",
      kick: "下线",
      saved: "已保存",
      copied: "已复制",
      circuitOk: "算力正常",
      circuitOpen: "已触顶熔断",
      pwPrompt: "输入新密码（至少 8 位）：",
      bridgeOnce: "新桥接密钥（仅展示一次，请立即保存）：",
    },
    en: {
      title: "doubleh Orbit · Ops Console",
      theme: "Dark",
      themeLight: "Light",
      downloadBackup: "Hot Backup (.db)",
      kpiUsers: "Users / Active Sessions",
      kpiGate: "Registration Gate",
      kpiFinops: "Month FinOps / Cap",
      kpiVault: "SQLite Size / Rev",
      cardAccessTitle: "Access Gate, Invites & Members",
      cardAccessSub: "Manage public registration policy, one-time invite codes, and user accounts",
      modeInvite: "Invite Only",
      modeClosed: "Closed",
      modeOpen: "Open",
      modeBootstrap: "Awaiting First Owner",
      inviteLabelPh: "Label (e.g. Family / Co-traveler)",
      genInvite: "Create Invite",
      membersTitle: "Accounts",
      cardLlmTitle: "Global LLM Gateway & FinOps Cap",
      cardLlmSub: "Hot-update API credentials (masked on read) and enforce monthly spend circuit breaker",
      llmProvider: "Provider",
      llmModel: "Default Model",
      llmBase: "Base URL",
      llmProxy: "HTTP Proxy (blank = system default; DIRECT = bypass)",
      llmKey: "API Key (blank keeps current)",
      llmBudget: "Global Monthly Cap (CNY)",
      saveLlm: "Save Gateway",
      testLlm: "Test Connection",
      clearKey: "Clear Key",
      finopsModels: "Spend by Model",
      cardVaultTitle: "Data Vault & System Health",
      cardVaultSub: "Online consistent SQLite WAL backup (zero downtime) and core table counts",
      downloadBackupBtn: "Download Consistent Hot Backup (.db)",
      pruneSessions: "Prune Expired Sessions",
      refresh: "Refresh",
      cardBridgeTitle: "Ecosystem Bridge & Delivery Audit",
      cardBridgeSub: "Rotate localhost Prism ↔ Orbit bridge key and inspect webhook receipts",
      bridgeKeyLabel: "Bridge key:",
      rotateBridge: "Rotate Key",
      testBridge: "Send Test Event",
      notifAuditTitle: "Recent Notification Receipts (20)",
      noInvites: "No invite codes yet",
      noUsers: "Empty database: first registered user claims Owner automatically",
      noModels: "No metered LLM calls yet",
      noNotifs: "No notification logs yet",
      copyLink: "Copy link",
      revoke: "Revoke",
      owner: "Owner",
      disabled: "Disabled",
      disable: "Disable",
      enable: "Enable",
      resetPw: "Reset PW",
      kick: "Revoke Sessions",
      saved: "Saved",
      copied: "Copied",
      circuitOk: "Healthy",
      circuitOpen: "Circuit Open",
      pwPrompt: "Enter new password (8+ chars):",
      bridgeOnce: "New bridge key (shown once — copy now):",
    },
  };

  let locale = localStorage.getItem("orbit.ops.locale") || (navigator.language.startsWith("zh") ? "zh" : "en");
  let dark = localStorage.getItem("orbit.ops.theme") === "dark";
  let state = null;
  let toastTimer = 0;

  const $ = (id) => document.getElementById(id);
  const t = (k) => (I18N[locale] && I18N[locale][k]) || I18N.en[k] || k;

  function applyTheme() {
    document.documentElement.classList.toggle("dark", dark);
    $("themeBtn").textContent = dark ? t("themeLight") : t("theme");
  }

  function applyI18n() {
    document.documentElement.lang = locale === "zh" ? "zh-CN" : "en";
    document.querySelectorAll("[data-i18n]").forEach((el) => {
      el.textContent = t(el.dataset.i18n);
    });
    document.querySelectorAll("[data-i18n-ph]").forEach((el) => {
      el.placeholder = t(el.dataset.i18nPh);
    });
    applyTheme();
  }

  function showToast(msg) {
    const el = $("toast");
    el.textContent = msg;
    el.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { el.hidden = true; }, 2400);
  }

  async function opsFetch(path, method = "GET", body) {
    const headers = { Accept: "application/json" };
    if (method !== "GET") {
      headers["X-Orbit-Ops-Action"] = "1";
    }
    if (body !== undefined) {
      headers["Content-Type"] = "application/json";
    }
    const res = await fetch(path, {
      method,
      headers,
      body: body !== undefined ? JSON.stringify(body) : undefined,
      credentials: "same-origin",
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({ detail: `HTTP ${res.status}` }));
      throw new Error(err.detail || `HTTP ${res.status}`);
    }
    return res.json();
  }

  function fmtBytes(n) {
    if (n < 1024) return `${n} B`;
    if (n < 1048576) return `${(n / 1024).toFixed(1)} KB`;
    return `${(n / 1048576).toFixed(2)} MB`;
  }

  function fmtUptime(s) {
    const h = Math.floor(s / 3600);
    const m = Math.floor((s % 3600) / 60);
    return h > 0 ? `${h}h ${m}m` : `${m}m ${s % 60}s`;
  }

  function el(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function modeLabel(m) {
    if (m === "bootstrap") return t("modeBootstrap");
    if (m === "closed") return t("modeClosed");
    if (m === "open") return t("modeOpen");
    return t("modeInvite");
  }

  function render() {
    if (!state) return;
    applyI18n();
    $("subMeta").textContent = `${state.public_domain} · rev ${state.version} · up ${fmtUptime(state.uptime_sec)}`;
    $("principalPill").textContent = state.principal;
    const totalSess = state.users.reduce((a, u) => a + u.active_sessions, 0);
    $("kpiUsers").textContent = `${state.table_counts.users} / ${totalSess}`;
    $("kpiGate").textContent = modeLabel(state.registration.effective_mode);
    $("kpiFinops").textContent = `¥${state.llm.month_cost_cny.toFixed(2)} / ¥${state.llm.global_monthly_budget_cny.toFixed(0)}`;
    $("kpiVault").textContent = `${fmtBytes(state.db_bytes)} · ${state.version}`;

    const activeMode = state.registration.stored_mode === "auto" ? state.registration.effective_mode : state.registration.stored_mode;
    document.querySelectorAll("#regModeGroup button").forEach((btn) => {
      btn.dataset.on = String(btn.dataset.mode === activeMode);
    });

    // Invites
    const invBox = $("inviteList");
    invBox.innerHTML = "";
    if (!state.invites.length) {
      invBox.appendChild(el("div", "list-empty", t("noInvites")));
    } else {
      state.invites.forEach((inv) => {
        const row = el("div", "list-row");
        row.appendChild(el("code", "", inv.code));
        const info = el("div", "grow");
        info.appendChild(el("span", "small muted", `${inv.label || "—"} · ${inv.used_count}/${inv.max_uses}`));
        row.appendChild(info);
        if (inv.expired || inv.exhausted) {
          row.appendChild(el("span", "badge warn", inv.exhausted ? "Used" : "Expired"));
        } else {
          const copyBtn = el("button", "btn sm", t("copyLink"));
          copyBtn.type = "button";
          copyBtn.addEventListener("click", () => {
            const origin = state.public_domain.includes(".") ? `https://${state.public_domain}` : window.location.origin;
            navigator.clipboard?.writeText(`${origin}/?invite=${inv.code}`).catch(() => undefined);
            showToast(t("copied"));
          });
          row.appendChild(copyBtn);
        }
        const delBtn = el("button", "btn ghost sm danger", t("revoke"));
        delBtn.type = "button";
        delBtn.addEventListener("click", async () => {
          try {
            await opsFetch(`./invites/${inv.id}`, "DELETE");
            await load();
          } catch (e) { showToast(e.message); }
        });
        row.appendChild(delBtn);
        invBox.appendChild(row);
      });
    }

    // Users
    const uBox = $("userList");
    uBox.innerHTML = "";
    if (!state.users.length) {
      uBox.appendChild(el("div", "list-empty", t("noUsers")));
    } else {
      state.users.forEach((u) => {
        const row = el("div", "list-row");
        const info = el("div", "grow");
        const title = el("strong", "", `${u.display_name} (@${u.username})`);
        info.appendChild(title);
        info.appendChild(el("div", "small muted tnum", `${u.home_timezone} · ${u.project_count} proj · ${u.active_sessions} sess · ¥${u.total_cost_cny.toFixed(2)}`));
        row.appendChild(info);
        if (u.is_owner) row.appendChild(el("span", "badge ok", t("owner")));
        if (!u.is_active) row.appendChild(el("span", "badge danger", t("disabled")));

        const pwBtn = el("button", "btn sm", t("resetPw"));
        pwBtn.type = "button";
        pwBtn.addEventListener("click", async () => {
          const pw = window.prompt(t("pwPrompt"));
          if (!pw || pw.length < 8) return;
          try {
            await opsFetch(`./users/${u.id}`, "PATCH", { new_password: pw });
            showToast(t("saved"));
            await load();
          } catch (e) { showToast(e.message); }
        });
        row.appendChild(pwBtn);

        const kickBtn = el("button", "btn ghost sm", t("kick"));
        kickBtn.type = "button";
        kickBtn.addEventListener("click", async () => {
          try {
            await opsFetch(`./users/${u.id}`, "PATCH", { revoke_sessions: true });
            showToast(t("saved"));
            await load();
          } catch (e) { showToast(e.message); }
        });
        row.appendChild(kickBtn);

        const togBtn = el("button", u.is_active ? "btn sm danger" : "btn sm", u.is_active ? t("disable") : t("enable"));
        togBtn.type = "button";
        togBtn.addEventListener("click", async () => {
          try {
            await opsFetch(`./users/${u.id}`, "PATCH", { is_active: !u.is_active });
            showToast(t("saved"));
            await load();
          } catch (e) { showToast(e.message); }
        });
        row.appendChild(togBtn);
        uBox.appendChild(row);
      });
    }

    // LLM Form
    const form = $("llmForm");
    form.elements.llm_provider.value = state.llm.provider || "";
    form.elements.llm_model.value = state.llm.model || "";
    form.elements.llm_base_url.value = state.llm.base_url || "";
    form.elements.llm_proxy_url.value = state.llm.proxy_url || "";
    form.elements.llm_proxy_url.placeholder = state.llm.effective_proxy || "http://127.0.0.1:7890";
    form.elements.llm_api_key.value = "";
    form.elements.global_monthly_budget_cny.value = String(state.llm.global_monthly_budget_cny);
    $("llmKeyMask").textContent = state.llm.has_api_key ? `Key: ${state.llm.masked_api_key}` : "Key: —";
    const cb = $("circuitBadge");
    cb.textContent = state.llm.circuit_open ? t("circuitOpen") : t("circuitOk");
    cb.className = `badge ${state.llm.circuit_open ? "danger" : "ok"}`;

    const ml = $("modelLedger");
    ml.innerHTML = "";
    if (!state.finops_by_model.length) {
      ml.appendChild(el("div", "list-empty", t("noModels")));
    } else {
      state.finops_by_model.forEach((m) => {
        const row = el("div", "list-row");
        row.appendChild(el("strong", "grow tnum", m.model));
        row.appendChild(el("span", "small muted tnum", `${m.calls} calls · ${m.tokens} tok`));
        row.appendChild(el("strong", "tnum", `¥${m.cost_cny.toFixed(4)}`));
        ml.appendChild(row);
      });
    }

    // Table counts
    const tc = $("tableCounts");
    tc.innerHTML = "";
    Object.entries(state.table_counts).forEach(([name, count]) => {
      const box = el("div", "count-box");
      box.appendChild(el("small", "", name));
      box.appendChild(el("strong", "", String(count)));
      tc.appendChild(box);
    });

    // Bridge
    $("bridgeMask").textContent = state.bridge.has_key ? state.bridge.masked_key : "—";
    $("bridgeSnippet").textContent =
      `curl -X POST ${state.bridge.endpoint} \\\n` +
      `  -H "Content-Type: application/json" \\\n` +
      `  -H "X-Orbit-Bridge-Key: <ORBIT_BRIDGE_KEY>" \\\n` +
      `  -d '{"kind":"macro_event","title_zh":"Prism 盘中风向异动","event_time":"20:30"}'`;

    // Notification audit
    const nl = $("notifList");
    nl.innerHTML = "";
    if (!state.notification_logs.length) {
      nl.appendChild(el("div", "list-empty", t("noNotifs")));
    } else {
      state.notification_logs.forEach((n) => {
        const row = el("div", "list-row");
        row.appendChild(el("span", "badge", n.provider));
        const g = el("div", "grow");
        g.appendChild(el("strong", "small", n.title));
        g.appendChild(el("div", "small muted", n.detail));
        row.appendChild(g);
        row.appendChild(el("span", `badge ${n.status.includes("error") ? "danger" : "ok"}`, n.status));
        nl.appendChild(row);
      });
    }
  }

  async function load() {
    try {
      state = await opsFetch("./state");
      render();
    } catch (e) {
      $("healthPill").textContent = "ERR";
      $("healthPill").className = "pill danger";
      showToast(e.message);
    }
  }

  document.addEventListener("DOMContentLoaded", () => {
    applyI18n();
    $("langBtn").addEventListener("click", () => {
      locale = locale === "zh" ? "en" : "zh";
      localStorage.setItem("orbit.ops.locale", locale);
      render();
    });
    $("themeBtn").addEventListener("click", () => {
      dark = !dark;
      localStorage.setItem("orbit.ops.theme", dark ? "dark" : "light");
      applyTheme();
    });
    $("refreshBtn").addEventListener("click", () => void load());

    document.querySelectorAll("#regModeGroup button").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          await opsFetch("./settings", "PATCH", { registration_mode: btn.dataset.mode });
          showToast(t("saved"));
          await load();
        } catch (e) { showToast(e.message); }
      });
    });

    $("inviteForm").addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const form = ev.currentTarget;
      const fd = new FormData(form);
      try {
        await opsFetch("./invites", "POST", {
          label: String(fd.get("label") || "").trim(),
          max_uses: Number(fd.get("max_uses")) || 1,
          expires_days: Number(fd.get("expires_days")) || 14,
        });
        form.reset();
        showToast(t("saved"));
        await load();
      } catch (e) { showToast(e.message); }
    });

    const PRESETS = {
      openai: { provider: "openai", base: "https://api.openai.com/v1", model: "gpt-4o-mini" },
      gemini: { provider: "gemini", base: "https://generativelanguage.googleapis.com/v1beta/openai", model: "gemini-2.5-flash" },
      deepseek: { provider: "deepseek", base: "https://api.deepseek.com/v1", model: "deepseek-chat" },
      minimax: { provider: "minimax", base: "https://api.minimaxi.com/v1", model: "MiniMax-Text-01" },
    };
    document.querySelectorAll("#llmPresets button").forEach((btn) => {
      btn.addEventListener("click", () => {
        const p = PRESETS[btn.dataset.preset];
        if (!p) return;
        const f = $("llmForm");
        f.elements.llm_provider.value = p.provider;
        f.elements.llm_base_url.value = p.base;
        f.elements.llm_model.value = p.model;
      });
    });

    $("llmForm").addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const fd = new FormData(ev.currentTarget);
      const payload = {
        llm_provider: String(fd.get("llm_provider") || "").trim(),
        llm_model: String(fd.get("llm_model") || "").trim(),
        llm_base_url: String(fd.get("llm_base_url") || "").trim(),
        llm_proxy_url: String(fd.get("llm_proxy_url") || "").trim(),
        global_monthly_budget_cny: Number(fd.get("global_monthly_budget_cny") || 0),
      };
      const key = String(fd.get("llm_api_key") || "").trim();
      if (key) payload.llm_api_key = key;
      try {
        await opsFetch("./settings", "PATCH", payload);
        showToast(t("saved"));
        await load();
      } catch (e) { showToast(e.message); }
    });

    $("clearKeyBtn").addEventListener("click", async () => {
      try {
        await opsFetch("./settings", "PATCH", { llm_api_key: "__CLEAR__" });
        showToast(t("saved"));
        await load();
      } catch (e) { showToast(e.message); }
    });

    $("testLlmBtn").addEventListener("click", async () => {
      const box = $("llmTestResult");
      box.hidden = false;
      box.className = "notice";
      box.textContent = "Testing...";
      try {
        const r = await opsFetch("./test-llm", "POST", {});
        box.className = r.ok ? "notice" : "notice warn";
        box.textContent = `${r.mode} · ${r.latency_ms}ms · ${r.detail}`;
      } catch (e) {
        box.className = "notice warn";
        box.textContent = e.message;
      }
    });

    $("rotateBridgeBtn").addEventListener("click", async () => {
      try {
        const r = await opsFetch("./rotate-bridge-key", "POST", {});
        const wrap = $("newBridgeWrap");
        wrap.hidden = false;
        wrap.textContent = `${t("bridgeOnce")} ${r.bridge_key}`;
        await load();
      } catch (e) { showToast(e.message); }
    });

    $("testBridgeBtn").addEventListener("click", async () => {
      try {
        const r = await opsFetch("./test-bridge", "POST", {});
        showToast(r.has_user ? t("saved") : t("noUsers"));
      } catch (e) { showToast(e.message); }
    });

    $("pruneBtn").addEventListener("click", async () => {
      try {
        const r = await opsFetch("./prune-sessions", "POST", {});
        showToast(`Pruned ${r.deleted}`);
        await load();
      } catch (e) { showToast(e.message); }
    });

    void load();
  });
})();
