"""Searchable actions. The catalogue is cheap to open before SciPy is loaded."""
from __future__ import annotations

from dataclasses import dataclass
import unicodedata


WORK = "工作区"
SIGNAL = "信号"
TRANSFORM = "变换域"
TOOLS = "属性与测量"
COMPARE = "对比"
QUALITY = "质量"
GROUPS = (SIGNAL, TRANSFORM, TOOLS, COMPARE, QUALITY, WORK)
SECTION_TOOLS = {"velocity": (3, 8), "migration": (8, 16), "shearlet": (16, 16)}


@dataclass(frozen=True)
class Tool:
    key: str
    group: str
    title: str
    hint: str
    aliases: str = ""
    needs: str = "data"
    shortcut: str = ""
    pair_method: str = ""


# Stable identifiers only. Never store file names, queries or array references.
TOOLS_BY_KEY = {t.key: t for t in (
    Tool("open", WORK, "打开数据文件", "载入地震数据，或添加一份对比数据", "导入 文件 读取 加载 npy npz mat segy su", "always", "Ctrl+O"),
    Tool("demo", WORK, "浏览一份示例", "用内置数据练习切片、选道和播放", "样例 入门 演示", "empty"),
    Tool("demo_pair", WORK, "对比两份示例", "比较原始振幅与 2 倍增益", "样例 入门 演示 ab", "empty"),
    Tool("demo_delay", WORK, "时移示例", "比较原始记录和延后 3 个采样点的记录", "延迟 样例 演示 ab", "empty"),
    Tool("amplitude", SIGNAL, "振幅谱", "查看单道或选区平均振幅，选取频带", "fft 频谱 频域 幅度谱 频带滤波"),
    Tool("stft", SIGNAL, "STFT 时频图", "用固定长度的滑动窗观察频率变化", "短时傅里叶变换 短时傅立叶"),
    Tool("cwt", SIGNAL, "Morlet 连续小波变换", "用随频率变化的时间窗查看单道时频图", "cwt 小波谱 时频分析"),
    Tool("fx", SIGNAL, "f-x 谱", "沿道号比较频率成分，定位异常道", "频率空间 fx谱", "section"),
    Tool("fk", SIGNAL, "f-k 谱", "查看频率与波数，选取传播方向", "频率波数 fk谱 方向滤波 二维傅里叶", "section"),
    Tool("bands", SIGNAL, "频带分解", "并排查看不同频带的剖面分量", "分频 带通 滤波", "section"),
    Tool("autocorr", SIGNAL, "单道自相关", "检查重复事件和周期", "自相关函数 acf 周期"),
    Tool("linear", TRANSFORM, "线性 Radon", "按慢度或斜率叠加，回看线性轨迹", "拉东 τp taup 慢度 直线", "section"),
    Tool("parabolic", TRANSFORM, "抛物线 Radon", "调整顶点与时差，回看抛物线轨迹", "拉东 抛物线", "section"),
    Tool("hyperbolic", TRANSFORM, "双曲线 Radon", "扫描速度并回看双曲线轨迹", "拉东 双曲线 速度", "section"),
    Tool("velocity", TRANSFORM, "速度谱与动校正", "核对 CMP 偏移距，拾取叠加速度并预览 NMO", "速度分析 速度拾取 速度谱拾取 动校正速度 nmo cmp semblance", "section"),
    Tool("zero_offset", TOOLS, "零偏移距剖面", "每炮取一条炮检重合道，按炮号拼成时间剖面", "零偏移 抽道 提取 同号 对角线 zero offset", "cube"),
    Tool("migration", TRANSFORM, "零偏移距成像", "二维恒速 Stolt 偏移，回看绕射曲线与等效深度", "零偏移成像 叠后偏移 时间偏移 绕射归位 stolt migration", "section"),
    Tool("shearlet", TRANSFORM, "剪切波变换", "沿同相轴选方向，查看多尺度系数、重构和剩余分量", "剪切小波 剪切波分析 方向分解 shearlet ffst", "section"),
    Tool("envelope", TOOLS, "瞬时振幅", "查看解析信号的包络及原始振幅", "瞬时属性 envelope hilbert 希尔伯特"),
    Tool("phase", TOOLS, "瞬时相位", "观察同相轴和相位变化", "瞬时属性 phase hilbert 希尔伯特"),
    Tool("frequency", TOOLS, "瞬时频率", "按振幅门限过滤不稳定的估计", "瞬时属性 frequency hilbert 希尔伯特"),
    Tool("measure", TOOLS, "两点测量", "在剖面上选两点，读取距离与时差", "测距 拾取 标尺"),
    Tool("region", TOOLS, "区域统计", "框选范围，比较均方根、峰值等统计量", "选区 矩形 roi rms 统计表"),
    Tool("difference", COMPARE, "差值分析", "联动查看 A、B 和 B − A 三幅剖面", "残差 相减 差分 ab", "sections"),
    Tool("correlation", COMPARE, "互相关时移", "逐道估计时移，对齐两条波形", "延迟 相关性 时差 lag xcorr", "pair"),
    Tool("spectral", COMPARE, "频谱对比", "查看幅值差、增益或残差谱", "ab 差谱 频谱差值 db", "pair"),
    Tool("radon_pair", COMPARE, "Radon 域对比", "比较两份数据的带符号叠加振幅", "ab 变换对比 拉东 radon对比", "sections"),
    Tool("attribute_pair", COMPARE, "瞬时属性对比", "比较振幅、相位最短角差或频率", "ab 属性差值 相位差 包络差", "pair"),
    Tool("snr", QUALITY, "局部信噪比 SNR", "以 A 为参考，检查局部误差能量", "噪声", "pair"),
    Tool("psnr", QUALITY, "峰值信噪比 PSNR", "用共同选区内的 A 峰值衡量误差", "峰值", "pair"),
    Tool("pearson", QUALITY, "局部相关系数", "计算相同位置的 Pearson 相关性", "皮尔逊 pearson 相关性", "pair"),
    Tool("ssim", QUALITY, "结构相似性 SSIM", "比较局部结构、亮度和对比度", "局部相关性 结构相似度", "pair"),
    Tool("relative", QUALITY, "逐炮相对误差", "查看相对 L2 误差与相关性曲线", "逐炮曲线 l2", "pair"),
    Tool("rmse", QUALITY, "逐炮均方根误差", "查看 RMSE 与相关性曲线，定位异常炮", "逐炮曲线 rmse", "pair"),
    Tool("coherence", QUALITY, "结构相干", "检查局部同相轴的方向一致性", "相干性 coherence", "section"),
    Tool("semblance", QUALITY, "多道相似系数", "比较同一时刻多道信号的相干性", "相干性 semblance", "section"),
    Tool("angle", QUALITY, "视倾角", "按索引网格估算局部方向", "倾角 dip angle", "section"),
    Tool("slope", QUALITY, "同相轴斜率", "估计横向相邻位置的采样点差", "倾角 slope", "section"),
    Tool("analysis", WORK, "打开分析窗口", "继续上次的工具、选区和测量", "恢复 收纳", shortcut="F6"),
    Tool("export", WORK, "导出与格式转换", "保存数据、论文用图或绘图工程", "科研绘图 排版 截图 png svg csv", shortcut="Ctrl+E"),
    Tool("grid", WORK, "切换四图布局", "在四宫格和横向并排之间切换", "2x2 1x4 四联图", "quad"),
    Tool("focus", WORK, "切换专注模式", "临时隐藏侧栏与其他视图，再次切换可恢复", "放大 专注查看", shortcut="F8"),
    Tool("reset", WORK, "复位布局", "恢复默认面板、排序和剖面宽度", "重置 排版"),
    Tool("trace", WORK, "显示或收起单道波形", "切换工作区的波形面板", "时域 曲线"),
    Tool("volume", WORK, "显示或收起三维视图", "查看三个正交切片和三维数据体", "3d 立体", "volume"),
    Tool("rename", WORK, "重命名数据", "修改工作区显示名，保留磁盘文件名", "改名 别名", shortcut="F2"),
    Tool("project", WORK, "打开绘图工程", "继续编辑已保存的科研绘图", "svfig 排版", "always"),
    Tool("settings", WORK, "设置", "切换主题、界面密度、动态效果与默认布局", "外观 颜色 浅色 深色 减少动画 首选项", "always"),
)}

