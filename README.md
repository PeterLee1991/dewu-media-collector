# 得物博主作品采集器 · Dewu Collector

仿抖音采集器做的桌面版（tkinter，无浏览器依赖），用来采集**得物社区博主**的图文/视频作品，
按博主与时间归档、支持监控增量、失败续传、图片格式与质量选择。

> 数据来源：得物 App 的社区接口（`app.dewu.com`），需导入一份**登录态请求头**（见下文「凭证」）。

项目主页：<https://github.com/PeterLee1991/dewu-media-collector>

---

## 一、能力边界（实测结论，先看这个）

| 功能 | 状态 | 说明 |
| --- | --- | --- |
| 按关键词搜博主 | ✅ 可用 | `POST /sns-rec/v1/search/user-list`，一次 50 条，含粉丝数/简介/认证 |
| 按 uid 添加博主 | ✅ 可用 | 直接输入数字 uid；采到作品后自动回填昵称与头像 |
| 拉取我的关注列表 | ✅ 可用 | 由关注动态流聚合（得物没有独立关注列表接口） |
| 采集博主全部作品 | ✅ 可用 | `GET /sns-rec/v1/uhomepage/contents`，一页 17 条，2 秒可取 40 篇 |
| 图文作品下载 | ✅ 可用 | 原图直下，支持四档质量与格式转换 |
| 视频作品下载 | ✅ 可用 | 720p mp4，链接带 `auth_key` 时效，采到必须立即下 |
| 作品监控（增量） | ✅ 可用 | 按间隔轮询，只入库/下载新作品 |
| 喜欢 / 收藏列表 | ❌ 无接口 | 30 余条候选路径全部 404，页签已改为「关注动态 / 我的作品」 |
| 我的作品列表 | ⚠️ 需创作者号 | `POST /sns-user-biz/v1/h5/draft/data-center/content-list`，普通号返回空 |
| 博主粉丝数 | ⚠️ 部分 | 搜索结果里有 `fans`；作品流的 `userInfo` 不含粉丝数 |
| 免凭证单篇下载 | ✅ 可用 | 贴链接/ID 即下，匿名可访问分享页；拿不到「博主的全部作品列表」 |
| 浏览器登录取凭证 | ✅ 可用 | 系统 Edge/Chrome + CDP 读 httpOnly cookie，约 30 秒 |
| 手机/模拟器取凭证 | ✅ 可用 | 先 `adb root` 读 MMKV 登录态；缺 H5 头时在得物 App 内置 WebView 截完整请求头（不用系统浏览器） |
| 内置模拟器 | ✅ 可用 | 自带 Google Android 11 模拟器（x86_64 + ARM 转译），一键下载启动，画面内嵌可点击 |

---

## 二、安装

### 普通用户：安装版（推荐）

