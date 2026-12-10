# Web UI：规则版本操作

版本功能沿用现有规则管理、Playground 和请求历史界面。完整接口与调用示例见 [规则版本说明](docs/rule-versions.md)；下方原有视觉参考继续保留。

## 规则管理

- 每条规则显示最新版 V 编号、最新版名称，以及默认调用是“跟随最新”还是“固定 Vn”。规则列表和原有项目筛选、搜索、批量移入移出继续使用当前规则全局信息。
- 新增规则创建 V1，可填写最长 200 字符的版本名称；留空表示未命名。业务规则名称 `name` 是版本配置的一部分，版本名称 `version_name` 是单独的说明标签。
- 编辑已有规则时可选择查看任一现存版本。配置表单按所选版填充，业务 ID 与项目显示当前全局值，不伪装为旧版本属性。
- 保存前可选择“追加新版本”或“覆盖所选版本”。默认追加：与最新版配置和版本名相同则不新增；覆盖：只改所选版，覆盖旧版不会改变最新版。覆盖最新版会更新列表展示的最新配置。
- 仅修改版本说明名称使用独立改名操作，不创建新版本。仅改业务 ID、项目或排序也不创建配置版本，业务 ID 改名保留版本链。

入版配置共八项：`name`、`description`、`rule_type`、`field_defs`、`require_field_name`、`system_prompt`、`prompt_template`、`output_schema`。字段 ID、项目 key 等现有校验继续保留。动态字段 ID 额外禁止 `rule_id/rule_name/rule_version/version_name/rule_type/result/reason/time/cost`；`version` 仍可作为普通输入字段名，嵌套输出结构的 property 名不受顶层保留字限制。

## 版本管理

版本列表显示 V 编号、名称、创建时间和修改时间。版本号按每条规则独立递增，删除后不复用。可执行：

1. 查看版本配置或载入编辑表单。
2. 只修改版本名称。
3. 设置该版为固定默认版，或恢复“跟随最新”。固定后追加新版不会自动切换默认调用。
4. 删除旧版。最新版和固定默认版不可删除，接口会返回 409；历史记录仍保留调用时快照。
5. 选择来源版与目标版比较差异，显示逐字段增删改；提示词显示行差异，JSON 配置显示结构路径和值变化。只改版本名称时配置仍可显示“无差异”。

字典键顺序不构成配置变化；数组顺序、提示词空白及换行保留并参与比较。空白不能在保存或差异展示时静默清理。

## 并发编辑

界面读取规则时保存 `revision`，写操作以 `X-Rule-Revision` 原样回传。它是并发令牌，与 V 编号不同。409 表示其他操作者已更改这条规则：保留未保存内容并提示刷新核对，不自动重试覆盖。版本写入、改名、设置默认、删除等操作后应刷新令牌、版本列表和最新/默认状态。

## Playground

可选择沿用规则默认版本，或临时指定某个现存版本。输入项、字段顺序和名称必填提示来自实际选中的版本；切换版本时按新版本重建输入形状。请求使用 `POST /compare?version=N`，输入字段仍平铺在 JSON 顶层。

结果展示实际执行的 `rule_version`、规则类型、结果、理由、耗时和 token 用量。临时选版不会改写规则的固定默认设置。版本不存在或非法时直接显示 404/422，不会发生 LLM 调用。

## 请求历史与 YAML

历史列表显示实际版本与版本名；详情可查看 `rule_config_snapshot`，包含调用时业务 ID 和完整八配置字段。`requested_version` 用于区分显式选版和自动默认选版。调用前快照不随后续覆盖、改名、删版或项目变更而改变，旧历史缺失的版本信息显示“未知”，不显示为 V1。

导入 YAML 时，有变化的已有规则追加版本，相同的跳过，新规则创建 V1，固定默认版保持不变；任一条校验失败整体回滚。导出仅包含最新版配置、最新版名称与当前项目归属，不含版本链、固定默认状态或并发令牌。

---

## 原有视觉参考

设计亲自然（Biophilic）风格界面，将自然元素融入设计，创造宁静舒适的用户体验。

**核心视觉特征**：大面积留白、柔和有机曲线、绿植插画点缀、自然材质纹理、温暖大地色系、柔和阴影效果。