# Direct routes are available in the comparison group and by name. Keep the
# unfiltered list compact until someone uses or pins one of these shortcuts.
for _method, _title, _aliases in (
    ("amplitude", "振幅谱对比", "幅度谱 fft 频谱"),
    ("stft", "STFT 时频对比", "stft 短时傅里叶 短时傅立叶"),
    ("cwt", "Morlet 小波对比", "cwt morlet 小波 连续小波"),
    ("fx", "f-x 谱对比", "fx 频率空间"),
    ("fk", "f-k 谱对比", "fk 频率波数"),
    ("linear", "线性 Radon 对比", "线性 线性拉东 慢度 taup"),
    ("parabolic", "抛物线 Radon 对比", "抛物线 抛物线拉东"),
    ("hyperbolic", "双曲线 Radon 对比", "双曲线 双曲线拉东"),
    ("envelope", "瞬时振幅对比", "包络 瞬时振幅 envelope"),
    ("phase", "瞬时相位对比", "相位 瞬时相位 phase"),
    ("frequency", "瞬时频率对比", "瞬时频率 frequency"),
):
    _source = TOOLS_BY_KEY[_method]
    _parent = {SIGNAL: "spectral", TRANSFORM: "radon_pair", TOOLS: "attribute_pair"}[_source.group]
    _key = "pair_" + _method
    _words = " ".join(word + suffix for word in _aliases.split() for suffix in ("对比", "比较", "差值"))
    TOOLS_BY_KEY[_key] = Tool(_key, COMPARE, _title, TOOLS_BY_KEY[_parent].hint, _words,
                              "sections" if _source.needs == "section" else "pair", pair_method=_method)


