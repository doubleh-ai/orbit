import type { Bi, Cabin } from "./types";

export { CURRENT_VERSION } from "./releaseVersion";

export type ReleaseVisualId =
  | "navi_task_receipt"
  | "photo_queue"
  | "calendar_access"
  | "flight_transfer"
  | "expense_receipt"
  | "push_receipt"
  | "ledger_personal_report"
  | "ledger_entry_split"
  | "trip_tab_layout"
  | "local_chat_draft"
  | "resume_pdf"
  | "phone_trip_navigation"
  | "companion_record_lookup"
  | "debt_repayments"
  | "triage_current_duties"
  | "coop_ai_flights_merge_track"
  | "vault_visibility_toggle"
  | "trip_shared_spine_split_tracks"
  | "convergence_dual_corridor_map"
  | "pwa_offline_vault_pack"
  | "airplane_mode_cold_boot"
  | "connections_orbit_graph"
  | "cross_cabin_network_picker"
  | "trip_coop_vault_memo"
  | "agent_pdf_gdrive_vault"
  | "android_gesture_bar_fusion"
  | "four_device_oppo_push"
  | "ios_scrolledge_compact"
  | "premium_details_pass"
  | "premium_light_motion"
  | "share_sheet_live"
  | "task_detail_two_column"
  | "minimal_geist_skin"
  | "work_linear_workspace"
  | "project_exec_portal"
  | "e2e_hygiene_single_version"
  | "live_wallclock_sync"
  | "work_linear_portal"
  | "universal_trash_30d"
  | "minimal_precision_skin"
  | "ios_swipe_dismiss_clean"
  | "ios26_real_device_102pt"
  | "ledger_collab_multicurrency"
  | "voice_camera_composer"
  | "ios26_simulator_zero_blur"
  | "webkit_solid_topbar"
  | "ios_appshell_polish"
  | "minimal_skin_ios_dock"
  | "web_search_ios_kbd"
  | "mobile_fold_island"
  | "pwa_push_ingest"
  | "clean_companion_triage"
  | "hybrid_arrow_map"
  | "forge_rendered_report"
  | "geo_corridor_map"
  | "schedule_month_zh"
  | "trips_radar_ledger"
  | "copilot_omni_crud"
  | "schedule_drag_ics"
  | "proactive_heartbeat"
  | "smart_booking_llm"
  | "booking_editor"
  | "flight_schedule"
  | "flight_corridor"
  | "editorial_chat"
  | "release_center"
  | "virtual_cursor"
  | "multi_flight_import"
  | "companions_cast"
  | "delegation_portal";

export interface ReleaseFeature {
  id: string;
  tag: Bi;
  title: Bi;
  summary: Bi;
  points: { zh: string[]; en: string[] };
  visual: ReleaseVisualId;
  animated: boolean;
  jumpCabin?: Cabin;
}

export interface ReleaseEntry {
  version: string;
  date: string;
  headline: Bi;
  intro: Bi;
  features: ReleaseFeature[];
}