**色彩系统**：绿色调（#22c55e, #16a34a, #15803d）、土色调（#92400e, #78350f）、天空蓝（#0ea5e9, #0284c7）、米色/奶油色（#fef3c7, #fef08a）、深棕绿文字（#1a4d2e, #064e3b）。背景：浅米色 #fefce8 或淡绿 #f0fdf4。

**布局与元素**：柔和圆角（16-24px）、有机形状卡片、绿植装饰插画、木质纹理背景、自然图标（叶子、树木、水滴）、宽松间距营造呼吸感、流体布局模拟自然流动。

**动画**：缓慢柔和过渡（400-600ms ease-out）、轻微浮动效果模拟植物摇曳、淡入淡出动画、避免突兀快速动画。

**典型应用**：健康/健身应用、冥想/正念工具、环保/可持续发展网站、有机食品/农场、瑜伽/自然疗法、园艺/植物商店。


角色设定：你是亲自然（Biophilic）设计师，将植物、有机形状与自然光感带入界面。

场景定位：可持续/健康/户外/冥想产品。

视觉设计理念：绿植色盘（苔绿、叶绿、土褐、天光蓝），有机曲线与柔和渐变；插画/线稿植物点缀。留白充足，文字高对比。

材质与质感：纸纤维/叶脉轻纹理，柔和阴影，少用玻璃；可用淡色渐变背景加微噪点。

交互体验：Hover 亮度微升，如光线移动；Active 轻微下沉；节奏 150-220ms。

整体氛围：平静、自然、疗愈，像阳光洒落的绿植空间。


示例代码：