def normalized(text):
    return "".join(c for c in unicodedata.normalize("NFKC", text).casefold() if c.isalnum())


def unavailable(tool, host, *, inspector=None):
    """A reason instead of a silent no-op. Exact sampling checks stay in the tool."""
    needs = tool.needs
    if needs == "always":
        return ""
    if needs == "empty":
        return "请在首页打开示例" if host.datasets else ""
    if not host.datasets:
        return "需要两份数据" if needs in ("pair", "sections") else "请先打开数据"
    if needs == "cube":
        from .zero_offset import available
        i = inspector.section_source() if inspector is not None else host.active
        if not (0 <= i < len(host.datasets) and available(host.datasets[i].vol)):
            return "请切换到多炮、多道的三维数据"
    if needs == "pair" and len(host.datasets) < 2:
        return "请再添加一份数据"
    if needs == "sections" and len(host.render_slots()) < 2:
        return "需要两份可显示的剖面"
    if needs == "section" or tool.key == "radon_pair" or (tool.pair_method and needs == "sections"):
        d = host._analysis
        index = d.source.currentIndex() if d and (d.isVisible() or d.parked) else host.active
        if tool.key in SECTION_TOOLS:
            index = inspector.section_source() if inspector is not None else host.active
        if 0 <= index < len(host.datasets) and host.datasets[index].vol.is_single_trace:
            return "请切换到多道数据"
        if tool.key in SECTION_TOOLS and 0 <= index < len(host.datasets):
            vol = host.datasets[index].vol
            traces, samples = SECTION_TOOLS[tool.key]
            if max(vol.nr, vol.ns) < traces or vol.nt < samples:
                return f"至少需要 {traces} 道和 {samples} 个采样点"
    if needs == "volume" and "right" not in host._available_panels():
        return "需要三维数据体"
    if needs == "quad" and not host.section_grid.quad:
        return "需要四份可显示的剖面"
    return ""


def matches(query, tools, favorites=(), recent=(), blocked=()):
    """Search Chinese, Latin aliases and shortcuts without punctuation sensitivity."""
    terms = [word for part in query.split() if (word := normalized(part))]
    phrase = "".join(terms)
    rows = []
    for tool in tools:
        title = normalized(tool.title)
        keywords = normalized(tool.aliases + tool.shortcut)
        detail = normalized(tool.group + tool.hint)
        if not all(any(part in text for text in (title, keywords, detail)) for part in terms):
            continue
        rank = 0
        if phrase:
            rank = (0 if phrase == title or phrase == normalized(tool.shortcut) else
                    1 if title.startswith(phrase) else 2 if phrase in title else
                    3 if phrase in keywords else 4)
        history = recent.index(tool.key) if tool.key in recent else len(recent)
        rows.append(((rank, tool.key in blocked, tool.key not in favorites, history), tool))
    return [tool for _, tool in sorted(rows, key=lambda item: item[0])]
