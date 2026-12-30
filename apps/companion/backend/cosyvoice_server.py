#!/usr/bin/env python3
"""兼容入口：CosyVoice TTS 服务 canonical 在 skills/software/voice-clone/scripts/cosyvoice_server.py。

保留此路径供 watchdog / 旧文档调用；技能目录自包含，可直接拷走运行。
"""
import runpy
from pathlib import Path

TARGET = Path(__file__).resolve().parents[3] / "skills/software/voice-clone/scripts/cosyvoice_server.py"
if __name__ == "__main__":
    runpy.run_path(str(TARGET), run_name="__main__")
