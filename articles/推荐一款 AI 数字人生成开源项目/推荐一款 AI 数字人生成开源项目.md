---
title: "推荐一款 AI 数字人生成开源项目"
author: "Ollana"
date: "2026-12-11 07:35:00"
source: "https://mp.weixin.qq.com/s/2eB_FUkV6rJFrjAhR49ZCA"
tags: []
---

# 推荐一款 AI 数字人生成开源项目

> 公众号: Ollana
> 发布时间: 2026-12-11 07:35:00
> 原文链接: https://mp.weixin.qq.com/s/2eB_FUkV6rJFrjAhR49ZCA

---




- 【目录】
- 一、项目简介
- 二、核心功能
- 三、项目亮点
- 四、项目结构
- 五、技术栈

- 前端（App 层）
- AI / 后端服务
- 开发工具链

- 六、本地快速部署启动

- 方式一：直接安装预编译包（最快体验）
- 方式二：从源码编译运行
- 关键配置

- 七、项目代码仓库地址

# 推荐一款 AI 数字人生成开源项目

---

## 一、项目简介

推荐一款基于 Flutter 的开源数字人陪伴应用，支持 iOS 与 Android 双平台。接入 **Vidu S2-Avatar** 实时视频生成模型与 **Agora（声网）** 实时音视频通信 SDK，实现全屏实时互动的数字人视频通话——不是对着静态图片打字的"假数字人"，而是拥有表情、动作、口型同步的真正活灵活现的 AI 角色。

![Image](images/img_001.png)

用户可以上传一张照片，搭配自定义人设提示词，"捏出"一个能跟你视频通话的 AI 数字人。

![Image](images/img_002.png)

**AI数字人大模型比对**

Vidu S3（生数科技）主打实时交互与流式编辑，而美团 LongCat（LongCat-Video-Avatar）则更侧重于离线高质量生成与长视频稳定性。

两者定位不同：‌Vidu S3 是实时流式数字人+视频编辑模型，LongCat-Video-Avatar 是离线音频驱动数字人视频生成模型‌，前者强在实时交互与指令跟随，后者强在长视频稳定与多人场景。

| 维度 | Vidu S3 | 美团 LongCat |
| --- | --- | --- |
| **核心定位** | **实时交互**数字人模型 | **离线生成**数字人视频模型 |
| **技术路线** | 流式生成，支持实时换装、换景、局部编辑source\_group\_web\_1 | 基于 Diffusion Transformer，支持音视频驱动生成source\_group\_web\_2 |
| **主要场景** | 实时互动直播、虚拟陪伴、实时特效source\_group\_web\_3 | 电商口播、短视频制作、虚拟主播source\_group\_web\_4 |
| **交互性** | 强（支持语音、文本、图片实时指令）source\_group\_web\_5 | 弱（主要作为视频生成工具） |

---

## 二、核心功能

| 功能 | 说明 |
| --- | --- |
| **形象定制** | 使用官方推荐形象，或上传 PNG/JPG/WebP 照片（≤20MB）创建专属数字人角色 |
| **人设编辑** | 支持超长提示词（最多 50000 字符），精确设定角色性格、背景、说话风格 |
| **实时视频通话** | 全屏实时互动，数字人有表情、口型、动作响应，基于 Vidu S2-Avatar 实时流式生成 |
| **语音对话** | 支持通义千问、豆包两套音色体系，通话中实时语音交互 |
| **文字对话** | 基于通义千问模型，支持文字输入聊天 |
| **快捷动作** | 通话中可发送分类快捷动作指令（如起身、走动、挥手等） |
| **知识库（Beta）** | 可选择文档作为角色知识来源（暂未完全接入） |
| **历史记录** | 保存通话历史，支持查看与回溯 |
| **推荐数字人** | 内置官方预制的多个人气角色可直接使用 |
| **草稿保存** | 创建角色过程中可保存草稿 |

---

## 三、项目亮点

1. **真实时互动，非假数字人**
   接入 Vidu S2-Avatar 实时流式推理，通话是全屏实时视频，数字人能根据语音做出自然表情和动作，音画同步。
2. **开箱即用的 APK/IPA**
   GitHub Releases 直接提供预编译安装包（Android arm64 APK + iOS 未签名 IPA），无需开发环境即可体验。

   ![Image](images/img_003.png)
3. **三步上手极简部署**
   装 App → 设置里填 Vidu API Key → 选形象建角色 → 开始通话。零门槛使用。
4. **高度可定制**

- 形象：任意照片生成数字人
- 人设：5万字提示词定义角色灵魂
- 声音：多音色可选可试听
- 动作：通话中实时触发动作指令

