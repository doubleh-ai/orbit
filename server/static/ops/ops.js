(() => {
  const I18N = {
    zh: {
      loading: "正在载入…",
      systemSummary: "系统概览",
      integrations: "外部服务",
      servicesInfo: "密钥只可替换，留空保留。先保存变更，再检查服务器连通性。",
      servicesDemo: "演示环境只读，无法输入凭据或发起检查。",
      servicesLocked: "当前只读。请在服务端设置独立的 ORBIT_INTEGRATIONS_KEY，并使用运维凭据登录。",
      servicesFailed: "暂时无法读取外部服务配置，请检查运维权限并刷新。",
      servicesDiscard: "有未保存的更改，确定放弃吗？",
      serviceConfigured: "配置齐全",
      serviceMissing: "配置未齐",
      googleConfigured: "OAuth 已配置",
      googleMissing: "OAuth 未配齐",
      serviceEnabled: "已启用",
      serviceDisabled: "未启用",
      serviceSet: "已设置，留空保留",
      serviceUnset: "未设置",
      googleVerify: "仅检查服务器能否连接 Google。请在工作台授权后，分别验证日历、表格和邮件。",
      googleWebClient: "Web 客户端",
      importClient: "导入客户端 JSON",
      importedClient: "已填入 Web 客户端，请核对回调地址后保存。",
      invalidClient: "请使用 Google Cloud 下载的 Web 客户端 JSON。",
      redirectUri: "Orbit 回调地址",
      invalidCallback: "请填写已在 Google 登记的 Orbit 回调地址，路径为 /api/google/callback。",
      tokenReady: "已设置 Google 令牌加密密钥。",
      generateToken: "保存时首次生成 Google 令牌加密密钥",
      googlePicker: "Google 文件选择器",
      pickerKey: "Picker 专用 API 密钥",
      pickerApp: "项目编号（App ID）",
      googleEnable: "启用 Google 接入",
      voiceTitle: "OpenAI 在线语音",
      voiceVerify: "仅检查实时语音和转写模型的访问权限，不发起通话。请在工作台试通话，核对收音与播放。",
      voiceSeconds: "每次通话秒数（30–600）",
      voiceTurns: "每次对话轮数（1–24）",
      voiceEnable: "启用在线语音",
      probeService: "检查连接",
      googleSave: "保存 Google",
      voiceSave: "保存语音",
      serviceSaving: "保存中…",
      serviceChecking: "检查中…",
      serviceUnchecked: "尚未检查连接",
      servicePassed: "连接正常",
      serviceFailed: "连接检查未通过",
      serviceToken: "令牌",
      serviceIdentity: "身份",
      serviceCalendar: "日历",
      serviceDrive: "云端硬盘",
      serviceGmail: "邮件",
      serviceSheets: "表格",
      serviceModel: "实时语音",
      serviceTranscription: "转写",
      integrationUpdate: "更新外部服务配置",
      integrationCheck: "检查外部服务连接",
      integrationInvalid: "配置有误，请核对凭据、回调地址和启用条件。",
      integrationLocked: "配置已锁定，请刷新状态并核对运维权限。",
      integrationInUse: "当前配置仍在使用中，请先处理已有连接。",
      integrationNotReady: "请先补全并保存配置。",
      integrationBusy: "另一次操作正在进行，请稍后重试。",
      integrationUnavailable: "操作失败，请刷新确认服务状态。",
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
      integrations: "External services",
      servicesInfo: "Leave credentials blank to keep them. Save changes before checking server connectivity.",
      servicesDemo: "Read-only demo. Credential entry and service checks are disabled.",
      servicesLocked: "Read only. Configure a separate ORBIT_INTEGRATIONS_KEY on the server and sign in with Ops credentials.",
      servicesFailed: "Cannot load external services. Check Ops access and refresh.",
      servicesDiscard: "Discard unsaved changes?",
      serviceConfigured: "Configured",
      serviceMissing: "Incomplete",
      googleConfigured: "OAuth configured",
      googleMissing: "OAuth incomplete",
      serviceEnabled: "Enabled",
      serviceDisabled: "Off",
      serviceSet: "Set · leave blank to keep",
      serviceUnset: "Not set",
      googleVerify: "Checks server connectivity only. Authorize Google in the workspace and verify Calendar, Sheets and Gmail there.",
      googleWebClient: "Web client",
      importClient: "Import client JSON",
      importedClient: "Web client loaded. Review the callback URL before saving.",
      invalidClient: "Use the web client JSON downloaded from Google Cloud.",
      redirectUri: "Orbit callback URL",
      invalidCallback: "Use the registered Orbit callback URL ending in /api/google/callback.",
      tokenReady: "Google token encryption key is set.",
      generateToken: "Generate the initial Google token encryption key on save",
      googlePicker: "Google Picker",
      pickerKey: "Picker API key",
      pickerApp: "Project number (App ID)",
      googleEnable: "Enable Google integration",
      voiceTitle: "OpenAI voice",
      voiceVerify: "Checks access to the realtime and transcription models without starting a call. Test the microphone and playback in the workspace.",
      voiceSeconds: "Seconds per call (30–600)",
      voiceTurns: "Turns per call (1–24)",
      voiceEnable: "Enable voice",
      probeService: "Check connection",
      googleSave: "Save Google",
      voiceSave: "Save voice",
      serviceSaving: "Saving…",
      serviceChecking: "Checking…",
      serviceUnchecked: "Connection not checked",
      servicePassed: "Connected",
      serviceFailed: "Check failed",
      serviceToken: "Token",
      serviceIdentity: "Identity",
      serviceCalendar: "Calendar",
      serviceDrive: "Drive",
      serviceGmail: "Gmail",
      serviceSheets: "Sheets",
      serviceModel: "Realtime voice",
      serviceTranscription: "Transcription",
      integrationUpdate: "Update external service",
      integrationCheck: "Check external service",
      integrationInvalid: "Check credentials, callback and required settings.",
      integrationLocked: "Configuration locked. Refresh and check Ops access.",
      integrationInUse: "Configuration in use. Review existing connections first.",
      integrationNotReady: "Complete and save the configuration first.",
      integrationBusy: "An operation is in progress. Try again shortly.",
      integrationUnavailable: "Operation failed. Refresh to confirm the service state.",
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
    integration_update: "integrationUpdate",
    integration_check: "integrationCheck",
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
      ...(path.startsWith("./integrations") ? { cache: "no-store", redirect: "error" } : {}),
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
    if (entry.action === "integration_check") return t(entry.detail === "ok" ? "servicePassed" : "serviceFailed");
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
      let target = entry.target || "—";
      if (entry.action === "integration_update" || entry.action === "integration_check") {
        if (target === "voice") target = t("voiceTitle");
        if (target === "google") target = "Google Workspace";
      }
      row.append(
        ledgerCell("opsEntryTime", fmtDateTime(entry.created_at), "tnum"),
        action,
        ledgerCell("opsAuditActor", entry.actor || "—"),
        ledgerCell("opsAuditTarget", target, "tnum"),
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
    renderServices();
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

  const serviceChecks = {
    google: ["token", "identity", "calendar", "drive", "gmail", "sheets"],
    voice: ["model", "transcription"],
  };
  const serviceNames = Object.keys(serviceChecks);
  const serviceErrors = {
    integration_invalid: "integrationInvalid",
    integration_locked: "integrationLocked",
    integration_in_use: "integrationInUse",
    integration_not_ready: "integrationNotReady",
    integration_busy: "integrationBusy",
  };
  let services = null;
  let serviceBusy = "";
  let servicePage = 0;

  const editable = () => services?.editable === true && services.demo === false;
  const credentialFields = (name) => $(name + "Fields").querySelectorAll("[data-key]");

  function serviceMessage(name, key, error = false) {
    const message = $(name + "Message");
    message.hidden = !key;
    message.dataset.i18n = key || "";
    message.textContent = key ? t(key) : "";
    message.toggleAttribute("data-error", error);
  }

  function resetService(name) {
    const saved = services?.[name];
    $(name + "Enabled").checked = saved?.enabled === true;
    credentialFields(name).forEach((input) => { input.value = ""; });
    if (name === "google") {
      $("googleJson").value = "";
      $("redirectUri").value = saved?.redirect_uri || "";
      $("generateTokenKey").checked = false;
    } else {
      $("voiceSeconds").value = saved?.seconds ?? "";
      $("voiceTurns").value = saved?.turns ?? "";
    }
    serviceMessage(name);
  }

  // Credentials only live in masked input fields until this service is submitted.
  function changes(name) {
    const saved = services[name];
    const patch = {};
    const enabled = $(name + "Enabled").checked;
    if (enabled !== saved.enabled) patch.enabled = enabled;
    credentialFields(name).forEach((input) => {
      if (input.value.trim()) patch[input.dataset.key] = input.value.trim();
    });
    if (name === "google") {
      const uri = $("redirectUri").value.trim();
      if (uri && uri !== saved.redirect_uri) patch.redirect_uri = uri;
      if (!saved.token_key_set && $("generateTokenKey").checked) patch.generate_token_key = true;
    } else {
      const seconds = $("voiceSeconds").valueAsNumber;
      const turns = $("voiceTurns").valueAsNumber;
      if (seconds !== saved.seconds) patch.seconds = seconds;
      if (turns !== saved.turns) patch.turns = turns;
    }
    return patch;
  }

  const dirty = (name) => editable() && Object.keys(changes(name)).length > 0;

  function serviceButtons(name) {
    const locked = !editable() || !!serviceBusy;
    const modified = dirty(name);
    $(name + "Fields").disabled = locked;
    $(name + "Save").disabled = locked || !modified;
    $(name + "Probe").disabled = locked || modified;
  }

  function renderCheck(name) {
    const check = services.checks?.[name];
    const panel = $(name + "Check");
    if (!check) {
      panel.textContent = t("serviceUnchecked");
      return;
    }
    const heading = el("div", "sec-hd");
    const result = el("strong", null, t(check.ok ? "servicePassed" : "serviceFailed"));
    result.dataset.ok = String(check.ok);
    heading.append(result, el("span", "muted small", fmtDateTime(check.at * 1000)));
    const items = el("div", "row-gap wrap");
    for (const key of serviceChecks[name]) {
      const ok = check.items?.[key];
      const label = t("service" + key[0].toUpperCase() + key.slice(1));
      const item = el("span", "check-item", label);
      item.setAttribute("role", "img");
      item.title = label + " · " + t(ok == null ? "serviceUnchecked" : ok ? "servicePassed" : "serviceFailed");
      item.setAttribute("aria-label", item.title);
      const icon = document.createElementNS("http://www.w3.org/2000/svg", "svg");
      icon.setAttribute("viewBox", "0 0 16 16");
      const path = document.createElementNS(icon.namespaceURI, "path");
      path.setAttribute("d", ok == null ? "M3 8h10" : ok ? "M2 8l4 4 8-8" : "M3 3l10 10M13 3L3 13");
      icon.append(path);
      item.prepend(icon);
      if (ok != null) item.dataset.ok = String(ok);
      items.append(item);
    }
    panel.replaceChildren(heading, items);
  }

  function renderServices() {
    if ($("integrationsPanel").hidden) return;
    const info = $("integrationInfo");
    info.toggleAttribute("data-warn", !editable() && !serviceBusy);
    $("serviceCards").hidden = !services;
    $("refreshServices").disabled = !!serviceBusy;
    if (!services) {
      info.textContent = t(serviceBusy ? "loading" : "servicesFailed");
      return;
    }
    info.textContent = t(services.demo ? "servicesDemo" : editable() ? "servicesInfo" : "servicesLocked");
    $("redirectUri").placeholder = expectedCallback() || "https://…/api/google/callback";
    $("tokenReady").hidden = !services.google.token_key_set;
    $("generateToken").hidden = !!services.google.token_key_set;
    $("pickerState").textContent = t(services.google.picker_ready ? "serviceConfigured" : "serviceMissing");
    for (const name of serviceNames) {
      const saved = services[name];
      const configLabel = (name === "google" ? "google" : "service") + (saved.configured ? "Configured" : "Missing");
      $(name + "State").replaceChildren(
        el("span", saved.configured ? "badge ok" : "badge warn", t(configLabel)),
        el("span", saved.enabled ? "badge ok" : "badge", t(saved.enabled ? "serviceEnabled" : "serviceDisabled")),
      );
      credentialFields(name).forEach((input) => {
        input.placeholder = t(saved[input.dataset.key + "_set"] ? "serviceSet" : "serviceUnset");
      });
      renderCheck(name);
      serviceButtons(name);
    }
  }

  function clearServices() {
    servicePage++;
    services = null;
    serviceBusy = "";
    for (const name of serviceNames) {
      resetService(name);
      serviceButtons(name);
    }
    $("serviceCards").hidden = true;
  }

  async function loadServices() {
    if (serviceBusy || (serviceNames.some(dirty) && !confirm(t("servicesDiscard")))) return;
    clearServices();
    const page = servicePage;
    serviceBusy = "load";
    renderServices();
    try {
      const data = await opsFetch("./integrations");
      if (page !== servicePage || !data?.google || !data?.voice) return;
      services = data;
      serviceNames.forEach(resetService);
    } catch {
      if (page === servicePage) services = null;
    } finally {
      if (page === servicePage) {
        serviceBusy = "";
        renderServices();
      }
    }
  }

  function expectedCallback() {
    return state?.public_domain ? "https://" + state.public_domain + "/api/google/callback" : "";
  }

  function validCallback(value) {
    try {
      const url = new URL(value);
      return url.protocol === "https:" && (!expectedCallback() || value === expectedCallback())
        && !url.username && !url.password && !/[?#\\\s]/.test(value) && url.pathname === "/api/google/callback";
    } catch {
      return false;
    }
  }

  async function importGoogleClient() {
    const file = $("googleJson").files[0];
    $("googleJson").value = "";
    if (!file || !editable() || serviceBusy) return;
    const page = servicePage;
    serviceBusy = "import";
    renderServices();
    try {
      if (file.size > 65536) throw new Error();
      const { web } = JSON.parse(await file.text());
      if (page !== servicePage) return;
      if (![web?.client_id, web?.client_secret].every((s) => typeof s === "string" && s.trim())) throw new Error();
      const callbacks = (web.redirect_uris || []).filter((s) => typeof s === "string" && validCallback(s));
      const current = $("redirectUri").value;
      // Do not guess which environment a multi-origin client belongs to.
      $("redirectUri").value = callbacks.includes(current) ? current : callbacks.length === 1 ? callbacks[0] : "";
      for (const key of ["client_id", "client_secret"]) {
        $("googleFields").querySelector('[data-key="' + key + '"]').value = web[key].trim();
      }
      serviceMessage("google", $("redirectUri").value ? "importedClient" : "invalidCallback");
    } catch {
      if (page === servicePage) serviceMessage("google", "invalidClient", true);
    } finally {
      if (page === servicePage) {
        serviceBusy = "";
        renderServices();
      }
    }
  }

  async function runService(name, save) {
    if (!editable() || serviceBusy) return;
    const patch = save ? changes(name) : null;
    if (save ? !Object.keys(patch).length : dirty(name)) return;
    if (save && name === "google" && (patch.redirect_uri || patch.enabled || patch.client_id)
        && !validCallback($("redirectUri").value)) {
      serviceMessage(name, "invalidCallback", true);
      $("redirectUri").focus();
      return;
    }
    if (save && name === "voice" && (!$("voiceSeconds").reportValidity() || !$("voiceTurns").reportValidity())) return;
    if (save && patch.enabled) {
      const needed = name === "google" ? ["client_id", "client_secret"] : ["api_key"];
      const missing = needed.find((key) => !services[name][key + "_set"] && !patch[key]);
      const needToken = name === "google" && !services.google.token_key_set && !patch.generate_token_key;
      if (missing || needToken) {
        const field = missing ? $(name + "Fields").querySelector('[data-key="' + missing + '"]') : $("generateTokenKey");
        serviceMessage(name, "integrationNotReady", true);
        field.focus();
        return;
      }
    }
    const page = servicePage;
    const other = name === "google" ? "voice" : "google";
    const keepOther = dirty(other);
    serviceBusy = name;
    serviceMessage(name, save ? "serviceSaving" : "serviceChecking");
    renderServices();
    try {
      const data = save
        ? await opsFetch("./integrations", "PATCH", { [name]: patch })
        : await opsFetch("./integrations/check", "POST", { service: name });
      if (page !== servicePage) return;
      if (!data?.google || !data?.voice) throw new Error();
      services = data;
      resetService(name);
      if (!keepOther || !editable()) resetService(other);
      if (save) serviceMessage(name, "saved");
      void refreshAudit().catch(() => { auditUnavailable = true; renderAudit(); });
    } catch (error) {
      if (page !== servicePage) return;
      // Never show a raw validation error, which could contain submitted values.
      const key = Object.hasOwn(serviceErrors, error.message) ? serviceErrors[error.message] : "integrationUnavailable";
      if (save) resetService(name);
      serviceMessage(name, key, true);
    } finally {
      if (page === servicePage) {
        serviceBusy = "";
        renderServices();
        if (!save && $(name + "Message").hidden) {
          const result = $(name + "Check");
          if (result.getBoundingClientRect().top < document.querySelector(".topbar").getBoundingClientRect().bottom) {
            result.scrollIntoView({ block: "center" });
          }
        }
      }
    }
  }

  function setupServices() {
    function navigate() {
      const show = location.hash === "#integrations";
      if (show === !$("integrationsPanel").hidden) return;
      if (!show && !serviceBusy && serviceNames.some(dirty) && !confirm(t("servicesDiscard"))) {
        location.hash = "integrations";
        return;
      }
      $("overviewPanel").hidden = show;
      $("integrationsPanel").hidden = !show;
      for (const name of ["overview", "integrations"]) {
        const btn = $(name + "Btn");
        btn.dataset.on = String(name === (show ? "integrations" : "overview"));
        btn.setAttribute("aria-pressed", btn.dataset.on);
      }
      if (show) void loadServices();
      else clearServices();
    }
    $("integrationsBtn").onclick = () => { location.hash = "integrations"; };
    $("overviewBtn").onclick = () => { location.hash = "overview"; };
    $("refreshServices").onclick = () => void loadServices();
    $("importClient").onclick = () => {
      if (editable() && !serviceBusy) $("googleJson").click();
    };
    $("googleJson").onchange = importGoogleClient;
    for (const name of serviceNames) {
      $(name + "Fields").oninput = () => {
        serviceMessage(name);
        serviceButtons(name);
      };
      $(name + "Save").onclick = () => void runService(name, true);
      $(name + "Probe").onclick = () => void runService(name, false);
    }
    window.addEventListener("hashchange", navigate);
    window.addEventListener("pagehide", clearServices);
    window.addEventListener("pageshow", (event) => {
      if (event.persisted && !$("integrationsPanel").hidden) void loadServices();
    });
    navigate();
  }

  document.addEventListener("DOMContentLoaded", () => {
    applyI18n();
    setupServices();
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