从 [Releases](https://github.com/PeterLee1991/dewu-media-collector/releases/latest) 下载：

- **安装版**：`DewuCollector-Setup-1.2.12.exe`，双击按向导安装；
- **便携版**：`DewuCollector-1.2.12-portable.zip`，解压后直接运行 `DewuCollector.exe`，免安装。

安装版按向导安装即可：

- 默认装到 `%LOCALAPPDATA%\DewuCollector`，按当前用户安装，不需要管理员权限；
- 自动创建开始菜单和桌面快捷方式，安装完可直接启动；
- 卸载时会询问是否同时删除 `data\`（作品库、设置、凭证、内置模拟器镜像，约 4~5 GB）；选“否”则保留数据，重装后继续用；
- 若安装时出现「错误 5: 拒绝访问」或创建快捷方式/卸载项被拦截，请放行本安装程序（未签名，部分安全软件会拦截）后重试。

### 从源码运行

```bat
pip install -r requirements.txt
python main.py
```

依赖只有 `requests` 与 `Pillow`（格式转换用）。Python 3.9+，Windows / macOS / Linux 均可跑。

检查环境：

```bat
python main.py --selftest   :: 打印目录、Tk、Pillow、库文件状态
python main.py --probe      :: 只构造界面后退出，用于定位原生崩溃
python main.py --logintest 30 :: 诊断浏览器登录取证：拉起登录页等 30 秒（不真正登录）
```

---

## 三、凭证：三种自动获取方式

得物接口要求一整套 App 请求头（`appId / platform / deviceId / duid / shumeiid / duToken …`），
缺一个就 401「签名认证失败」。界面「导入凭证」里给了三条路，任选其一：

| 方式 | 前提 | 耗时 | 结果 |
| --- | --- | --- | --- |
| ① 浏览器登录自动获取（推荐） | 本机有 Edge 或 Chrome | 约 30 秒 | 自动填入并保存 |
| ② 从手机/模拟器抓取 | 有已连接设备，或用软件内置模拟器 | 约 10 秒（首次装模拟器约数分钟） | 自动填入并保存 |
| ③ 手工粘贴 | 已有 Frida/抓包导出的请求头 | — | 手动填 JSON |

### ① 浏览器登录自动获取

点「① 浏览器登录自动获取（推荐）」→ 弹出一个独立浏览器窗口 → 用手机号+验证码登录
`creator.dewu.com`（得物唯一有网页登录入口的地方）→ 程序每 2 秒读一次登录态，
验证能打通作品接口后自动填入对话框并保存。

要点（`app/browser_login.py`）：

- 用**系统自带**的 Edge/Chrome，独立 `--user-data-dir=<data>/browser`，不碰你自己的浏览数据；
- 走 CDP：`--remote-debugging-port=<随机空闲端口>` → `/json/list` 取页面 → 自带 WebSocket 发命令；
- 启动后会先确认页面真能执行 JS（`location.href`）；Edge/Chrome 首次启动偶尔渲染进程崩溃只剩空白页，程序会结束该独立配置的浏览器并自动重启（最多 3 次），不需要手动重点；
- 等待登录期间每 4 秒探活，页面崩溃或窗口被关都会在日志说明；浏览器 stderr 写入 `data/logs/browser-login.log`；
- 若程序所在目录带 Windows 的 **Low 完整性标签**（如某些工作区/受限目录），冻结 exe 会以低完整性运行，它启动的 Edge/Chrome 渲染进程会空白或崩溃。1.2.12 起启动浏览器前会检测并直接给出提示：把便携版解压到桌面或其他普通目录后再运行，或用管理员执行 `icacls "<程序目录>" /setintegritylevel "(OI)(CI)M" /T`；
- 读 `Storage.getCookies`（**能读 httpOnly**，`document.cookie` 读不到）＋ localStorage；
- 候选 token：cookie 里的 `x-auth-token` / `duToken`，localStorage 里名字含 token/auth/ticket 的项；
- 验证：拿 token 打一次 `sns-rec/v1/uhomepage/contents`，`code == 200` 才算通过。

### ② 从手机/模拟器抓取

点「② 从手机/模拟器抓取」：有已连接的手机/模拟器就直接抓；没有设备时会自动使用软件**内置模拟器**——
未安装会询问后下载安装（约 1.9 GB），然后自动启动模拟器、安装并打开得物。首次在模拟器窗口里登录得物后，
再点一次同一个按钮即可抓到凭证并自动填入保存。

抓取成功后默认会弹窗询问是否关闭内置模拟器以释放内存/CPU；可在「设置 → 模拟器」里关闭这个提示。
只关闭本软件内置的 `dewu` AVD（会校验设备 serial 与 AVD 名），MuMu、雷电等第三方模拟器不受影响；停止时也不 kill adb server。

得物把登录态存在 **MMKV 文件**里，不在 WebView：

```
/data/data/com.shizhuang.duapp/files/mmkv/du_account
```

`app_webview/` 下没有 Cookies 落盘，`shared_prefs/CookiePersistence.xml` 是空的、`USERS.xml` 只有 `<map />`，
所以从 `document.cookie` 读**永远读不到** —— 这就是旧版「明明登录了却报没抓到凭证」的原因
（那条日志里的页面其实是程序自己打开的分享页，不是你的登录页）。

现在的流程（`app/device.py` 的 `grab_cred_root`）：

1. `adb root`（模拟器可直接 root；真机需要 userdebug / root 版）；
2. `adb exec-out cat du_account` 把 4 KB 的 MMKV 原文件拉回来；
   **必须用 `exec-out`**，`shell cat` 会把二进制按文本解码弄坏；
3. 按 MMKV 格式解析：前 4 字节是长度，**真正的键值从偏移 8 开始**（偏移 4~7 是 `ff ff ff 07` 头部标记，
   当成 keyLen 会解析出 0 个键）—— 之后重复 `varint(keyLen) + key + varint(valLen) + value`；
4. 拿到 7 个键：`sp_users_token`（duToken）、`sp_users_jwt`（Bearer JWT，payload 里有 userId）、
   `sp_users_cookie`、`version_code`、`channel`、`isUSERS`、`visitorUserId`；
5. 拼成请求头：`x-auth-token` / `duToken` / `Authorization: Bearer …` / `x-user-id` / `Cookie`。

拿不到 root 时自动退回 WebView devtools 那一路（能拿到什么算什么）。

### 凭证能干什么（已实测打通作品列表）

| 项 | 结论 |
| --- | --- |
| 账号身份 | `sp_users_jwt` 的 payload 里有 `userId`、`isGuest`，能确认是本人还是游客 |
| 搜索 / 添加博主 / 关注列表 / 我的 | ✅ 靠这份凭证 |
| 采集博主作品（`app.dewu.com/sns-rec/v1/uhomepage/contents`） | ✅ 实测 HTTP 200 |
| 下载图片 / 视频 | ✅ 不需要凭证（OSS 直链） |

**关键：真正管用的不是单条 token，而是一整套 H5 请求头。**
得物 H5 页面（App 内 WebView 打开的 `m.dewu.com/h5-sociality/...`）每发一个业务请求都会带上：

`x-auth-token`（`Bearer <JWT>`）、`duToken`、`cookieToken`、`SK`、`uuid`、`deviceId`、`duid`、
`shumeiid`、`deviceTrait`、`ua`、`emu`、`isRoot`、`isProxy`、`appId: h5`、`appVersion`、`platform`、`channel`

这套头里**没有 sks 签名**（`SK` 是设备指纹，不是签名）。只要整份照抄，
`GET https://app.dewu.com/sns-rec/v1/uhomepage/contents?userId=<uid>&pageSize=N`
直接返回 `{"code":200,...,"data":{"list":[...]}}`。已在本机 `emulator-5554` 上实测：
一个博主一次拿到 12 篇作品，12 组图片全部下完。

以前「抓到 token 也 401」的原因就是字段必须**成套**——少了 `cookieToken` / `SK` / `uuid` /
`deviceId` / `shumeiid` 任意一个，都会 `401 / code 700「请先登录」`。

所以「抓凭证」现在做的是三步：

1. **先读登录态**：`adb root` 直读 `files/mmkv/du_account`。App 里还没登录时立刻提示
   「请先在得物 App 里完成登录」，**不打开任何网页、更不会弹出系统浏览器**；
2. **缺 H5 那套头时**才在得物 App **内置 WebView**（`BrowserActivity`，不是系统 Chrome）
   里打开 H5 页（`creator-center`），用同一条 CDP 连接 `Network.enable` 后监听，从真实请求里截一份完整头；
3. 都不行再退回已打开 WebView 页面里的 cookie（不再主动打开网页）。

抓到后会**立刻用这份头打一次作品接口自检**，日志里出现
`接口自检：通过（作品接口返回 N 篇）` 才算成功——不再有「假装成功」。

### ③ 手工粘贴

1. 手机装得物 App 并登录；
2. 用 Frida Hook okhttp / 抓包工具导出一份请求头；
3. 存成 `{"headers": {"appId": "...", "duToken": "...", ...}}`；
4. 对话框里粘贴 → 保存并自检。

导入成功后标题右侧显示 `● 已登录`，状态栏出现 `凭证可用`。
**凭证会过期**（`duToken` 是 JWT），失效后重新走一次 ① 或 ② 即可。

### 免凭证下载（完全不用登录）

顶栏「免凭证下载」：贴作品链接或纯数字 ID，一行一个，程序从分享页
（`community-share?trendId=`）的 `__NEXT_DATA__` 里取标题、作者、图片/视频地址直接下载。

- 适合：只要某几篇作品，或不想把登录态交给工具；
- 限制：**只能逐篇**，拿不到「某博主的全部作品列表」（分享页里没有相关推荐，已实测）；
- 链接形态都认：`https://m.dewu.com/rn-activity/community-share?trendId=306737863`、纯 ID、
  `dw4.co` 短链、整段分享文案（自动挑出 ID）；
- 可设并发（1~12，默认 6）与「顺手下载图片/视频」。

### 内置模拟器（不用装 MuMu / 雷电）

顶栏「模拟器」= 软件自带一套安卓环境，从下载到跑起来全自动，**不依赖任何第三方模拟器**。

| 步骤 | 做什么 | 耗时 |
| --- | --- | --- |
| ① 下载并安装 | 拉 Google 官方 Emulator 37.4.3（452 MB）+ Android 11 (API 30) x86_64 镜像（1.4 GB），解到 `data/runtime` | 视网速，5~30 分钟 |
| ② 启动 | 建 AVD（1080×1920 / 4 核 / 2 GB / swiftshader GPU）并开机 | 首次 30~60 秒，之后约 20 秒 |
| ③ 安装得物 | 自动找 `apk/` 下的主包 + 3 个 config split，`install-multiple` 一次装完 | 约 1 分钟 |
| ④ 打开得物 → 登录 | 在左边画面里点（**点画面 = 点手机**），底部输入框可给手机打字 | — |
| ⑤ 抓凭证 | `adb root` 后直读 `files/mmkv/du_account`，解析出 duToken / JWT / userId | 约 3 秒 |

为什么 x86_64 能跑只有 arm64 的得物：Android 11 官方镜像自带 `libndk_translation`，
`ro.product.cpu.abilist = x86_64,x86,arm64-v8a,armeabi-v7a,armeabi`，arm64-only 应用直接装、直接跑（已实测到登录页）。

要点：

- 用 **WHPX** 硬件加速（Windows 自带 Hyper-V 平台），系统要开着「Hyper-V / 虚拟机监控程序平台」；
- 模拟器是**独立进程**（DETACHED），关掉软件它继续跑，下次点「启动」接着用；
- 「停止」= `adb emu kill`；卡住时任务管理器结束 `qemu-system-x86_64`；
- 首次下载 ≈ 1.9 GB，解压后占 ≈ 5 GB，落在 `data/runtime/android`；想换盘或与别的副本共享，设环境变量 `DEWU_EMU_ROOT=<目录>`；
- 底部输入框走 `adb shell input text`，**只支持 ASCII/数字**（手机号够用；中文请用弹出的模拟器窗口配合输入法）。

#### 在 VMware / VirtualBox 里跑（必须开嵌套虚拟化）

x86_64 镜像**必须有硬件加速**，而虚拟机默认不把 VT-x 暴露给 guest，于是 emulator 起来就退，
界面上只看到「启动模拟器…」之后没反应，外带一直闪黑框（那是程序在反复调 adb 探测设备）。现在都处理了：

- 启动前先跑 `emulator -accel-check`，不可用立刻停下把原因写进日志，不再空等 4 分钟；
- 所有 adb / emulator 调用都加了 `CREATE_NO_WINDOW`，不再闪黑框；
- emulator 的 stdout/stderr 落到 `data\logs\emulator.log`，界面底部「查看运行日志」直接打开。

开启方式（三步都要）：

1. **关掉虚拟机**（关机，不是挂起）；
2. VMware：`编辑虚拟机设置 → 硬件 → 处理器 → 虚拟化引擎` 勾「虚拟化 Intel VT-x/EPT 或 AMD-V/RVI」；
   VirtualBox：`设置 → 系统 → 处理器` 勾「启用嵌套 VT-x/AMD-V」；
3. 进 guest 后打开「Windows 虚拟机监控程序平台」功能——**这一步最常漏，缺它就是
   `accel: 6 / Android Emulator hypervisor driver is not installed`**：
   在软件「模拟器」页点 **「修复加速」**（自动弹管理员窗口跑 dism），或管理员 PowerShell 手动执行
   `dism /Online /Enable-Feature /FeatureName:HypervisorPlatform /All`，然后**重启**。

验证：打开软件「模拟器」页，状态行要显示「加速可用」，日志里出现
`硬件加速：WHPX(...) is installed and usable.`。命令行自查：

```powershell
& ".\data\runtime\android\emulator\emulator.exe" -accel-check
& ".\vendor\adb\adb.exe" devices
Get-Content ".\data\logs\emulator.log" -Tail 20
```

虚拟机内存至少 4 GB（AVD 自己占 2 GB）、CPU 至少 2 核（AVD 按 `min(4, 核数)` 自动分配）。

**如果宿主不让开嵌套虚拟化**：内置模拟器在这台 guest 里跑不了。可以换路——
在宿主机上跑模拟器/真机，然后让 guest 用 `adb connect <宿主IP>:<端口>` 连过去（「环境」页就是干这个的）。

#### 得物安装包放哪（本地没有会自动下载）

「安装得物」找的是 **exe 同级的 `apk\` 目录** —— 便携版就是你解压出来的那个文件夹：

    D:\DewuCollector-1.0.0-portable\
    ├─ DewuCollector.exe
    ├─ apk\                            ← 安装包放这里
    │   ├─ com.shizhuang.duapp.apk     主包（约 263 MB）
    │   ├─ config.arm64_v8a.apk        split（约 86 MB）
    │   ├─ config.en.apk
    │   └─ config.mdpi.apk
    └─ data\

规则：

- 文件名随意，**不用改叫 dewu.apk**，中文名「得物.apk」也认；
- 目录里有多个 apk 时，取体积最大的当主包，`config.*` 当 split，一起 `install-multiple`；
- 也认 `vendor\apk\`、`_vm\apk\`（源码运行时）。

本地没有包时点「安装得物」，会弹窗问要不要自动下载，**默认走国内源**：

| 顺序 | 源 | 大小 | 实测 |
| --- | --- | --- | --- |
| 1 | 应用汇 appchina.com | 约 132 MB | **4.3 MB/s**，30 秒下完；官方原签名 `CN=Jerry Ching, O=Hupu` |
| 2 | APKPure（XAPK） | 约 366 MB | 备用，海外线路 0.1~1 MB/s，经常断 |

第 1 个失败自动换第 2 个，日志里写明用的是哪个源、版本号、地址、速度；
进度条和状态行实时显示 `下载中 62%（83 MB / 132 MB，4.3 MB/s）`。

想指定自己的源：设环境变量 `DEWU_APK_URL=<直链>`，会最先尝试它。

不想下载就手工放包：手机里已装的得物用 MT 管理器 / ApkExtractor 导出，
或浏览器打开 `appchina.com` 搜「得物」下载 apk，拖进 `apk\` 目录再点一次「安装得物」。

#### 启动时那个一闪而过 / 一直挂着的黑窗口

那是 emulator 的辅助进程 **`netsimd.exe`**（网络模拟守护进程）。emulator 用
`CREATE_NEW_CONSOLE` 把它拉起来，所以它会自己弹一个控制台窗口，命令行参数和创建标志都管不到。
`-feature -Netsim` 也关不掉（实测 emulator 37.4.3 直接回 `[FeatureControl] Bad feature name: 'Netsim'`）。

软件的处理方式：点「启动」时先把 `data\runtime\android\emulator\netsimd.exe` 改名成
`netsimd.exe.disabled`，emulator 找不到它就不再拉这个进程，窗口自然没有。日志里会看到两行回退警告，
这是正常的、上网不受影响：

```
WARNING | Unable to establish gRPC connection with netsim.
WARNING | Failed to init netsim Wifi packet stream, fall back to previous network stack.
```

另有一层兜底：万一改名失败（文件被占用 / 你手动改回来了），启动后 40 秒内会持续扫描控制台窗口
（`ConsoleWindowClass` 和 Win11 的 `CASCADIA_HOSTING_WINDOW_CLASS` 都认），标题带 `netsimd` 的直接隐藏。
如果模拟器在 netsimd 缺席时起不来，程序会自动把它改回去并提示你再点一次「启动」。

### 外接设备（真机 / 第三方模拟器）

顶栏「环境」是「从设备抓凭证」的配套页：

- **刷新** → 显示 adb 路径、检测到的模拟器、当前连接设备、设备里是否装了得物；
- **启动模拟器并连接** → 从常见安装路径启动 MuMu 12 / 雷电 9 / BlueStacks 5，并按各自端口 adb connect；
- **安装得物到设备** → 自动找 `apk/` 下的得物安装包（主包 + config split 一起装）；
- **一键抓凭证** → 等价于凭证窗口的「②」。

内置 `vendor/adb/adb.exe`（37.0.3），没装模拟器也能直接抓真机。常见模拟器端口：
MuMu 12 `16384/16416/16448`、MuMu 6 `7555`、雷电 `5555/5557/5559`、BlueStacks 5 `5555/5565/5575`、
夜神 `62001`、逍遥 `21503`。

---

## 四、界面（v1.1）

```
┌─ 顶部：[凭证]  [工具 ▾]  [设置]  ● 已登录 ┐
│ 左：博主列表（头像 · 勾选 · 作品/文件 · 简介 · 进 · 监）        │
│ 右：采集选中 / 仅最新 / 全部博主 / 暂停 / 全部停止 / 开启监控    │
│     运行日志 │ 下载进度 │ 已入库作品 │ 关注动态                │
└─ 底部：统计条 · 进度条（含百分比）· 待下载数 ─────────────────┘
```

- **顶栏**：只留最常用的「凭证 / 设置」，其余收进 **工具 ▾** 菜单——免凭证下载、内置模拟器、
  运行环境/抓凭证、打开存储目录、打开数据目录、更换存储目录、切换深浅色、清除凭证；
  右上角绿色胶囊显示登录态。
- **博主列表**：头像缩略图 + 勾选框 + 作品数/文件数 + 简介；「已采」列 ✓ 表示本地已有作品，
  「监控」列 ◉ 表示开启自动监控（悬停表头或单元格可看完整说明）；斑马纹隔行底色；
  搜索框输入即过滤（180ms 防抖，不重建整表）；没有博主时显示引导文案；
  超过 400 个博主时先画前 400 行、其余分块补上。
- **已入库作品页**：顶部有搜索框（标题/正文/博主/作品 ID）、刷新、打开目录、
  最近 300 篇计数；每行带封面缩略图、发布时间、类型、文件数、体积，分块插入（每拍 150 行）。
  切到该页签才查库（启动时不预加载）。鼠标在封面缩略图上停留约 0.4 秒弹出 300×400 放大预览，移开/滚动/切页签即收起。
- **下载进度页**：进度列改成 `▰▰▰▰▰▱▱▱ 62%` 图形条 + 百分比，每行还显示 完成数/总数、体积、状态；
  表头实时显示 进行中 / 完成 / 共多少篇；双击一行打开已下载目录，未下载的弹任务详情。
- **作品列表对话框（双击博主）**：新增搜索框和「只看未下载」复选；分块渲染（每拍 400 行），
  表头复选框一键全选/取消全选；标题列随窗口自动拉伸。列表改为按游标分页、滚动到底部
  自动加载下一批（启动只拉最新一页，右上角显示「主页共 N 篇」）；全选状态下新加载的作品
  会自动勾选。`Esc` 关闭任意对话框。本地还没有作品的博主会自动拉取最新一页并刷新
  （不再显示 0 / 0）；「采集选中」只补全作品列表，需要下载时再勾选点「下载选中」。
  设置页示例路径使用占位名「示例博主」，不显示真实博主。
- **悬停封面/博主行** → 放大预览；下载/已入库/关注动态三页行高统一 36px。
- **主题** → 设置里选 深色 / 浅色 / 跟随系统，保存后立刻生效。

### 性能（v1.1 优化点与实测）

| 场景 | 优化前 | 优化后 | 做法 |
| --- | --- | --- | --- |
| 空闲事件泵 | 固定 90ms 一轮，每轮刷新列表 | 空闲 150ms，有事件 60ms | 自适应轮询间隔 |
| 3000 条进度事件 + 500 条列表事件 | 每条事件都扫描全部任务、刷新列表 | 单帧 800 条 2.3ms | 同作品事件合并、列表刷新节流 0.6s、统计 0.5s |
| 每帧 100 条下载进度 | 每次全量扫描 `_jobs` | 1.67ms / 帧 | `_job_run/_job_done` 增量计数，汇总 120ms 节流 |
| 启动 | 预加载 300 篇已入库 + 关注动态 | 不查库，切页签才加载 | 懒加载 + 脏标记 |
| 博主表渲染 | 每次重建全部行、无头像 | 2 次渲染 6.9ms | 索引 dict、分块、头像缓存复用 |
| 作品列表 3076 篇 | 一次性全部 insert 250ms | 首帧 287ms 且分块，不阻塞重绘 | 每拍 400 行、按 ID 去重 |
| 作品列表 搜索「adidas」 | 需重查 + 重建整表 | 过滤 5.9ms | 只过滤已读入内存的行 |
| 已入库作品 搜索 | 无搜索 | 过滤 200 篇 < 10ms（不含 180ms 防抖） | 内存过滤 + 分块 + 封面缩略图 |

> 测量脚本：`_prof2.py`（把库复制到 TEMP 后跑，不碰真实数据）；测量环境：本机 Windows，3076 篇 / 19443 文件。

---

## 五、设置项

| 项 | 默认 | 说明 |
| --- | --- | --- |
| 界面主题 | 深色 | 深色 / 浅色 / 跟随系统，保存后立刻生效 |
| 存储目录 | `data/downloads` | 所有下载的根目录 |
| 图片质量 | 高清 1080 | 原图 / 1080 / 中等(q80) / 小图 720，走 OSS 实时缩放 |
| 保存格式 | 保持原格式 | jpg / png / webp 转换（Pillow） |
| 下载图片 / 视频 | 开 / 开 | 关掉可只存元数据 |
| 并发线程 | 4 | 下载并发，接口请求始终串行 |
| 请求间隔 | 0.6 s | 接口限速，建议 0.5~1.0 |
| 每页条数 | 20 | 作品列表分页大小 |
| 监控间隔 | 30 分 | 监控模式轮询周期 |
| 自动下载 | 开 | 采集后立刻下载 |
| 保存文案 | 开 | 每篇作品目录写 `文案.txt`（UTF-8 带 BOM，标题+正文；目录就是根时命名 `文案_<作品id>.txt`），并登记进库（kind=`txt`） |
| 文件名按标题 | 关 | 开启后图片/视频文件名为 `标题_01.jpg` / `标题_01.mp4`（标题清洗后最长 40 字，空标题回退模板命名），目录结构不变 |
| 命名模板 | `{nickname}/{title}_{content_id}/{idx}.{ext}` | 支持 `{nickname} {user_id} {YYYY} {MM} {DD} {content_id} {kind} {idx} {ext} {title}`；默认按「博主/作品标题_id」单作品建文件夹，同标题作品靠 id 后缀区分，空标题用「未命名」 |
| 下载分类方式 | 按博主分类 | 关注动态/我的作品的落盘结构 |

> **v1.2.0 迁移说明**：旧版默认模板 `{nickname}/{YYYY}-{MM}/{content_id}_{idx}.{ext}` 在首次启动时自动换成新的按标题默认模板（`naming_v` 标记为 2）；用户自己改过的模板保持不变。已下载的旧目录不会自动搬迁，改动后新下载的作品走新结构。

---

## 六、目录结构

```
dewu-collector/
├─ main.py                  程序入口（--selftest / --probe / --tkbare / --idle）
├─ requirements.txt
├─ build.ps1                打包脚本：-Mode portable（目录版+zip，默认）/ installer（安装包）/ single（单文件）
├─ installer/DewuCollector.iss  Inno Setup 安装脚本（开始菜单/桌面快捷方式、卸载时可选清数据）
├─ assets/dewu.ico           应用与安装包图标
├─ DewuCollectorDir.spec    目录版打包配置（推荐）
├─ DewuCollector.spec       单文件打包配置
├─ rth_tcl.py               运行期钩子：让 Tcl/Tk 库从磁盘加载
├─ tools/export_tcl.py      从 Python 的 Tcl zipfs 导出库脚本到 vendor\tcl
├─ vendor/tcl/              导出的 tcl_library + tk_library（随包分发，约 4.3 MB）
├─ vendor/adb/              内置 adb 37.0.3（设备桥用，约 8.9 MB）
├─ apk/                     得物安装包（主包 263 MB + 3 个 split，装内置模拟器用）
├─ app/
│  ├─ api.py                HTTP 客户端（凭证、限速、三个业务接口）
│  ├─ engine.py             采集/下载/监控引擎（线程 + 事件总线）
│  ├─ db.py                 SQLite（authors / feeds / files / fav）
│  ├─ models.py             Author / Feed / Media 数据模型
│  ├─ net.py                流式下载（续传、暂停、取消、进度回调）
│  ├─ imagefmt.py           格式转换（jpg/png/webp）
│  ├─ paths.py              目录与文件名模板
│  ├─ config.py             配置读写
│  ├─ eventbus.py           线程安全事件队列
│  ├─ ssr.py                免凭证通道（分享页 __NEXT_DATA__ → Feed）
│  ├─ device.py             设备桥：adb / 模拟器 / WebView CDP 抓凭证
│  ├─ browser_login.py      浏览器登录（Edge/Chrome + CDP 读 httpOnly cookie）
│  ├─ emu.py                内置模拟器：下载/安装/建 AVD/启动/截图/点击遥控
│  └─ ui/
│     ├─ main_window.py     主窗口
│     ├─ dialogs.py         设置 / 凭证 / 搜索 / 作品列表 / 环境 / 免凭证
│     ├─ widgets.py         日志视图、封面缓存、悬停预览、滚动容器
│     └─ theme.py           浅色/深色/跟随系统主题
└─ data/
   ├─ config.json           配置
   ├─ library.db            采集库
   ├─ downloads/            默认下载目录
   └─ runtime/              模拟器运行时（首次「下载并安装」后出现，约 5 GB）
```

---

## 七、接口备忘（改代码前先看）

```
基础域   https://app.dewu.com
请求头   整套 App 头，缺一个 → 401 签名认证失败

搜博主   POST /sns-rec/v1/search/user-list   {"keyword":"穿搭","pageSize":20}
作品流   GET  /sns-rec/v1/uhomepage/contents?userId=&lastId=&pageSize=   （一页 17）
关注流   GET  /sns-rec/v1/attention/feed?lastId=&pageSize=              （一页 21）
我的作品 POST /sns-user-biz/v1/h5/draft/data-center/content-list        {"page":1,"pageSize":20}
博主资料 GET  /sns-rec/v1/user/profile?userId=
```

- **只有 GET 的接口不能 POST**，反之亦然（写错直接 404）；
- 作品字段：`feed.content.media.list[] = {mediaType:'img'|'video', url, width, height}`，
  计数在 `feed.counter`（`lightNum/replyNum/collectNum/readNum/shareNum`）；
- 视频 URL 带 `auth_key=<expire>-…`，过期后 403，所以采集后应立即下载；
- CDN（`image-cdn.poizon.com` / `video-cdn-auth.dewu.com`）**不需要签名头**，只要 UA + Referer。

---

## 八、常见问题

**401 签名认证失败** — 凭证过期或头不全，重新导入一份。
**搜不到博主** — 关键词换成昵称片段或得物号；也可直接输入 uid。
**关注列表为空** — 账号没有关注人，或关注的人近期没有动态（关注列表由动态流聚合）。
**下载全部失败且提示 auth_key** — 视频链接过期，重新采集一次。
**图片下载很慢** — 检查请求间隔与并发；图片质量选「中等」可省 4/5 流量。
**打包后窗口一闪就没 / 提示 0xC0000005** — 见第九节的两个坑（Tcl 库已修；游戏加加要退出）。
**浏览器登录窗口开着但一直「等待登录中」** — 确认是在那个新窗口里登录的（手机号+验证码），登录后页面要加载完；
若换过浏览器配置文件，程序读的是 `data/browser`，登录态不共享你日常浏览器的。新版会自动检测渲染进程是否崩溃并重启登录窗口（最多 3 次）；若仍停在空白页，把 `data\logs\browser-login.log` 尾部发出来即可定位。
**浏览器登录提示「低完整性级别（Low，0x1000）」/ 空白页** — 程序所在目录带 Windows 的 Low 完整性标签，exe 会降级运行，启动的 Edge/Chrome 必崩（日志里是 `0x517a7ed`、`msedge_elf.dll`）。把程序复制/解压到桌面后运行；或管理员执行 `icacls "<程序目录>" /setintegritylevel "(OI)(CI)M" /T`，再用 `icacls "<程序目录>"` 确认显示 `Medium Mandatory Level`。诊断可用 `DewuCollector.exe --selftest`（看 `INTEGRITY` 行）和 `DewuCollector.exe --logintest 30`。
**本机没有 Edge/Chrome** — 改用「② 从手机/模拟器抓取」或手工粘贴。
**免凭证下载拿不到「该博主全部作品」** — 设计如此：分享页只含单篇内容，没有作品列表接口（已实测 30+ 路径）。
**「采集选中」只拿到十几篇、再次点显示「拿到 0 篇」** — 已修。接口每页只给 14~17 篇（`pageSize` 传多少都无效），旧版增量模式遇到「整页都是已有的」就直接停，若库里只有最新 1 页（之前点过「仅最新」）就永远补不齐老作品。现在库里记 `authors.full_synced`：没完整翻到过最后一页的博主会一路翻到底（实测该博主 3076 篇，翻完 124 秒 200+ 页），翻完标记 1，之后增量模式才允许提前收工。
**下载进度显示全部完成，磁盘上却只有一两个文件** — 命名模板少了唯一性字段，不同作品/图片写到同一路径互相覆盖，且第二次起「文件已存在」被直接计为完成。已修，`normalize_template` 三道保险：末段缺 `{ext}` 补 `_{idx}.{ext}`；有 `{ext}` 没 `{idx}` 在 `{ext}` 前插 `{idx}.`；整条路径没有 `{content_id}` 就在文件名前插 `{content_id}/` 目录。例：`{nickname}/{idx}.{ext}` → `{nickname}/{content_id}/{idx}.{ext}`，`{nickname}` → `{content_id}/{nickname}_{idx}.{ext}`（旧配置读取时自动改并写回 config.json）。启动迁移会把「同一路径挂了多个作品」的 `files` 行连同受牵连作品一起清掉、状态改回 `pending`，点「下载进度 → 续传待下载」按正确路径重下。
**「续传待下载」报 `OperationalError: unable to open database file`，有历史采集记录的作品都下不了** — 已修。待下载列表的 `ORDER BY added_at` 需要 SQLite 建临时排序文件，而部分环境下（打包版 + 8.3 短 TEMP 路径等）临时文件建不出来，SQLite 就把错误报成「打不开数据库」，和 `library.db` 本身无关。现在每条连接都设 `PRAGMA temp_store=MEMORY`（排序走内存）、`pending_feeds` 排序改在 Python 里做、并新增 `idx_feeds_status_added` 索引；`--selftest` 的 `PENDING : ok N` 一行为准。更新后点「下载进度 → 续传待下载」即可按新模板重下全部历史作品。
**「环境」页说没找到 adb** — 源码跑时需 `vendor/adb/adb.exe` 存在（项目自带）；打包版已内置在 `_internal/_adb`。
**「模拟器」页点「下载并安装」没动静** — 看右边日志：多为磁盘不足（要求 ≥ 7 GB）或网络断。也可手动把
`emulator-windows_x64-17110731.zip` 与 `x86_64-30_r16.zip` 放进 `data/runtime/download` 再点一次，已下好的文件会跳过。
**启动模拟器报 WHPX / accel 不可用** — Windows 功能里打开「Hyper-V」与「虚拟机监控程序平台」并重启；BIOS 里开 VT-x。
**在 VMware / VirtualBox 里起不来、一直闪黑框** — 虚拟机没开嵌套虚拟化，见第三节末尾「在 VMware / VirtualBox 里跑」；
新版不再闪黑框、失败会直接说原因，日志在 `data\logs\emulator.log`（界面底部「查看运行日志」）。
**模拟器里得物闪退** — 必须装 4 个包（主包 + `config.arm64_v8a` + `config.en` + `config.mdpi`），只装主包会因缺 split 闪退。
**明明登录了却「没抓到带 x-auth-token 的 cookie」** — 旧版从 WebView 的 `document.cookie` 读，但得物根本不往那儿写；
登录态在 `files/mmkv/du_account` 里，现在改为 `adb root` 直读并解析 MMKV，点「抓凭证」约 3 秒出结果。
若仍失败：真机没 root（模拟器可直接 root）、或得物版本把 MMKV 加密了 —— 退一步用「浏览器登录自动获取」。
**凭证抓到了，采集还是 401 / 700「请先登录」** — 这套头不完整。得物要求 `x-auth-token` + `duToken` +
`cookieToken` + `SK` + `uuid` + `deviceId` + `shumeiid` 成套出现，缺一个就 401。重新点「抓凭证」让它
从 App WebView 里截一份完整头，日志出现「接口自检：通过」就正常了。见第三节。

---

## 九、打包与分发

### 三种形态

| 形态 | 命令 | 产物 | 说明 |
| --- | --- | --- | --- |
| 安装版（推荐分发） | `build.ps1 -Mode installer` | `dist\DewuCollector-Setup-1.2.12.exe`（约 24.5 MB） | 需要 Inno Setup 6（会自动找 PATH 或 `%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe`） |
| 目录版 | `build.ps1` | `dist\DewuCollector\` + `dist\DewuCollector-1.2.12-portable.zip`（约 32 MB） | 免解包，启动快，最稳 |
| 单文件 | `build.ps1 -Mode single` | `dist\DewuCollector.exe`（约 30 MB） | 单 exe 便携，启动要先解包到 %TEMP% |

```powershell
powershell -ExecutionPolicy Bypass -File build.ps1              # 目录版 + 便携 zip
powershell -ExecutionPolicy Bypass -File build.ps1 -Mode installer # 安装包（Inno Setup）
powershell -ExecutionPolicy Bypass -File build.ps1 -Mode single # 单文件 exe
```

首次打包若缺 `vendor\tcl`，脚本会自动调用 `tools\export_tcl.py` 导出。

安装包与便携 zip 都不包含 `data\`、`apk\`（避免把几 GB 的模拟器镜像/APK 打进安装包），首次使用时由程序自己下载或读取同级 `apk\` 目录。

两个 spec 都带上了 `vendor\adb`（打成 `_internal\_adb`，约 8.9 MB），打包版的「环境」页可直接用内置 adb，无需安装 platform-tools。

### 打包后「窗口起来几秒就 0xC0000005」的两个坑

**坑一：Tcl/Tk 库脚本没打进去（本项目已修）**

Python 3.13+ 的 Windows 官方构建把 `tcl_library` / `tk_library` 内嵌进
`tcl90.dll` / `tcl9tk90.dll` 的 zipfs，路径是 `//zipfs:/lib/tcl/tcl_library`，
磁盘上根本没有 tcl 目录。PyInstaller 只复制 DLL 不复制库脚本，于是 exe 能建窗口、
2~4 秒后访问违规崩溃，且没有 crash.log、没有 stdout。

修法（已落地）：

```
tools\export_tcl.py          把两个库目录复制成普通文件到 vendor\tcl
spec: datas=[('vendor\\tcl', '_tcl')] + runtime_hooks=['rth_tcl.py']
rth_tcl.py                   启动时设 TCL_LIBRARY / TK_LIBRARY 指向 _tcl 目录
```

验证：`DewuCollector.exe --selftest` 的 `TK` 行正常，且窗口能稳定存活。

**坑二：游戏加加（GamePP）/ 反作弊覆盖层注入（与本程序无关）**

若 exe 仍秒崩，先把游戏加加退出（`Get-Process GamePP | Stop-Process`）。
GamePP 会把 overlay DLL 注入新进程，连「把 python.exe 改名后建窗口」都同样崩，
并往 stderr 刷 `GAMEPP-IPC-OVERLAY` 字样。干净机器上没有这个问题。

### 打包不会删你的运行数据

`dist\DewuCollector\data\` 里是模拟器镜像（4~5 GB）、数据库、下载的图片，**打包脚本不动它**。

容易踩的坑是 PyInstaller 的 `COLLECT` 默认输出到 `dist\DewuCollector`，会先把该目录清空 ——
于是模拟器正在写的 `data\logs\emulator.log` 被占用，打包直接抛
`PermissionError: [WinError 32] ... emulator.log`。

现在的做法：

```powershell
PyInstaller --distpath dist\_stage DewuCollectorDir.spec   # 产物先落 _stage
robocopy dist\_stage\DewuCollector dist\DewuCollector /E   # 只覆盖 exe + _internal
Remove-Artifact dist\_stage                                # 清掉临时产物
```

打包时的 zip 也排除了 `data`（`Get-ChildItem $dir | Where-Object { $_.Name -ne 'data' }`），
所以包里只有 30 MB 左右，解压覆盖老目录不会丢镜像。
### 单文件版的临时目录坑

onefile 需要可写的 `%TEMP%`。个别机器 `%TEMP%` 是 8.3 短路径
（如 `C:\Users\USER~1\AppData\Local\Temp`），会直接报
`[PYI-16444:ERROR] Could not create temporary directory!`。
解决办法：改用目录版，或把 `%TEMP%` 指到普通长路径。

### 诊断命令

```bat
DewuCollector.exe --selftest   :: FROZEN / DATA_DIR / TK / PILLOW / DB / 凭证
DewuCollector.exe --probe      :: 只构造主窗口再退出（200 ms），验证 Tk 是否可用
DewuCollector.exe --tkbare     :: 最简 Tk 窗口存活 8 秒，判断是否为环境注入问题
DewuCollector.exe --idle       :: 不开窗口只跑 6 秒，区分运行时问题与窗口问题
```

`data\fault.log` 记录原生崩溃时的 Python 栈（faulthandler），`data\crash.log` 记录 Python 异常，
排查打包问题先看这两个文件。
