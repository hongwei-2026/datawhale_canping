"""图片材料识别：MiniMax 多模态（可选）+ 文件名启发兜底。

用于 ZIP/教师材料中的 png/jpg 等：抽出可读描述写入 snippet，
供规则与 DeepSeek 文本分类使用。未配置视觉 Key 时不阻断流程。
"""

from __future__ import annotations

import base64
import json
import mimetypes
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from .import_limits import IMAGE_EXTS, MAX_VISION_BYTES

# 实验教学常见图片线索 → 写入 snippet，帮助归类
_NAME_HINTS: list[tuple[str, str]] = [
    ("示波器", "示波器/波形类实验仪器画面，可作实验过程或设备使用佐证"),
    ("波形", "实验波形/测量曲线截图，可核对数据采集与分析"),
    ("电路", "电路板或接线图，可作实验装置/设计佐证"),
    ("装置", "实验装置或台架照片"),
    ("台架", "实验台架/工位照片"),
    ("安全", "实验室安全检查或防护相关照片"),
    ("设备", "实验设备实物或铭牌照片"),
    ("白板", "白板推导/讲解照片，可作过程性学习证据"),
    ("截图", "软件或仪器界面截图"),
    ("报告", "实验报告页扫描/拍照"),
    ("评分", "评分表或量表照片"),
    ("数据", "数据表或原始记录照片"),
    ("误差", "误差分析相关图表照片"),
]


def _load_env() -> None:
    try:
        from dotenv import load_dotenv

        from .db import ROOT

        load_dotenv(ROOT / ".env")
    except Exception:
        pass


def is_image_path(path: Path | str) -> bool:
    return Path(path).suffix.lower() in IMAGE_EXTS


def filename_image_hint(name: str) -> str:
    hits = [desc for kw, desc in _NAME_HINTS if kw in (name or "")]
    if hits:
        return "；".join(hits[:3])
    return "未从文件名识别出明确实验要素，需人工打开图片核对是否与实验相关"


def caption_image(path: Path | str, *, max_chars: int = 800) -> dict[str, Any]:
    """返回 {ok, text, provider, error?}。始终尽量给出可用 text。"""
    path = Path(path)
    name = path.name
    base = f"[图片材料] 文件名：{name}。{filename_image_hint(name)}。"

    if not path.is_file():
        return {"ok": False, "text": base + " 文件缺失。", "provider": "missing", "error": "missing"}

    size = path.stat().st_size
    if size <= 0:
        return {"ok": False, "text": base + " 空文件。", "provider": "empty", "error": "empty"}
    if size > MAX_VISION_BYTES:
        return {
            "ok": True,
            "text": base + f" 图片偏大（{size // 1024}KB），未送视觉模型，请人工查看。",
            "provider": "size_skip",
            "error": None,
        }

    _load_env()
    api_key = (os.environ.get("MINIMAX_API_KEY") or "").strip()
    if not api_key:
        return {
            "ok": True,
            "text": base + " 未配置 MINIMAX_API_KEY，仅按文件名启发；配置后可自动识图。",
            "provider": "filename",
            "error": None,
        }

    try:
        vision_text = _minimax_understand(path, api_key=api_key)
    except Exception as e:
        return {
            "ok": False,
            "text": base + f" 视觉 API 调用失败（{e}），请人工查看。",
            "provider": "minimax_error",
            "error": str(e),
        }

    vision_text = (vision_text or "").strip()
    if not vision_text:
        return {
            "ok": False,
            "text": base + " 视觉模型未返回有效描述。",
            "provider": "minimax_empty",
            "error": "empty_response",
        }

    text = f"[图片识别·MiniMax] {vision_text}"[:max_chars]
    return {"ok": True, "text": text, "provider": "minimax", "error": None}


def _minimax_understand(path: Path, *, api_key: str) -> str:
    """OpenAI 兼容 chat.completions + image_url(base64)。"""
    base = (os.environ.get("MINIMAX_BASE_URL") or "https://api.minimax.chat/v1").rstrip("/")
    # 兼容写成 .../v1 或根域名
    if not base.endswith("/v1"):
        if base.endswith("/"):
            base = base + "v1"
        else:
            base = base + "/v1"
    model = (os.environ.get("MINIMAX_MODEL") or "MiniMax-M3").strip() or "MiniMax-M3"
    mime = mimetypes.guess_type(str(path))[0] or "image/jpeg"
    b64 = base64.b64encode(path.read_bytes()).decode("ascii")
    data_url = f"data:{mime};base64,{b64}"

    prompt = (
        "这是工程教育认证实验课教学材料中的一张图片。"
        "请用中文 80～150 字说明：画面主要内容、是否像实验装置/波形/数据表/报告扫描/安全检查等；"
        "若有可读文字请摘录关键信息。不要空话。"
    )
    body = {
        "model": model,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": data_url}},
                ],
            }
        ],
        "max_completion_tokens": 400,
        "temperature": 0.2,
    }
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    group = (os.environ.get("MINIMAX_GROUP_ID") or "").strip()
    if group:
        headers["GroupId"] = group

    req = urllib.request.Request(
        f"{base}/chat/completions",
        data=json.dumps(body).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=90) as resp:
            raw = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", errors="replace")[:300]
        raise RuntimeError(f"HTTP {e.code}: {detail}") from e

    choices = raw.get("choices") or []
    if not choices:
        raise RuntimeError("无 choices")
    msg = choices[0].get("message") or {}
    content = msg.get("content")
    if isinstance(content, list):
        parts = []
        for p in content:
            if isinstance(p, dict) and p.get("type") == "text":
                parts.append(p.get("text") or "")
            elif isinstance(p, str):
                parts.append(p)
        text = "\n".join(parts).strip()
    else:
        text = str(content or "").strip()
    # 去掉部分模型夹带的 thinking 块
    import re

    text = re.sub(r"<think>[\s\S]*?</think>", "", text, flags=re.I)
    text = re.sub(r"<thinking>[\s\S]*?</thinking>", "", text, flags=re.I)
    return text.strip()
