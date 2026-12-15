# Google 连接

在「设置 → 时区与通知 → Google 连接」按需开通。设置 `ORBIT_DEMO=1` 的独立实例使用示例账号和模拟数据，无法连接真实 Google。未接入 Google 也能粘贴一封邮件、手动导入文件。

在与服务相同的环境变量下，从仓库根目录运行 `.venv/bin/python scripts/check_orbit_integrations.py`。分别检查授权回调、令牌加密、文件选择器和实时语音的 `ready`、`issues` 与 `blocked_by`。脚本不加载配置文件、不打开业务数据库、不发起网络请求，也不会打印密钥。任一项未就绪都会返回 1，包括可选的语音和文件选择器。配置通过后仍需用测试账号验证授权、读取和撤销。

## 在隔离的测试环境启用真实授权

1. 使用独立数据目录、普通登录账号和 `ORBIT_DEMO=0`。通过 HTTPS 访问。仅限本机开发时可用回环地址。不要复用演示实例的用户目录或会话。
2. 在同一个 Google Cloud 项目中配置 OAuth 同意页和测试用户，按需要启用 Calendar、Gmail、Drive、Sheets、Google Picker API。创建 Web 应用 OAuth 客户端。回调须与访问页面同源且与配置完全一致，例如 `http://127.0.0.1:8000/api/google/callback`。使用 Picker 时登记同源 JavaScript 来源，例如 `http://127.0.0.1:8000`。[Google Web 授权说明](https://developers.google.com/identity/protocols/oauth2/web-server)
3. 通过服务的私密配置注入下表中的值，重启进程。避免把回调的查询参数写入访问日志。Uvicorn 本地联调可用 `--no-access-log`，反向代理也需单独配置。勿将密钥、回调地址中的授权码或令牌提交到版本库。
4. 以测试账号先开忙闲，再按需开其他用途。授权回调使用 PKCE 和一次性 state，绑定当前登录会话。同一 Orbit 用户各用途使用同一个已验证的 Google 账号。留意 Google 同意页列出的实际授权范围，特别是邮箱。面向外部用户提供服务前，按 Google 对相应用途的要求核对验证状态。

| 服务端变量 | 用途 |
|---|---|
| `ORBIT_GOOGLE_CLIENT_ID`、`ORBIT_GOOGLE_CLIENT_SECRET` | Web 客户端 ID 和保密凭据 |
| `ORBIT_GOOGLE_REDIRECT_URI` | 固定回调路径 `/api/google/callback`，含完整协议、域名和实际端口 |
| `ORBIT_GOOGLE_TOKEN_KEY` | 独立且稳定的 Fernet 密钥。私下用 `cryptography.fernet.Fernet.generate_key()` 生成并安全备份。更换前断开连接，丢失后需要重新授权 |
| `ORBIT_GOOGLE_PICKER_KEY`、`ORBIT_GOOGLE_APP_ID` | 可选文件选择器的浏览器 API Key 和数字项目编号。限制 Key 的可用来源和 API。选择器单独请求短期令牌，浏览器仅把选中的文件 ID 交回 Orbit |

## 每项连接的范围

实际授权含身份确认所需的 openid 和 email。Orbit 的读取策略比部分 Google 授权范围更窄。

| 入口 | Google 范围简写 | 应用行为 |
|---|---|---|
| 日历忙闲 | calendar.freebusy | 所选日的主日历忙闲，5 分钟内可用于本人空档与接驳检查，无会议标题。过期或失去授权时显示未知 |
| 日程详情 | calendar.events.readonly | 同步主日历所选日期的时间、标题。增量游标失效时重新拉取该日 |
| 写入独立日历 | calendar.app.created | 预览确认后向 Orbit 创建的独立日历新增私人日程，不修改原会议或发送邀请 |
| Drive、Docs、Sheets | drive.file | 读取用户选定或已授权的文档、PDF、表格范围。写回单个单元格须单独预览确认。复查源版本及旧值，以 RAW 写入。并发编辑在复查和写入之间仍有时间差，请先用副本测试 |
| Gmail 改签邮件 | gmail.readonly | 权限覆盖整个邮箱。仅按需列出近 30 天最多 6 封候选并展开选中的一封。无定时扫信或发信功能 |

参阅 [Calendar 权限](https://developers.google.com/workspace/calendar/api/auth)、[增量同步](https://developers.google.com/workspace/calendar/api/guides/sync)、[Drive 权限](https://developers.google.com/workspace/drive/api/guides/api-specific-auth) 和 [Gmail 权限](https://developers.google.com/workspace/gmail/api/auth/scopes)。

## 验收与撤销

- 选择本次会话（退出或最长一小时）、至所选行程结束日（按授权时的结束日）或长期。真实账号信息、令牌和连接缓存加密保存。用途、访问时间和到期状态供连接管理使用。选择本次会话时，忙闲缓存仅供授权的登录会话使用。其他设备、后台任务和已过期的会话都不能据此判断是否空闲。
- 暂停后验证旧预览和忙闲缓存失效。单项移除只清除 Orbit 端访问。断开整个账号时同时尝试 Google 撤权。如提示未确认，请到 Google 账号检查第三方访问。已主动保存的私人草稿和已写入的外部内容仍会保留。
- 如果写入中断，按原操作查回执。无法确定结果时请核对 Google 原件，避免重复操作。撤权无法召回外部服务已经接收的请求。
- 在空白测试日历及测试表格中实际执行一次写入并核对结果，再测暂停、恢复、断开。运行 `.venv/bin/python -m pytest -q tests/test_google_workspace.py` 可离线检查权限和回执逻辑。自动测试使用替身，不能证明真实 Google 账号、Picker 弹窗和应用审核状态可用。