5. **跨平台一套代码**
   基于 Flutter，iOS 和 Android 共享同一套 Dart 代码库。
6. **开源可学习**
   采用 AGPL-3.0 协议，完整源码公开，适合学习 Flutter 全栈开发、AI 数字人集成、实时音视频架构。

   ![Image](images/img_004.png)

---

## 四、项目结构

基于标准 Flutter 工程结构与应用功能推断：

```
xiaoyu/
├── lib/# Dart 源代码（核心业务逻辑）
│   ├── main.dart               # 应用入口
│   ├── app.dart                # 应用根组件/路由配置
│   ├── core/# 核心基础设施
│   │   ├── config/# API 配置、常量
│   │   ├── network/# HTTP/WebSocket 网络层
│   │   └── utils/# 工具类
│   ├── features/# 按功能模块划分（feature-first 架构）
│   │   ├── home/# 首页（数字人列表、推荐）
│   │   ├── chat/# 实时通话（Agora RTC + Vidu）
│   │   ├── character/# 角色创建与管理（形象、人设、声音）
│   │   ├── history/# 通话历史记录
│   │   ├── settings/# 设置（API Key 配置等）
│   │   └── knowledge/# 知识库管理（Beta）
│   └── shared/# 跨功能共享组件
│       ├── widgets/# 通用 UI 组件
│       └── models/# 数据模型
├── android/# Android 原生工程
│   ├── app/
│   │   ├── src/main/
│   │   │   ├── AndroidManifest.xml
│   │   │   ├── kotlin/# Kotlin 原生桥接
│   │   │   └── res/
│   │   └── build.gradle
│   └── gradle/
├── ios/# iOS 原生工程
│   ├── Runner/
│   │   ├── Info.plist
│   │   ├── AppDelegate.swift
│   │   └── Assets.xcassets/
│   ├── Runner.xcworkspace/
│   └── Podfile                 # CocoaPods 依赖
├── assets/# 静态资源（图片、字体、默认角色等）
├── test/# 单元测试与 Widget 测试
├── pubspec.yaml                # Flutter 项目配置与依赖管理
├── pubspec.lock                # 依赖版本锁定
├── analysis_options.yaml       # Dart 代码分析规则
├── README.md                   # 项目说明文档
├── LICENSE                     # AGPL-3.0 许可证
└── .gitignore
```

> **注**：以上结构根据 GitHub 仓库元信息（Dart 语言、Flutter 框架）、应用截图功能模块及开发者工程习惯合理推断。具体子目录划分可能因版本迭代有所调整，以仓库实际代码为准。

---

## 五、技术栈

### 前端（App 层）

| 技术 | 用途 |
| --- | --- |
| **Flutter / Dart** | 跨平台 UI 框架与编程语言 |
| **Agora RTC SDK** | 实时音视频通话底层（声网） |
| **State Management** | 状态管理（推测使用 Riverpod/Bloc/Getx 之一） |

### AI / 后端服务

| 技术 | 用途 |
| --- | --- |
| **Vidu S2-Avatar** | 实时数字人视频生成（语音驱动表情、口型、动作） |
| **通义千问（Qwen）** | LLM 对话推理 + 语音合成 |
| **豆包（Doubao）** | 备用语音合成模型 |
| **Vidu Platform API** | 通话计费与流式推理接口（按量付费，用户自备 Key） |

### 开发工具链

| 工具 | 用途 |
| --- | --- |
| Flutter SDK | 跨平台编译构建 |
| Gradle | Android 构建 |
| Xcode + CocoaPods | iOS 构建 |
| GitHub Actions | CI/CD（自动生成各平台安装包） |

---

## 六、本地快速部署启动

### 方式一：直接安装预编译包（最快体验）

1. 前往仓库 Releases 页面
2. 下载对应平台的安装包：

- **Android**：`xiaoyu-v0.1.0-build.8-arm64-v8a.apk`（约 97MB，arm64 设备）
- **iOS**：`xiaoyu-v0.1.0-build.8-unsigned.ipa`（约 50MB，需自签名安装）

3. 安装后打开 App → 进入**设置** → 填入你的 **Vidu API Key**（在 https://platform.vidu.cn 注册获取）
4. 返回首页 → 选择推荐数字人或创建新角色 → 开始实时视频通话

### 方式二：从源码编译运行

**前置环境准备：**

```
# 1. 安装 Flutter SDK（推荐 3.x 以上）
# https://docs.flutter.dev/get-started/install

# 2. 验证环境
flutter doctor

# 3. 克隆项目
git clone https://github.com/hsuehly/xiaoyu.git
cd xiaoyu

# 4. 拉取依赖
flutter pub get
```