export const RELEASES: ReleaseEntry[] = [
  {
    version: "v0.24.0",
    date: "2026-12-17",
    headline: { zh: "直接问 Navi，随手切项目", en: "Speak to Navi and switch projects in one tap" },
    intro: { zh: "说完就能得到答复。常用项目保持原位，切回来还能接着看上次的进度。", en: "Get a reply when you finish speaking. Projects stay in place and remember the view you left." },
    features: [
      {
        id: "navi-voice-turns", tag: { zh: "语音", en: "Voice" },
        title: { zh: "说完就问，写入前确认", en: "Talk hands-free and review changes" },
        summary: { zh: "浏览器支持语音识别时，点波形开始对话。试试「打开工作舱」，再问「这个项目还有什么没完成」。", en: "In a supported browser, tap the waveform to start. Ask Navi to open Work, then ask what’s left in the project." },
        points: { zh: ["讲话结束会自动发送。点停止播放就能打断朗读，切到后台会关闭麦克风。", "修改数据前先核对提案。只想写草稿时，点麦克风听写。"], en: ["Finished speech sends automatically. Stop playback to interrupt. Leaving the tab turns off the mic.", "Review proposed changes before applying them. Use the microphone to dictate a draft."] },
        visual: "editorial_chat", animated: false, jumpCabin: "triage",
      },
      {
        id: "steady-projects", tag: { zh: "工作舱", en: "Work" },
        title: { zh: "三个项目，点一下就到", en: "Three projects, one tap away" },
        summary: { zh: "手机和桌面的项目位置保持稳定。各项目分别记住自己的看板、列表或时间线和筛选条件。", en: "Project positions stay stable on desktop and mobile. Each one keeps its board, list or timeline and filters." },
        points: { zh: ["在全部项目中直接推进任务。", "点里程碑旁的铅笔修改名称、说明或日期，关联任务保留。"], en: ["Advance tasks from the combined view.", "Edit milestone details or dates with the pencil. Linked tasks stay put."] },
        visual: "work_linear_workspace", animated: false, jumpCabin: "work",
      },
      {
        id: "navi-review", tag: { zh: "对话", en: "Chat" },
        title: { zh: "接着问图片，找回旧提案", en: "Follow up on images and find earlier proposals" },
        summary: { zh: "Navi 可以回看当前对话中仍可访问的图片。只想新建任务时，说清「先不排时间」即可。", en: "Navi can revisit accessible images from this chat. Ask for a task without scheduling it." },
        points: { zh: ["从「今天」查看原话，放弃尚未执行的提案。", "回执不明时先核对结果，避免重复写入。"], en: ["Open the original request from Today or discard an unexecuted proposal.", "Check uncertain results before retrying a change."] },
        visual: "navi_task_receipt", animated: false, jumpCabin: "triage",
      },
      {
        id: "navi-model-control", tag: { zh: "设置", en: "Settings" },
        title: { zh: "核对实际使用的模型", en: "See which model answered" },
        summary: { zh: "模型与预算支持选择 GPT-6.3 Astra 或跟随系统，流水里可以对照请求型号和网关回报。", en: "Select GPT-6.3 Astra or follow the system setting. Compare requested and reported models in the usage log." },
        points: { zh: ["保留童话原画与形象切换。Google 连接暂不开放，可撤销已有授权。", "管理员可在运维台检查外部服务配置和连通性。"], en: ["Keep the illustrated avatars. New Google connections are paused. Existing access can be revoked.", "Admins can check external service settings and connectivity in Ops."] },
        visual: "companions_cast", animated: false, jumpCabin: "agents",
      },
    ],
  },
  {
    version: "v0.23.0",
    date: "2026-12-17",
    headline: { zh: "和 Navi 接着聊，把事情办完", en: "Pick up where you left off with Navi" },
    intro: { zh: "从工作切到日程，再到出行和账本，Navi 都能接着上文帮你处理。需要确认时，先看清改动再决定。", en: "Keep one conversation across work, schedules, trips and expenses. Review changes that need your approval before they take effect." },
    features: [
      {
        id: "navi-across-areas",
        tag: { zh: "个人助理", en: "Assistant" },
        title: { zh: "一个 Navi，跨页面接着办", en: "One Navi across every page" },
        summary: { zh: "在任务详情里交给 Navi，接着说「明早给它留半小时」。Navi 会核对空档，办完后告诉你实际排在几点。", en: "Hand a task to Navi and ask for half an hour tomorrow morning. Navi checks availability and reports the time actually booked." },
        points: { zh: ["执行结果可以定位查看，支持撤销的操作可从回执撤回。", "OpenAI 默认模型更新为 GPT-6.3 Astra，保留你指定的模型和预算。更换形象也会保留对话。"], en: ["Open the saved item from the receipt and undo supported changes.", "GPT-6.3 Astra is the new OpenAI default. Your overrides and budget stay in place. Changing the avatar keeps your conversations."] },
        visual: "navi_task_receipt", animated: false, jumpCabin: "work",
      },
      {
        id: "navi-composer-recovery",
        tag: { zh: "对话", en: "Chat" },
        title: { zh: "照片并排传，消息接着写", en: "Send photos in parallel and keep typing" },
        summary: { zh: "点加号选照片或文件。缩略图边缘显示进度，红圈表示上传异常，点图重试，点右上角取消。", en: "Add files from the plus menu. Each photo shows its progress around the edge. Tap a red outline to retry or the corner button to cancel." },
        points: { zh: ["大文件分片续传，收到回执前先核对上传结果。", "回复按标题、列表和表格排版。通话被打断时，等你重新开启麦克风。"], en: ["Large uploads resume in chunks and check for an existing receipt before retrying.", "Replies use headings, lists and tables. Interrupted calls wait for you to turn the microphone back on."] },
        visual: "photo_queue", animated: false, jumpCabin: "triage",
      },
      {
        id: "peer-calendar-recovery",
        tag: { zh: "协作", en: "Collaboration" },
        title: { zh: "提议留给正确的人", en: "Keep calendar proposals with the right person" },
        summary: { zh: "在同一标签页收起他人行程，回来时可继续编辑。共享权限变了，先重新选择成员。", en: "Reopen a shared calendar in the same tab to finish a draft. Pick the member again if access changes." },
        points: { zh: ["返回页面时先核对权限，等待期间隐藏旧日程和草稿。", "没收到回执时，原样重试会核对同一份提议，避免重复发送。"], en: ["Previous events and drafts stay hidden while access is checked.", "After a missing receipt, retrying the same proposal checks the original request to prevent duplicates."] },
        visual: "calendar_access", animated: false, jumpCabin: "schedule",
      },
      {
        id: "rebook-and-transfer",
        tag: { zh: "出行", en: "Trips" },
        title: { zh: "改签后再核对接驳时间", en: "Recheck connections after a flight change" },
        summary: { zh: "从选中的改签邮件核对本人航段，检查到达时间是否赶得上接驳。多人同行时，先确认哪些信息属于自己。", en: "Check your flight against a selected rebooking email and see if you can still make your transfer. Confirm which details are yours when traveling together." },
        points: { zh: ["配置 Google 后可选取邮件和表格，先暂存再确认。", "按本人行程整理中英文入境资料，缺失或有歧义的内容留给你核对。"], en: ["Connect Google to stage selected emails and spreadsheet data for review.", "Prepare bilingual arrival details from your itinerary. Missing or ambiguous fields stay open for review."] },
        visual: "flight_transfer", animated: false, jumpCabin: "trips",
      },
      {
        id: "ledger-receipts-and-links",
        tag: { zh: "账本", en: "Ledger" },
        title: { zh: "重试记账前先查回执", en: "Check the receipt before retrying" },
        summary: { zh: "断线后再提交同一笔费用，先检查是否已经保存。付款人和分摊名单有变化时，重新核对后再入账。", en: "After a disconnect, Orbit checks whether the expense was saved. Review changes to the payer or participants before posting." },
        points: { zh: ["整本和个人报表可分别管理分享链接。", "账单分次退款按原单累计折算，平账建议逐笔列出。"], en: ["Manage full-book and personal report links separately.", "Partial refunds use the original purchase for rounding. Settlement suggestions list individual transfers."] },
        visual: "expense_receipt", animated: false, jumpCabin: "ledger",
      },
      {
        id: "device-delivery-status",
        tag: { zh: "提醒", en: "Notifications" },
        title: { zh: "按设备查看通知状态", en: "Check delivery on each device" },
        summary: { zh: "在时区与通知中查看各设备的处理结果，区分浏览器已接受和显示失败。", en: "In Time and notifications, see which browsers accepted a notification and which reported a display failure." },
        points: { zh: ["静默结束或恢复连接后，重新核对提醒是否仍有用。", "跨窗口处理航班变更时，过时的提醒不会覆盖最新进展。"], en: ["After quiet hours or a disconnect, Orbit checks whether reminders still apply.", "Older flight reminders no longer replace newer updates across tabs."] },
        visual: "push_receipt", animated: false, jumpCabin: "agents",
      },
    ],
  },
  {
    version: "v0.22.0",
    date: "2026-12-15",
    headline: { zh: "先记一笔，慢慢算清", en: "Capture the cost now, fill in the details later" },
    intro: { zh: "手头只有大概价格，或拿到小票还没空拆？先记下来，等有空再确认金额和分摊。", en: "Save a rough estimate or a receipt total now. Confirm the amount and split it when you have time." },
    features: [
      {
        id: "expense-stages",
        tag: { zh: "账本", en: "Ledger" },
        title: { zh: "预估、待拆分和实账分开记", en: "Keep estimates separate from actual spending" },
        summary: { zh: "预计车费 80 元，拿到票据后改成 76 元确认入账。预估不计入支出、结算或分享报表。", en: "Estimate a fare at 80, then book the actual 76. Estimates stay out of spending, settlements and shared reports." },
        points: { zh: ["先记总额，分次补齐小票明细。未拆金额随时可见，待分摊的费用暂不结算。", "记账和确认时都能写备注。账本成员能看，分享链接不包含备注。"], en: ["Itemize a total in stages and see what remains. Unallocated costs wait for settlement.", "Add notes as you go. Only book members can see them."] },
        visual: "ledger_entry_split", animated: false, jumpCabin: "ledger",
      },
      {
        id: "statement-details",
        tag: { zh: "报表", en: "Reports" },
        title: { zh: "逐笔核对每个人的分摊", en: "Review each person’s share line by line" },
        summary: { zh: "在账本或同行账本打开「账本报表」，按天、分类、原币和每笔分摊查看整本或个人明细。", en: "Open Ledger reports from a book or a trip to review daily totals, categories, original currencies and each split." },
        points: { zh: ["支持打印和下载长图。分享支出汇总只展示消费和退款。", "结算考虑已付款和退款，重复点击或断线重试不会重复记账。"], en: ["Print or download an image. Shared expense summaries show purchases and refunds only.", "Settlements account for past transfers and refunds and handle repeated submissions."] },
        visual: "ledger_personal_report", animated: false, jumpCabin: "ledger",
      },
      {
        id: "flight-local-time",
        tag: { zh: "日程", en: "Schedule" },
        title: { zh: "起降时间跟票面一致", en: "Flight times match your ticket" },
        summary: { zh: "上海和东京的整点并排对齐，城市名固定在上方。航班按两地当地时间展示起降，并标出时差和时长。", en: "Compare aligned hours under fixed city labels. Flights show local departure and arrival times, the time difference and duration." },
        points: { zh: ["跨夜航班在到达日也能看到。", "追问航班沿用日期和航班号，关闭联网后仍保持离线。"], en: ["Overnight flights appear on the arrival day too.", "Follow-ups keep the flight number, date and your choice to stay offline."] },
        visual: "live_wallclock_sync", animated: true, jumpCabin: "schedule",
      },
      {
        id: "today-reminders",
        tag: { zh: "今天", en: "Today" },
        title: { zh: "一项停滞任务只提醒一次", en: "One reminder per stalled task" },
        summary: { zh: "同一轮停滞只更新天数，保留你的延后或处理结果。点开提醒可以核对原任务。", en: "A reminder updates its day count without losing a snooze or decision. Open it to check the original task." },
        points: { zh: ["重名任务独立显示，聊天提案附上时间。", "晨报中途重启后，只补发仍有效、尚未尝试的渠道。"], en: ["Tasks with matching titles stay distinct. Chat proposals show the time.", "After a restart, briefings resume only on eligible channels that have not been tried."] },
        visual: "triage_current_duties", animated: false, jumpCabin: "triage",
      },
      {
        id: "project-controls",
        tag: { zh: "工作", en: "Work" },
        title: { zh: "项目切换和新建放在一起", en: "Create projects beside the project switcher" },
        summary: { zh: "邀请和分享靠在一起。手机点更多即可打开周报和项目设置。", en: "Invite and share sit together. On phones, open More for the weekly report and project settings." },
        points: { zh: ["周报按当前项目、无所属或全部项目分别汇总。", "在电脑上按 Esc 可以关闭分享窗口。"], en: ["Weekly reports follow the selected project, unassigned tasks or all projects.", "Press Esc to close the share dialog on desktop."] },
        visual: "work_linear_workspace", animated: true, jumpCabin: "work",
      },
      {
        id: "trip-history-recovery",
        tag: { zh: "出行", en: "Trips" },
        title: { zh: "改错行程可以撤销", en: "Undo a change to your itinerary" },
        summary: { zh: "先看历史版本，再决定是否恢复。误删行程的原件暂缺时，可以先找回可用内容。", en: "Preview an earlier version before restoring it. Recover available parts of a deleted trip while a file is missing." },
        points: { zh: ["旧链接和已撤销的协作权限不会恢复。多人改签前会核对旅客与当前版本。", "桌面出行舱的伙伴回到右下角。"], en: ["Old links and revoked access stay disabled. Group changes check the travelers and the latest version.", "Desktop companions are back in the lower-right corner of Trips."] },
        visual: "trip_tab_layout", animated: false, jumpCabin: "trips",
      },
      {
        id: "assistant-share-method",
        tag: { zh: "伙伴", en: "Companions" },
        title: { zh: "把好用的方法分享给朋友", en: "Share a useful method with a friend" },
        summary: { zh: "在聊天里编辑方法，预览并去掉私人内容，再分享给已登录用户。之后可以随时撤回。", en: "Edit a method in chat, remove personal details in preview and share it with signed-in users. Revoke access at any time." },
        points: { zh: ["常用设备可以导出和导入收录草稿及附件。", "聊天确认费用时，其他设备已修改的账目会请你重新核对。"], en: ["Move intake drafts and attachments between trusted devices.", "If an expense changes on another device, chat asks you to review it again."] },
        visual: "local_chat_draft", animated: false, jumpCabin: "agents",
      },
    ],
  },
  {
    version: "v0.21.0",
    date: "2026-12-14",
    headline: { zh: "给每个人一份明白账", en: "A clear statement for everyone" },
    intro: { zh: "一起出行后，可以把整本账发给大家，也可以只给一位朋友看与他有关的收支。", en: "Send everyone the full trip report or give one friend a statement of their own." },
    features: [
      {
        id: "ledger-reports",
        tag: { zh: "账本", en: "Ledger" },
        title: { zh: "选好范围，再分享报表", en: "Choose what to share" },
        summary: { zh: "打开「账本报表」，选整本或个人，核对分类、原币金额、退款和结算后，由账主生成只读链接。", en: "In Ledger reports, choose the book or one person. Review categories, original currencies, refunds and settlements before the owner creates a read-only link." },
        points: { zh: ["拿到链接的人免登录即可查看和打印。分享前可修改称呼，记得检查账本名和账目标题。", "个人报表隐藏其他人的份额。备注和后续变动不会分享，账主可随时撤销链接。"], en: ["Anyone with the link can view and print it. Set display names and check the book and entry titles first.", "Personal reports hide others’ shares. Notes and later changes stay private. The owner can revoke links at any time."] },
        visual: "ledger_personal_report", animated: false, jumpCabin: "ledger",
      },
      {
        id: "expense-editing",
        tag: { zh: "明细", en: "Details" },
        title: { zh: "点开一笔，核对谁付了钱", en: "Open an expense to check who paid" },
        summary: { zh: "查看每人的份额和记账汇率。账主或仍有写入权限的原记账人可以修改普通消费。", en: "Check each share and the exchange rate used. Owners and original authors with write access can edit regular expenses." },
        points: { zh: ["在出行舱或账本修改同一笔，两边同步更新。", "已关联退款的消费、结算和借还记录保留原始明细。"], en: ["Edits in Trips and Ledger stay in sync.", "Expenses with refunds, settlements and loan records keep their original details."] },
        visual: "ledger_entry_split", animated: false, jumpCabin: "ledger",
      },
      {
        id: "trip-tab-layout",
        tag: { zh: "出行", en: "Trips" },
        title: { zh: "切换页签，位置不跳动", en: "Trip tabs stay in place" },
        summary: { zh: "同行人筛选放在页签上方。手机上的行程名称和地址有一整行可用。", en: "Traveler filters sit above the tabs. Trip titles and addresses have room to wrap on phones." },
        points: { zh: ["共享行程也能看清长地址。", "大屏侧栏给伙伴留出位置，方便编辑行程。"], en: ["Long addresses are easier to read in shared itineraries too.", "On larger screens your companion sits in the sidebar, clear of editing controls."] },
        visual: "trip_tab_layout", animated: false, jumpCabin: "trips",
      },
      {
        id: "local-inbox-drafts",
        tag: { zh: "草稿", en: "Drafts" },
        title: { zh: "离开对话，回来接着写", en: "Pick up where you left off" },
        summary: { zh: "在常用设备上，聊天文字和附件自动暂存到本机，也可以从私人收件箱继续。", en: "On trusted devices, text and attachments save locally. Resume the draft from your private inbox." },
        points: { zh: ["保存失败时会提醒你，临时会话不留本机草稿。", "正式收录前仍可核对内容和存放位置。"], en: ["You’ll see a warning if saving fails. Temporary chats leave no saved drafts.", "Review the content and destination before filing."] },
        visual: "local_chat_draft", animated: false, jumpCabin: "triage",
      },
    ],
  },
  {
    version: "v0.20.0",
    date: "2026-12-14",
    headline: { zh: "接着写，接着走", en: "Keep writing, keep moving" },
    intro: { zh: "等伙伴回复时可以写下一条。路上打开出行舱，先看还没走完的行程。", en: "Draft the next message while you wait. Open Trips to see what’s still ahead." },
    features: [
      {
        id: "pending-chat",
        tag: { zh: "聊天", en: "Chat" },
        title: { zh: "发出消息，腾出输入框", en: "A fresh composer after sending" },
        summary: { zh: "发送失败时自动恢复原文。如果你已经在写下一条，保留你刚写的内容。", en: "A failed send restores the original unless you’ve started another draft." },
        points: { zh: ["切换伙伴后，附件和重试留在原对话。", "快捷导入保留原来的目标和共享范围，目标不明时先放进私人收件箱。"], en: ["Attachments and retries stay with their conversation.", "Quick import keeps your destination and sharing choices. Unclear items go to your private inbox."] },
        visual: "editorial_chat", animated: false, jumpCabin: "triage",
      },
      {
        id: "travel-ahead",
        tag: { zh: "出行", en: "Trips" },
        title: { zh: "走过的行程自动收起", en: "Past stops fold away" },
        summary: { zh: "跨夜航班和还在入住的酒店继续显示。展开历史或搜索就能找到之前的安排。", en: "Overnight flights and active hotel stays stay visible. Expand or search past plans." },
        points: { zh: ["按纸卡或 Visit Japan Web 核对日本入境资料，支持英日对照和脱敏打印。", "新增泰国、新加坡入境准备。报备晚点后可先看接驳建议再决定。"], en: ["Review Japanese arrival details in English and Japanese for paper or Visit Japan Web. Print a redacted copy.", "Prepare for Thailand or Singapore. Report a delay to review connection options before making changes."] },
        visual: "phone_trip_navigation", animated: false, jumpCabin: "trips",
      },
      {
        id: "time-that-fits",
        tag: { zh: "今天", en: "Today" },
        title: { zh: "按空档和精力选一件事", en: "One task that fits your energy" },
        summary: { zh: "调整可用时间和精力，看看伙伴为什么推荐这件事。也可以略过。", en: "Set your available time and energy. See why a task fits or skip it." },
        points: { zh: ["问「今天的行程」按时间查看自己的日程和航段。周视图完整显示副时区。", "安排跨时区约会、暂停习惯提醒、核对证件期限。", "核对退款后的分摊，在原对话里改正待记金额。"], en: ["Ask for today’s itinerary to see your own events and flights. Secondary times wrap in week view.", "Plan across time zones, pause habits and check document expiry.", "Check splits after a refund and correct a pending expense in chat."] },
        visual: "triage_current_duties", animated: false, jumpCabin: "triage",
      },
      {
        id: "snow-bear",
        tag: { zh: "伙伴", en: "Companions" },
        title: { zh: "北极熊来接雪花了", en: "Meet the polar bear" },
        summary: { zh: "小熊伸出爪子，看雪花在掌心融化。到伙伴设置里就能预览。", en: "Watch a snowflake melt in a bear’s paw in companion settings." },
        points: { zh: ["手绘版和经典版都有独立头像。", "开启减少动态效果时显示静态原画。"], en: ["Choose the illustrated or classic portrait.", "Reduced motion shows the still artwork."] },
        visual: "companions_cast", animated: false, jumpCabin: "agents",
      },
    ],
  },
  {
    version: "v0.19.0",
    date: "2026-12-13",
    headline: { zh: "会动的伙伴和全新的「今天」", en: "Animated companions and a new Today" },
    intro: { zh: "挑一只喜欢的伙伴，从今天能完成的一件事开始。出行时，聊天草稿和上传进度也能接着用。", en: "Choose a companion and start with one doable task. Pick up drafts and uploads after a connection drops." },
    features: [
      {
        id: "illustrated-companions",
        tag: { zh: "伙伴", en: "Companions" },
        title: { zh: "20 只伙伴，各有小动作", en: "20 companions with distinct gestures" },
        summary: { zh: "蓝金枕着爪子打盹，德文转耳听声，西高地歪头摇尾。到设置里点头像，选好再确认。", en: "Bluegold dozes on her paws, Devon perks up an ear and Westie tilts his head. Tap a portrait in Settings to preview your choice." },
        points: { zh: ["手绘版和经典版可以随时切换，选择保存在这台设备上。", "开启减少动态效果后显示静态原画。"], en: ["Switch between illustrated and classic art on each device.", "Reduced motion keeps the still illustration."] },
        visual: "companions_cast", animated: false, jumpCabin: "agents",
      },
      {
        id: "today-next-action",
        tag: { zh: "今天", en: "Today" },
        title: { zh: "先看眼前最合适的一件事", en: "Start with one task that fits" },
        summary: { zh: "确认事项和后续跟进分开看。可以直接开始专注，或把提醒推迟到专注结束。", en: "See pending decisions separately from follow-ups. Start a focus session or hold reminders until it ends." },
        points: { zh: ["一句话可以同时安排提醒、记账和报备行程。", "从原对话更正或撤销操作，断线后先核对执行结果。"], en: ["Combine a reminder, an expense and a trip update in one message.", "Correct actions in context. Orbit checks for completed work before retrying."] },
        visual: "triage_current_duties", animated: false, jumpCabin: "triage",
      },
      {
        id: "recover-files-and-drafts",
        tag: { zh: "聊天与存根", en: "Chat and vault" },
        title: { zh: "找回草稿，接着传文件", en: "Recover drafts and resume uploads" },
        summary: { zh: "未发出的文字按账号和对话留在本机。传输、识别和保存的进度分开显示。", en: "Unsent text stays on this device for the right account and thread. Uploads show separate transfer, recognition and save steps." },
        points: { zh: ["大于 1 MiB 的文件分块上传，失败后可单独重试。", "24 小时内，在同一浏览器登录原账号，回到原对话或行程，按原选项重选文件即可续传。"], en: ["Files over 1 MiB upload in chunks and can be retried individually.", "Within 24 hours, use the same browser and account to reselect the file with the same options in the original chat or trip."] },
        visual: "resume_pdf", animated: false, jumpCabin: "trips",
      },
      {
        id: "trip-stages-and-check-ins",
        tag: { zh: "出行", en: "Trips" },
        title: { zh: "先看下一程，随时更新进度", en: "See the next trip and check in" },
        summary: { zh: "即将出发的行程排在前面，过去的行程可以展开或搜索。告诉伙伴「我到札幌了」就能报备抵达。", en: "Upcoming trips appear first. Expand or search past trips, and tell your companion when you arrive." },
        points: { zh: ["起降和汇合提醒按当地时间发送，区分预计到达与本人报备。", "按旅客准备入境信息，改签时核对受影响的接驳。"], en: ["Local-time alerts distinguish scheduled arrivals from traveler check-ins.", "Prepare entry details per traveler and review connections after a change."] },
        visual: "phone_trip_navigation", animated: false, jumpCabin: "trips",
      },
      {
        id: "calendar-focus-review",
        tag: { zh: "日程", en: "Schedule" },
        title: { zh: "重排之前先看冲突", en: "Check conflicts before rescheduling" },
        summary: { zh: "日程先展示个人时间线，重叠安排分栏显示。双时区、共享和外部日历可从工具中打开。", en: "The personal timeline separates overlapping events. Open calendar tools for a second time zone, sharing and external calendars." },
        points: { zh: ["排期会检查时间限制和剩余专注时长。", "可以暂停当天的习惯提醒，确认后再顺延私人安排。"], en: ["Planning checks time constraints and available focus time.", "Pause habit reminders for the day and confirm before moving personal plans."] },
        visual: "schedule_month_zh", animated: false, jumpCabin: "schedule",
      },
      {
        id: "private-context-and-receipts",
        tag: { zh: "隐私", en: "Privacy" },
        title: { zh: "决定哪些内容可以记住和分享", en: "Control what gets remembered and shared" },
        summary: { zh: "可设置私人记忆的范围和有效期。快捷导入先存到私人收件箱，分享前可预览内容。", en: "Set the scope and expiry of private memories. Save imports to your private inbox and preview what others will see." },
        points: { zh: ["私聊按会话隔离，附件保留在原对话。", "账本支持关联原单退款，断线重试会核对是否已入账。"], en: ["Private conversations keep their own history and attachments.", "Link refunds to purchases and check for saved entries before retrying."] },
        visual: "vault_visibility_toggle", animated: false, jumpCabin: "agents",
      },
    ],
  },
  {
    version: "v0.18.2",
    date: "2026-12-10",
    headline: { zh: "行程协作与多屏体验", en: "Trip collaboration and responsive navigation" },
    intro: { zh: "查看和分享同行支出汇总，优化日程、行程导航与伙伴形象。", en: "Review and share trip expense summaries, with improved schedule, trip navigation and companion appearances." },
    features: [
      {
        id: "trip-expense-summary",
        tag: { zh: "同行账本", en: "Trip ledger" },
        title: { zh: "每人支出汇总与只读分享", en: "Per-person expenses and read-only sharing" },
        summary: { zh: "查看每人的付款、应分摊和结算建议，并可创建或撤销汇总链接。", en: "See each person's payments, share and settlement, and create or revoke a summary link." },
        points: { zh: ["分享链接展示汇总，不展示逐笔明细。", "汇率和分摊依据行程账本计算。"], en: ["Shared links show summaries without individual expenses.", "Calculations use the trip ledger's rates and allocation."] },
        visual: "trips_radar_ledger", animated: false, jumpCabin: "trips",
      },
      {
        id: "responsive-trip-nav",
        tag: { zh: "多屏", en: "Responsive" },
        title: { zh: "行程与日程导航更顺手", en: "Improved trip and schedule navigation" },
        summary: { zh: "宽屏在页面内切换，窄屏将常用导航放在底部；支持日期拖动和事项编辑。", en: "Navigate within the page on wide screens or from a compact footer on narrow screens; drag dates and edit trip tasks." },
        points: { zh: ["长名称和较多项目通过查找入口管理。", "日程重叠时改善时间块的显示。"], en: ["Browse long names and larger collections through search.", "Overlapping schedule items are easier to read."] },
        visual: "phone_trip_navigation", animated: false, jumpCabin: "trips",
      },
      {
        id: "new-companion-looks",
        tag: { zh: "伙伴", en: "Companions" },
        title: { zh: "新增雪纳瑞和西高地形象", en: "Schnauzer and Westie appearances" },
        summary: { zh: "为现有伙伴选择两种新形象，伙伴和气泡随屏幕尺寸适配。", en: "Choose two new looks for existing companions, with responsive character and bubble sizing." },
        points: { zh: ["新形象使用轻柔的整体浮动。", "已有伙伴分工保持不变。"], en: ["The new looks use a gentle floating motion.", "Existing companion responsibilities remain unchanged."] },
        visual: "companions_cast", animated: false, jumpCabin: "agents",
      },
    ],
  },
  {
    version: "v0.18.1",
    date: "2026-12-10",
    headline: { zh: "手机出行导航与聊天凭证归档", en: "Mobile trip navigation and chat vouchers" },
    intro: { zh: "从手机底栏切换行程视角，直接在凭证网盘上传原件，或从 Roam 对话找回凭证。", en: "Switch trip views from the phone footer, upload originals to the vault, or recover vouchers from your Roam chat." },
    features: [
      {
        id: "phone-trip-navigation",
        tag: { zh: "手机", en: "Mobile" },
        title: { zh: "行程视角和存根放到手机底栏", en: "Trip views and vouchers in the phone footer" },
        summary: { zh: "直板手机可在底部切换总览、存根、备忘、地图和账本，同行人入口就在右侧。", en: "On single-screen phones, the footer opens Overview, Vault, Memos, Map and Ledger, with a traveler picker on the right." },
        points: {
          zh: ["电脑与可识别的折叠屏继续使用页内导航。", "浮动伙伴根据屏幕尺寸自动适配。"],
          en: ["Computers and detected foldables use the in-page navigation.", "The floating companion adapts to the screen size."],
        },
        visual: "phone_trip_navigation",
        animated: false,
        jumpCabin: "trips",
      },
      {
        id: "voucher-sharing-controls",
        tag: { zh: "凭证网盘", en: "Trip vault" },
        title: { zh: "每份凭证都可以单独选谁能看", en: "Choose who can see each voucher" },
        summary: { zh: "上传区改为横排，默认可见性使用并排选项。同批文件可分别选择。", en: "The upload area uses a compact row. Visibility choices appear side by side and can differ for each file in a batch." },
        points: {
          zh: ["上传者可以在归档后调整单份凭证的可见性。", "撤回共享时，同行页面会移除该文件并关闭它的预览。"],
          en: ["Uploaders can change visibility after a voucher is archived.", "Revoking sharing removes the voucher from the companion view and closes its preview."],
        },
        visual: "vault_visibility_toggle",
        animated: false,
        jumpCabin: "trips",
      },
      {
        id: "archive-chat-vouchers",
        tag: { zh: "Roam", en: "Roam" },
        title: { zh: "从聊天归档和找回行程原件", en: "Archive and recover trip originals from chats" },
        summary: { zh: "Roam 识别到机票或酒店确认单后，可按上传时的可见性存入已明确的行程。", en: "Roam can archive recognized flight tickets and hotel confirmations to a confirmed trip with their upload-time visibility." },
        points: {
          zh: ["可用「找回聊天里的凭证」补回本人历史原件。", "行程匹配或可见性不明确时，凭证会留待上传者核对。"],
          en: ["Use Recover chat vouchers to find originals from your own chats.", "The uploader can review vouchers whose destination or visibility needs confirmation."],
        },
        visual: "multi_flight_import",
        animated: true,
        jumpCabin: "trips",
      },
    ],
  },
  {
    version: "v0.18.0",
    date: "2026-12-10",
    headline: {"zh": "伙伴查证、多人行程与还款记账", "en": "Workspace lookups, shared trips and repayments"},
    intro: {"zh": "伙伴可结合当前页面核对记录；多人行程按乘客管理凭证与日期，账本可单独记录还款。", "en": "Companions can check records from the current page. Group trips track vouchers and dates by traveler, and debt ledgers track repayments."},
    features: [
      {
        id: "grounded-companions",
        tag: {"zh": "伙伴", "en": "Companions"},
        title: {"zh": "伙伴可以先查记录再行动", "en": "Companions can look up records before acting"},
        summary: {"zh": "单聊与圆桌可结合当前页面、选中对象和账号权限，查询工作区记录。", "en": "Direct and roundtable chats can look up records for the current page and selection with your account permissions."},
        points: {"zh": ["查询任务、日程或账本时可查看结果来源。", "移动任务前可以核对目标项目，完成后可以撤销。"], "en": ["Inspect the sources returned for tasks, schedules and ledgers.", "Review the destination before moving a task and undo the move afterwards."]},
        visual: "companion_record_lookup",
        animated: false,
        jumpCabin: "agents",
      },
      {
        id: "originals-and-flights",
        tag: {"zh": "出行舱", "en": "Trips"},
        title: {"zh": "一份机票原件可关联多段航班", "en": "One original can cover several flight legs"},
        summary: {"zh": "Roam 可查阅你有权访问的凭证，按乘客和当地日期列出对应航段。", "en": "Roam reads vouchers you can access and identifies flight legs by traveler and local date."},
        points: {"zh": ["在航班卡或按天行程打开同一份原件。", "团期调整保留各自的出发日，顶栏按个人航班当地时间显示出行状态。"], "en": ["Open the same original from a flight card or the day itinerary.", "Group date changes preserve individual departures. The travel status follows your own local flight times."]},
        visual: "multi_flight_import",
        animated: true,
        jumpCabin: "trips",
      },
      {
        id: "voucher-recovery",
        tag: {"zh": "凭证网盘", "en": "Trip vault"},
        title: {"zh": "找回聊天中的原件，逐个文件设置共享", "en": "Recover chat originals and choose who can see each file"},
        summary: {"zh": "可以从自己的历史聊天找回凭证，归档时确认所属行程。", "en": "Recover vouchers from your own chat history and confirm their destination trip."},
        points: {"zh": ["上传时沿用个人默认可见性，每个文件都可以单独选择。", "上传者可以在归档后更新文件的共享状态。"], "en": ["Use your upload default or choose visibility for each file.", "Uploaders can change sharing after a document has been filed."]},
        visual: "vault_visibility_toggle",
        animated: false,
        jumpCabin: "trips",
      },
      {
        id: "stay-address",
        tag: {"zh": "动线地图", "en": "Route map"},
        title: {"zh": "按住宿和活动的实际地址定位", "en": "Locate stays and activities by their address"},
        summary: {"zh": "修改地址后，地图、导航链接和出示卡同步更新。", "en": "Address edits update the route map, navigation links and driver card."},
        points: {"zh": ["支持同一行程中的跨城市地点；遇到同名酒店可指定日期。", "无法确认坐标时保留原址，并提供地图搜索。"], "en": ["Locate stops across cities and identify same-name hotels by date.", "Stops without verified coordinates retain the address for map search."]},
        visual: "hybrid_arrow_map",
        animated: true,
        jumpCabin: "trips",
      },
      {
        id: "stay-controls",
        tag: {"zh": "手机", "en": "Mobile"},
        title: {"zh": "住宿卡右下角可直接编辑和删除", "en": "Edit or delete a stay from its lower-right corner"},
        summary: {"zh": "长地址、同行人标签和多份凭证可以换行，两个操作键始终在同一组。", "en": "Addresses, traveler labels and vouchers can wrap while the two controls stay together."},
        points: {"zh": ["每个按钮的触控区域为 44 × 44 像素。", "伙伴与操作键重叠时会让开。"], "en": ["Each control has a 44 × 44 pixel touch target.", "The companion moves aside when it would cover the controls."]},
        visual: "booking_editor",
        animated: false,
        jumpCabin: "trips",
      },
      {
        id: "repayments",
        tag: {"zh": "账本舱", "en": "Ledgers"},
        title: {"zh": "分别记垫付和还款", "en": "Track advances and repayments separately"},
        summary: {"zh": "欠款账本按双方显示垫付金额、已还金额和未还余额。", "en": "Debt ledgers show advances, repayments and the balance for each pair of participants."},
        points: {"zh": ["可以分次还款，也可以一次结清。", "已有独立共享账本可由所有者逐笔核对并确认转换。"], "en": ["Record a partial repayment or settle the full balance.", "Owners can review entries before converting an existing standalone shared ledger."]},
        visual: "debt_repayments",
        animated: false,
        jumpCabin: "ledger",
      },
    ],
  },
  {
    version: "v0.17.2",
    date: "2026-12-10",
    headline: { zh: "同行票据自动归属与分诊提醒修复", en: "Traveler Assignment and Triage Reminder Fixes" },
    intro: {
      zh: "凭证网盘将机票和车票放到对应同行人的行程，分诊台自动收起失效的巡检卡。",
      en: "The trip vault puts tickets on the right traveler’s itinerary, and Triage closes outdated duty cards.",
    },
    features: [
      {
        id: "vault-ticket-traveler",
        tag: { zh: "出行舱", en: "Trips" },
        title: { zh: "凭证网盘按同行视角导入机票和车票", en: "Trip Vault Imports Tickets Into the Selected Track" },
        summary: {
          zh: "多人行程里的第一张机票也会归到正确的同行人。",
          en: "The first ticket in a group trip is assigned to the right traveler.",
        },
        points: {
          zh: ["切到某位同行人的视角后上传，交通归到这位同行人。", "总览上传默认归上传者，酒店默认全员同行。"],
          en: ["Upload from a traveler’s view to assign transit to that traveler.", "Uploads in All Tracks assign transit to the uploader and keep accommodations shared by default."],
        },
        visual: "trip_shared_spine_split_tracks",
        animated: true,
        jumpCabin: "trips",
      },
      {
        id: "triage-current-reminders",
        tag: { zh: "分诊台", en: "Triage" },
        title: { zh: "自动收起失效的巡检提醒", en: "Outdated Duty Cards Close Automatically" },
        summary: {
          zh: "行程改期或专注建议跨天时，旧卡会退出待确认列表。",
          en: "When trip dates change or a focus suggestion expires overnight, the old card leaves the inbox.",
        },
        points: {
          zh: ["补录酒店后，缺住宿的提醒会在下一次巡检时收起。", "升级时会清理已经失效的待确认卡片。"],
          en: ["The missing-stay card closes on the next check after a hotel is added.", "The update also closes existing cards that have expired."],
        },
        visual: "triage_current_duties",
        animated: false,
        jumpCabin: "triage",
      },
    ],
  },
  {
    version: "v0.17.1",
    date: "2026-12-10",
    headline: {
      zh: "同行协作修复 · 对话录入同伴航班不再丢失 · 个人行程一键合并为支线 · 凭证可选共享或仅自己可见",
      en: "Co-op Fixes · Companion Flights From Chat Now Land · 1-Tap Merge of a Personal Trip Into the Shared Trip · Shared or Private Vouchers",
    },
    intro: {
      zh: "修复同行人用 Roam 录入自己航班时「提示确认却没有确认卡、实际未写入」的问题；新增把加入共享行程前已单独建好的个人行程一键合并为个人支线；行程凭证默认对全部同行人共享，并支持单份设为仅自己可见。",
      en: "Fixes companions' chat-imported flights that promised a confirmation card but never wrote anything, adds a 1-tap merge of a personal trip into the shared trip as a personal track, and makes trip vouchers shared by default with a per-file private option.",
    },
    features: [
      {
        id: "coop-ai-flights-merge",
        tag: { zh: "对话录入 · 行程合并", en: "Chat Import · Trip Merge" },
        title: {
          zh: "同伴航班对话录入正常出确认卡并自动归属本人 · 个人行程一键合并进共享行程",
          en: "Companion Flights From Chat Show a Confirm Card & Land on Their Own Track · 1-Tap Merge of Personal Trips",
        },
        summary: {
          zh: "开启联网时对话录入也会生成确认卡，确认后航班自动标记为录入者（或指定同伴）的个人支线；独立创建的个人行程可直接合并进共享行程。",
          en: "Chat imports now produce a confirmation card even with web search on; approved flights are tagged to the requester or named companion, and separate personal trips can be merged into the shared trip.",
        },
        points: {
          zh: [
            "修复确认卡丢失：此前开启「联网」后 Roam 的回复会被当作只读问答，导致航班草稿被丢弃；现在只要指令包含添加、录入、导入等意图，确认卡都会正常出现。",
            "航班自动归属同行人：多人行程中用对话录入的航班默认归属录入者本人，也可说「帮我添加 B 的机票」自动归到对应同伴，不会占用其他人的个人日程。",
            "个人行程一键合并：若你在加入共享行程前已经自己建了一份日期重叠的行程，出行舱会弹出提示，一键把航班、酒店、活动、凭证、待办与备忘合并过去，按日期自动对齐天数，重复航班自动跳过，原行程进入垃圾站可恢复。",
          ],
          en: [
            "Confirm card no longer dropped: web-search turns were treated as read-only answers so flight drafts were discarded; any add/import/record request now shows the confirmation card.",
            "Flights auto-assigned to the right traveler: chat-imported flights default to the requester in multi-traveler trips, or to a named companion, without polluting others' personal calendars.",
            "1-tap personal trip merge: if you created an overlapping trip before joining the shared one, a banner lets you merge flights, stays, activities, vouchers, todos and memo, aligned by date with duplicates skipped; the original goes to Trash.",
          ],
        },
        visual: "coop_ai_flights_merge_track",
        animated: true,
        jumpCabin: "trips",
      },
      {
        id: "vault-visibility-toggle",
        tag: { zh: "凭证共享 · 隐私开关", en: "Shared Vault · Privacy" },
        title: {
          zh: "行程凭证默认全员共享 · 单份一键设为仅自己可见",
          en: "Trip Vouchers Shared by Default · Per-File Private Toggle",
        },
        summary: {
          zh: "同行人上传的机票、酒店单等凭证默认全员可查阅；护照、保单等敏感文件可在上传时或事后由上传者设为仅自己可见。",
          en: "Vouchers uploaded by any traveler are visible to everyone by default; sensitive files like passports can be made private by the uploader, at upload time or later.",
        },
        points: {
          zh: [
            "每份凭证标注「同行共享」或「仅自己可见」，上传者可随时切换。",
            "上传区新增「上传后仅自己可见」开关。",
            "仅自己可见的文件对其他成员、免注册同行链接与行程卡片关联均不可见，直接访问文件地址也会被拒绝。",
          ],
          en: [
            "Every voucher shows a Shared or Only-me badge, switchable by its uploader.",
            "The upload area adds an Upload as private switch.",
            "Private files are hidden from other members, the zero-signup co-op link, and itinerary stub chips; direct file URLs are refused too.",
          ],
        },
        visual: "vault_visibility_toggle",
        animated: false,
        jumpCabin: "trips",
      },
    ],
  },
  {
    version: "v0.17.0",
    date: "2026-12-09",
    headline: {
      zh: "多人同行「共行主干 + 个人分流支线」· 异地航班独立规划与酒店连住共享 · 机场汇合与分流提醒 · 公共必带与个人行李双层清单",
      en: "Multi-Traveler Shared Spine & Personal Tracks · Split Flights + Shared Multi-Night Hotels · Airport Convergence Hints · Shared & Personal Packing Lists",
    },
    intro: {
      zh: "针对结伴出游中「去往同一目的地、中途共住同一家酒店，但往返航班与出发城市不尽相同」的真实场景，出行舱全新推出「共行主干 + 个人分流支线」架构：无需拆分行程，也无需旅伴先注册账号，即可在同一趟行程下按成员视角独立规划各自的机票车票、共享多晚连住酒店，自动推算机场落地汇合等待时长与返程分流时刻，并将行前准备清单升级为「公共必带 + 个人行李」双层协作模式。",
      en: "Built for real-world group trips where companions share hotels and activities at the destination while flying in from different cities or times: plan individual flight tracks alongside a shared stay spine inside one trip (even for external companions without an Orbit account), get automatic airport convergence & split-departure hints, and collaborate with a dual-layer Shared Gear + Personal Luggage packing checklist.",
    },
    features: [
      {
        id: "shared-spine-personal-tracks",
        tag: { zh: "共行主干 · 个人支线", en: "Shared Spine · Personal Tracks" },
        title: {
          zh: "顶部成员视角切换条 · 未注册旅伴一键开启支线 · 多晚酒店连住横幅 · 双层行前清单",
          en: "Traveler View Switcher · Zero-Signup Companion Tracks · Multi-Night Stay Banners · Dual Packing Checklist",
        },
        summary: {
          zh: "在「全部总览」「只看我」与「只看旅伴」之间一键切换：切入任一成员视角即可专注为其单独导入机票或核对动线，同时完整保留全员共住酒店与公共活动。",
          en: "Switch seamlessly between All Tracks, My Track, and any companion's track to import or audit individual flights while keeping shared hotels and group activities intact.",
        },
        points: {
          zh: [
            "成员视角切换与免注册旅伴支线：支持从联络舱一键点选好友，或直接输入未注册旅伴称呼开启专属视角；切换至某人视角导入订单时，机票默认归属该成员，酒店与活动默认全员同行。",
            "多晚连住酒店跨天展示：酒店节点支持设置入住与退房天数（或从确认单自动识别连住晚数），在按天行程的每一晚自动置顶「今晚住宿（第 X/Y 晚）」横幅及退房日晨间提醒。",
            "按天时间线全要素补齐：完整展示起降时间区间、航班号/确认码徽标、成员彩色归属胶囊与一键打开 PDF 凭证存根按钮，同行双方均可看到完整清晰的每日动线。",
            "公共必带与个人行李双层清单：彻底解决多人共享行程下的清单可见性割裂——「公共必带」全员可见、共同勾选与认领，「我的个人行李」支持每位成员各自智能生成专属穿衣与证件清单。",
          ],
          en: [
            "Traveler View Switcher & external companion tracks: Pick a friend from Connections or type any companion's name without requiring signup; importing while viewing a track pre-assigns flights to that traveler while keeping stays shared.",
            "Multi-night hotel stay spans: Set check-in and check-out days (or auto-detect nights from hotel vouchers) to render Tonight's Stay banners across every covered night plus check-out morning cues.",
            "Complete day-by-day timeline rows: Displays full departure–arrival time ranges, flight/booking badges, color-coded traveler pills, and 1-tap PDF voucher stub buttons for every member.",
            "Shared Gear + Personal Luggage packing lists: Shared group gear is visible and checkable by all trip members, while each traveler can independently run Smart Packing for their own private luggage.",
          ],
        },
        visual: "trip_shared_spine_split_tracks",
        animated: true,
        jumpCabin: "trips",
      },
      {
        id: "convergence-radar-dual-corridor-map",
        tag: { zh: "自动汇合 · 双色航线", en: "Convergence · Dual-Track Map" },
        title: {
          zh: "异地航班落地自动汇合与返程分流提示 · 按人独立查漏补缺雷达 · 双色飞行走廊与个人日程隔离",
          en: "Airport Convergence & Split-Departure Hints · Per-Traveler Gap Radar · Multi-Color Flight Map & Calendar Isolation",
        },
        summary: {
          zh: "当两位旅伴从不同城市飞抵同一机场或同城时，系统自动计算先后落地顺序与等待时长；行前雷达按每人各自航线独立核验转机衔接与返程缺口，互不干扰。",
          en: "Automatically computes arrival order and meetup wait times when companions fly in on separate flights, audits connections and missing return legs per traveler, and isolates personal calendars.",
        },
        points: {
          zh: [
            "机场落地汇合与返程分流卡片：同日不同航班飞抵目的地时，自动在按天行程生成「汇合点」提示卡（标注谁先落地、相差多少分钟及随后共住酒店）；返程各自飞往不同城市时自动生成「分流点」提醒。",
            "按人独立核验的行前雷达：转机衔接紧迫度与缺返程机票提醒按每位成员的有效航线独立计算，既不会因同伴同日异地航班产生误报，也能精准提示哪位成员尚未录入返程交通。",
            "多轨彩色飞行走廊地图：路线与地图支持双色/多色弧线同时呈现全员各自的飞行走廊与目的地汇合点，切换单人视角时地图自动聚焦并重算该成员专属航线视野。",
            "个人日程与时区纯净隔离：日程与时区舱以及跨时区跳变提醒仅投射「全员同行」与包含你本人的航班及活动，旅伴单独搭乘的航班不会污染你的个人日历或触发专注块误冲突。",
          ],
          en: [
            "Automatic meetup & split-departure cards: Renders Convergence banners on arrival days showing who lands first, wait minutes, and shared hotel check-in, plus Split banners when flying home separately.",
            "Per-traveler radar & transfer checks: Evaluates tight connections and missing return tickets along each traveler's own track—preventing false cross-traveler warnings while pinpointing who still needs a return flight.",
            "Multi-color flight corridor map: Draws color-coded flight arcs for each traveler converging on the destination in All Tracks view, and re-centers the bounding box when filtering to a single traveler.",
            "Personal calendar & timezone isolation: Schedule & Timezone blocks and flight timezone-jump banners only project shared items plus your own track so a friend's flight never blocks your focus calendar.",
          ],
        },
        visual: "convergence_dual_corridor_map",
        animated: true,
        jumpCabin: "trips",
      },
    ],
  },
  {
    version: "v0.16.0",
    date: "2026-12-09",
    headline: {
      zh: "PWA 全离线随身缓存引擎 · 已下载/预览 PDF 与照片断网秒开 · 一键离线打包整趟行程 · 飞行模式冷启动无感进入",
      en: "PWA Full Offline Vault Engine · Instant Offline PDF & Photo Viewing · 1-Click Whole-Trip Offline Pack · Airplane-Mode Cold Boot",
    },
    intro: {
      zh: "为桌面与手机 PWA 引入持久双层离线缓存引擎：任何在线上传、预览或下载过的机票酒店 PDF 与图片存根均自动持久保存在本机沙盒中，日常版本升级也不会丢失；支持在出行舱或 PWA 中心一键离线打包整趟行程（含日程、路线图、待办、门锁备忘录与全部 PDF/图片原件），在飞机飞行模式、高铁隧道或境外无信号时冷启动应用依然可完整浏览全舱数据与原件，并在退出登录时自动安全擦除。",
      en: "Introduces a dual-bucket persistent PWA offline engine: every uploaded, previewed, or downloaded flight/hotel PDF and photo is cached locally across app updates; pack an entire trip (itinerary, route map, todos, door-code memo, and all PDF/image stubs) in one tap, cold-boot Orbit in Airplane Mode without getting kicked to login, and automatically wipe local caches upon sign-out.",
    },
    features: [
      {
        id: "pwa-offline-pdf-vault-pack",
        tag: { zh: "离线 PDF · 随身行程包", en: "Offline PDFs · Trip Pack" },
        title: {
          zh: "PDF 与图片凭证自动持久缓存 · 一键离线保存整趟行程 · 跨版本保留与本机空间管理",
          en: "Automatic Persistent PDF & Photo Caching · 1-Click Whole-Trip Offline Pack · Local Storage Manager",
        },
        summary: {
          zh: "无论是刚上传的电子客票 PDF、在线点开预览过的酒店确认单，还是点击「离线缓存本行程」打包的整套出行资料，均存入独立持久文件桶，断网下也能直接内嵌预览、下载原件或调起系统分享。",
          en: "Uploaded, previewed, or batch-packed trip PDFs and photos live in a dedicated persistent Cache Storage bucket for instant offline Blob preview, file download, and native OS share sheet access.",
        },
        points: {
          zh: [
            "上传/预览/下载即自动离线就绪：在出行舱凭证网盘、订单智能识别或对话舱中上传与预览过的任意 PDF 及照片，自动写入本机 orbit-offline-files-v1 持久桶，卡片实时点亮「本机已缓存」绿色标识。",
            "一键离线打包整趟行程：出行舱总览顶栏与凭证网盘新增「离线缓存本行程」按钮，一键将日程时间线、双模路线图、未完成清单、共享备忘录及该行程下所有 PDF/图片存根同步至本机。",
            "本地 Blob 零网络秒开预览与原生分享：预览弹窗直接从本机缓存构建内存流渲染 PDF 与高清图片，飞行模式下不仅能直接查看与下载原件，在 iPhone 与安卓上还可一键唤起系统原生全屏预览或隔空投送。",
            "跨版本持久保留与退出安全擦除：应用外壳升级至新版本时完整保留已下载的离线文件；在六席伙伴 PWA 中心可随时查看本机缓存份数与占用体积、一键缓存全部行程或释放空间，退出登录时自动彻底清空以保护隐私。",
          ],
          en: [
            "Auto-cached on upload, preview, or download: Every PDF and image you upload or open in Trip Vault, Booking Import, or Copilot Chat is persisted to orbit-offline-files-v1 with a live Cached Offline badge.",
            "1-click whole-trip offline pack: Tap Save Trip Offline in the Trip header or Stub Vault to bundle the itinerary, route map, unfinished todos, shared memo, and every PDF/photo voucher onto your device.",
            "Zero-network Blob viewer & native OS share: The voucher preview modal renders directly from local Blob memory so viewing, downloading, and iOS/Android native share/Quick Look work seamlessly in Airplane Mode.",
            "Survives app updates & wipes on sign-out: App shell updates never evict your offline files; inspect cached count & MB usage in PWA Center, cache all trips at once, or clear files — with automatic privacy wipe on logout.",
          ],
        },
        visual: "pwa_offline_vault_pack",
        animated: true,
        jumpCabin: "trips",
      },
      {
        id: "airplane-mode-workspace-cold-boot",
        tag: { zh: "飞行模式 · 离线冷启动", en: "Airplane Mode · Cold Boot" },
        title: {
          zh: "飞行模式冷启动直入工作区 · 全舱位只读快照回退 · 恢复联网自动无感重连",
          en: "Airplane-Mode Cold Boot Straight Into Workspace · All-Cabin Snapshot Fallback · Automatic Reconnect",
        },
        summary: {
          zh: "彻底解决传统网页应用断网刷新即白屏或误退回登录页的痛点：离线冷启动桌面图标即可直接进入上次同步的完整工作区，自由切换八大舱位查阅资料。",
          en: "Eliminates blank screens and accidental sign-outs when opening the PWA without signal: cold-launch straight into your last synced workspace and browse all eight cabins offline.",
        },
        points: {
          zh: [
            "断网冷启动免踢出登录：Service Worker 在安装阶段预缓存完整前端构建产物，并同步维护会话与工作区快照；飞行模式或无信号冷启动应用时直入主界面，仅在联网服务器明确返回会话过期时才退回登录。",
            "八大舱位与同行共享页全面可读：分诊台、日程与时区（日/周/月）、工作舱、出行舱（含天气雷达、路线图、待办与备忘）、账本舱、生活舱、联络舱及曾打开过的免注册同行链接均支持离线回退浏览。",
            "离线状态感知与联网自动恢复：无网络或读取本地快照时顶栏自动提示「离线模式」并暂停后台长连接轮询以节省电量；一旦飞机落地恢复信号，自动无感刷新最新云端状态。",
          ],
          en: [
            "Cold-start offline without sign-out: Service Worker precaches hashed app bundles alongside session and state snapshots so launching Orbit with zero signal opens your workspace immediately.",
            "All 8 cabins & visited co-op links readable offline: Browse Triage, Schedule (day/week/month), Work, Trips (radar, route map, todos, memo), Ledgers, Life, Connections, and previously opened co-op links offline.",
            "Battery-friendly offline awareness & auto-sync: Displays a clear Offline badge in the topbar while pausing background SSE/push polling, then silently resyncs the moment connectivity returns.",
          ],
        },
        visual: "airplane_mode_cold_boot",
        animated: true,
        jumpCabin: "agents",
      },
    ],
  },
  {
    version: "v0.15.0",
    date: "2026-12-09",
    headline: {
      zh: "全新独立「联络舱」 · 平台双向好友与专属加友链接 · 外部关系网档案自动升级 · 同心星轨图谱与跨舱快捷选人",
      en: "New Connections Cabin · Bidirectional Orbit Friends & Personal Invite Links · External Network Profiles · Concentric Orbit Map & Cross-Cabin Picker",
    },
    intro: {
      zh: "正式推出独立一级舱位「联络舱」：既支持平台内成员双向加好友、分诊台一键审批与专属加友链接（支持附带单次注册码邀请新朋友），也能把尚未注册的家人、同行旅伴与外部合作伙伴沉淀进关系网档案；内置名录卡片与同心星轨图谱双视图，并将快捷选人器与未注册账号智能引导打通至出行舱、账本舱、工作舱与日程授权。",
      en: "Introduces Connections as a dedicated cabin combining bidirectional Orbit friendships, Triage approval cards, and personal friend links (with optional single-use signup invite bundles) alongside rich external relationship profiles that auto-upgrade when contacts join Orbit — complete with an interactive Concentric Orbit Map and 1-tap person pickers across Trips, Ledgers, Work, and Schedule.",
    },
    features: [
      {
        id: "connections-cabin-orbit-map",
        tag: { zh: "联络舱 · 星轨图谱", en: "Connections · Orbit Map" },
        title: {
          zh: "平台双向好友 + 外部关系网双轨沉淀 · 专属加友链接与注册邀请包 · 同心星轨图谱",
          en: "Bidirectional Orbit Friends + External Relationship Profiles · Personal Friend Links · Concentric Orbit Map",
        },
        summary: {
          zh: "在一个清爽克制的联络中心同时管理平台好友与尚未注册的外部关系人，实时查看各方当地城市时钟与昼夜节律，并通过三层同心星轨直观俯瞰核心家人、挚友旅伴与外部协作网。",
          en: "Manage both Orbit friends and non-registered external contacts in one calm directory with live local clocks, timezone rhythm dots, and an interactive 3-ring Concentric Orbit Map.",
        },
        points: {
          zh: [
            "双向好友申请与分诊台联动：支持输入用户名（自动兼容带 @ 前缀）发送好友申请，对方可在分诊台待确认卡片或联络舱顶部一键接受连接；反向待处理申请自动双向合并通过。",
            "专属加友链接与单次注册码邀请包：每位用户拥有可随时开关或重置的 /?friend= 专属链接，实例管理员更可一键生成附带 14 天单次注册码的组合邀请链接，新朋友点开即可完成注册并自动成为好友。",
            "外部关系网档案与无感绑定升级：为未注册的家人、向导或合作方记录圈层（核心家人 / 挚友 / 旅伴 / 同事协作 / 外部伙伴）、常驻时区、联络渠道、纪念日与同行偏好；删除支持 30 天垃圾站撤回，且对方日后通过绑定链接或同名 @账号加入时自动原地升级为平台好友。",
            "名录视图与同心星轨图谱双模式：支持按成员类型、五大圈层与关键词检索，切换至星轨图谱即可按内轨、中轨、外轨交互点选任意联系人查看实时时差与档案详情。",
          ],
          en: [
            "Bidirectional friend requests & Triage cards: Send requests by username (with or without leading @); recipients can accept directly from Triage or Connections, with automatic mutual acceptance on reverse requests.",
            "Personal friend links & signup invite bundles: Share a toggleable, rotatable /?friend= link for 1-click connection, or bundle a single-use 14-day signup code so newcomers register and connect in one flow.",
            "External relationship profiles with seamless upgrade: Store circle, timezone, role, contact hints, key dates, and travel/dietary preferences for non-Orbit contacts with 30-day Trash protection — automatically merging when they join Orbit.",
            "Directory Cards & Concentric Orbit Map: Filter across 5 relationship circles or switch to the interactive SVG Orbit Map plotting inner, mid, and outer rings around your home timezone.",
          ],
        },
        visual: "connections_orbit_graph",
        animated: true,
        jumpCabin: "connections",
      },
      {
        id: "cross-cabin-picker-fallback",
        tag: { zh: "跨舱选人 · 智能兜底", en: "Cross-Cabin Picker" },
        title: {
          zh: "出行舱 / 账本舱 / 工作舱 / 日程跨舱一键选人 · 未注册 @账号一键转存外部关系网并开启同行链接",
          en: "1-Tap Person Picker Across Trips, Ledgers, Work & Schedule · Smart External Fallback for Unregistered @Handles",
        },
        summary: {
          zh: "联络舱沉淀的好友与外部成员可直接服务于所有协作场景；在多人行程共享或项目邀请中输入尚未注册的 @账号时，不再弹出笼统报错，而是提供一键存入关系网并复制免注册同行链接的顺滑闭环。",
          en: "Connections feeds directly into every collaboration modal, replacing generic user-not-found errors with a 1-click path to save external contacts and copy zero-signup co-op links.",
        },
        points: {
          zh: [
            "联络舱卡片一键投送全平台：在任意联系人卡片上点击「拉入行程」「拉入账本」或「对齐时区」，即可将对方直接加入当前出行协作、添加为多币种分账参与人，或切换副时区查看日程重叠窗。",
            "四大协作舱位内置快捷点选条：出行舱多人共享弹窗、账本舱参与人管理、工作舱项目成员邀请以及日程委托授权下拉框均自动展示联络舱好友与外部成员气泡，一点即入。",
            "未注册 @账号智能引导卡：在出行舱或工作舱邀请尚未注册的 @用户名时，自动呈现内联引导卡，支持一键将其存入联络舱外部关系网并自动开启、复制免注册同行共享链接。",
            "全端导航自适应排布：桌面端与折叠屏展开态左侧栏新增独立「联络舱」入口与待处理申请角标；手机窄屏保持底部 6 栏黄金间距，并通过右上角快捷菜单与 Cmd+K 全局搜索随时直达。",
          ],
          en: [
            "1-click cross-cabin dispatch from Connections: Add any friend or external contact straight into an active trip, add them as a multi-currency ledger participant, or align your secondary timezone to their city.",
            "Embedded quick-pick chips across cabins: Trip Co-op Share, Ledger Participants, Work Project Invites, and Schedule Delegation prioritize your Connections directory for 1-tap selection.",
            "Smart fallback for unregistered @handles: Typing an unregistered @username in Trip or Work invites now offers a 1-click inline card to save them to your External Network and copy a zero-signup co-op link.",
            "Adaptive 4-device navigation: Dedicated Connections rail item with pending request badge on desktop & unfolded foldables, while mobile preserves its clean 6-tab bottom dock with topbar menu & Cmd+K access.",
          ],
        },
        visual: "cross_cabin_network_picker",
        animated: true,
        jumpCabin: "trips",
      },
    ],
  },
  {
    version: "v0.14.0",
    date: "2026-12-09",
    headline: {
      zh: "出行舱多人同行共享中心 · 对话与网盘 PDF/照片自动入舱留存 · Google Drive 云备份 · 待办与共享备忘录",
      en: "Multi-Person Trip Co-op Hub · Agent PDF/Photo Extraction & Stub Vault · Google Drive Sync · Todos & Shared Memo",
    },
    intro: {
      zh: "将出行舱全面升级为多人同行协作工作台：支持将机票酒店 PDF 或照片直接发给对话伙伴或拖入凭证网盘，自动解析行程并永久留存原件存根；提供本地高速直连预览 + 按需接入 Google Drive 双写备份；内置免注册同行共享链接、未完成事件清单与 Markdown 共享备忘录。",
      en: "Upgrades Trips into a full multi-person travel collaboration hub: send flight/hotel PDFs or photos to Agent chat or drop them into the Stub Vault to auto-extract bookings while archiving original files; combines fast local previews with optional Google Drive backup, zero-signup companion co-editing links, unfinished trip todos, and a shared Markdown memo pad.",
    },
    features: [
      {
        id: "agent-pdf-stub-gdrive-vault",
        tag: { zh: "PDF 识别 · 凭证网盘", en: "PDF Parse · Stub Vault" },
        title: {
          zh: "对话与出行舱直传 PDF / 照片自动转行程 · 行程凭证网盘存根 · 按需接入 Google Drive 备份",
          en: "Direct PDF & Photo Extraction in Chat & Trips · Voucher Stub Vault · Optional Google Drive Sync",
        },
        summary: {
          zh: "机票电子客票 PDF、酒店确认单或门票截图直接发给 Roam 或拖入凭证网盘，既把关键信息结构化写入行程日程，又将原文件关联到对应航班/酒店卡片充当随身网盘存根。",
          en: "Send airline e-ticket PDFs, hotel confirmations, or ticket screenshots to Roam or drop them into the Stub Vault to populate itinerary cards and link the original file right onto each flight or stay.",
        },
        points: {
          zh: [
            "对话舱与智能导入原生支持 PDF（<= 12–15 MB）与图片（PNG / JPEG / WebP）：内置中英文 PDF 矢量文本（/FlateDecode + /ToUnicode CMap）与扫描件内嵌图像双路提取，确认入舱后自动归档至「凭证网盘」并在航班/住宿卡生成一键「凭证存根」预览芯片",
            "出行舱新增「凭证网盘」子页：支持拖拽批量上传、按类别筛选（机票航班 / 铁路车票 / 酒店住宿 / 门票预约 / 签证保险 / 票据小票）、浏览器内嵌 PDF / 高清原图预览、原件下载及 30 天垃圾站防误删恢复",
            "本机高速空间监测 + 可选 Google Drive 云端备份：实时展示服务器剩余可用空间（GB），支持通过 OAuth2 刷新令牌或 Access Token 绑定指定 Google Drive 目录，实现一键批量或上传即自动双写同步",
          ],
          en: [
            "Native PDF (<= 12–15 MB) and image (PNG / JPEG / WebP) support in Copilot Chat & Smart Import: extracts text from CJK/ASCII /ToUnicode PDFs or embedded scans, proposes structured itinerary items, and links a 1-tap Voucher Stub preview chip directly onto flight and hotel cards",
            "Dedicated Stub Vault tab in Trips: drag-and-drop multi-file upload with auto-extraction toggle, category filters (Flights, Trains, Stays, Tickets, Visa/Insurance, Receipts), inline PDF & image viewer, original download, and 30-day Trash recovery",
            "Live server disk telemetry + optional Google Drive connector: displays real-time server free GB alongside an OAuth2 Refresh Token / Access Token Google Drive uploader for 1-click batch or automatic cloud mirroring",
          ],
        },
        visual: "agent_pdf_gdrive_vault",
        animated: true,
        jumpCabin: "trips",
      },
      {
        id: "trip-coop-todos-memo",
        tag: { zh: "多人共享 · 备忘待办", en: "Co-op Link · Todos & Memo" },
        title: {
          zh: "免注册同行共享链接 + 平台成员邀请 · 未完成事件阶段清单 · Markdown 共享备忘录",
          en: "Zero-Signup Companion Co-op Link + Member Invites · Staged Unfinished Todos · Shared Markdown Memo",
        },
        summary: {
          zh: "一条链接发到微信群，旅伴无需注册账号即可输入昵称共同上传机酒 PDF、核对日程、勾选未完成待办与编辑出行备忘录；支持切换只读/共编模式与口令锁。",
          en: "Share one link in your group chat so companions can view the itinerary, upload PDF/photo stubs, check off open tasks, and co-edit the trip memo without creating an account — with read/write & passcode controls.",
        },
        points: {
          zh: [
            "双模多人协作（「免注册链接共编」+「平台账号邀请」）：发起人可自由开关链接、切换「同行共编 / 仅只读查看」、设置 4 位以上访问口令、按需勾选是否开放凭证存根与备忘录，并可联动打开同行分账本",
            "新增「待办与备忘」子页 — 未完成事件清单：按「行前准备 / 待订票务 / 旅途待办 / 返程收尾」四阶段归类未办事项，支持指派同行负责人、勾选完成进度与垃圾站恢复",
            "本次出行共享备忘录：支持标题、列表、代码块、引用与外链的轻量 Markdown 渲染与实时共编，适合集中存放门锁密码、集合地点、紧急联络与退税须知，也可让对话伙伴直接代写更新",
          ],
          en: [
            "Dual collaboration modes (Zero-signup `/?trip_coop=` link + Orbit member invites): toggle co-edit vs read-only permissions, optional 4+ char passcode lock, granular Vault/Memo visibility switches, and direct jump to the linked shared ledger",
            "Unfinished Trip Todos board: organizes open action items across Pre-trip, To-book, On-trip, and Return stages with companion assignees, live completion counter, and 30-day Trash protection",
            "Shared Trip Memo Pad: clean Markdown rendering and collaborative editing for door codes, Wi-Fi, meetup points, and travel notes — also writable directly via Agent chat actions",
          ],
        },
        visual: "trip_coop_vault_memo",
        animated: true,
        jumpCabin: "trips",
      },
    ],
  },
  {
    version: "v0.13.1",
    date: "2026-12-09",
    headline: {
      zh: "安卓 / 折叠屏底部手势导航条同色零接缝融合 · 动态 Manifest 主题色同步",
      en: "Android & Foldable Bottom Gesture Bar Seamless Color Fusion · Dynamic Theme Manifest",
    },
    intro: {
      zh: "针对安卓 / ColorOS 独立桌面模式（WebAPK / WebappActivity）底部系统手势条不跟随 <meta name='theme-color'>、且省略 theme_color 时保留旧绿色底栏的底层机制，升级服务端实时动态 /manifest.webmanifest 与安卓同色底栏融合。",
      en: "Solves Android / ColorOS standalone WebAPK bottom gesture navigation bar retaining legacy green colors by serving a live cookie-synced /manifest.webmanifest with exact theme_color & background_color parity and fusing the Android bottom dock plane.",
    },
    features: [
      {
        id: "android-gesture-bar-fusion",
        tag: { zh: "底栏零色差融合", en: "Bottom Bar Fusion" },
        title: {
          zh: "动态 /manifest.webmanifest 实时返回当前深浅色与皮肤底色 · 安卓外屏与内屏底边一体贴合",
          en: "Dynamic Cookie-Synced /manifest.webmanifest & Seamless Android Bottom Dock Plane",
        },
        summary: {
          zh: "无论使用经典灵动深色（#131917）、简约石墨深色（#101114）还是浅色纸感模式，服务端都会按当前设备皮肤实时返回同色 theme_color，消除底部绿条断层。",
          en: "Whether in Companion Dark (#131917), Minimal Graphite Dark (#101114), or light modes, the server dynamically returns exact matching theme_color and background_color values so the OS gesture bar blends invisibly.",
        },
        points: {
          zh: [
            "服务端动态 `/manifest.webmanifest`（`Cache-Control: no-store` + `crossorigin=\"use-credentials\"`）：结合前端实时写入的 `orbit_ui_bg` Cookie 与账号皮肤配置，精准输出当前界面的 `theme_color` 与 `background_color`，并从 Service Worker 离线壳缓存中剥离旧静态清单",
            "安卓外屏与展开内屏底边零色差：为 `html[data-platform=\"android\"] .bottom-dock` 对齐同一 `var(--bg)` 底色，使外屏底部六舱导航栏、展开内屏主画布与 ColorOS 底部系统手势条融为同一深色平面",
            "兼容 Chrome 110+ User-Agent 缩减策略：新增 `Accept-CH: Sec-CH-UA-Model` 协商头解析，即使浏览器将 UA 冻结为 `Android 10; K`，也能精准识别 OPPO / Find N 机型标签",
          ],
          en: [
            "Dynamic `/manifest.webmanifest` (`Cache-Control: no-store` + `crossorigin=\"use-credentials\"`): combines live `orbit_ui_bg` cookie and account preferences to serve exact `theme_color` & `background_color` hex values while bypassing stale Service Worker manifest caching",
            "Unified Android bottom plane: aligns `html[data-platform=\"android\"] .bottom-dock` to `var(--bg)` so outer-screen bottom tabs, unfolded main canvas, and the ColorOS bottom gesture bar form one unbroken surface",
            "Chrome 110+ UA-Reduction support: adds `Accept-CH: Sec-CH-UA-Model` client-hint detection so OPPO / Find N devices are recognized even when UA freezes to `Android 10; K`",
          ],
        },
        visual: "android_gesture_bar_fusion",
        animated: true,
        jumpCabin: "agents",
      },
    ],
  },
  {
    version: "v0.13.0",
    date: "2026-12-09",
    headline: {
      zh: "四端形态精准解耦与安卓免 Google 本机通知：PC · iPhone · 安卓外屏 · 折叠屏展开态",
      en: "4-Form-Factor Adaptive Shell & Zero-FCM Android Chrome Notifications: PC, iPhone, Android & Foldable",
    },
    intro: {
      zh: "彻底拆分 PC、iPhone、Android 直板/外屏与折叠屏展开态四套适配逻辑：消除安卓顶部空洞与底部绿色手势条，折叠屏展开自动切换「左侧 68px 紧凑图标导航栏 + 右侧并排分屏对话」、合上外屏瞬时切回底栏；并为 OPPO 等国行安卓 Chrome 内置免 Google FCM 的本机直连系统通知。",
      en: "Decouples PC, iPhone, Android bar/outer-cover, and Unfolded Foldable shells: eliminates Android top gaps and green gesture bars, auto-switches unfolded foldables to a 68px Compact Left Rail with side-by-side split Copilot chat, and introduces a zero-FCM direct system notification channel for OPPO / China Android Chrome.",
    },
    features: [
      {
        id: "four-device-oppo-push",
        tag: { zh: "四端适配 · 通知", en: "4-Device & Push" },
        title: {
          zh: "折叠屏展开紧凑侧栏与并排分屏 · 安卓顶部/底栏贴合 · OPPO 免 FCM 本机系统通知",
          en: "Foldable Compact Rail & Split Chat, Android Chrome Polish & Zero-FCM Direct Notifications",
        },
        summary: {
          zh: "不再用同一套手机规则套用所有屏幕，让每一台设备各司其职；国行安卓无需 Google 服务即可直接开启 Chrome 系统通知。",
          en: "Tailors navigation, safe areas, and notification delivery natively to PC, iPhone, Android, and Dual-Fold screens.",
        },
        points: {
          zh: [
            "OPPO / 国行安卓免 Google 本机系统通知：点击「开启本机推送」时若 Google FCM 不可达（2.8 秒内自动探测降级），无缝切换为 Orbit 本机直连通知，通过实时事件流与心跳直接拉起 ColorOS 原生系统通知横幅与桌面角标",
            "折叠屏展开态（640–1080px）专属形态：展开内屏自动切换为左侧 68px 紧凑图标导航栏（单手直达全 7 舱与垃圾站）并支持右侧交流舱并排分屏对话；合上外屏（<640px）自动切回底部导航栏与清爽顶栏，解决窄外屏标题截断",
            "Android 与 iPhone 安全区彻底解耦：Android 端完全关闭 iOS 专属状态栏顶帽并归零额外顶部留白，移除 manifest 写死的绿色 theme_color，消除底部手势条绿边；支持安卓系统侧滑返回手势直接收起交流舱",
            "按平台智能呈现 PWA 指引：安卓端自动展示「系统分享 → Orbit」跨应用导入与后台锁定保活贴士，不再误显 iOS 快捷指令步骤",
          ],
          en: [
            "Zero-FCM direct notifications for OPPO / China Android Chrome: automatically detects unreachable Google FCM within 2.8s and registers a direct notification channel that triggers native Android system banners and app badges via live event stream & heartbeat sync",
            "Unfolded Foldable (640–1080px) layout: switches to a 68px Compact Left Icon Rail with all 7 cabins + Trash and supports side-by-side split Copilot chat; folding to the outer cover (<640px) seamlessly restores the bottom dock and compact topbar",
            "Decoupled Android vs iPhone chrome: zeroes artificial top safe-area padding and disables .ios-status-cap on Android, removes hardcoded green manifest theme_color so system gesture bars match Dark/Light themes, and maps Android system Back to close mobile Copilot overlays",
            "Platform-aware PWA Center: surfaces Android System Share Target and ColorOS recent-task lock tips on Android instead of iOS Shortcuts instructions",
          ],
        },
        visual: "four_device_oppo_push",
        animated: true,
        jumpCabin: "agents",
      },
    ],
  },
  {
    version: "v0.12.2",
    date: "2026-12-09",
    headline: {
      zh: "移动端无界融顶与紧凑顶栏：消除顶部大留白 · 滚动显隐分割线 · 快捷设置收纳",
      en: "Seamless Scroll-Edge Mobile Header: 44pt Tighter Clearance, Scroll-Reveal Divider & Quick-Settings Menu",
    },
    intro: {
      zh: "针对 iOS 26 独立 PWA 顶部留白偏高、底部分割线割裂的体验痛点完成专项优化：采用原生 scrollEdge 无界融顶架构，在静止时隐藏顶栏底边线并柔化灵动背景衔接、下滑滚动时平滑浮现分割线；在保证 100% 零虚化的前提下砍掉三重叠加留白，将首屏内容整体上提约 44pt，并将手机顶栏右侧低频按钮收纳进「⋯」快捷设置菜单。",
      en: "Eliminates the tall blank header ceiling on iOS 26 standalone PWAs: adopts an Apple-style scroll-edge seamless canvas (borderless at rest with feathered ambient glow transition, hairline divider fading in only on scroll), reclaims ~44pt of stacked vertical padding while keeping every control 100% clear of the 0..85pt variable-blur pocket, and collapses secondary mobile topbar controls into a clean More menu.",
    },
    features: [
      {
        id: "ios-scrolledge-compact",
        tag: { zh: "移动端顶栏", en: "Mobile Header" },
        title: {
          zh: "原生无界融顶 + 整体上提 44pt + 右侧「⋯」快捷设置收纳",
          en: "Scroll-Edge Seamless Canvas, 44pt Vertical Lift & Collapsed Quick-Settings Menu",
        },
        summary: {
          zh: "告别「顶栏上方一大块空白 + 一条灰线切开首屏」的压迫感，让手机端首屏紧凑自然、更接近原生 iOS 应用。",
          en: "Replaces the tall framed header box with a continuous top canvas, compact zero-blur spacing, and a decluttered two-icon mobile action bar.",
        },
        points: {
          zh: [
            "原生 scrollEdge 无界融顶：页面处于顶部静止时自动隐藏顶栏底部分割线并柔化灵动皮肤氛围光晕顶边，让顶栏与正文融为同一张连续画布；向下滚动超过 6px 时平滑浮现 1px 分割线",
            "精准贴合 85pt 清晰线、整体上提约 44pt：基于 iPhone 16 Pro 逐像素扫描将 --safe-top-ui 校准至 safe-top + 22px（81–84pt）配 32px 紧凑顶栏，砍掉顶栏内部与正文的重复上内边距，零虚化且无需重装桌面图标",
            "手机顶栏减负收纳：移动端顶栏右侧仅保留高频「搜索」与「⋯ 快捷设置」，将六席伙伴、灵动/简约皮肤、深浅色、中英切换与退出登录统一收进精致弹出菜单",
            "清理废弃 WebKit 标签与非 iOS 冗余留白：移除 index.html 中已废弃的 apple-mobile-web-app-status-bar-style，并取消 Android / 桌面独立 PWA 的额外顶部占位",
          ],
          en: [
            "Apple-style scroll-edge header: hides the bottom hairline divider and feathers Companion ambient glow at scrollTop = 0 for a continuous top canvas, smoothly revealing the 1px border once content scrolls past 6px",
            "Calibrated 85pt zero-blur clearance & ~44pt lift: compacts the iOS standalone topbar strip to 32px at safe-top + 22px (81–84pt) and trims redundant main top padding — zero blur without reinstalling the Home Screen icon",
            "Decluttered mobile topbar: keeps only Search and a More (⋯) quick-settings popover housing Companions, Companion/Minimal skin, Dark/Light theme, Language, and Sign out",
            "WebKit meta & cross-platform PWA hygiene: removes the deprecated apple-mobile-web-app-status-bar-style tag and eliminates extra standalone top padding on Android and desktop PWAs",
          ],
        },
        visual: "ios_scrolledge_compact",
        animated: true,
        jumpCabin: "triage",
      },
    ],
  },
  {
    version: "v0.12.1",
    date: "2026-12-09",
    headline: {
      zh: "质感升级第二轮：导航字重与面包屑焕新 · 精致日期按钮 · 账本图标方块 · 审批退场动效",
      en: "Premium Polish, Round Two: Harmonious Breadcrumb & Rail Typography, Date Pills, Ledger Tiles & Approval Exit Motion",
    },
    intro: {
      zh: "统一顶栏与侧栏「全局 / 领域 / 伙伴」的中文无衬线字型与字号层级，消除等宽回退字体违和感；同时把系统原生日期控件换成精致的日期按钮，账本操作区与分类配上图标，分诊台审批后卡片优雅退场并配数字滚动与数量角标，左侧栏选中项滑动切换，工作舱手机端收起次要操作，命令面板按类分组。",
      en: "Harmonizes Global / Areas / Companions typography across the topbar breadcrumb and sidebar rail; replaces native date fields with styled date pills, adds icons to ledger actions and categories, animates Triage approval exits with count-up KPIs and count chips, slides the active rail indicator, collapses secondary mobile Work actions, and groups the command palette.",
    },
    features: [
      {
        id: "premium-details-pass",
        tag: { zh: "细节打磨", en: "Detail Polish" },
        title: {
          zh: "全局 / 领域排版焕新、日期按钮、账本图标方块、审批退场与侧栏滑动指示条",
          en: "Breadcrumb & Rail Typography, Date Pills, Ledger Tiles, Approval Exit & Sliding Rail Indicator",
        },
        summary: {
          zh: "把还显得粗糙或字型割裂的细节整体打磨一遍，灵动与简约两套皮肤同步生效，所有动效仍遵循「减少动态效果」。",
          en: "A second pass over typography harmony and remaining rough edges across both Companion and Minimal skins, while honoring Reduce Motion.",
        },
        points: {
          zh: [
            "导航与顶栏字型统一：顶栏「全局 / 分诊台」「领域 / 工作舱」告别 10px 等宽回退字体，升级为同族无衬线 13.5px 面包屑与柔和斜杠分隔；左侧栏「全局 / 领域 / 伙伴」提升至 12px 清晰字级与字距，侧栏选中项平滑滑动切换",
            "精致日期按钮：任务截止日与账本消费日期显示为「12月18日 周四」并配日历图标，点击仍唤起系统日期选择器；任务详情侧栏新增「任务概况」卡片",
            "账本：语音 / 拍照 / 相册 / 成员四个操作变成带图标的立体方块；币种只常驻 5 个常用，其余收进「更多币种」；消费分类配上餐饮、交通、住宿等图标",
            "分诊台与工作舱：批准后卡片亮起绿色边框再上浮退场，待审批与今日容量数字滚动出现，区块标题旁显示数量角标；工作舱手机端收起次要操作进「⋯」菜单；命令面板按「匹配结果 / 导航 / 指令」分组",
          ],
          en: [
            "Unified navigation & breadcrumb typography: topbar \"Global / Triage\" and \"Areas / Work\" move from 10px monospace fallback to a harmonious 13.5px UI sans-serif breadcrumb with a slash divider; sidebar \"Global / Areas / Companions\" headings step up to a crisp 12px scale alongside a sliding active rail indicator",
            "Date pills: task due dates and ledger spend dates read like \"Thu, Dec 18\" with a calendar glyph and still open the system picker; task detail gains an Overview card",
            "Ledger: voice / camera / photo / members become elevated icon tiles; only 5 common currencies stay visible with the rest under More; spending categories get icons",
            "Triage & Work: approved cards glow green then float away, approval and capacity numbers count up, and section titles show count chips; Work collapses secondary actions into a mobile More menu; command palette is grouped into Matches / Navigate / Commands",
          ],
        },
        visual: "premium_details_pass",
        animated: true,
        jumpCabin: "ledger",
      },
    ],
  },
  {
    version: "v0.12.0",
    date: "2026-12-09",
    headline: {
      zh: "全平台质感升级：光影景深 · 弹性动效 · 双色图标 · 全新「分享进展」面板",
      en: "Premium Polish Across Orbit: Light & Depth, Spring Motion, Duotone Icons & a New Share Sheet",
    },
    intro: {
      zh: "对灵动与简约两套皮肤做了一次全平台视觉走查：统一三级景深与顶部高光、鼠标跟随光晕、弹性弹窗与列表入场、滑动分段指示器和双色导航图标；并把「分享进展」从一堆散乱的勾选框重做成带实时预览的分享面板。简约皮肤保持克制，光影与动效均更轻。",
      en: "A full visual pass over both Companion and Minimal skins: a three-level depth system with top highlights, pointer-follow spotlight, spring modals and staggered lists, a sliding segmented indicator and duotone nav icons, plus a rebuilt Share-progress sheet with a live visitor preview. Minimal stays restrained with lighter light and motion.",
    },
    features: [
      {
        id: "share-sheet-live",
        tag: { zh: "分享进展", en: "Share Sheet" },
        title: {
          zh: "全新分享面板：一键开关、链接胶囊、公开范围开关与「访客看到的样子」实时预览",
          en: "New Share Sheet: Live Toggle, Link Capsule, Visibility Switches & Live Visitor Preview",
        },
        summary: {
          zh: "告别挤在一起的勾选框与小按钮：左侧是带呼吸灯的「对外链接」总开关、可一键复制 / 打开的链接胶囊、带图标与说明的公开范围开关和口令行；右侧实时预览访客打开链接后看到的内容。",
          en: "Replaces cramped checkboxes with a live master switch with a breathing indicator, a copy / open link capsule, icon-led visibility switches with descriptions, a passcode row, and a live preview of what visitors will see.",
        },
        points: {
          zh: [
            "对外链接总开关：开启后面板整体提亮并出现呼吸灯，链接胶囊支持一键复制（图标变为对勾）与新窗口打开",
            "公开范围改为带图标与一句话说明的开关行：统计指标、待办任务、评论数量；口令行支持显示 / 隐藏与清除",
            "右侧「访客看到的样子」：迷你浏览器卡片随开关实时变化（指标块、待办行、评论角标、口令锁），关闭时自动置灰",
            "底部操作栏：未保存提示、保存成功对勾动效；「重置链接」增加二次确认，避免误点让旧链接失效；手机上自动变为全屏单栏",
          ],
          en: [
            "Master live switch lights up the panel with a breathing indicator; the link capsule copies with a check-mark morph or opens in a new tab",
            "Visibility as icon-led switch rows with one-line descriptions (metrics, backlog, comment counts); passcode row with show / hide and clear",
            "Live visitor preview: a mini browser card that reacts instantly to every switch (metrics, backlog rows, comment badges, lock) and greys out when off",
            "Footer with unsaved indicator and save confirmation; Rotate link now asks for confirmation; full-screen single column on phones",
          ],
        },
        visual: "share_sheet_live",
        animated: true,
        jumpCabin: "work",
      },
      {
        id: "premium-light-motion",
        tag: { zh: "光影动效", en: "Light & Motion" },
        title: {
          zh: "光影景深与弹性动效体系：灵动更通透、简约更精致，导航图标全新双色化",
          en: "Light, Depth & Spring Motion: Airier Companion, Crisper Minimal, Duotone Navigation Icons",
        },
        summary: {
          zh: "为两套皮肤分别调校了三级景深、光晕与动效节奏：卡片悬停轻浮并跟随鼠标泛起光晕，弹窗与列表弹性入场，分段控件指示器滑动切换，导航图标改为双色并在激活时轻弹。所有动效遵循系统「减少动态效果」设置。",
          en: "Each skin gets its own depth, light and motion rhythm: cards lift and catch a pointer-follow glow, modals and lists spring in, segmented controls glide, and nav icons become duotone with a gentle pop. Everything respects Reduce Motion.",
        },
        points: {
          zh: [
            "三级景深与顶部高光：卡片、悬浮层、弹窗层次分明；弹窗、命令面板加入渐变细边与柔和背景虚化，主按钮加入光泽与悬停扫光",
            "鼠标跟随光晕与悬停轻浮：任务卡、决策卡、伙伴卡随光标泛起柔光；弹窗弹性弹入、列表逐条入场、进度条从零生长、轻提示弹起",
            "分段控件滑动指示器（看板 / 列表 / 时间线等所有切换）、全新开关控件、勾选框对勾弹入；命令面板每行配图标并新增快捷键提示栏",
            "导航图标双色化并在激活时轻弹，手机底栏激活项带胶囊底色；日程工具墙收纳为一行，「待你确认」不再用告警红，简约暗色主按钮不再刺眼",
          ],
          en: [
            "Three-level depth with top highlights; modals and the command palette gain gradient hairlines and a soft backdrop blur; primary buttons get a sheen and hover sweep",
            "Pointer-follow glow and hover lift on task, decision and companion cards; spring modals, staggered lists, growing progress bars and springy toasts",
            "Sliding indicator on every segmented control, a new switch control and animated check marks; command palette rows gain icons and a shortcut footer",
            "Duotone nav icons with an activation pop and a pill highlight in the mobile dock; the schedule button wall becomes one row; calmer section headings and a softer Minimal dark CTA",
          ],
        },
        visual: "premium_light_motion",
        animated: true,
        jumpCabin: "triage",
      },
    ],
  },
  {
    version: "v0.11.1",
    date: "2026-12-09",
    headline: {
      zh: "任务详情重做：居中宽屏两栏视图 · 点击即改自动保存 · J/K 连续切换任务",
      en: "Task Detail Redesign: Centered Two-Column View, Click-to-Edit Autosave & J/K Navigation",
    },
    intro: {
      zh: "参考 Linear、Jira、Notion、Plane 等主流项目管理工具，把原来 460px 窄右侧抽屉 + 表单式字段 + 手动保存的任务详情，重做为桌面端居中宽屏两栏视图：左侧专注正文与协作，右侧集中属性，所有修改即时自动保存，并保留右侧快速浏览可选模式。",
      en: "Inspired by Linear, Jira, Notion and Plane, the narrow 460px form-style drawer with manual Save buttons becomes a centered two-column view: content and collaboration on the left, properties on the right, every edit autosaved, with an optional side-peek mode kept for quick triage.",
    },
    features: [
      {
        id: "task-detail-two-column",
        tag: { zh: "任务详情", en: "Task Detail" },
        title: {
          zh: "居中宽屏两栏任务详情：左正文右属性、点击即改自动保存、连续切换与任务链接",
          en: "Centered Two-Column Task Detail: Content Left, Properties Right, Autosave, Navigation & Deep Links",
        },
        summary: {
          zh: "桌面端默认在屏幕中央以约 1040px 宽屏打开：大标题、描述、子任务与动态评论在左，状态 / 优先级 / 项目 / 里程碑 / 截止日 / 预估 / 专注在右；去掉所有「保存」按钮，改完即存。",
          en: "Opens as a ~1040px centered view on desktop with title, description, subtasks and activity on the left and status / priority / project / milestone / due / estimate / focus on the right. All Save buttons are gone; every change persists instantly.",
        },
        points: {
          zh: [
            "左右两栏布局：左侧大标题可直接点击修改，描述点击即编辑 Markdown；右侧紧凑属性栏一行一项，点一下弹出选择，选完即保存",
            "全程自动保存：去掉「保存 / 保存笔记」按钮与「编辑 / 预览」切换，失焦、回车或 ⌘↵ 即存，关闭或切换任务时自动补存未提交的草稿",
            "顶部面包屑显示「项目 / 里程碑 / #编号」，支持 ↑↓ 按钮或 J / K 键直接切换上一个 / 下一个任务，并可一键全屏展开与复制任务链接（打开链接直达该任务）",
            "右侧快速浏览作为可选模式保留在「⋯ 更多」菜单，并记住你的偏好；手机与折叠屏切换为全屏单栏，删除收进更多菜单并仍先进垃圾站",
          ],
          en: [
            "Two-column layout: inline-editable title and click-to-edit Markdown description on the left; compact one-row properties with popover pickers on the right",
            "Autosave everywhere: no more Save / Save notes buttons or Edit / Preview toggle; saves on blur, Enter or Cmd+Enter, and flushes drafts on close or navigation",
            "Breadcrumb header (project / milestone / #id), Up / Down buttons and J / K keys to move between tasks, one-click expand and copy-link that opens the task directly",
            "Side peek kept as an optional mode in the More menu and remembered per user; mobile and foldables use a full-screen single column; delete lives in More and still goes to Trash",
          ],
        },
        visual: "task_detail_two_column",
        animated: true,
        jumpCabin: "work",
      },
    ],
  },
  {
    version: "v0.11.0",
    date: "2026-12-09",
    headline: {
      zh: "真·简约办公皮肤重构（Linear / Geist 级）· 工作舱单屏高密度升级 · 客户级项目进展对外门户",
      en: "Linear / Geist Minimal Office Overhaul, Single-Screen Work Cabin & Executive Project Status Portal",
    },
    intro: {
      zh: "围绕简约办公皮肤、工作舱主页与对外项目进展分享页完成全面视觉与信息架构重塑：彻底告别套娃边框与霓虹彩标，采用 Linear / Vercel Geist 极简精工体系；工作舱压缩冗余巨型卡片使 80%+ 视口直达任务；对外进展门户独立重构为 1080px 高管/客户级双栏简报。",
      en: "A ground-up design and frontend overhaul across Minimal Office skin, Work Cabin, and the public Project Status Portal: removes nested borders, heavy shadows, and neon badges in favor of a true Linear / Geist system; reclaims 80%+ of Work Cabin viewport for tasks; and rebuilds ?project= into a standalone 1080px executive status report.",
    },
    features: [
      {
        id: "minimal-geist-skin",
        tag: { zh: "简约精工", en: "Minimal Skin" },
        title: {
          zh: "真·Linear / Geist 简约办公皮肤：去套娃阴影、单色几何徽章、顶栏与左栏静音化",
          en: "True Linear / Geist Minimal Skin: Flat Surfaces, Monochrome Badges & Quiet Chrome",
        },
        summary: {
          zh: "不再只是替换配色变量，而是从结构层级重构简约皮肤：卡片去高光与重阴影、顶栏控件与左栏底部按钮扁平静音化、六席伙伴徽章统一为高级单色几何方块、暗色模式拉开清晰层级对比，并彻底清除浅色简约模式下的暖米色残留。",
          en: "Rebuilds Minimal Office structurally: flat crisp 1px cards without bevels or heavy shadows, quiet ghost topbar and sidebar utilities, monochrome geometric companion badges, clear dark-mode luminance steps, and zero warm-beige bleed.",
        },
        points: {
          zh: [
            "全域去套娃与统一圆角（8px / 6px）：普通卡片取消内高光与重投影，仅浮层弹窗与下拉菜单保留轻盈景深",
            "顶栏与左侧栏静音降噪：时钟胶囊、命令面板、中英切换与左侧「垃圾站 / 更新日志」改为无边框幽灵态，悬停轻显",
            "六席伙伴徽章去糖果霓虹：统一为克制的单色几何微标，彻底适配公司办公与高管演示场景",
            "暗色层级重校（#101114 画布 -> #15171c 边栏 -> #16181e 卡片）并清除工作舱、记忆与周视图的暖米色硬编码残留",
          ],
          en: [
            "Flat 1px surfaces & unified 8px/6px geometry: removes bevel glares and card shadows, reserving elevation for modals and popovers",
            "Quiet topbar & sidebar chrome: ghost clock capsule, utility pills, and flat Trash / What's New rows",
            "Monochrome geometric companion badges replacing all 6 neon rainbow tints for authentic enterprise office polish",
            "Recalibrated dark luminance steps (#101114 canvas -> #15171c rail -> #16181e cards) with zero warm-beige leaks",
          ],
        },
        visual: "minimal_geist_skin",
        animated: true,
        jumpCabin: "agents",
      },
      {
        id: "work-linear-workspace",
        tag: { zh: "工作舱重构", en: "Work Cabin" },
        title: {
          zh: "工作舱单屏高密度工作区：80%+ 视口直达任务、去重控件与行内里程碑胶囊",
          en: "Single-Screen Linear Work Cabin: 80%+ Viewport for Tasks, Deduplicated Controls & Inline Milestones",
        },
        summary: {
          zh: "将原本占去 70%+ 屏幕高度的双层巨型卡片合并为 3 行紧凑工作区头，消除重复的项目下拉与桌面端重复垃圾站按钮，将里程碑升级为可点击筛选的紧凑行内胶囊，任务卡片标题置顶更易扫读。",
          en: "Replaces the stacked ~600px double mega-cards with a crisp 3-row workspace header, eliminates duplicate project dropdowns and desktop trash buttons, converts milestones into clickable inline pills, and puts task titles first.",
        },
        points: {
          zh: [
            "3 行极简工作区头：第 1 行统一项目切换与成员头像栈/操作，第 2 行内联健康度、进度条与里程碑胶囊，第 3 行整合三视图、快速新建任务与优先级搜索",
            "彻底去重：移除与顶部项目标签重复的项目下拉框，桌面端隐藏冗余的垃圾站按钮（统一使用左侧栏入口）",
            "行内里程碑胶囊：单行展示里程碑名称、交付摘要、目标日与完成百分比，点击即刻按里程碑筛选看板/列表/时间线",
            "高密度任务卡：任务标题置顶对齐优先级徽标，简约模式下看板采用无边框平铺泳道，单屏可同时浏览更多交付项",
          ],
          en: [
            "3-row compact workspace header: unified project switcher & avatar stack, inline telemetry & milestone pills, and merged view/quick-add/filter bar",
            "Zero duplicate controls: removes the redundant project dropdown and desktop trash button",
            "Inline clickable milestone pills showing title, deliverable summary, target date, and completion % in a single row",
            "Title-first Kanban cards with flat Minimal lanes so 80%+ of the viewport stays focused on execution",
          ],
        },
        visual: "work_linear_workspace",
        animated: true,
        jumpCabin: "work",
      },
      {
        id: "project-exec-portal",
        tag: { zh: "对外简报", en: "Status Portal" },
        title: {
          zh: "独立 1080px 高管/客户级项目进展门户：置顶进展播报、路线图与右侧吸附总览",
          en: "Standalone 1080px Executive Status Report Portal: Pinned Updates, Roadmap & Sticky Overview",
        },
        summary: {
          zh: "彻底脱离旧版行程卡片样式并修复边距碰撞问题，打造面向老板与外部客户的独立只读进展简报页：首屏置顶最新健康播报，主栏呈现连通式里程碑路线图与交付清单，右侧吸附展示交付总览与本地化项目档案。",
          en: "Completely detached from Trip Pass CSS to eliminate border collisions and cramped width: features a sticky topbar, Executive Hero with pinned latest status update, connected milestone roadmap, clean deliverables ledger, and sticky delivery overview rail.",
        },
        points: {
          zh: [
            "独立 1080px 简报排版：修复旧版卡片 0px 边距贴边碰撞，自带优雅明暗主题切换与可打印（@media print）样式",
            "首屏置顶「最新进展播报」：带红黄绿健康度色条与作者时间戳，老板打开链接 3 秒即可掌握项目最新结论",
            "左主右辅双栏（68% / 32%）：左侧展示连通式里程碑路线图与分组交付清单，右侧吸附展示完成率、四段式进度条与核心指标",
            "零内部噪声泄露：自动将原始时区 ID 本地化为「上海 · UTC+8」格式，并隐藏无意义的 0m 番茄专注占位",
          ],
          en: [
            "Standalone 1080px executive layout with crisp Light/Dark themes and clean @media print support, fixing all border collisions",
            "Pinned Latest Status Update callout right below the hero with health accent bar, author monogram, and date",
            "Asymmetric 68% / 32% layout: connected milestone roadmap and deliverables ledger on the left, sticky delivery overview and project brief on the right",
            "Zero internal noise: formats timezones cleanly (e.g. Shanghai · UTC+8) and omits meaningless 0m focus timers",
          ],
        },
        visual: "project_exec_portal",
        animated: true,
        jumpCabin: "work",
      },
    ],
  },
  {
    version: "v0.10.2",
    date: "2026-12-09",
    headline: {
      zh: "修复垃圾站保留天数占位符 · 桌面端版本号去重 · 全平台真实浏览器端到端巡检治理",
      en: "Fixed Trash Retention Placeholders, Single Version Badge & Full-Platform Browser E2E Hardening",
    },
    intro: {
      zh: "针对垃圾站保留天数占位符与桌面端版本号重复显示问题开展全平台 7 舱 + 5 个对外门户的真实浏览器端到端全量巡检，一并修复工作舱新建里程碑提交校验、垃圾站卡片样式与弹窗 Esc 关闭体验，并将占位符校验与浏览器 E2E 回归永久纳入发布门禁。",
      en: "Fixes uninterpolated day-count placeholders in Recycle Bin and Triage Undo toasts, eliminates the duplicate desktop version pill, and resolves Milestone creation validation, Trash item card layout, and Modal Escape handling discovered during a full-platform headless browser E2E sweep across all 7 cabins and 5 public portals.",
    },
    features: [
      {
        id: "e2e-hygiene-single-version",
        tag: { zh: "全量巡检", en: "E2E Polish" },
        title: {
          zh: "垃圾站天数正确渲染 · 版本号单点呈现 · 里程碑描述落库与全平台浏览器回归门禁",
          en: "Clean Trash Retention Labels, Single Version Entry, Milestone Notes & Full Browser E2E Gate",
        },
        summary: {
          zh: "修复变量名错位导致的「保留天数 / 剩余天数」占位符显示异常；桌面端仅在左侧栏展示唯一版本入口，移动端自动切换至顶栏展示；同步修复全量浏览器实测发现的里程碑提交与弹窗按键细节。",
          en: "Fixes day-count interpolation across Recycle Bin and Undo toasts, keeps exactly one version badge per viewport (>900px left rail, <=900px top bar), persists Milestone descriptions end-to-end, and adds permanent static + Playwright E2E regression gates.",
        },
        points: {
          zh: [
            "修复垃圾站与分诊台占位符：正确渲染「保留 7 / 14 / 30 / 90 天」「剩余 X 天」与撤销轻提示，同时补齐垃圾站条目卡片排版与计数徽标样式",
            "版本号严格去重：宽屏（> 900px）仅在左侧导航栏显示版本号，平板与手机端（<= 900px）仅在顶栏显示版本号，任意屏幕始终只呈现 1 处",
            "浏览器全量实测顺手修复：工作舱「新建里程碑」支持保存交付说明并同步展示在对外进展门户；修复弹窗内点击恢复按钮后按 Esc 无法关闭的问题",
            "永久固化双门禁：`check_ui_hygiene.py` 新增全站 i18n 模板变量静态校验，新增 `verify_full_browser_e2e.py` 覆盖全 7 舱与 5 个对外门户的真实浏览器交互回归",
          ],
          en: [
            "Fixed Recycle Bin & Triage placeholder interpolation ('Keep 30 days', '30d left', Undo toast) and aligned Trash item card & count pill styles",
            "Single version badge per viewport: visible only in the left rail above 900px and only in the top bar at 900px and below",
            "Browser E2E sweep fixes: Work 'Add Milestone' now persists optional descriptions to DB and public portals; Escape key reliably closes modals even after inner buttons unmount",
            "Permanent gates added: static template-variable verification in `check_ui_hygiene.py` plus full-platform Playwright E2E suite `verify_full_browser_e2e.py`",
          ],
        },
        visual: "e2e_hygiene_single_version",
        animated: true,
        jumpCabin: "work",
      },
    ],
  },
  {
    version: "v0.10.1",
    date: "2026-12-09",
    headline: {
      zh: "全端实时走时引擎 · 修复日程与时区时钟滞后 · 锁屏唤醒秒级校准与跨日自动切换",
      en: "Live Minute-Aligned Wall-Clock Sync Across Schedule, Topbar & Portals with Instant Wakeup",
    },
    intro: {
      zh: "根治页面停留或后台唤醒后「日程与时区」与顶栏时间停留在上次刷新时刻（如实际 15:06 仍显示 15:02）的问题：全站接入整分对齐的实时走时引擎，确保双时区卡片、时间轴红色当前时刻线、顶栏时钟与协作者当地时钟始终分秒不差。",
      en: "Fixes stale timezone clocks that remained frozen at the last `/api/state` fetch (e.g., showing 15:02 at 15:06). Adds a minute-boundary live clock engine with instant foreground wakeup and midnight rollover across the entire app.",
    },
    features: [
      {
        id: "live-wallclock-sync",
        tag: { zh: "实时走时", en: "Live Clock" },
        title: {
          zh: "整分零漂移走时 · 顶栏 / 日程双时区 / 红线当前时刻 / 协作者时钟全量实时同步",
          en: "Minute-Boundary Live Ticker for Schedule, Topbar, Timeline Marker & Collaborators",
        },
        summary: {
          zh: "由客户端基于 IANA 时区实时计算各地时间、UTC 偏移与昼夜状态（工作/晚间/静默），精准对齐每分钟 `:00` 秒边界刷新，并在 iOS PWA 亮屏唤醒或切换标签页时零延迟校准。",
          en: "Computes live local time, UTC offset, and work/evening/quiet states per IANA timezone right on every `:00` minute boundary, with zero-delay recalibration on iOS PWA resume or tab focus.",
        },
        points: {
          zh: [
            "日程与时区实时校准：家乡时区、副时区卡片以及日视图时间轴上的红色当前时刻线（`.now`）每分钟整点自动推进，不再停留在上次打开页面的时刻",
            "全舱时钟统一同步：顶栏双时区胶囊、工作舱/出行舱协作者当地时钟、他人共享行程与对外门户时钟全面接入同一实时走时引擎",
            "锁屏唤醒与跨日自愈：监听 `visibilitychange` / `pageshow` / `focus`，iPhone 锁屏切回桌面应用瞬间校准时钟并在后台挂起超 45 秒或跨过午夜时自动刷新日程状态",
          ],
          en: [
            "Schedule & Timezones live accuracy: Home/Secondary timezone cards and the red current-time marker (`.now`) advance automatically on every minute boundary",
            "Unified live clocks everywhere: Topbar dual clocks, Work/Trips collaborator local times, and Shared/Guest portals stay 100% synced",
            "Instant foreground wakeup & midnight rollover: Recalibrates immediately on `visibilitychange` / `pageshow` / `focus` and refreshes state across midnight or after >45s background sleep",
          ],
        },
        visual: "live_wallclock_sync",
        animated: true,
        jumpCabin: "schedule",
      },
    ],
  },
  {
    version: "v0.10.0",
    date: "2026-12-09",
    headline: {
      zh: "工作舱旗舰升级与一键对外进展门户 · 全舱 30 天垃圾站 · 曜石精工简约皮肤 · 全平台状态记忆",
      en: "Flagship Work Cabin & Progress Portal · 30-Day Universal Recycle Bin · Precision Minimal Skin · Platform UI Cache",
    },
    intro: {
      zh: "对标 Linear / Plane / Attio 全面重塑工作舱（里程碑、健康度更新、看板/列表/时间线三视图、项目设置与删除、免登录对外进展数据链接）；全 7 舱接入 30 天可配置垃圾站与删除即时撤销；主界面移除占空间的六席伙伴横条；重构简约办公皮肤为「曜石精工 + 温润纸感」双配色；并实现全平台筛选与视图选项跨舱缓存，同时将任务「预算」更名为清晰的「预估 30m」。",
      en: "Upgrades Work into a Linear/Plane-class workspace (milestones, health updates, Board/List/Timeline views, project settings & deletion, and 1-click read-only external progress portals); adds a configurable 30-day Recycle Bin with instant Undo across all 7 cabins; declutters Triage by removing the 6-companion banner; overhauls the Minimal Office skin into Precision Graphite & Warm Stone; persists view/filter state across all cabins; and clarifies task 'Appetite' as 'Est. 30m'.",
    },
    features: [
      {
        id: "work-linear-portal",
        tag: { zh: "工作舱旗舰", en: "Flagship Work" },
        title: {
          zh: "里程碑 · 健康度周报 · 三视图切换 · 项目删除 · 一键分享进展门户",
          en: "Milestones, Health Updates, 3-View Switcher, Project Delete & Shareable Portal",
        },
        summary: {
          zh: "工作舱升级为专业项目管理面板：新增项目健康度红黄绿灯与更新流、里程碑进度条与点击筛选、四格执行 Bento 指标与分段状态条、看板/列表/时间线三视图、项目设置与安全删除，以及像行程卡一样的 `?project=` 免登录只读进展门户。",
          en: "Full project management upgrade: On Track / At Risk / Off Track health updates, milestone progress bars with click-to-filter, 4-metric Executive Bento + segmented status bar, Board/List/Timeline views, project settings & deletion, and a `?project=` external progress portal.",
        },
        points: {
          zh: [
            "一键对外进展与数据门户（`?project=<token>`）：支持开关控制、可选访问口令、公开维度勾选（待办/评论/核心指标）与链接重置，对方免登录即可查看项目健康度、里程碑与实时数据",
            "里程碑与三视图切换：支持为项目创建/删除里程碑并关联任务，自由在「看板 · 列表 · 时间线」间切换，四格 Bento 指标实时汇总完成率、进行中、逾期数与累计专注时长",
            "项目设置与删除能力：支持修改项目名称/简介/周期/目标日期/健康度，支持删除项目并自动进入垃圾站保留 30 天",
            "清晰时长表达：原「预算 1」（源自 Shape Up Appetite 专注块）现已全面更名为直观的「预估 30m」",
          ],
          en: [
            "1-click external Progress & Data Portal (`?project=<token>`) with enable toggle, optional passcode, privacy switches (backlog/comments/metrics), and link rotation",
            "Milestones & 3-View Switcher (Board / List / Timeline) plus 4-cell Executive Bento metrics and multi-segment status bar",
            "Project Settings modal to edit name, summary, cycle, target date, health, and safely Delete Project to the 30-day Recycle Bin",
            "Clarified 'Appetite' blocks into explicit human-readable 'Est. 30m' across Work and Schedule",
          ],
        },
        visual: "work_linear_portal",
        animated: true,
        jumpCabin: "work",
      },
      {
        id: "universal-trash-30d",
        tag: { zh: "全舱垃圾站", en: "Recycle Bin" },
        title: {
          zh: "全 7 舱统一 30 天垃圾站 · 删除即时撤销 · 自动到期清理",
          en: "Universal 30-Day Recycle Bin Across All 7 Cabins with Instant Undo",
        },
        summary: {
          zh: "所有舱室的删除操作（工作项目、任务、里程碑、出行行程、日程块、外部日历、账本、证照、习惯、随笔、长期记忆、分诊条目）均安全快照归档至全舱垃圾站，支持自定义 7/14/30/90 天保留周期与一键还原。",
          en: "Every deletion across Work, Trips, Schedule, Ledger, Life, Agents, and Triage archives a recoverable snapshot into the universal Recycle Bin with configurable 7/14/30/90-day retention and instant Undo toast.",
        },
        points: {
          zh: [
            "删除即弹底部「撤销」轻提示（5 秒内一键秒撤），左侧导航栏、各舱室工具栏与 Cmd+K 均可随时打开垃圾站",
            "支持按舱室筛选、关键词搜索、一键恢复原位、单条彻底删除与清空垃圾站，并支持配置 7 / 14 / 30 / 90 天自动清理周期",
            "全平台筛选与视图选项缓存：工作舱「重置筛选（全部项目）」、日程视图、出行/账本/生活/伙伴当前选项均按账号本地记忆，跨舱切换与刷新不丢失",
          ],
          en: [
            "Instant 5-second Undo toast on delete, plus Trash access from every cabin toolbar, left navigation rail, and Cmd+K",
            "Filter by cabin, search deleted snapshots, 1-click Restore, Purge Forever, Empty Trash, and configurable 7/14/30/90-day auto-purge",
            "Platform-wide UI option caching: Work 'All projects' reset, Schedule view/panel, Trips/Ledger/Life/Agents tabs persist across cabin switches and reloads",
          ],
        },
        visual: "universal_trash_30d",
        animated: true,
        jumpCabin: "triage",
      },
      {
        id: "minimal-precision-skin",
        tag: { zh: "美学重塑", en: "Precision Minimal" },
        title: {
          zh: "曜石精工 / 温润纸感双简约皮肤 · 矢量角色徽章 · 分诊台去噪",
          en: "Precision Graphite & Warm Stone Minimal Skin, Vector Badges & Decluttered Triage",
        },
        summary: {
          zh: "彻底告别旧版刺眼纯蓝按钮与灰方块字母头像：简约办公皮肤全面升级为 Linear/Vercel 风格「曜石精工」与 Attio/Notion 风格「温润纸感」双配色，搭配 Lucide 精细角色图标；同时移除分诊台顶部占空间的六席伙伴横条。",
          en: "Replaces the harsh blue Minimal theme and plain letter boxes with Linear/Vercel-inspired Precision Graphite and Attio/Notion Warm Stone palettes plus crisp Lucide vector role badges, and removes the 6-companion strip from Triage.",
        },
        points: {
          zh: [
            "「曜石精工」默认配色：深色 `#0b0c0f` 曜石底面配高对比纯白主按钮与 `#818cf8` 雾靛蓝焦点，浅色 `#f9f9fb` 冷灰底面配纯黑主按钮，公司电脑打开高级克制",
            "「温润纸感」可选配色：在「伙伴 → 时区与偏好」或 Cmd+K 一键切换至暖石纸面与陶土强调色，同步保存到账号多端生效",
            "主界面分诊台移除顶部六席伙伴卡片横条，直接聚焦高信噪比待办与简报，随时通过右下角对话舱与任意伙伴沟通",
          ],
          en: [
            "Precision Graphite default: `#0b0c0f` dark obsidian / `#f9f9fb` crisp light surfaces with high-contrast monochrome primary buttons and muted indigo accents",
            "Selectable Warm Stone palette in Agents -> Preferences or Cmd+K, synced across devices",
            "Removed the space-consuming 6-companion banner from Triage so actionable items take center stage",
          ],
        },
        visual: "minimal_precision_skin",
        animated: true,
        jumpCabin: "agents",
      },
    ],
  },
  {
    version: "v0.9.2",
    date: "2026-12-09",
    headline: {
      zh: "根治右划退出对话舱顶部头像残留 · WebKit 零回弹卸载与 0..160pt 像素门禁",
      en: "Zero Top Avatar Remnants on Swipe-Right Copilot Dismiss & WebKit Layer Teardown",
    },
    intro: {
      zh: "彻底修复在 iPhone 上右划退出交流舱对话框后，顶部偶发残留 Navi 头像上半部分的问题：消除手势退出前的 transform 回弹竞态、关闭后通过两段式 display: none 彻底销毁 <dh-companion> 独立 GPU 图层并触发顶栏重绘刷新，同时补齐 WebKit 逐帧滑出与 0..160pt 零残留像素门禁。",
      en: "Eliminates the iPhone WebKit artifact where the upper half of Navi's avatar could linger at the top after swiping right to dismiss CopilotDock: removes the pre-close transform snap-back race in useSwipeDismiss, tears down closed <dh-companion> GPU layers via 2-phase display: none plus a top-chrome repaint flush, and adds a WebKit 0..160pt post-swipe pixel diff gate.",
    },
    features: [
      {
        id: "ios-swipe-dismiss-clean",
        tag: { zh: "iOS 手势根治", en: "iOS Swipe Fix" },
        title: {
          zh: "消除右划退出对话舱顶部残留 · 零回弹滑出与 GPU 图层彻底卸载",
          en: "Clean Swipe-Right Dismiss, GPU Layer Teardown & Paint Containment",
        },
        summary: {
          zh: "修复 useSwipeDismiss 在关闭前过早清空内联 transform 导致的回弹与二次过渡，关闭后直接卸载顶栏 <dh-companion> 硬件合成图层并刷新固定顶栏，确保退出后顶部干干净净。",
          en: "Fixes the pre-close inline transform wipe in useSwipeDismiss, unmounts the header <dh-companion> composited layer when closed, and flushes fixed top chrome so zero ghost pixels remain.",
        },
        points: {
          zh: [
            "消除 155ms 预关闭回弹竞态：useSwipeDismiss 在 165ms 滑出完成后先置 hidden 并触发 onDismiss，等待 React 提交关闭态两个动画帧后再清理内联 transform，滑出单调不回弹",
            "两段式 display: none + <dh-companion> 卸载：移动端对话舱关闭完成后切换为 display: none 并卸载头部 Navi 动态头像组件，彻底销毁 Shadow DOM 独立 GPU 图层与悬浮动画",
            "顶栏合成层保护与重绘刷新：修正 .dock-hd .mascot-host 裁剪选择器并增加 contain: paint；退出时自动刷新 .ios-status-cap 与 .topbar 合成层，防止 iOS WebKit 旧瓦片残留",
            "新增 WebKit 逐帧 + 0..160pt 像素零残留门禁：自动化验证真实多步右划手势单调离场、关闭后 display: none、以及退出前后顶部 0..160pt 像素误差为 0.0",
          ],
          en: [
            "Zero pre-close snap-back: useSwipeDismiss hides offscreen at 105% before invoking onDismiss and waits two animation frames after React commits closed state before clearing inline styles",
            "2-phase display: none & <dh-companion> teardown: hides closed mobile CopilotDock via display: none and unmounts the header mascot so no Shadow DOM GPU CALayer stays alive",
            "Paint containment & top-chrome repaint flush: fixes the .dock-hd .mascot-host clip selector with contain: paint and flushes .ios-status-cap/.topbar layers on close",
            "Automated WebKit post-swipe remnant gate: verifies monotonic slide-out, display: none teardown, and 0.0 pixel diff across y = 0..160pt before vs after swipe dismiss",
          ],
        },
        visual: "ios_swipe_dismiss_clean",
        animated: true,
        jumpCabin: "triage",
      },
    ],
  },
  {
    version: "v0.9.1",
    date: "2026-12-09",
    headline: {
      zh: "iOS 26 真机 102pt 顶部零虚化根治 · 顶栏与更新日志全端底色零色差",
      en: "iOS 26 Real-Device 102pt Zero-Blur Fix & Unified Body-Matched Top Chrome",
    },
    intro: {
      zh: "根据真机 iPhone iOS 26 截图像素实测，将独立 PWA 顶部安全净空由 78pt 提升至 102pt，并将顶栏、交流舱与更新日志/任务抽屉顶部底色全部统一为与 body / theme-color 完全一致的 var(--bg)，彻底消除顶部光学模糊与深色雾感渐变；同步修正 CSS 打包加载顺序并升级模拟器至 102pt 真机精度。",
      en: "Calibrated from real iPhone iOS 26.1+ screenshot telemetry: raises standalone PWA top clearance from 78pt to 102pt, unifies topbar, CopilotDock, Release Notes, and Task Drawer headers to var(--bg) matching body and theme-color to eliminate the foggy top vignette, fixes CSS bundle import order, and upgrades the WebKit + CoreImage simulator to 102pt.",
    },
    features: [
      {
        id: "ios26-real-device-102pt",
        tag: { zh: "iOS 26 根治", en: "iOS 26 Fix" },
        title: {
          zh: "真机 102pt 顶部零虚化 · 消除更新日志与顶栏深色雾感渐晕",
          en: "102pt Real-Device Clearance & Zero Top Vignette on Modals and Topbar",
        },
        summary: {
          zh: "实测 iOS 26.1+ 独立 PWA 系统顶部柔光虚化向下延伸至约 93–101pt；同时当顶栏底色（--surface-raised）与 body（--bg）存在色差时，系统顶部口袋会混入深色雾感。本次从光学净空与底色一致性两层彻底根治。",
          en: "Real iPhone scanline analysis showed iOS 26.1+ standalone top blur extends to ~93–101pt, while any mismatch between header (--surface-raised) and body (--bg) paints a foggy vignette. Both root causes are eliminated cleanly.",
        },
        points: {
          zh: [
            "独立 PWA 安全净空升级至 102pt：将 --safe-top-ui 提高至 max(calc(var(--safe-top) + 40px), 102px)，使更新日志标题/图标、主顶栏按钮与交流舱头部全部位于 y >= 106pt，完全脱离系统高斯模糊区",
            "全端顶部底色统一为 var(--bg)：将 .ios-status-cap、移动端 .topbar、交流舱头部及更新日志/任务抽屉顶部统一为 var(--bg)，与 body 及 theme-color 保持 0 色差，彻底消除 y = 0..108px 的深色雾感渐变",
            "修正 CSS 加载优先级：在 main.tsx 中将基础设计表 prism-design.css 提前至 App 组件之前导入，确保弹窗与组件样式不再被基础规则覆盖",
            "模拟器门禁校准至真机 102pt：WebKit 27.2 + CoreImage 审计脚本同步扩展至 0..102pt 虚化遮罩与 0..110pt 像素比对，并新增极简深色更新日志场景与 body 同色断言（误差 < 1.0）",
          ],
          en: [
            "102pt standalone top clearance: raises --safe-top-ui to max(calc(var(--safe-top) + 40px), 102px) so Release Notes icons/titles, topbar controls, and Copilot headers sit cleanly at y >= 106pt",
            "Zero-vignette unified top chrome: aligns .ios-status-cap, mobile .topbar, Copilot headers, Release Notes, and Task Drawer headers to var(--bg) for a 100% match with body and theme-color",
            "Fixed CSS bundle import order: imports prism-design.css before App.tsx in main.tsx so base .scrim/.modal rules never override component sheets",
            "Calibrated 102pt simulator gate: upgrades WebKit 27.2 + CoreImage compositor to 0..102pt mask / 0..110pt diff, adds Minimal Dark Release Notes check, and asserts body background equality (delta < 1.0)",
          ],
        },
        visual: "ios26_real_device_102pt",
        animated: true,
        jumpCabin: "triage",
      },
    ],
  },
  {
    version: "v0.9.0",
    date: "2026-12-09",
    headline: {
      zh: "独立多币种协作账本舱 · 语音转写与相机直拍 · 通知徽标去重与多屏等宽排布",
      en: "Standalone Multi-Currency Collaborative Ledger, Voice STT + Camera Capture & Multi-Screen UI Polish",
    },
    intro: {
      zh: "记账能力正式升级为独立一级「账本舱」，支持多账本、15 种货币锁定汇率、免注册同行人与外部共享链接；交流舱与记账全面接入语音转写（gpt-4o-transcribe）与后置相机直拍；同步修复双重提醒红点、日程工具栏多屏按钮等宽对齐及聊天图片缩略图展示。",
      en: "Upgrades expense tracking into a first-class Ledger Cabin with multi-book support, 15 currencies, zero-signup companions, and shareable guest links; adds gpt-4o-transcribe voice clips and direct rear-camera capture across Chat and Ledger; plus fixes duplicate badges, symmetric multi-screen Schedule controls, and user image thumbnail display.",
    },
    features: [
      {
        id: "ledger-collab-multicurrency",
        tag: { zh: "独立账本舱", en: "Ledger Cabin" },
        title: {
          zh: "多账本 · 15 币种锁定汇率 · 混合多人协作与外部共享链接",
          en: "Multi-Book, 15-Currency Locked FX & Hybrid Collaborative Splitting",
        },
        summary: {
          zh: "超越单次行程的独立记账空间：自动创建日常总账本并与所有出行舱账本双向实时同步，支持语音记一笔、拍小票识别、4 种分摊模式与一键结清。",
          en: "A dedicated finance workspace beyond single trips: auto-syncs a Daily Ledger plus 1:1 Trip Books with voice logging, receipt camera OCR, 4 split modes, and 1-tap Settle Up.",
        },
        points: {
          zh: [
            "多账本与双向同步：默认提供「日常总账本」，可自由新建家庭/多人/报销账本，并与出行舱「同行账本」实时双向同步",
            "15 种货币自动折算与汇率锁定：覆盖 CNY/JPY/USD/EUR/GBP/HKD/SGD/TWD/KRW/THB/AUD/CAD/CHF/MYR/NZD，记账时锁定当笔汇率且支持手动微调与一键刷新实时汇率",
            "混合多人协作：支持直接输入姓名添加免注册同行人（如 Alex、爸妈）或邀请已注册 Orbit 账号，并可生成带可选口令与读写开关的外部协作链接（?ledger=...）",
            "4 种专业分摊与最小转账结清：支持平均 AA、按份数、按精确金额、全额代付，自动计算成员净额与最少转账结清路径，一键记为已结清并支持导出 CSV",
          ],
          en: [
            "Multi-book & 2-way Trip sync: starts with a Daily Ledger, supports custom Household/Shared/Work books, and stays 2-way synced with Trip expenses",
            "15 currencies with locked FX rates: converts CNY, JPY, USD, EUR, GBP, HKD, SGD, TWD, KRW, THB, AUD, CAD, CHF, MYR, NZD with editable per-entry rate locks and live FX refresh",
            "Hybrid collaboration: add zero-signup virtual companions or registered Orbit users, and share a guest ledger link (?ledger=...) with optional passcode and write toggle",
            "4 split modes & minimum transfers: Equal, Shares, Exact, and Reimburse modes with net balance bars, 1-tap Settle Up, and CSV export",
          ],
        },
        visual: "ledger_collab_multicurrency",
        animated: true,
        jumpCabin: "ledger",
      },
      {
        id: "voice-camera-ui-polish",
        tag: { zh: "语音 · 相机 · 排布", en: "Voice & UI Polish" },
        title: {
          zh: "语音片段转写（gpt-4o-transcribe）· 相机直拍 · 红点去重 · 多屏等宽与图片气泡优化",
          en: "Voice Clip STT, Direct Camera, Unread-Only Badge, Symmetric Grid & Chat Thumbnails",
        },
        summary: {
          zh: "录完语音自动转写进输入框供确认，点相机直接调起后置摄像头拍图；右下角伙伴徽标与分诊台待办彻底解耦，日程按钮采用 6 列对称网格适配全尺寸显示器。",
          en: "Record voice clips directly into editable transcripts, snap photos with the rear camera, decouple the bottom-right companion badge from Triage counts, align Schedule buttons in a 6-column grid, and render user images cleanly above chat bubbles.",
        },
        points: {
          zh: [
            "语音片段转写确认：接入已实测可用的 OpenAI gpt-4o-transcribe（自动回退 gpt-4o-mini-transcribe / whisper-1），支持中英混说，交流舱转写进输入框确认后发送，账本舱自动解析成待确认草稿卡",
            "后置相机直拍：交流舱、账本舱与快捷导入均新增独立相机按钮（capture=environment），手机端一键直拍小票、订单或界面问题",
            "消除双重红点误解：左下角「分诊台」专责显示待确认决策数；右下角伙伴浮标彻底解耦，仅在对话舱关闭且收到伙伴新回复时才提示未读数",
            "全显示器等宽按钮网格：日程工具栏重构为 6 列最小公倍数对称网格，双时区卡片严格等宽不再截断（彻底告别「东京 · UT...」与参差不齐的按钮宽度）",
            "聊天图片展示升级：已发送图片以 74x74 圆角缩略图卡片独立呈现于用户气泡上方右对齐；待发附件在输入框顶部以 46x46 缩略图配右上角深色圆形关闭角标展示，右下角升级为圆形向上箭头发送键",
          ],
          en: [
            "Voice clip transcription: powered by live-verified gpt-4o-transcribe (fallback gpt-4o-mini-transcribe / whisper-1) with bilingual support — review transcripts before sending or committing",
            "Direct rear-camera capture: dedicated camera triggers across CopilotDock, Ledger Cabin, and Quick Import alongside Photo Library pickers",
            "No duplicate red badges: bottom-left Triage shows pending decisions while bottom-right CompanionPerch shows only genuinely unread agent replies",
            "Symmetric 6-column Schedule grid: every toolbar row fills 100% width cleanly across phones, foldables, laptops, and ultrawide displays with equal-width timezone cards",
            "Refined chat image thumbnails: sent images render as 74x74 rounded cards above right-aligned bubbles; pending composer thumbnails sit at top-left with dark circular X badges and a circular ArrowUp send button",
          ],
        },
        visual: "voice_camera_composer",
        animated: true,
        jumpCabin: "schedule",
      },
    ],
  },
  {
    version: "v0.8.3",
    date: "2026-12-09",
    headline: {
      zh: "iOS 26 液态玻璃零虚化全端治理 · 移动端全屏无缝弹窗 · 内置 WebKit + CoreImage 模拟器审计",
      en: "iOS 26 Zero-Blur Top Chrome Across All Views & Modals, Full-Screen Mobile Sheets & CoreImage Simulator Gate",
    },
    intro: {
      zh: "依据 Apple WebKit 源码（PageColorSampler / LocalFrameView / WKWebViewIOS）与真机像素实测，全面治理顶栏、交流舱与所有弹窗的顶部安全区净空；同步引入基于 WebKit 27.2 与 macOS CoreImage 的 iOS 26 独立 PWA 模拟器审计门禁。",
      en: "Grounded directly in Apple WebKit's PageColorSampler and LocalFrameView source plus real iPhone 16 Pro pixel measurements, clears all headers, modals, and drawers past iOS 26's 0..78pt Liquid Glass blur pocket and adds a WebKit 27.2 + CoreImage iOS 26 PWA simulator gate.",
    },
    features: [
      {
        id: "ios26-simulator-zero-blur",
        tag: { zh: "iOS 26 零虚化", en: "iOS 26 Zero-Blur" },
        title: {
          zh: "全端顶部 0..78pt 纯净净空 · 移动端更新日志全屏化 · WebKit + CoreImage 模拟器门禁",
          en: "0..78pt Clean Top Zone, Full-Screen Mobile Sheets & CoreImage Blur Delta Audit",
        },
        summary: {
          zh: "统一引入 `--safe-top-ui` 安全净空，让主顶栏、交流舱、任务抽屉与更新日志弹窗的全部标题与控件彻底避开 iOS 26 顶部液态玻璃虚化区；清除 `y = 0` 处的渐变、画布与弹窗毛玻璃干扰，并通过 6 场景模拟器像素差异门禁。",
          en: "Introduces unified `--safe-top-ui` clearance so every header, Copilot bar, task drawer, and Release Notes sheet renders a continuous solid surface across iOS 26's 0..78pt blur zone, removes y=0 gradients/canvas/backdrop-filter blockers, and enforces a 6-screen CoreImage blur-delta gate.",
        },
        points: {
          zh: [
            "消除弹窗顶部虚化光晕：移动端（<= 680px）将更新日志与任务详情抽屉升级为全屏原生视图，顶部由 `var(--surface-raised)` 从 `y = 0` 连续贯通至标题下方，彻底消除悬空弹窗边框落入 iOS 26 顶部虚化带造成的灰雾感",
            "满足 WebKit `PageColorSampler` 采样规范：将 `.ios-status-cap` 提升至 `z-index: 9999` 与 `>= 12px` 高度，并把 `.col-main` 氛围渐变与登录页动态画布下移离开 `y = 0`，移除移动端弹窗遮罩的 `backdrop-filter` 干扰",
            "全端顶部控件零入侵虚化区：独立 PWA 下自动预留 `--safe-top-ui`（`--safe-top + 16px`），确保顶栏文字、交流舱角色头像与返回/关闭按钮、指令面板全部位于 `y >= 78pt` 锐利区",
            "新增自研 iOS 26 PWA 模拟器门禁（`simulate_ios26_pwa.py`）：结合真实 Apple WebKit 27.2 与 macOS `CoreImage` 高斯渐进虚化合成，对登录、分诊台、交流舱、更新日志、指令面板与简约白底 6 大场景强制校验顶部像素差异 `mean_delta < 1.0`",
          ],
          en: [
            "Eliminated modal top blur halo: converts Release Notes and Task Inspector into edge-to-edge full-screen mobile sheets on <= 680px with a continuous solid `--surface-raised` header from y=0",
            "WebKit PageColorSampler compliance: elevates `.ios-status-cap` to z-index 9999 with height > 10px, shifts ambient gradients and login canvas below y=0, and removes mobile `.scrim` backdrop-filter",
            "0..78pt top blur clearance: standalone iOS applies `--safe-top-ui` (`--safe-top + 16px`) across topbar, CopilotDock (clamping mobile mascot height), Task Drawer, and Command Palette",
            "Self-contained iOS 26 PWA simulator gate (`simulate_ios26_pwa.py`): pairs real Apple WebKit 27.2 with macOS CoreImage progressive top-blur compositing across 6 states, enforcing mean pixel delta < 1.0",
          ],
        },
        visual: "ios26_simulator_zero_blur",
        animated: true,
        jumpCabin: "triage",
      },
    ],
  },
  {
    version: "v0.8.2",
    date: "2026-12-09",
    headline: {
      zh: "Apple WebKit 顶栏根治 · iOS 26 实色状态栏顶帽与全端无缝顶栏 · 真机引擎级自动化门禁",
      en: "Apple WebKit Topbar Fix, iOS 26 Solid Status-Bar Cap & Real WebKit Verification Gate",
    },
    intro: {
      zh: "彻底解决 iPhone WebKit 下顶栏因容器查询塌缩成空白黑块的问题；按照 iOS 26 WebKit 顶部颜色采样规范，构建全宽实色固定状态栏顶帽与统一底色顶栏，并引入真实 Apple WebKit 引擎自动化回归门禁。",
      en: "Eliminates the WebKit 0px-width topbar collapse on iPhone, implements an iOS 26 FixedContainerEdge solid status-bar cap with unified header chrome across views and Copilot, and adds a real Apple WebKit verification gate.",
    },
    features: [
      {
        id: "webkit-solid-topbar",
        tag: { zh: "WebKit 顶栏根治", en: "WebKit Topbar Fix" },
        title: {
          zh: "消除 iPhone 顶栏消失黑块 · 实色状态栏顶帽零虚化 · 真实 WebKit 回归门禁",
          en: "Fixed iPhone Topbar Collapse, iOS 26 Solid Status Cap & Real WebKit Gate",
        },
        summary: {
          zh: "为顶栏显式声明全宽与移动端固定定位，修复 WebKit 容器查询下的 0px 塌缩；新增真实 DOM 实色状态栏顶帽，统一顶栏与交流舱头部底色，彻底关闭 iOS 26 系统顶部渐进虚化；并在测试链路中接入真实 Playwright WebKit 引擎校验。",
          en: "Explicitly sizes and pins the mobile topbar to prevent CSS inline-size containment collapse in WebKit, adds a real fixed opaque status-bar cap matching both topbar and Copilot header surfaces for iOS 26 FixedContainerEdge sampling, and verifies every release in real Playwright WebKit.",
        },
        points: {
          zh: [
            "根治 iPhone 顶栏变空白黑块：为 `.topbar` 补齐显式 `width: 100%; align-self: stretch` 并在移动端固定吸顶（`position: fixed; top: 0`），彻底修复 WebKit 下 `container: topbar / inline-size` 内在宽度归零导致的整条顶栏消失问题",
            "符合 iOS 26 WebKit 顶部采样机制：新增真实 DOM 实色状态栏顶帽（`.ios-status-cap`，`position: fixed; top: 0; width: 100%; height: max(var(--safe-top), 6px)`），搭配 `100%` 不透明实色底色，彻底关闭 iOS 26 顶部系统渐进虚化",
            "顶栏与交流舱无缝一体化：统一 `.ios-status-cap`、`.topbar` 与移动端 `CopilotDock` 顶栏/模式栏使用同一 `--surface-raised` 表面色，并针对灵动岛与独立 PWA 锁定 `100vh` 视口高度，彻底告别色差接缝与裁切",
            "新增真实 Apple WebKit 自动化门禁：在移动端验收脚本中引入真实 Playwright WebKit 引擎（iPhone 393×852 + 灵动岛安全区），自动断言顶栏宽高、滚动吸顶、状态栏实色采样与交流舱头部几何位置",
          ],
          en: [
            "Fixed iPhone blank topbar collapse: explicitly sets `width: 100%` and pins mobile `.topbar` with `position: fixed; top: 0`, preventing WebKit `container: topbar / inline-size` from collapsing to 0px wide",
            "iOS 26 FixedContainerEdge compliance: adds a real fixed opaque `.ios-status-cap` DOM element at `top: 0` spanning `100%` width and `max(var(--safe-top), 6px)` height to suppress iOS 26 progressive top blur",
            "Seamless unified header chrome: aligns `.ios-status-cap`, `.topbar`, and mobile Copilot `.dock-hd`/`.dock-modes` onto `--surface-raised` with explicit `100vh` standalone viewport sizing",
            "Real Apple WebKit verification gate: adds a headless Playwright WebKit pass at iPhone 393×852 with Dynamic Island safe areas asserting topbar geometry, scroll pinning, opaque cap color, and Copilot header layout",
          ],
        },
        visual: "webkit_solid_topbar",
        animated: true,
        jumpCabin: "triage",
      },
    ],
  },
  {
    version: "v0.8.1",
    date: "2026-12-09",
    headline: {
      zh: "iOS 原生 App-Shell 零顶栏虚化 · 一触即发与相册直选 · 消除右滑叠屏与皮肤闪烁",
      en: "iOS Native App-Shell Zero Top Blur, Instant Send & Native Photo Picker, Clean Swipe & Zero Skin Flash",
    },
    intro: {
      zh: "全面重构底层滚动容器为独立 App-Shell 架构，彻底关闭 iOS 26 顶部系统渐进虚化；修复手机端点击发送仅关闭键盘、相册按钮无响应、右滑退出触发三层叠屏以及切换皮肤偶发闪回的问题。",
      en: "Upgrades Orbit to a locked App-Shell viewport that eliminates iOS 26 top status-bar progressive blur, fixes iOS tap-to-send keyboard dismissal and photo picker taps, eliminates triple-layer swipe collisions, and prevents stale state flashes.",
    },
    features: [
      {
        id: "ios-appshell-polish",
        tag: { zh: "iOS 深度修复", en: "iOS Core Fixes" },
        title: {
          zh: "App-Shell 零顶栏虚化 · 键盘一触即发 · 原生相册直选 · 单层顺滑右滑",
          en: "Zero Top Blur, Instant Tap-to-Send, Native Photo Picker & Single-Layer Swipe",
        },
        summary: {
          zh: "锁定根文档视口并改用内层独立滚动，移除透明毛玻璃层，从根源消除顶部虚化与蒙板闪烁；发送按钮与相册按钮直连原生触摸事件并自动压缩 iPhone 照片；标签切换改为无痕历史替换，彻底告别三层页面重叠。",
          en: "Locks the root viewport with an inner scroll container and solid opaque chrome, wires Send and Photo Picker for instant iOS touch response with automatic photo normalization, and replaces tab hash history to eliminate multi-screen swipe collisions.",
        },
        points: {
          zh: [
            "消除顶部状态栏虚化：改为固定 `100dvh` App-Shell（与原生 Web App 同构，根文档不再滚动）并移除顶栏与交流舱透明 `backdrop-filter`，iOS 26 顶部文字与按钮 100% 清晰锐利",
            "修复「点发送只关键盘」：移除失焦瞬间的同步高度回弹竞争，并为发送按钮补齐触控即时发送与防失焦保护，键盘展开状态下轻点「发送」一次必达",
            "修复「选照片无反应」：改用原生全覆盖 `<label><input type=\"file\" accept=\"image/*\"></label>` 触控直达，iOS 独立 PWA 稳定拉起系统相册/拍照，并自动压缩超 4MB 或 HEIC 照片",
            "消除右滑三层叠屏与皮肤闪回：底部舱位切换改用 `history.replaceState` 避免触发 iOS 原生浏览器历史侧滑快照，并为皮肤/主题云端同步加上请求序锁，杜绝蒙板消失与旧皮肤闪回",
          ],
          en: [
            "Zero top status-bar blur: locked 100dvh App-Shell viewport with inner `.main-scroll` and solid opaque topbar/dock chrome prevents iOS 26 progressive scroll-edge blur",
            "Instant Send on iOS: removes synchronous focusout height collapse and dispatches send reliably on touch without keyboard dismissal swallowing the tap",
            "Reliable iOS Photo Picker: native full-coverage `<input type=\"file\" accept=\"image/*\">` inside `<label>` opens iOS Photos/Camera in standalone PWAs and auto-normalizes HEIC / >4MB images",
            "Clean swipe & zero skin flash: cabin navigation uses `history.replaceState` to prevent iOS back-swipe multi-layer snapshots, and preference mutations guard against stale `/api/state` overwrites",
          ],
        },
        visual: "ios_appshell_polish",
        animated: true,
        jumpCabin: "trips",
      },
    ],
  },
  {
    version: "v0.8.0",
    date: "2026-12-09",
    headline: {
      zh: "简约办公皮肤与多端同步 · 移动端交流舱零虚化/零空白重构",
      en: "Minimal Office Skin with Multi-Device Sync & Mobile Copilot Native Redesign",
    },
    intro: {
      zh: "推出专为职场办公电脑打造的「简约办公」中性极简皮肤（全面隐藏卡通宠物、切换现代无衬线中性灰蓝配色、支持云端多端同步保存与单台设备独立固定），同时彻底重构移动端交流舱，消除 iOS 状态栏顶部虚化与底部大块空白。",
      en: "Introduces the work-safe Minimal Office skin (zero cartoon mascots, crisp slate/graphite palette, cloud-synced across devices with optional per-workstation pinning) and redesigns the mobile Copilot dock to eliminate iOS top status-bar blur and bottom blank voids.",
    },
    features: [
      {
        id: "minimal-skin-ios-dock",
        tag: { zh: "简约皮肤 & 移动端重构", en: "Minimal Skin & iOS Dock" },
        title: {
          zh: "职场「简约办公」皮肤 · 多端云保存与本机固定 · iOS 交流舱精修",
          en: "Minimal Office Skin, Cross-Device Persistence & Redesigned Mobile Copilot",
        },
        summary: {
          zh: "顶栏、登录页、指令面板与设置页一键切换「经典灵动 / 简约办公」，默认写入云端账号并在所有登录设备间实时同步；也可在公司电脑单独勾选「仅固定当前设备」；手机端交流舱重构为单行对齐顶栏、全宽三栏模式条与贴底输入框。",
          en: "Toggle between Companion and Minimal Office from the topbar, login screen, Command Palette, or Settings—synced to your account across devices or pinned per workstation—while mobile Copilot adopts a crisp single-row header and bottom-flush composer.",
        },
        points: {
          zh: [
            "职场「简约办公」皮肤：采用现代中性灰白 / 碳黑配色与无衬线字体，移除背景光晕与全站卡通动物形象，伙伴头像转为极简字母徽标，右下角悬浮宠物切换为低调「AI 助手」胶囊，登录页精简为居中单栏登录卡",
            "多端配置云端保存 + 本机独立固定：皮肤偏好存入账号数据库并通过 SSE 在所有已登录设备间实时同步；也可在「六席伙伴 → 时区与通知」将办公电脑独立固定为简约皮肤，不影响个人手机端",
            "消除 iOS 顶部虚化：PWA 状态栏切换为标准主题色模式，移动端交流舱重构为 32px 单行水平导航头并预留安全区上边距，彻底避开 iOS 26 顶部状态栏渐进虚化带",
            "消除交流舱底部大片空白：仅在键盘真正弹出时绑定 `visualViewport` 高度，常态下原生 `top: 0; bottom: 0` 满屏贴底，搭配全宽三栏模式条与清晰分割线",
          ],
          en: [
            "Work-safe Minimal Office skin: clean neutral slate/graphite palette, sans-serif headings, zero ambient glows, zero cartoon mascots (replaced by crisp geometric monograms and a discreet Copilot pill), and a focused single-card login screen",
            "Multi-device cloud sync + optional workstation pin: persists `skin` in your account with live SSE sync across devices, plus a 1-click per-device pin option in Settings so your office PC stays Minimal independently of your phone",
            "Eliminates iOS top status-bar blur: uses standard theme-color PWA status bar and a redesigned compact single-row mobile Copilot header positioned cleanly below the Dynamic Island feather zone",
            "Eliminates bottom blank void: pins Copilot flush to `top: 0; bottom: 0` when the keyboard is closed and only applies `visualViewport` height when an input is actively focused with the virtual keyboard open",
          ],
        },
        visual: "minimal_skin_ios_dock",
        animated: true,
        jumpCabin: "agents",
      },
    ],
  },
  {
    version: "v0.7.2",
    date: "2026-12-09",
    headline: {
      zh: "交流舱原生实时联网搜索 · 全站右滑返回上一级 · iOS 独立 PWA 退出栏与键盘防穿帮精修",
      en: "Copilot Live Web Search, Universal Swipe-Right Back, and iOS PWA Header / Keyboard Viewport Fix",
    },
    intro: {
      zh: "为交流舱接入 OpenAI Responses 原生实时联网搜索（支持查询天气预报、航班动态与实时资讯并附可点击来源链接）；全面支持 iOS 原生手感右滑退出与左边缘右滑返回上一级；彻底修复 iOS 独立 PWA 顶栏被灵动岛遮挡、Safari 键盘弹出后顶栏顶飞/底部穿帮以及暗色启动白屏闪烁。",
      en: "Adds native live Web Search with clickable citations in Copilot, introduces interactive swipe-right-to-dismiss and left-edge swipe-back across cabins and overlays, and fixes iOS standalone PWA header occlusion, Safari virtual-keyboard viewport bleed, and dark-mode startup flash.",
    },
    features: [
      {
        id: "web-search-ios-kbd",
        tag: { zh: "联网搜索 & iOS 精修", en: "Live Web & iOS UX" },
        title: {
          zh: "Copilot 实时联网查证 · 全站右滑返回 · iOS 键盘与加载体验修复",
          en: "Live Web Search in Copilot, Swipe-Right Back & iOS Safari/PWA Viewport Polish",
        },
        summary: {
          zh: "输入框新增「联网」开关，遇到实时天气、航班延误或新闻时自动调用原生联网检索并展示可点击来源；交流舱顶栏常驻「返回」与高对比「×」按钮；所有弹窗/抽屉与页面支持跟手右滑返回；弹出键盘时交流舱紧贴可视视口不再穿帮，深色模式冷启动零白闪。",
          en: "A new Web toggle in Copilot grounds real-time weather, flight status, and news with clickable source pills; Copilot always shows a safe-area Back + Close header; swipe-right dismisses overlays and navigates back across tabs/cabins; VisualViewport sync locks mobile chat flush to the iOS keyboard with zero bleed and zero dark-mode boot flash.",
        },
        points: {
          zh: [
            "原生实时联网搜索：后端接入 OpenAI Responses `web_search` 流式检索，自动识别天气、航班状态、政策汇率等实时问题，前端流式展示「正在联网检索」状态并在回复下方附带可点击来源链接（自动清理追踪参数）",
            "iOS 独立 PWA 退出栏永不丢失：为独立主屏模式设置顶部安全区保底（>= 54px），交流舱顶栏新增左侧「返回」按钮与右侧高对比「×」关闭键，不再被灵动岛或系统状态栏压住",
            "全站右滑返回上一级：交流舱、任务抽屉、指令面板、更新日志及所有弹窗支持跟手右滑关闭；主页面左边缘右滑依次回退子标签（动线地图/账本/周月视图）与上一个舱位，并展示「返回」指示胶囊",
            "Safari 键盘视口与暗色首屏修复：监听 `visualViewport` 实时贴合键盘高度并锁定底层滚动、底部加装不透明防穿帮裙边，彻底消除输入框下方露出背景页的问题；HTML 同步预涂深色主题与 `theme-color`，消除加载白闪",
          ],
          en: [
            "Native live Web Search: streams OpenAI Responses `web_search` results for real-time weather, flight status, and news, surfacing a live searching indicator and clickable cleaned source citation links",
            "Always-visible iOS PWA exit controls: enforces a >= 54px standalone safe-area floor and adds a dedicated Back pill + high-contrast Close button in the Copilot header",
            "Universal swipe-right back: interactive right-swipe dismisses Copilot, Task Drawer, Command Palette, Release Notes, and modals; left-edge swipe steps back through sub-tabs and cabin history with a visual Back pill",
            "Safari keyboard & startup polish: syncs Copilot to `window.visualViewport` with mobile body scroll-lock and an opaque anti-bleed skirt so background cabins never peek under the keyboard, plus pre-paint dark theme boot to eliminate white flash",
          ],
        },
        visual: "web_search_ios_kbd",
        animated: true,
        jumpCabin: "trips",
      },
    ],
  },
  {
    version: "v0.7.1",
    date: "2026-12-09",
    headline: {
      zh: "灵动岛全场景安全区避让 · 双折叠内外屏双形态适配 · 移动端 7 列月历与核心交互精修",
      en: "Dynamic Island Full Safe-Area Polish, Dual-Fold Cover & Inner Split Adaptation, and 7-Column Mobile Month View",
    },
    intro: {
      zh: "针对标准全面屏、iPhone 灵动岛独立 PWA、横屏挖孔以及双折叠手机（344px 窄外屏 + 712–880px 展开内屏 + 动态开合）完成了 22 屏全链路深度验证与精修，全面消除遮挡、缩放抖动与信息折叠问题。",
      en: "Completes a 22-screen mobile audit across standard phones, iPhone Dynamic Island standalone PWAs (portrait & landscape), and bi-fold devices (344px outer cover, 712-880px unfolded inner square screens, and live fold transitions).",
    },
    features: [
      {
        id: "mobile-fold-island",
        tag: { zh: "灵动岛 & 双折叠", en: "Island & Dual-Fold" },
        title: { zh: "灵动岛全界面安全区 · 双折叠展开分屏 · 移动端 7 列月历与防遮挡", en: "Dynamic Island Safe-Area, Dual-Fold Split Drawer & Mobile UX Overhaul" },
        summary: {
          zh: "登录页、顶栏、交流舱、任务抽屉、更新日志、指令面板与访客页全面避让灵动岛与底部手势条；双折叠展开内屏自动启用右侧分屏交流舱与双列看板；移动端月视图升级为真正的 7 列日历 + 当日议程卡。",
          en: "Every header, drawer, modal, toast, and guest surface respects Dynamic Island & Home Indicator insets with 16px zero-zoom iOS inputs; unfolded dual-fold screens unlock side-by-side Copilot drawers and 2-column grids; mobile Month View becomes a true 7-column calendar.",
        },
        points: {
          zh: [
            "灵动岛与横屏全避让：登录顶栏、主顶栏、交流舱头尾、任务抽屉、更新日志与 Toast 统一接入安全区变量，全站移动端输入框升级至 16px 杜绝 iOS 点击自动放大",
            "双折叠内外屏双形态：344px 窄外屏优化登机牌、顶栏与 2 列记账表单；712–880px 展开内屏保留右侧分屏交流舱、2×2 看板、三列伙伴栏与双列席位卡，支持动态开合实时切换",
            "移动端体验精修：月视图升级为 7 列紧凑日历 + 底部选中日议程卡；悬浮伙伴小屏默认收起不遮挡地图缩放与按钮；修复指令面板高亮隐身字并补充触摸关闭按钮",
            "细节补齐：首屏登录按钮一屏直达，修复三列 KPI 缺失分割线与平账建议截断，FinOps 表格支持横向顺滑滑动，移除链接按钮多余下划线",
          ],
          en: [
            "Full Dynamic Island & landscape safe-area protection across Login, Topbar, Copilot, Task Drawer, Release Notes, Modals, and Toasts, plus 16px touch inputs to eliminate iOS auto-zoom",
            "Dual-Fold ergonomics: 344px outer cover adapts boarding passes, topbar, and 2-up expense inputs; 712-880px unfolded inner screens keep right-side split Copilot, 2x2 Kanban, 3-col Crew, and 2-col Companion Seats with live fold transitions",
            "Mobile UX polish: true 7-column Month Calendar with interactive day agenda, auto-compact non-obstructing Companion Perch FAB, high-contrast Command Palette with tap close button",
            "Visual fixes: above-the-fold mobile Login, restored 3-column KPI dividers and full-width Ledger settlements, swipeable FinOps table, and clean borderless-underline link buttons",
          ],
        },
        visual: "mobile_fold_island",
        animated: true,
        jumpCabin: "schedule",
      },
    ],
  },
  {
    version: "v0.7.0",
    date: "2026-12-09",
    headline: {
      zh: "全平台沉浸式 PWA 桌面端 · 原生锁屏推送与图标角标 · 安卓系统分享与 iOS 快捷导入",
      en: "Cross-Platform PWA Suite: Native Lock-Screen Web Push, App Badges, Android Share Target & Universal Quick Import",
    },
    intro: {
      zh: "无需上架应用商店即可安装到 iPhone、安卓与桌面端：补齐高清 PNG 桌面图标与灵动岛安全区适配，内置零依赖 RFC 8291/8292 标准 VAPID 加密锁屏推送与未读角标，同时打通安卓原生「分享 → Orbit」菜单、应用内相册/剪贴板快捷导入与 iOS 快捷指令后台导入接口。",
      en: "Install Orbit like a native app on iOS, Android, and desktop with crisp PNG icons, Dynamic Island safe-area insets, zero-dependency RFC 8291/8292 VAPID encrypted Web Push + unread badges, Android OS Share Sheet integration, and an iOS Shortcut quick-ingest API.",
    },
    features: [
      {
        id: "pwa-push-ingest",
        tag: { zh: "移动端 PWA 套件", en: "Cross-Platform PWA" },
        title: { zh: "iOS / 安卓原生锁屏通知 · 跨应用分享与快捷导入", en: "Lock-Screen Push, OS Share Sheet & Universal Quick Import" },
        summary: {
          zh: "在「六席伙伴 → 时区与通知」一键开启本机锁屏推送与查看安装引导；分诊台与指令面板新增「快捷导入」，支持相册拍照、剪贴板读图/文本、安卓系统分享直达与 iOS 快捷指令后台入库。",
          en: "Enable encrypted lock-screen push and badges in Companions -> Timezones & Notifications; import screenshots, bookings, receipts, subscriptions, or tasks in one tap from Quick Import, Android Share Sheet, or iOS Shortcuts.",
        },
        points: {
          zh: [
            "补齐 180×180 iOS 高清桌面图标、192/512 安卓自适应图标、灵动岛安全区与深浅色动态状态栏融合",
            "新增标准 VAPID 加密 Web Push（支持 iOS 16.4+ 主屏幕、安卓 Chrome/Edge 与桌面端），关闭页面也能收到锁屏通知与桌面未读红点角标",
            "安卓安装 PWA 后自动注册系统「分享 → Orbit」菜单，相册/微信截图直传解析；iOS 提供专属 Bearer 导入接口，配合快捷指令/轻点背板截屏自动入库并弹推送回执",
            "分诊台与 ⌘K 新增「快捷导入」入口，支持相册/拍照、一键读剪贴板图片与文字，自动分流至出行舱、账本、生活金库或工作待办",
          ],
          en: [
            "Crisp 180/192/512 PNG & maskable app icons, Dynamic Island safe-area insets, and dynamic light/dark theme-color status bar",
            "Standard RFC 8291/8292 VAPID Web Push delivers lock-screen notifications and live home-screen unread badges across iOS 16.4+, Android, and desktop",
            "Android WebAPK registers natively in the OS Share Sheet; iOS Shortcuts use a revocable Bearer quick-ingest endpoint with instant push confirmation",
            "Universal Quick Import modal in Triage and Command Palette supports photo/camera capture, clipboard image/text paste, and auto-routing to Trips, Ledger, Vault, or Work",
          ],
        },
        visual: "pwa_push_ingest",
        animated: true,
        jumpCabin: "agents",
      },
    ],
  },
  {
    version: "v0.6.4",
    date: "2026-12-09",
    headline: {
      zh: "统一灵动国漫伙伴画风 · 分诊台文案精简升级为「待确认」",
      en: "Unified Cel Companion Style & Refined Triage Confirmation Copy",
    },
    intro: {
      zh: "根据界面打磨反馈：收口伙伴形象为唯一的「灵动国漫」动态画风（移除冗余的三种次要画风开关），并将分诊台与晨报中的「待拍板」全面升级为更克制现代的「待确认 / 待你确认」。",
      en: "Standardizes all 18 companion seats on the animated Cel art style by removing extra secondary style toggles, and refines Triage labels from dated approval phrasing to clean confirmation copy.",
    },
    features: [
      {
        id: "clean-companion-triage",
        tag: { zh: "界面与文案打磨", en: "UI & Copy Polish" },
        title: { zh: "单一灵动国漫画风 · 分诊台「待确认」清爽文案", en: "Single Animated Cel Style & Clean Triage Labels" },
        summary: {
          zh: "六席伙伴展开形象面板直达 18 款灵动国漫形象选择，不再展示多余画风切换；分诊台指标卡、分区标题、伙伴气泡与晨报统一采用「待确认 / 待你确认」。",
          en: "Companion customization opens straight to the 18 animated Cel animals without redundant style pickers, while Triage KPIs, headings, perch whispers, and briefings use clean confirmation terminology.",
        },
        points: {
          zh: [
            "移除「哑光微雕 / 专色版画 / 几何切面」三种多余画风，全部 18 种动物统一采用支持动态姿态的「灵动国漫」画风",
            "六席伙伴展开面板精简为直接选动物形象，席位标签同步精简为动物名称（如「德文卷毛猫」）",
            "分诊台指标卡、标题、伙伴气泡、快捷提问与晨报全面将「待拍板 / 待你拍板」替换为「待确认 / 待你确认」",
          ],
          en: [
            "Removes secondary Matte, Print, and Planar styles; all 18 companions standardize on the animated Cel style",
            "Companion drawer opens directly to the animal selector with a cleaner seat badge",
            "Refines Triage KPI cards, section headers, companion whispers, quick prompts, and briefings to clean confirmation terminology",
          ],
        },
        visual: "clean_companion_triage",
        animated: true,
        jumpCabin: "triage",
      },
    ],
  },
  {
    version: "v0.6.3",
    date: "2026-12-09",
    headline: {
      zh: "带方向箭头与序号的实景交互地图 · 240+ 全球机场与动态地理编码 · 一键直跳 Google / 高德地图",
      en: "Directional Sequenced Live Tile Maps, 240+ Global Airports & Geocoding, and Native Map Handoff",
    },
    intro: {
      zh: "全面升级出行舱地图引擎：每段航线与城市动线均标明顺序编号（1/2/3/4）与落地箭头，内置免 Key 实景瓦片地图（全球实景 + 高德街道 + 离线矢量三模切换，支持拖拽缩放），扩充至 240+ 全球机场并接入 SQLite 缓存动态地理编码，杜绝「生成不了的地图」。",
      en: "Upgrades Trips maps with numbered directional flight arcs, a zero-key interactive tile engine (Live Global, AMap Streets with GCJ-02 alignment, and Offline Schematic), 240+ built-in airports plus cached live geocoding, and one-tap handoff to Google Maps, AMap, or Apple Maps.",
    },
    features: [
      {
        id: "hybrid-arrow-map",
        tag: { zh: "出行实景地图", en: "Live Route Map" },
        title: { zh: "航线方向箭头与序号高亮 · 实景 / 高德 / 矢量三模切换", en: "Directional Sequenced Arcs & 3-Mode Interactive Map" },
        summary: {
          zh: "每段航班自动标出顺序编号与落点箭头（支持点击航段卡片单独高亮），可在全球实景瓦片、高德中文街道与离线矢量简图间自由切换，无需配置任何第三方 API Key。",
          en: "Every flight and city leg renders a sequence badge, mid-arc directional marker, and arrival arrowhead with click-to-spotlight focus across Live Global, AMap Streets, and Offline Schematic views.",
        },
        points: {
          zh: [
            "航线与城市动线新增顺序编号（1 · CA725 / 2 · MM111）、中段航向机标与落点箭头，往返航段自然分弧不再混淆方向",
            "新增后端磁盘缓存瓦片代理：支持「实景地图」「高德街道（国内火星坐标自动对齐、境外无缝补全）」「矢量简图（离线兜底）」自由切换与拖拽缩放",
            "内置机场库由 64 个扩充至 240+（涵盖清迈/普吉/巴厘岛/冰岛/丽江/阿勒泰等），并接入 SQLite 缓存的动态地理编码，小众城市、高铁站与酒店也能精准落点",
            "站点列表与「出示卡」新增一键跳转 Google 地图、高德地图与 Apple 地图，出门步行/打车直接唤起原生导航",
          ],
          en: [
            "Numbered leg pills (1 · CA725, 2 · MM111), mid-arc plane markers, trimmed arrival arrowheads, and click-to-spotlight leg focus",
            "Cached same-origin tile proxy powers Live Global, AMap Streets (auto WGS-84 to GCJ-02 in China + overseas tile fallback), and Offline Schematic modes with zoom & pan",
            "Expanded airport catalog to 240+ global & regional hubs plus SQLite-cached geocoding for arbitrary cities, rail stations, and hotels",
            "One-tap external handoff to Google Maps, AMap, and Apple Maps directly from stop rows and the Driver Card modal",
          ],
        },
        visual: "hybrid_arrow_map",
        animated: true,
        jumpCabin: "trips",
      },
    ],
  },
  {
    version: "v0.6.2",
    date: "2026-12-09",
    headline: {
      zh: "Forge 周报富文本排版渲染 · 纯文本/Markdown 双格式复制与一键存入复盘",
      en: "Rendered Editorial Forge Weekly Reports, Dual Export & One-Click Journal Archive",
    },
    intro: {
      zh: "Forge 周报弹窗不再裸露原始 Markdown 符号，默认以清晰的标题层级、强调要点与排版阅读视图呈现，同时提供纯文本复制、Markdown 导出及一键归档至生活复盘随笔。",
      en: "Forge Weekly Reports now render rich editorial typography in-app instead of raw Markdown syntax, paired with plain-text copy, Markdown export for external docs, and one-click archiving to Life Journal.",
    },
    features: [
      {
        id: "forge-rendered-report",
        tag: { zh: "工作舱体验", en: "Work Editorial" },
        title: { zh: "Forge 周报富文本渲染 · 双格式复制与一键归档复盘", en: "Rich Rendered Weekly Report, Plain/Markdown Copy & Journal Archive" },
        summary: {
          zh: "自动将标题、有序/无序列表、加粗与引用渲染为易读的排版卡片；Markdown 仅作为复制给飞书/Notion/GitHub 的导出格式，日常阅读更清爽。",
          en: "Renders headings, lists, bold metrics, and quotes cleanly in-app while keeping Markdown strictly as an optional export format for Notion, Feishu, or GitHub.",
        },
        points: {
          zh: [
            "周报正文默认渲染为带分隔标题与高亮要点的富文本视图，不再显示 ## / - 等原始标记",
            "新增「复制文本」（去标记纯文本，适合直接发聊天/邮件）与「复制 Markdown」（适合粘贴到文档工具）",
            "新增「存入复盘」，一键将本周总结归档至生活舱 · 复盘随笔",
          ],
          en: [
            "Renders headings, lists, bold metrics, and quotes cleanly without raw ## or - syntax",
            "Offers both Copy text (clean plain text for IM/email) and Copy Markdown (for Notion/GitHub/docs)",
            "One-click Save to Journal archives the weekly summary directly into Life Cabin's Reflection Journal",
          ],
        },
        visual: "forge_rendered_report",
        animated: true,
        jumpCabin: "work",
      },
    ],
  },
  {
    version: "v0.6.1",
    date: "2026-12-09",
    headline: {
      zh: "真实地理海岸线底图 · 日程月视图与中文地域时区 · 纯净私有空间",
      en: "Geographic Coastline Basemap, Schedule Month View, Localized Chinese Cities & Cleaner Workspace",
    },
    intro: {
      zh: "响应体验反馈：为航线走廊补齐离线矢量地理底图与不截断的航段卡片，日程舱正式上线月视图并全面支持中文城市/时区名称，同时移除不需要的 Prism 联动入口与初始默认占位日程。",
      en: "Adds an offline vector geographic basemap with legible flight-leg cards, introduces Month View and native Chinese city/timezone labels in Schedule, and removes unneeded Prism clutter and starter placeholder blocks.",
    },
    features: [
      {
        id: "geo-corridor-map",
        tag: { zh: "出行地图", en: "Geo Basemap" },
        title: { zh: "真实地理海岸线矢量底图 · 完整航段卡片不截断", en: "Vector Coastline Basemap & Un-truncated Flight-Leg Cards" },
        summary: {
          zh: "航线走廊与城市动线改用等比例地理投影，内置中国沿海、朝鲜半岛、日本列岛（北海道/本州/四国/九州）及全球矢量海岸线、经纬网与比例尺，并修复下方航段卡片被挤扁截断的问题。",
          en: "Projects routes with true latitude aspect correction over offline vector coastlines (China, Korea, Japan's main islands, SE Asia, and global continents), graticules, and a scale bar, with roomy leg cards below.",
        },
        points: {
          zh: [
            "内置离线矢量海陆底图（中国东岸、韩半岛、日本北海道/本州/九州/四国与全球陆块），离线秒开且适配深浅主题",
            "新增经纬网格标注、海域标签、指北针与动态公里比例尺，真实地理比例不再拉伸变形",
            "下方航段条改为宽幅自适应双列卡片，完整展示航班号（D1 · CA725）、起降机场与里程耗时",
          ],
          en: [
            "Offline vector ocean/land basemap with high-detail East Asia coastlines and global landmasses in light & dark themes",
            "Aspect-ratio-locked projection with lat/lon graticule labels, compass rose, and dynamic metric scale bar",
            "Wide responsive leg cards below the map display full flight numbers, origin → destination, distance, and duration without clipping",
          ],
        },
        visual: "geo_corridor_map",
        animated: true,
        jumpCabin: "trips",
      },
      {
        id: "schedule-month-zh",
        tag: { zh: "日程与时区", en: "Month & Cities" },
        title: { zh: "日程新增「月视图」· 全界面中文城市与地域时区显示", en: "New Schedule Month View & Native Chinese City/Timezone Labels" },
        summary: {
          zh: "日程与时区新增「月视图」全景月历，一屏总览整月日程与跨天出行航班；中文模式下所有顶栏时钟、时区切换器与时间轴全面显示中文城市名（上海 / 伦敦 / 东京）。",
          en: "Adds a 7-column Month View alongside Day and Week views to scan an entire month of focus blocks and travel spans at once, plus native Chinese city names across clocks, dropdowns, and timelines.",
        },
        points: {
          zh: [
            "日程舱新增「月视图」（日 / 周 / 月三视图切换），支持按月翻页、显示跨天出行条与每日事件胶囊，点击日期直达日视图",
            "中文版顶栏时钟、时区卡片与下拉选项由英文三字码升级为中文地名（如「上海 · UTC+8」「伦敦 · UTC+0」「东京 · UTC+9」）",
            "移除注册时自动写入周一的 6 条默认占位巡检日程及多余的 Prism 同步按钮，保持个人空间清爽纯净",
          ],
          en: [
            "New Month View (Day / Week / Month switcher) with month navigation, travel span bars, event pills, and click-to-drill into Day View",
            "Chinese locale now displays localized city names (上海, 伦敦, 东京, 纽约) instead of raw 3-letter codes across clocks and selectors",
            "Removes unneeded Prism sync buttons and fake starter agent-duty blocks from new and existing private workspaces",
          ],
        },
        visual: "schedule_month_zh",
        animated: true,
        jumpCabin: "schedule",
      },
    ],
  },
  {
    version: "v0.6.0",
    date: "2026-12-09",
    headline: {
      zh: "全舱深度进化 · 硬核中转雷达 · ⌘K 全局穿透 · 日程拖拽与主动值守心跳",
      en: "Deep-Cabin Upgrade: Transfer Radar, Omni-Search, Interactive Timeline & Proactive Heartbeat",
    },
    intro: {
      zh: "Orbit 一次打通出行、协作、日程、工作、生活与后台值守四大深水区：航班转机预警与按人分摊账本、全舱可撤回 Copilot 读写与 ⌘K 全局穿透、日程拖拽缩放与双向 ICS 订阅、以及 6 席伙伴的后台主动巡检心跳。",
      en: "A four-wave capability leap across Orbit: transfer-risk radar and custom-split trip ledgers, reversible full-cabin Copilot CRUD and Omni-Search, drag-to-move/resize timelines with persistent ICS sync, and proactive background companion heartbeats.",
    },
    features: [
      {
        id: "trips-radar-ledger",
        tag: { zh: "出行深水区", en: "Trips Deep Loop" },
        title: { zh: "硬核中转排雷雷达 · 小票智能记账 · 按人分摊与 .ics 导出", en: "Transfer-Risk Radar, Smart Receipt Ledger & Trip .ics Export" },
        summary: {
          zh: "自动识别同日紧迫转机（<90m）、跨机场中转（<240m）与多日行程漏订酒店；账本支持按同行人自由分摊、小票一键解析，并支持一键导出整趟行程 .ics 日历。",
          en: "Flags tight (<90m) and cross-airport (<240m) connections plus missing hotel stays; adds per-member expense splits, smart receipt parsing, session-scoped offline trip cache, and full .ics calendar export.",
        },
        points: {
          zh: [
            "出行雷达自动检测同日短转机、跨机场转机与未录入住宿风险，并移除固定模板文案",
            "同行账本新增消费分类、按指定同行人自定义分摊及 Roam 小票智能识别记账",
            "支持一键导出整趟行程 .ics 日历，并在当前会话内提供出行信息离线缓存（登出即清除）",
          ],
          en: [
            "Trip Radar detects tight transfers (<90m), cross-airport swaps (<240m), and missing hotel stays",
            "Trip Ledger adds category selection, per-member custom splits, and Roam Smart Receipt parsing",
            "One-click itinerary .ics calendar export plus session-scoped offline trip pack cache (wiped on sign-out)",
          ],
        },
        visual: "trips_radar_ledger",
        animated: true,
        jumpCabin: "trips",
      },
      {
        id: "copilot-omni-crud",
        tag: { zh: "全局与生活", en: "Copilot & Life" },
        title: { zh: "⌘K 全舱穿透搜索 · Copilot 全量可撤回读写 · 订阅成本与分席模型路由", en: "⌘K Omni-Search, Full-Cabin Reversible Copilot CRUD & Subscription Cost Strip" },
        summary: {
          zh: "⌘K 一次检索任务、航班、日程、证照、习惯、复盘与伙伴记忆并直达高亮；对话助手新增 6 项可撤回读写动作；生活金库支持月度/年化订阅统计、编辑删除与账单智能识别。",
          en: "⌘K searches tasks, trip items, blocks, vault entries, habits, journal, and memories with jump-and-focus; Copilot gains 6 reversible CRUD actions; Life Vault tracks monthly/annual subscription burn with full CRUD and smart bill parsing.",
        },
        points: {
          zh: [
            "⌘K 全局指令面板支持跨舱实时搜索与键盘上下键直达对应条目",
            "Copilot 新增改/删行程项、删日程块、记旅行账单、习惯打卡、更新生活金库 6 项可撤回动作",
            "生活金库新增月均/年化订阅看板、智能账单解析、编辑删除与按周期续期，FinOps 支持按席位配置模型覆盖与月预算",
          ],
          en: [
            "⌘K Omni-Search indexes all cabins with keyboard navigation and jump-and-focus",
            "Copilot adds 6 reversible actions: update/delete trip items, delete blocks, log expenses, toggle habits, update vault",
            "Life Vault gains monthly/annual subscription strip, Smart Parse, edit/delete, and cycle-aware renew; Agents FinOps adds per-seat model & budget overrides",
          ],
        },
        visual: "copilot_omni_crud",
        animated: true,
        jumpCabin: "life",
      },
      {
        id: "schedule-drag-ics",
        tag: { zh: "日程与工作", en: "Schedule & Work" },
        title: { zh: "日程拖拽缩放 · Tempo 重排预览 · 持久 ICS 订阅与 Forge 周报", en: "Drag-to-Move/Resize Timeline, Reflow Diff Preview, Persistent ICS & Forge Weekly Report" },
        summary: {
          zh: "日视图支持自适应早晚时段、15 分钟吸附拖拽平移/拉伸时长及点击时段快建；Tempo 重排先预览前后对照；任务抽屉联动实际专注耗时并支持一键生成 Forge 周报。",
          en: "Day timeline adapts to early/late blocks with 15-min snap drag-move/resize and click-gutter quick add; Tempo Reflow previews Before/After diffs; Task Drawer tracks actual focus minutes and Work Cabin generates Forge Weekly Reports.",
        },
        points: {
          zh: [
            "日程时间轴自动扩展早晚航班时段，支持指针拖拽平移、底边拉伸改时长与点击小时快建",
            "Tempo 重排升级为先预览变更对照再确认应用；ICS 订阅支持 UID 增量更新、取消同步、刷新与删除",
            "工作舱任务卡片与抽屉展示实际专注/预估耗时，支持一键排入今日、启动番茄钟与生成 Forge Markdown 周报",
          ],
          en: [
            "Adaptive early/late timeline hours with 15-min snap pointer drag-move, bottom-edge resize, and gutter click-to-add",
            "Tempo Reflow previews Before/After diffs before applying; persistent ICS subscriptions support UID upsert, cancellation sync, refresh, and delete",
            "Work cards and Task Drawer roll up actual vs estimated focus minutes with 1-click Timebox, Start Focus, and Forge Weekly Reports",
          ],
        },
        visual: "schedule_drag_ics",
        animated: true,
        jumpCabin: "schedule",
      },
      {
        id: "proactive-heartbeat",
        tag: { zh: "主动值守", en: "Proactive Heartbeat" },
        title: { zh: "六席伙伴后台巡检心跳 · 自动晨报与真实 Prism 桥接", en: "Background Companion Heartbeat, Auto Morning Briefing & Live Prism Bridge" },
        summary: {
          zh: "生产环境正式启用 10 分钟后台心跳，六席伙伴按专长主动监测中转风险、停滞任务与疲劳节律；自动刷新外部 ICS 日历并按需推送每日晨报。",
          en: "Production enables a 10-minute background heartbeat: all 6 companions monitor domain signals (transfer risks, stalled tasks, focus fatigue), auto-refresh external ICS feeds, and deliver once-daily morning briefings.",
        },
        points: {
          zh: [
            "新增 Roam/Scout 行程风险信号、Forge 停滞任务信号与 Iggy 疲劳/晚间打卡信号",
            "后台心跳每 10 分钟巡检一次，自动刷新超 6 小时的外部 ICS 订阅并在早间窗口自动推送晨报",
            "生产模式 Prism 同步改用真实状态检查，不再注入测试用模拟行情卡片",
          ],
          en: [
            "Adds Roam/Scout trip-risk signals, Forge stalled-task signals, and Iggy focus-fatigue/evening habit cues",
            "10-minute background heartbeat auto-refreshes stale ICS feeds (>6h) and sends once-daily morning briefings",
            "Production Prism sync reports live webhook bridge readiness without injecting synthetic demo cards",
          ],
        },
        visual: "proactive_heartbeat",
        animated: true,
        jumpCabin: "agents",
      },
    ],
  },
  {
    version: "v0.5.3",
    date: "2026-12-08",
    headline: {
      zh: "航线走廊多机场精准识别 · 移动端防重叠排布与顶栏徽章修复",
      en: "Accurate Multi-Airport Corridor Parsing & Mobile Map Polish",
    },
    intro: {
      zh: "修复「北京大兴 / 东京羽田 / 上海虹桥」等多机场城市被前缀误拆成同城短途线的问题，补齐国内与东亚 30+ 常用机场，并全面升级手机端航线走廊地图的防重叠排布与顶栏版本号显示。",
      en: "Fixes multi-airport city mis-parsing (e.g. Beijing Daxing, Tokyo Haneda, Shanghai Hongqiao), adds 30+ Chinese and regional airports, and upgrades mobile flight corridor legibility and topbar badge rendering.",
    },
    features: [
      {
        id: "multi-airport-corridor",
        tag: { zh: "航线引擎", en: "Corridor Engine" },
        title: { zh: "多机场城市精准消歧 · 补齐国内与日韩 30+ 常用机场", en: "Multi-Airport Disambiguation & 30+ Domestic/Regional Hubs" },
        summary: {
          zh: "按航线箭头与精准机场名优先解析起降端，不再将「东京羽田 → 北京大兴」误判为同城航段，且自动补全登机牌三字码与北海道目的地标题。",
          en: "Resolves origin and destination endpoints cleanly without prefix collisions, adds 30+ domestic/regional hubs, and displays accurate destination titles and IATA codes.",
        },
        points: {
          zh: [
            "修复「北京大兴 PKX / 首都 PEK」「东京羽田 HND / 成田 NRT」「上海虹桥 SHA / 浦东 PVG」等双机场城市前缀冲突",
            "新增武汉天河（WUH）、大连周水子（DLC）、西安、重庆、青岛、哈尔滨、函馆、冲绳等 30+ 常用机场及北海道、洞爷湖坐标",
            "已有航班登机牌即使标题未含英文三字码，也会自动推断并展示出发/到达 IATA 机场代码",
          ],
          en: [
            "Fixes prefix collisions across dual-airport metros (PKX/PEK, HND/NRT, SHA/PVG, CTU/TFU, ITM/KIX, GMP/ICN)",
            "Adds 30+ hubs including Wuhan (WUH), Dalian (DLC), Xi'an (XIY), Chongqing (CKG), Qingdao (TAO), Hakodate (HKD), and Hokkaido coordinates",
            "Boarding passes automatically infer and show origin/destination IATA codes even for Chinese-only titles",
          ],
        },
        visual: "flight_corridor",
        animated: true,
        jumpCabin: "trips",
      },
      {
        id: "mobile-corridor-ui",
        tag: { zh: "移动体验", en: "Mobile UX" },
        title: { zh: "同城双机场防碰撞间距 · 移动端清晰角标与顶栏修复", en: "Anti-Overlap Pin Spacing & Mobile Topbar Badge Fix" },
        summary: {
          zh: "地图投影新增最小视觉间距算法，让羽田/成田等近邻机场自动错开不叠字，航段角标与下方里程列表一目了然。",
          en: "Pin repulsion separates nearby metro airports like HND and NRT cleanly, paired with crisp flight-code pills, smart label placement, and a fixed mobile version badge.",
        },
        points: {
          zh: [
            "地图投影自动对近邻机场（如 HND 与 NRT）施加最小间距排斥，并智能上下错位机场名称与白边描边防遮挡",
            "航线弧线中点改用高对比度航班号胶囊，地图下方新增按天航段里程明细并去重机场出示卡",
            "修复窄屏手机端顶栏版本号胶囊文字被隐藏成空白椭圆的问题",
          ],
          en: [
            "Automatic pin separation prevents nearby airports (e.g. HND & NRT) from overlapping, with smart above/below halo labels",
            "Arc midpoints render crisp flight-code pills while a chronological leg strip below shows full mileage and deduplicated airport cards",
            "Fixes mobile topbar CSS selector so the version pill displays cleanly on narrow screens",
          ],
        },
        visual: "release_center",
        animated: true,
        jumpCabin: "trips",
      },
    ],
  },
  {
    version: "v0.5.2",
    date: "2026-12-08",
    headline: {
      zh: "智能导入订单正式接入视觉大模型 · 联程多段一键批量提取",
      en: "Vision LLM Smart Booking Import & Multi-Leg Batch Extraction",
    },
    intro: {
      zh: "修复「智能导入订单」此前仅走本地正则与独立 Gemini Key 的问题，现已全面接入工作区已配置的统一多模态大模型网关，支持订单截图直读、剪贴板粘贴与多段联程航班批量核对写入。",
      en: "Smart Booking Import now connects directly to your configured multimodal LLM gateway instead of local regex fallbacks, supporting screenshot vision, clipboard paste, and multi-leg batch extraction.",
    },
    features: [
      {
        id: "smart-booking-llm",
        tag: { zh: "视觉大模型", en: "Vision LLM" },
        title: { zh: "接入统一多模态大模型网关 · 截图直读与透明状态提示", en: "Unified Multimodal Gateway & Transparent Engine Status" },
        summary: {
          zh: "直接复用管理台已配置的 OpenAI 兼容网关、Gemini 或 DeepSeek 模型，自动高清压缩大体积截图并补全三字码与起降双时区。",
          en: "Reuses your configured OpenAI-compatible, Gemini, or DeepSeek gateway with automatic screenshot compression, IATA enrichment, and dual-timezone detection.",
        },
        points: {
          zh: [
            "解析结果顶部实时标注当前识别模型名（如 gpt-6.2-sol），若预算触顶或网关不支持视觉则明确提示回退原因",
            "支持在输入框直接 Ctrl/Cmd+V 粘贴剪贴板截图，自动缩放高清大图并展示缩略图预览与移除按钮",
            "自动脱敏证件号、手机号与银行卡号，并纳入 Roam 的算力账本统计",
          ],
          en: [
            "Displays the exact model that parsed your booking, or the concrete fallback reason if vision or budget is unavailable",
            "Paste screenshots directly via Ctrl/Cmd+V with automatic client-side downscaling and thumbnail preview",
            "Redacts sensitive IDs, card numbers, and phone numbers while metering usage in Roam's FinOps ledger",
          ],
        },
        visual: "smart_booking_llm",
        animated: true,
        jumpCabin: "trips",
      },
      {
        id: "batch-booking-drafts",
        tag: { zh: "批量导入", en: "Batch Import" },
        title: { zh: "单张联程 / 往返截图一次提取多段航程与住宿", en: "Multi-Leg & Round-Trip Batch Review in One Shot" },
        summary: {
          zh: "上传包含去程、中转、返程的多段机票截图或长确认单，Roam 会按时间顺序拆分出全部草稿卡片，逐条微调后一键批量写入。",
          en: "Upload a round-trip or connecting flight screenshot to extract every leg chronologically, tweak or drop individual cards, and commit all at once.",
        },
        points: {
          zh: [
            "单次最多提取 8–12 段航程、高铁、酒店或定时活动，自动按行程起始日期换算归属第几天与跨日偏移（+d）",
            "每张识别卡片均可独立修改类型、航班号、起降时间、非预设 IANA 时区与航站楼备注，或单点移除多余项",
            "一键「确认写入（N 项）」后同步刷新登机牌、周/日日程与航线走廊动线图",
          ],
          en: [
            "Extracts multiple flights, trains, stays, or activities with automatic trip day index and arrival day offset (+d)",
            "Edit any field or custom IANA timezone per card, or remove unwanted items before saving",
            "Batch-commit writes every confirmed booking and refreshes Schedule and Route Map immediately",
          ],
        },
        visual: "multi_flight_import",
        animated: true,
        jumpCabin: "trips",
      },
    ],
  },
  {
    version: "v0.5.1",
    date: "2026-12-08",
    headline: {
      zh: "航班票务一键删除与原地纠错 · 行程全生命周期管理",
      en: "Flight & Booking Edit/Delete Controls & Trip Management",
    },
    intro: {
      zh: "当截图识别或手动录入的航班、酒店、站点出现偏差时，现可直接原地微调字段或一键安全删除，并实时同步更新周/日日程与航线走廊动线图。",
      en: "Fix misrecognized flights or duplicate bookings directly in place or delete them cleanly, with instant sync to your schedule and route map.",
    },
    features: [
      {
        id: "booking-editor",
        tag: { zh: "出行舱", en: "Trips" },
        title: { zh: "航班 / 酒店 / 站点一键删除与原地纠错", en: "1-Click Delete & In-Place Edit for Flights & Stops" },
        summary: {
          zh: "每张登机牌卡片、酒店卡片、按天行程条目与准备清单均支持编辑和删除，修改后自动联动日程与动线图。",
          en: "Every boarding pass, stay card, itinerary stop, and packing item now supports quick edits and safe deletion.",
        },
        points: {
          zh: [
            "登机牌底部与右侧按天行程均提供「编辑」与「删除」按钮，支持微调航班号、航线、起降时间、时区、跨日偏移与航站楼备注",
            "删除航班或站点时会弹出二次确认，确认后同步从周/日日程和航线走廊地图中移除，不再残留错误航段",
            "准备清单条目支持单点快速清理，整段误建行程也支持所有者编辑日期或确认删除",
          ],
          en: [
            "Edit flight codes, routes, times, timezones, day offsets, and terminal notes directly from boarding passes or daily rows",
            "Confirmed deletion automatically clears the corresponding schedule block and flight corridor leg",
            "Packing items delete in one click, and trip owners can edit dates/timezones or delete mistakenly created trips",
          ],
        },
        visual: "booking_editor",
        animated: true,
        jumpCabin: "trips",
      },
      {
        id: "release-sync",
        tag: { zh: "实时联动", en: "Live Sync" },
        title: { zh: "修改即同步日程与航线图", en: "Instant Schedule & Route Map Recalculation" },
        summary: {
          zh: "无需手动刷新或重复录入，航班时间与航段删改后，忙碌时长、跨时区冲突与航程公里数即时重算。",
          en: "Editing or removing any flight leg immediately recalculates busy minutes, free slots, and corridor mileage.",
        },
        points: {
          zh: [
            "删除错误识别的航班后，周视图忙碌分钟与空闲时段立即恢复准确",
            "修正起降时间或时区后，日视图时间轴与出发日提示同步更新",
          ],
          en: [
            "Removing a wrong flight immediately frees its window in Week Matrix and free-slot discovery",
            "Adjusting departure/arrival times or timezones updates Day Timeline and local-time hints live",
          ],
        },
        visual: "flight_schedule",
        animated: true,
        jumpCabin: "schedule",
      },
    ],
  },
  {
    version: "v0.5.0",
    date: "2026-12-08",
    headline: {
      zh: "航旅日程贯通 · 航线走廊地图 · 全新丝滑交流舱",
      en: "Flights on Schedule, Flight Corridor Map & Editorial Copilot",
    },
    intro: {
      zh: "出行舱录入的航班现已自动同步到周/日日程与跨城航线图，交流舱也完成了轻盈化重构，并新增常驻版本号与图文更新中心。",
      en: "Recorded trip flights now project directly onto your Day & Week schedules and corridor map, alongside a redesigned Copilot stream and visual release center.",
    },
    features: [
      {
        id: "flight-schedule",
        tag: { zh: "日程与时区", en: "Schedule & TZ" },
        title: { zh: "航班与行程自动映射周 / 日日程", en: "Automatic Trip & Flight Schedule Projection" },
        summary: {
          zh: "在出行舱录入的航班与定时活动会自动换算到你的家乡时区，直接出现在周视图与日视图时间轴上。",
          en: "Timed flights and itinerary stops convert cleanly into your home timezone across both Week Matrix and Day Timeline.",
        },
        points: {
          zh: [
            "跨时区起降自动换算（如东京 13:55–15:50 映射为上海 12:55–14:50），并保留当地时间角标",
            "自动计入每日忙碌时长、空闲槽位与冲突检测，避免飞行途中被误排会议",
            "出行期间每日顶部显示可点击的行程条（如 日本札幌 · D1/D2），一键直达出行舱",
          ],
          en: [
            "Converts cross-timezone departures & arrivals into your home timezone with local-time hints",
            "Counts flight windows toward busy minutes, free-slot discovery, and conflict detection",
            "Shows clickable trip day banners (e.g. Sapporo · D1/D2) across every day of your trip",
          ],
        },
        visual: "flight_schedule",
        animated: true,
        jumpCabin: "schedule",
      },
      {
        id: "flight-corridor",
        tag: { zh: "出行舱", en: "Trips" },
        title: { zh: "跨城航线走廊动线地图", en: "Multi-City Flight Corridor Route Map" },
        summary: {
          zh: "即使行程中只录入了多段航班，动线地图也能自动绘制跨城弧线航路，不再出现空白画布。",
          en: "Even transit-only itineraries now render curved flight arcs with distances, durations, and airport cards.",
        },
        points: {
          zh: [
            "自动识别常见机场与城市坐标（如杭州 HGH、大阪 KIX、札幌 CTS、东京 NRT），以贝塞尔弧线绘制航路",
            "全部天数视图自动去重同城机场坐标，按天筛选可单独查看去程或返程航段",
            "包含酒店/景点时自动支持「城市动线 / 航线走廊」双视角切换，并新增札幌地标出示卡",
          ],
          en: [
            "Plots recognized airports with curved Bezier arcs, flight badges, distances, and durations",
            "Deduplicates shared hubs on All Days while keeping Day-by-Day outbound & return views crisp",
            "Supports City Route / Flight Corridor toggle when local stops exist, plus Sapporo driver cards",
          ],
        },
        visual: "flight_corridor",
        animated: true,
        jumpCabin: "trips",
      },
      {
        id: "editorial-chat",
        tag: { zh: "交流舱", en: "Copilot Dock" },
        title: { zh: "全新编辑流对话 UI 与一体化确认卡", en: "Editorial Chat Stream & Unified Plan Card" },
        summary: {
          zh: "告别多层嵌套边框与生硬纯文本块，把回执、清单与确认按钮整合为一张轻盈顺手的卡片。",
          en: "Replaces nested bordered widgets with an airy editorial stream, rich text formatting, and one unified change card.",
        },
        points: {
          zh: [
            "一体化变更卡 `.orbit-plan-card` 整合步骤预览、领域图标、确认写入、定位查看、回放与撤回",
            "新增轻量富文本渲染：自动美化要点列表、加粗重点、航班号胶囊与等宽时间段",
            "修复「继续？」「可以帮我录入吗？」等追问被误判为只读问答的问题，底部升级自适应圆角输入胶囊",
          ],
          en: [
            "Merges receipts, action badges, and step manifests into one tactile confirmation card",
            "Formats bullet lists, bold callouts, flight code pills, and tabular timestamps automatically",
            "Preserves actions on polite follow-ups ('Continue?', 'Can you import this?') with an auto-growing composer",
          ],
        },
        visual: "editorial_chat",
        animated: true,
        jumpCabin: "triage",
      },
      {
        id: "release-center",
        tag: { zh: "版本中心", en: "Release Center" },
        title: { zh: "界面常驻版本号与可视化更新日志", en: "Persistent Version Badge & Visual Changelog" },
        summary: {
          zh: "侧边栏、顶栏、登录页与 ⌘K 指令面板均可随时查看当前版本号与构建号，新版发布自动弹出图文说明。",
          en: "Always see your live semantic version & build hash, with an automatic What's New visual showcase on every upgrade.",
        },
        points: {
          zh: [
            "侧边栏与移动端顶栏常驻版本徽章（v0.5.0），未读新版自动点亮提示圆点",
            "每次上线新版本后首次打开自动弹出图文/动效更新日志，随时可回看历史版本",
            "支持在每项更新卡片内一键「前往体验」，直接跳转到对应功能舱",
          ],
          en: [
            "Persistent version pill in the sidebar, topbar, login screen, and Command Palette",
            "Automatically highlights detailed feature points with motion previews whenever Orbit updates",
            "Includes one-click 'Try it' shortcuts straight to each upgraded cabin",
          ],
        },
        visual: "release_center",
        animated: false,
      },
    ],
  },
  {
    version: "v0.4.0",
    date: "2026-12-08",
    headline: {
      zh: "毫秒级流式秒回 · Prism 虚拟鼠标演示 · 一键建程入舱",
      en: "Instant Streaming Replies, Guided Virtual Cursor & 1-Click Trip Import",
    },
    intro: {
      zh: "借鉴 Prism 交互标准，全面升级交流舱发送响应速度、跨舱虚拟指针演示以及从截图一键创建完整多航段行程的能力。",
      en: "Upgrades Copilot responsiveness to 0ms optimistic sends, adds a Prism-inspired guided virtual pointer, and supports atomic multi-flight trip creation.",
    },
    features: [
      {
        id: "virtual-cursor",
        tag: { zh: "协同动效", en: "Guided UX" },
        title: { zh: "0ms 乐观上屏流式对话 & 虚拟鼠标跟随", en: "0ms Streaming Chat & Guided Virtual Cursor" },
        summary: {
          zh: "回车瞬间上屏并开启 60fps 渐进打字机流式输出，支持「演示 / 极速」双模式跨舱自动点击引导。",
          en: "Messages appear immediately with 60fps typewriter streaming and optional guided virtual mouse walkthroughs.",
        },
        points: {
          zh: [
            "后端 SSE 增量解码 JSON 回复字段，搭配中止生成按钮与实时进度光带",
            "演示模式下虚拟指针平滑移动并触发双环点击水波纹，检测到手动滚轮或点击立即暂停礼让",
          ],
          en: [
            "Incremental SSE JSON reply streaming with instant Stop control and top shimmer bar",
            "Smooth virtual cursor with double-ring click ripples that pauses immediately on manual input",
          ],
        },
        visual: "virtual_cursor",
        animated: true,
        jumpCabin: "triage",
      },
      {
        id: "multi-flight-import",
        tag: { zh: "智能入舱", en: "Smart Ingest" },
        title: { zh: "订单截图直读与多航段一键建程", en: "Screenshot Vision & Atomic Multi-Flight Import" },
        summary: {
          zh: "粘贴航班截图后无需手动先建旅行，伙伴直接组装「新建行程 + 多段航班」整包草稿一键写入。",
          en: "Upload a flight screenshot and confirm one atomic bundle that creates the trip and every cross-timezone flight leg.",
        },
        points: {
          zh: [
            "新增 `create_trip` 动作与 `trip_id: new` 跨步骤自动绑定，支持完整日期与起降时区字段",
            "整包写入支持一键原子撤回，误操作可干净回滚",
          ],
          en: [
            "Atomic `create_trip` + `trip_id: new` chaining preserves dates, badges, and origin/destination timezones",
            "Full one-click undo cleanly reverses the entire imported trip bundle",
          ],
        },
        visual: "multi_flight_import",
        animated: true,
        jumpCabin: "trips",
      },
    ],
  },
  {
    version: "v0.3.0",
    date: "2026-12-07",
    headline: {
      zh: "六席全身动态萌宠伙伴 · 双轨日程共享门户",
      en: "Six Animated Companions & Dual-Track Schedule Sharing Portal",
    },
    intro: {
      zh: "确立 Orbit 轻松温暖的六席伙伴形象与右下角灵动伴飞体验，同时上线免登录口令保护的外部日程门户。",
      en: "Introduces Orbit's six full-body animated companions and privacy-tiered schedule sharing & task delegation.",
    },
    features: [
      {
        id: "companions-cast",
        tag: { zh: "六席伙伴", en: "Companions" },
        title: { zh: "六席全身动态立绘与右下角灵动栖息", en: "Full-Body Animated Companions & Corner Perch" },
        summary: {
          zh: "总管德文 Navi、蓝金 Tempo、小猎豹 Forge、豹猫 Roam、小灵缇 Iggy 与阿比 Scout 全员焕新。",
          en: "Devon Navi, Bluegold Tempo, Cheetah Forge, Bengal Roam, Iggy, and Aby Scout with live sit/walk/nap poses.",
        },
        points: {
          zh: [
            "登录舞台支持切换 6 位伙伴与乖巧坐姿 / 元气迈步 / 打盹猫团 / 摸摸头互动",
            "工作台右下角常驻动态栖息角，随时根据当前舱室低语提示并一键唤起交流舱",
          ],
          en: [
            "Interactive login playground with pose switching and pat reactions across all 6 companions",
            "Ambient bottom-right perch whispers cabin-aware cues and opens the Copilot dock in one tap",
          ],
        },
        visual: "companions_cast",
        animated: true,
        jumpCabin: "agents",
      },
      {
        id: "delegation-portal",
        tag: { zh: "隐私协同", en: "Delegation" },
        title: { zh: "双轨日程共享门户与受控委派", en: "Dual-Track Schedule Portal & Controlled Delegation" },
        summary: {
          zh: "支持按「仅闲忙 / 完整详情」档位安全分享你的日程，外部访客或成员的排期提议均须分诊台确认。",
          en: "Share free/busy or full availability via passcode-protected portal links; all proposals land in Triage for approval.",
        },
        points: {
          zh: [
            "服务端硬脱敏：闲忙模式下绝不泄露日程标题与私密行李清单",
            "支持一键重置门户链接、口令保护以及同实例成员独立授权",
          ],
          en: [
            "Server-side redaction guarantees private titles and packing checklists never leak in free/busy mode",
            "Supports instant link rotation, optional passcode lock, and per-member workspace grants",
          ],
        },
        visual: "delegation_portal",
        animated: false,
        jumpCabin: "schedule",
      },
    ],
  },
];
