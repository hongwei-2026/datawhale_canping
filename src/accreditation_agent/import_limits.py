"""入库 / 材料上传体量与并发上限（产品预期与防拖垮）。"""

from __future__ import annotations

# 整包 ZIP（认证端课程入库）
MAX_ZIP_BYTES = 120 * 1024 * 1024  # 120MB
# 包内或教师单文件
MAX_MEMBER_BYTES = 40 * 1024 * 1024  # 40MB
# 送视觉模型的图片上限（过大则只做文件名启发）
MAX_VISION_BYTES = 8 * 1024 * 1024  # 8MB
# 同时跑 AI 分析任务数（认证入库 + 教师材料合计粗限）
MAX_RUNNING_AI_JOBS = 3

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}


def fmt_mb(n: int) -> str:
    return f"{n / (1024 * 1024):.0f}MB"


def zip_too_large_message(size: int) -> str:
    return (
        f"ZIP 过大（{fmt_mb(size)}，上限 {fmt_mb(MAX_ZIP_BYTES)}）。"
        "请拆成单门课小包，或去掉视频/原始大数据后再传。"
    )


def member_too_large_message(name: str) -> str:
    return f"「{name}」超过单文件上限 {fmt_mb(MAX_MEMBER_BYTES)}，已跳过。"


def busy_message(running: int) -> str:
    return (
        f"当前已有 {running} 个分析任务在跑（上限 {MAX_RUNNING_AI_JOBS}）。"
        "启用大模型时单次可能需 1～2 分钟；请稍候刷新，或取消勾选 AI 仅用规则快速分析。"
    )