**Android 端编译运行：**

```
# 连接 Android 设备或启动模拟器后
flutter run

# 或打包 APK
flutter build apk --release
# 产物位于 build/app/outputs/flutter-apk/app-release.apk
```

**iOS 端编译运行：**

```
# 需要 macOS + Xcode
cd ios && pod install && cd ..
flutter run -d <device-id>

# 或打包
flutter build ios --release
```

### 关键配置

- **Vidu API Key**：在 https://platform.vidu.cn 注册账号，创建应用后获取 API Key，填入 App 设置页面
- **Agora App ID**：如项目自行集成，需在声网控制台创建项目获取（通常开发者已内置或留配置入口）
- 通话费用走 Vidu 平台计费，需确保账户有余额

---

## 七、项目代码仓库地址

> 项目代码仓库地址:
> 数字人大模型：https://github.com/shengshu-ai/Vidu-S3
> 应用：https://github.com/hsuehly/xiaoyu



【**推荐阅读**】

**[1. 我们正处在一个技能快速贬值的时代，如何看待智能时代的价值重构？](https://mp.weixin.qq.com/s?__biz=MzkzOTIzNTkxMw==&mid=2247486052&idx=1&sn=cfe991d17ca078b522c01e73da173bd0&scene=21#wechat_redirect)**

**[2. 换多了工作后才知道，为什么 HR 看了你的简历觉得不合适，还要你来面试？](https://mp.weixin.qq.com/s?__biz=MzkzOTIzNTkxMw==&mid=2247486341&idx=1&sn=761c5d60c5e45495592019076b0b485b&scene=21#wechat_redirect)**

**[3. 当代很多女性: 上嫁没机会，下嫁怕吃亏,平嫁不甘心，不嫁又怕催,慕强而不自强，寄生而不共生，平庸而不自知,利益面前成熟，责任面前幼稚](https://mp.weixin.qq.com/s?__biz=MzkzOTIzNTkxMw==&mid=2247486449&idx=1&sn=a11dc5daf45c3ce0f8febe365f8cab79&scene=21#wechat_redirect)**

**[4. 金融“剩女”是“工伤” 大家以为金融女性难嫁人，其实是被动剩下来了](https://mp.weixin.qq.com/s?__biz=MzkzOTIzNTkxMw==&mid=2247486422&idx=1&sn=58919e216a5955276d9e032c44b8f311&scene=21#wechat_redirect)**

**[5. AI技术迭代发展迅猛，技术日新月异，当前的AI热潮成为现代人的集体技能焦虑](https://mp.weixin.qq.com/s?__biz=MzkzOTIzNTkxMw==&mid=2247486411&idx=1&sn=17db6ce7f62005cb41d35ef9b4f6ccf6&scene=21#wechat_redirect)**

**[6. 半年前开的网吧，因没生意关门大吉，老板把机子卖掉之后核算了一下，竟然没亏钱，不得不感慨，电脑配件这几个月涨得真离谱](https://mp.weixin.qq.com/s?__biz=MzkzOTIzNTkxMw==&mid=2247486302&idx=1&sn=788f27c7eaeaafef0503a3c770befa3a&scene=21#wechat_redirect)**

**[7. 逃离城市喧嚣：一对都市精英夫妻的田园生活](https://mp.weixin.qq.com/s?__biz=MzkzOTIzNTkxMw==&mid=2247486296&idx=1&sn=896e255f8ff33036541c42c1ffa8e799&scene=21#wechat_redirect)**

**[8. 所有人都要做好5年内彻底失业的准备，岗位正在被重新定义：消失的是机械重复，崛起的是人机协作](https://mp.weixin.qq.com/s?__biz=MzkzOTIzNTkxMw==&mid=2247486288&idx=1&sn=ed303c84995353ea4eb5be67769fc261&scene=21#wechat_redirect)**

**[9. 每一天的复利，看起来毫不起眼，长期下来，价值巨大。在不公平的世界中，创造属于自己的公平](https://mp.weixin.qq.com/s?__biz=MzkzOTIzNTkxMw==&mid=2247486126&idx=1&sn=cc0ce4f5ffe242c376794bf0e89c9006&scene=21#wechat_redirect)**

**[10. 忽然发现，我们活着的主要任务竟然是上班，除了上班以外的所有事情，比如结婚、旅游、看病，都需要靠请假来完成](https://mp.weixin.qq.com/s?__biz=MzkzOTIzNTkxMw==&mid=2247486016&idx=1&sn=fa57f5c94648c7c14919076b98b19701&scene=21#wechat_redirect)**