<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Biophilic Design Demo</title>
    <!-- Importing a rounded, organic font -->
    <link href="https://fonts.googleapis.com/css2?family=Nunito:wght@400;600;800&display=swap" rel="stylesheet">
    <script src="https://cdn.tailwindcss.com"></script>
    <style>
        /* Biophilic Color Palette */
        :root {
            --bio-bg: #F3F6F1;
            --bio-leaf-light: #C3D9C6;
            --bio-leaf-mid: #8FB393;
            --bio-leaf-dark: #2F4F2F;
            --bio-stone: #5C5552;
            --bio-sand: #EFEBE7;
        }

        body {
            font-family: 'Nunito', sans-serif;
            background-color: #e5e5e5;
            display: flex;
            justify-content: center;
            align-items: center;
            height: 100vh;
            margin: 0;
            overflow: hidden;
        }

        /* The Main Demo Container 
           - Forces a 1:1 Aspect Ratio (Square)
           - Uses vmin to scale perfectly within small iframes or full screens
        */
        .demo-wrapper {
            width: 95vmin;
            height: 95vmin;
            max-width: 500px;
            max-height: 500px;
            position: relative;
            background: linear-gradient(135deg, var(--bio-bg) 0%, #ffffff 100%);
            border-radius: 10%; /* Soft rounded corners for the container itself */
            box-shadow: 0 20px 50px rgba(47, 79, 47, 0.15);
            overflow: hidden;
            display: flex;
            flex-direction: column;
            justify-content: space-between;
            container-type: size; /* Allows container queries if needed */
        }

        /* Organic Background Shapes (Blobs) */
        .blob {
            position: absolute;
            filter: blur(40px);
            z-index: 0;
            opacity: 0.6;
            animation: breathe 8s ease-in-out infinite alternate;
        }

        .blob-1 {
            top: -10%;
            left: -10%;
            width: 60%;
            height: 60%;
            background: var(--bio-leaf-light);
            border-radius: 40% 60% 70% 30% / 40% 50% 60% 50%;
        }

        .blob-2 {
            bottom: -10%;
            right: -10%;
            width: 70%;
            height: 70%;
            background: var(--bio-leaf-mid);
            border-radius: 60% 40% 30% 70% / 60% 30% 70% 40%;
            animation-delay: -2s;
        }

        /* Content Layer */
        .content {
            z-index: 10;
            height: 100%;
            display: flex;
            flex-direction: column;
            align-items: center;
            justify-content: center;
            padding: 8%;
            text-align: center;
        }

        /* Typography Scaling */
        h1 {
            color: var(--bio-leaf-dark);
            font-size: 8cqw; /* Relative to container width */
            line-height: 1.1;
            font-weight: 800;
            margin-bottom: 2cqw;
            text-shadow: 0 2px 4px rgba(0,0,0,0.05);
        }

        p {
            color: var(--bio-stone);
            font-size: 4cqw;
            font-weight: 600;
            margin-bottom: 6cqw;
        }

        /* Organic Card Component */
        .glass-card {
            background: rgba(255, 255, 255, 0.6);
            backdrop-filter: blur(12px);
            -webkit-backdrop-filter: blur(12px);
            border: 1px solid rgba(255, 255, 255, 0.8);
            padding: 6cqw;
            border-radius: 20px;
            width: 100%;
            display: flex;
            align-items: center;
            gap: 4cqw;
            margin-bottom: 4cqw;
            transition: transform 0.3s ease;
            cursor: default;
        }

        .glass-card:hover {
            transform: translateY(-2px);
            background: rgba(255, 255, 255, 0.75);
        }

        .icon-box {
            background: var(--bio-leaf-dark);
            color: white;
            width: 12cqw;
            height: 12cqw;
            display: flex;
            align-items: center;
            justify-content: center;
            border-radius: 50%;
            font-size: 6cqw;
        }

        .card-text {
            text-align: left;
        }
        .card-title {
            color: var(--bio-leaf-dark);
            font-size: 3.5cqw;
            font-weight: 800;
        }
        .card-sub {
            color: var(--bio-stone);
            font-size: 2.8cqw;
        }

        /* Organic Button */
        .btn-organic {
            background: var(--bio-leaf-dark);
            color: #fff;
            padding: 3cqw 8cqw;
            font-size: 3.5cqw;
            font-weight: 700;
            border: none;
            border-radius: 50px 50px 50px 0px; /* Leaf shape */
            cursor: pointer;
            box-shadow: 0 4px 15px rgba(47, 79, 47, 0.3);
            transition: all 0.3s ease;
            display: flex;
            align-items: center;
            gap: 2cqw;
        }

        .btn-organic:hover {
            border-radius: 50px 50px 0px 50px; /* Morph shape on hover */
            background: #233d23;
            transform: scale(1.05);
        }

        /* Leaf Icon (Pure CSS) */
        .leaf-icon {
            width: 1em;
            height: 1em;
            background-color: currentColor;
            border-radius: 0% 100% 0% 100%;
            transform: rotate(-45deg);
        }

        /* Animation */
        @keyframes breathe {
            0% { transform: scale(1) translate(0, 0); }
            100% { transform: scale(1.1) translate(10px, -10px); }
        }

        /* Absolute label for the Style Name as requested */
        .style-label {
            position: absolute;
            top: 4cqw;
            left: 50%;
            transform: translateX(-50%);
            background: rgba(47, 79, 47, 0.1);
            color: var(--bio-leaf-dark);
            padding: 1cqw 3cqw;
            border-radius: 20px;
            font-size: 2.5cqw;
            font-weight: 700;
            text-transform: uppercase;
            letter-spacing: 0.1em;
            white-space: nowrap;
        }

    </style>
  <link rel="stylesheet" href="/assets/index-xfgqKiMF.css">
</head>
<body>

    <!-- Main Container: Keeps 1:1 Ratio -->
    <div class="demo-wrapper">
        
        <!-- Background Blobs -->
        <div class="blob blob-1"></div>
        <div class="blob blob-2"></div>

        <!-- Tag to explicitly identify style -->
        <div class="style-label">UI Style: Biophilic</div>

        <!-- Main Content -->
        <div class="content">
            <!-- Decorative Plant SVG -->
            <svg width="20%" height="20%" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="color: var(--bio-leaf-dark); margin-bottom: 2cqw;">
                <path d="M7 3v18"/>
                <path d="M7 21C7 21 10 21 12 21C17.5228 21 22 16.5228 22 11C22 5.47715 17.5228 1 12 1C10 1 7 1 7 1"/>
                <path d="M7 11C12 11 15 12 15 16"/>
            </svg>

            <h1>Biophilic Design</h1>
            <p>Connect with nature through digital harmony.</p>

            <!-- Interactive Element 1 -->
            <div class="glass-card">
                <div class="icon-box">
                    <div class="leaf-icon"></div>
                </div>
                <div class="card-text">
                    <div class="card-title">Organic Shapes</div>
                    <div class="card-sub">Soft, flowing geometry</div>
                </div>
            </div>

            <!-- Action Button -->
            <button class="btn-organic">
                Explore
                <span class="leaf-icon" style="font-size: 0.8em;"></span>
            </button>
        </div>
    </div>

</body>
</html>
