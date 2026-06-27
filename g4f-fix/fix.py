"""gpt4free 容器首次启动后修复脚本。

在 docker compose up -d 之后运行一次：
    docker exec g4f python /app/har_and_cookies/fix.py

或者：
    docker cp g4f-fix/fix.py g4f:/app/har_and_cookies/fix.py
    docker exec g4f python /app/har_and_cookies/fix.py
    docker restart g4f
"""

import re
import shutil
from pathlib import Path

VERSION_PY = Path("/app/g4f/version.py")
STUBS_PY = Path("/app/g4f/api/stubs.py")

changes = []

# 1. 修复 version.py：GitHub API 限流时不再抛异常，返回兜底版本号
if VERSION_PY.exists():
    content = VERSION_PY.read_text(encoding="utf-8")
    # 备份
    shutil.copy(VERSION_PY, VERSION_PY.with_suffix(".py.bak"))
    # 将 raise e 改为 return "v7.7.0"
    if 'raise e' in content and 'return "v7.7.0"' not in content:
        old_line = "                    raise e"
        new_line = '                    return "v7.7.0"  # Auto-fixed: GitHub rate limit fallback'
        new_content = content.replace(old_line, new_line)
        if new_content != content:
            VERSION_PY.write_text(new_content, encoding="utf-8")
            changes.append("version.py: replace raise e → return fallback version")
            print("[fix] version.py patched")
    elif 'return "v7.7.0"' in content:
        print("[fix] version.py already patched")
else:
    print("[fix] version.py not found")

# 2. 修复 stubs.py：放宽 reasoning_effort 校验
if STUBS_PY.exists():
    content = STUBS_PY.read_text(encoding="utf-8")
    shutil.copy(STUBS_PY, STUBS_PY.with_suffix(".py.bak"))
    # 将 Literal["low", "medium", "high"] 改为 Optional[str]
    old = 'Literal["low", "medium", "high"]'
    new = 'Optional[str]  # Auto-fixed: allow any reasoning_effort value'
    if old in content and new not in content:
        new_content = content.replace(old, new)
        if "from typing import" in new_content and "Optional" not in new_content.split("from typing import")[1].split("\n")[0]:
            # 确保导入了 Optional
            new_content = new_content.replace("from typing import ", "from typing import Optional, ")
        STUBS_PY.write_text(new_content, encoding="utf-8")
        changes.append("stubs.py: relax reasoning_effort validation")
        print("[fix] stubs.py patched")
    elif new in content:
        print("[fix] stubs.py already patched")
else:
    print("[fix] stubs.py not found")

if changes:
    print(f"\n[fix] Applied {len(changes)} patch(es):")
    for c in changes:
        print(f"  - {c}")
    print("\nPlease restart: docker restart g4f")
else:
    print("[fix] No changes needed")
