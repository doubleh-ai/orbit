(() => {
  const I18N = {
    zh: {
      loading: "正在载入…",
      systemSummary: "系统概览",
      maxUses: "最多使用次数",
      expiryDays: "有效天数",
      inviteUsed: "已用完",
      inviteExpired: "已过期",
      projects: "个项目",
      sessions: "个会话",
      calls: "次调用",
      tokens: "个词元",
      prunedSessions: "已清理 {n} 个会话",
      copyFailed: "未能复制链接",
      opsLedgerUnavailable: "记录暂时无法载入，请刷新重试。",
      opsSnapshotsTitle: "服务端滚动快照库（保留最近 7 份）",
      opsSnapshotCreate: "立即创建快照",
      opsSnapshotName: "快照文件",
      opsSnapshotSize: "大小",
      opsEntryTime: "时间",
      opsSnapshotActions: "操作",
      opsSnapshotEmpty: "暂无服务端快照",
      opsSnapshotDownload: "下载",
      opsSnapshotDelete: "删除",
      opsSnapshotDeleteConfirm: "要删除这份快照吗？",
      opsSnapshotCreated: "已创建快照",
      opsSnapshotDeleted: "已删除快照",
      opsAuditTitle: "运维操作审计日志",
      opsAuditAction: "操作",
      opsAuditActor: "操作者",
      opsAuditTarget: "对象",
      opsAuditDetail: "详情",
      opsAuditEmpty: "暂无运维操作记录",
      opsAuditLlmConfig: "更新模型配置",
      opsAuditLlmTest: "测试模型网关",
      opsAuditRegistration: "更新注册门禁",
      opsAuditInviteCreate: "创建邀请码",
      opsAuditInviteRevoke: "撤销邀请码",
      opsAuditUserRole: "更新成员角色",
      opsAuditUserDisable: "停用账号",
      opsAuditUserEnable: "启用账号",
      opsAuditUserPassword: "重设密码",
      opsAuditUserSessions: "撤销会话",
      opsAuditBridgeRotate: "轮换桥接密钥",
      opsAuditBridgeTest: "测试桥接",
      opsAuditSessionPrune: "清理过期会话",
      opsAuditSnapshotPrune: "滚动清理快照",
      opsAuditSnapshotDownload: "下载快照",
      opsAuditBackupDownload: "下载热备",
      opsAuditLocalPlanner: "本地规划器已启用",
      opsAuditLiveGateway: "网关连接成功",
      opsAuditGatewayFailed: "网关连接失败",
      opsAuditNoActiveUser: "没有活跃账号",
      opsAuditMember: "普通成员",
      opsTesting: "正在测试…",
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
      loading: "Loading…",
      systemSummary: "System summary",
      maxUses: "Maximum uses",
      expiryDays: "Days until expiry",
      inviteUsed: "Used up",
      inviteExpired: "Expired",
      projects: "projects",
      sessions: "sessions",
      calls: "calls",
      tokens: "tokens",
      prunedSessions: "Expired sessions removed ({n})",
      copyFailed: "Could not copy the link",
      opsLedgerUnavailable: "These records couldn’t load. Refresh to try again.",
      opsSnapshotsTitle: "Server Snapshot Vault (Latest 7)",
      opsSnapshotCreate: "Create Snapshot",
      opsSnapshotName: "Snapshot",
      opsSnapshotSize: "Size",
      opsEntryTime: "Time",
      opsSnapshotActions: "Actions",
      opsSnapshotEmpty: "No server snapshots yet",
      opsSnapshotDownload: "Download",
      opsSnapshotDelete: "Delete",
      opsSnapshotDeleteConfirm: "Delete this snapshot?",
      opsSnapshotCreated: "Snapshot created",
      opsSnapshotDeleted: "Snapshot deleted",
      opsAuditTitle: "Operations Audit Log",
      opsAuditAction: "Action",
      opsAuditActor: "Actor",
      opsAuditTarget: "Target",
      opsAuditDetail: "Detail",
      opsAuditEmpty: "No operations recorded yet",
      opsAuditLlmConfig: "Gateway updated",
      opsAuditLlmTest: "Gateway tested",
      opsAuditRegistration: "Registration updated",
      opsAuditInviteCreate: "Invite created",
      opsAuditInviteRevoke: "Invite revoked",
      opsAuditUserRole: "User role updated",
      opsAuditUserDisable: "User disabled",
      opsAuditUserEnable: "User enabled",
      opsAuditUserPassword: "Password reset",
      opsAuditUserSessions: "Sessions revoked",
      opsAuditBridgeRotate: "Bridge key rotated",
      opsAuditBridgeTest: "Bridge tested",
      opsAuditSessionPrune: "Expired sessions pruned",
      opsAuditSnapshotPrune: "Snapshot pruned",
      opsAuditSnapshotDownload: "Snapshot downloaded",
      opsAuditBackupDownload: "Live backup downloaded",
      opsAuditLocalPlanner: "Local planner active",
      opsAuditLiveGateway: "Gateway connected",
      opsAuditGatewayFailed: "Gateway connection failed",
      opsAuditNoActiveUser: "No active user",
      opsAuditMember: "Member",
      opsTesting: "Testing…",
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

  const auditActions = {
    llm_config_update: "opsAuditLlmConfig",
    llm_test: "opsAuditLlmTest",
    registration_mode_update: "opsAuditRegistration",
    invite_create: "opsAuditInviteCreate",
    invite_revoke: "opsAuditInviteRevoke",
    user_role_update: "opsAuditUserRole",
    user_disable: "opsAuditUserDisable",
    user_enable: "opsAuditUserEnable",
    user_password_reset: "opsAuditUserPassword",
    user_sessions_revoke: "opsAuditUserSessions",
    bridge_key_rotate: "opsAuditBridgeRotate",
    bridge_test: "opsAuditBridgeTest",
    session_prune: "opsAuditSessionPrune",
    snapshot_create: "opsSnapshotCreated",
    snapshot_delete: "opsSnapshotDeleted",
    snapshot_prune: "opsAuditSnapshotPrune",
    snapshot_download: "opsAuditSnapshotDownload",
    backup_download: "opsAuditBackupDownload",
  };

  const auditDetails = {
    local_planner: "opsAuditLocalPlanner",
    live_gateway: "opsAuditLiveGateway",
    gateway_failed: "opsAuditGatewayFailed",
    no_active_user: "opsAuditNoActiveUser",
    owner: "owner",
    member: "opsAuditMember",
  };

  let locale = localStorage.getItem("orbit.ops.locale") || (navigator.language.startsWith("zh") ? "zh" : "en");
  let dark = localStorage.getItem("orbit.ops.theme") === "dark";
  let state = null;
  let snapshots = [];
  let auditEntries = [];
  let snapshotsUnavailable = false;
  let auditUnavailable = false;
  let snapshotBusy = false;
  let toastTimer = 0;

  const $ = (id) => document.getElementById(id);
  const t = (k) => (I18N[locale] && I18N[locale][k]) || I18N.en[k] || k;

  function applyTheme() {
    document.documentElement.classList.toggle("dark", dark);
    $("themeBtn").textContent = dark ? t("themeLight") : t("theme");
  }

  function applyI18n() {
    document.documentElement.lang = locale === "zh" ? "zh-CN" : "en";
    document.title = t("title");
    document.querySelectorAll("[data-i18n]").forEach((el) => {
      el.textContent = t(el.dataset.i18n);
    });
    document.querySelectorAll("[data-i18n-ph]").forEach((el) => {
      el.placeholder = t(el.dataset.i18nPh);
    });
    document.querySelectorAll("[data-i18n-label]").forEach((el) => {
      el.setAttribute("aria-label", t(el.dataset.i18nLabel));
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

  function ledgerCell(label, value, cls) {
    const cell = el("td", cls, value);
    cell.setAttribute("role", "cell");
    if (label) cell.dataset.label = t(label);
    return cell;
  }

  function fmtDateTime(value) {
    const time = new Date(value);
    if (Number.isNaN(time.getTime())) return "—";
    return new Intl.DateTimeFormat(locale === "zh" ? "zh-CN" : "en", {
      dateStyle: "medium", timeStyle: "medium", hourCycle: "h23",
    }).format(time);
  }

  function renderSnapshots() {
    $("createSnapshotBtn").disabled = snapshotBusy || snapshotsUnavailable;
    $("snapshotEmpty").hidden = !snapshotsUnavailable && snapshots.length > 0;
    $("snapshotEmpty").textContent = t(snapshotsUnavailable ? "opsLedgerUnavailable" : "opsSnapshotEmpty");
    $("snapshotTable").hidden = snapshotsUnavailable || snapshots.length === 0;
    $("snapshotRows").replaceChildren(...snapshots.map((snapshot) => {
      const row = el("tr");
      row.setAttribute("role", "row");
      const links = el("div", "snapshot-links");
      const path = `./snapshots/${encodeURIComponent(snapshot.name)}`;
      const download = el("a", "btn sm", t("opsSnapshotDownload"));
      download.href = path;
      const remove = el("button", "btn ghost sm danger", t("opsSnapshotDelete"));
      remove.type = "button";
      remove.disabled = snapshotBusy;
      remove.addEventListener("click", () => {
        if (window.confirm(`${t("opsSnapshotDeleteConfirm")}\n${snapshot.name}`)) {
          void mutateSnapshot(path, "DELETE", "opsSnapshotDeleted");
        }
      });
      links.append(download, remove);
      const actions = ledgerCell();
      actions.append(links);
      row.append(
        ledgerCell(null, snapshot.name, "tnum"),
        ledgerCell("opsSnapshotSize", fmtBytes(snapshot.size_bytes), "tnum"),
        ledgerCell("opsEntryTime", fmtDateTime(snapshot.created_at), "tnum"),
        actions,
      );
      return row;
    }));
  }

  function auditDetail(entry) {
    if (entry.action === "registration_mode_update") return modeLabel(entry.detail);
    if (entry.action === "snapshot_create" && entry.detail) return fmtBytes(Number(entry.detail));
    const key = auditDetails[entry.detail];
    return key ? t(key) : entry.detail || "—";
  }

  function renderAudit() {
    $("auditEmpty").hidden = !auditUnavailable && auditEntries.length > 0;
    $("auditEmpty").textContent = t(auditUnavailable ? "opsLedgerUnavailable" : "opsAuditEmpty");
    $("auditTable").hidden = auditUnavailable || auditEntries.length === 0;
    $("auditRows").replaceChildren(...auditEntries.map((entry) => {
      const row = el("tr");
      row.setAttribute("role", "row");
      const action = ledgerCell("opsAuditAction");
      const key = auditActions[entry.action];
      const badge = el("span", "badge", key ? t(key) : entry.action);
      badge.title = entry.action;
      action.append(badge);
      row.append(
        ledgerCell("opsEntryTime", fmtDateTime(entry.created_at), "tnum"),
        action,
        ledgerCell("opsAuditActor", entry.actor || "—"),
        ledgerCell("opsAuditTarget", entry.target || "—", "tnum"),
        ledgerCell("opsAuditDetail", auditDetail(entry), "muted"),
      );
      return row;
    }));
  }

  async function refreshAudit() {
    const data = await opsFetch("./audit?limit=50");
    auditEntries = data.entries;
    auditUnavailable = false;
    renderAudit();
  }

  async function mutateSnapshot(path, method, message) {
    if (snapshotBusy || snapshotsUnavailable) return;
    snapshotBusy = true;
    renderSnapshots();
    try {
      const data = await opsFetch(path, method);
      snapshots = data.snapshots;
      showToast(t(message));
      await refreshAudit();
    } catch (e) {
      showToast(e.message);
    } finally {
      snapshotBusy = false;
      renderSnapshots();
    }
  }

  function render() {
    applyI18n();
    renderSnapshots();
    renderAudit();
    if (!state) return;
    $("subMeta").textContent = `${state.public_domain} · rev ${state.version} · up ${fmtUptime(state.uptime_sec)}`;
    $("principalPill").textContent = state.principal;
    $("principalPill").title = state.principal;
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
          row.appendChild(el("span", "badge warn", t(inv.exhausted ? "inviteUsed" : "inviteExpired")));
        } else {
          const copyBtn = el("button", "btn sm", t("copyLink"));
          copyBtn.type = "button";
          copyBtn.addEventListener("click", async () => {
            const origin = state.public_domain.includes(".") ? `https://${state.public_domain}` : window.location.origin;
            try {
              await navigator.clipboard.writeText(`${origin}/?invite=${encodeURIComponent(inv.code)}`);
              showToast(t("copied"));
            } catch {
              showToast(t("copyFailed"));
            }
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
        info.appendChild(el("div", "small muted tnum", `${u.home_timezone} · ${u.project_count} ${t("projects")} · ${u.active_sessions} ${t("sessions")} · ¥${u.total_cost_cny.toFixed(2)}`));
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
        row.appendChild(el("span", "small muted tnum", `${m.calls} ${t("calls")} · ${m.tokens} ${t("tokens")}`));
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
    const [nextState, vault, audit] = await Promise.allSettled([
      opsFetch("./state"), opsFetch("./snapshots"), opsFetch("./audit?limit=50"),
    ]);
    snapshotsUnavailable = vault.status === "rejected";
    auditUnavailable = audit.status === "rejected";
    snapshots = vault.status === "fulfilled" ? vault.value.snapshots : [];
    auditEntries = audit.status === "fulfilled" ? audit.value.entries : [];

    const health = $("healthPill");
    if (nextState.status === "fulfilled") {
      state = nextState.value;
      const form = $("llmForm");
      form.elements.llm_provider.value = state.llm.provider || "";
      form.elements.llm_model.value = state.llm.model || "";
      form.elements.llm_base_url.value = state.llm.base_url || "";
      form.elements.llm_proxy_url.value = state.llm.proxy_url || "";
      form.elements.llm_proxy_url.placeholder = state.llm.effective_proxy || "http://localhost:7890";
      form.elements.llm_api_key.value = "";
      form.elements.global_monthly_budget_cny.value = String(state.llm.global_monthly_budget_cny);
      health.textContent = "OK";
      health.className = "pill ok";
    } else {
      health.textContent = "ERR";
      health.className = "pill danger";
      showToast(nextState.reason.message);
    }
    render();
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
    $("createSnapshotBtn").addEventListener("click", () => {
      void mutateSnapshot("./snapshots", "POST", "opsSnapshotCreated");
    });

    document.querySelectorAll("#regModeGroup button").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          await opsFetch("./registration", "POST", { registration_mode: btn.dataset.mode });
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
      openai: { provider: "openai", base: "https://api.openai.com/v1", model: "gpt-6.3-astra" },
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
        await opsFetch("./llm", "POST", payload);
        showToast(t("saved"));
        await load();
      } catch (e) { showToast(e.message); }
    });

    $("clearKeyBtn").addEventListener("click", async () => {
      try {
        await opsFetch("./llm", "POST", { llm_api_key: "__CLEAR__" });
        showToast(t("saved"));
        await load();
      } catch (e) { showToast(e.message); }
    });

    $("testLlmBtn").addEventListener("click", async () => {
      const box = $("llmTestResult");
      box.hidden = false;
      box.className = "notice";
      box.textContent = t("opsTesting");
      try {
        const r = await opsFetch("./test-llm", "POST", {});
        box.className = r.ok ? "notice" : "notice warn";
        box.textContent = `${r.mode} · ${r.latency_ms}ms · ${r.detail}`;
        await refreshAudit().catch((e) => showToast(e.message));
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
        await refreshAudit();
      } catch (e) { showToast(e.message); }
    });

    $("pruneBtn").addEventListener("click", async () => {
      try {
        const r = await opsFetch("./prune-sessions", "POST", {});
        showToast(t("prunedSessions").replace("{n}", r.deleted));
        await load();
      } catch (e) { showToast(e.message); }
    });

    void load();
  });
})();
