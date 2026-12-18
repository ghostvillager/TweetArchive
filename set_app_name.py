# -*- coding: utf-8 -*-
"""
アプリ表示名 + applicationId を変更して、別アプリとして共存できるようにする。
使い方: python set_app_name.py "表示名"
"""
from __future__ import annotations

import pathlib
import re
import sys
import unicodedata


def to_app_id_suffix(name: str) -> str:
    """表示名から applicationId 用の英数字サフィックスを作る"""
    # 全角→半角っぽく分解
    s = unicodedata.normalize("NFKD", name)
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = s.lower()
    # 英数字以外は _
    s = re.sub(r"[^a-z0-9]+", "_", s)
    s = s.strip("_")
    if not s:
        s = "app"
    # 数字始まりは不可
    if s[0].isdigit():
        s = "a_" + s
    # 長すぎ防止
    return s[:40]


def replace_file(path: pathlib.Path, patterns: list[tuple[str, str]]) -> bool:
    if not path.exists():
        print(f"WARN: not found: {path}")
        return False
    text = path.read_text(encoding="utf-8")
    orig = text
    for pat, repl in patterns:
        text, n = re.subn(pat, repl, text, count=1, flags=re.M)
        if n == 0:
            # count=1 でだめなら全体
            text, n = re.subn(pat, repl, text, flags=re.M)
        if n == 0:
            print(f"WARN: pattern not matched in {path.name}: {pat}")
    if text != orig:
        path.write_text(text, encoding="utf-8")
        return True
    return False


def main() -> int:
    if len(sys.argv) < 2:
        print("usage: set_app_name.py <AppName>")
        return 1

    display_name = sys.argv[1].strip()
    if not display_name:
        print("empty name")
        return 1

    suffix = to_app_id_suffix(display_name)
    app_id = f"com.tweetarchive.{suffix}"

    root = pathlib.Path(__file__).resolve().parent
    manifest = root / "android" / "app" / "src" / "main" / "AndroidManifest.xml"
    main_dart = root / "lib" / "main.dart"

    # Gradle (Groovy or Kotlin DSL)
    gradle = root / "android" / "app" / "build.gradle"
    gradle_kts = root / "android" / "app" / "build.gradle.kts"

    print(f"Display name : {display_name}")
    print(f"applicationId: {app_id}")

    # 1) Manifest label
    if manifest.exists():
        t = manifest.read_text(encoding="utf-8")
        t2 = re.sub(r'android:label="[^"]*"', f'android:label="{display_name}"', t)
        if t2 != t:
            manifest.write_text(t2, encoding="utf-8")
            print("OK Manifest label")
        else:
            print("WARN Manifest label pattern not found")
    else:
        print("WARN Manifest not found")

    # 2) applicationId in build.gradle*
    id_patterns_groovy = [
        (r'applicationId\s+"[^"]+"', f'applicationId "{app_id}"'),
        (r"applicationId\s+'[^']+'", f'applicationId "{app_id}"'),
    ]
    id_patterns_kts = [
        (r'applicationId\s*=\s*"[^"]+"', f'applicationId = "{app_id}"'),
        (r"applicationId\s*=\s*'[^']+'", f'applicationId = "{app_id}"'),
    ]

    if gradle.exists():
        t = gradle.read_text(encoding="utf-8")
        t2 = t
        for pat, repl in id_patterns_groovy:
            t2, n = re.subn(pat, repl, t2)
            if n:
                break
        if t2 != t:
            gradle.write_text(t2, encoding="utf-8")
            print("OK build.gradle applicationId")
        else:
            print("WARN applicationId not found in build.gradle")
    elif gradle_kts.exists():
        t = gradle_kts.read_text(encoding="utf-8")
        t2 = t
        for pat, repl in id_patterns_kts:
            t2, n = re.subn(pat, repl, t2)
            if n:
                break
        if t2 != t:
            gradle_kts.write_text(t2, encoding="utf-8")
            print("OK build.gradle.kts applicationId")
        else:
            print("WARN applicationId not found in build.gradle.kts")
    else:
        print("WARN android/app/build.gradle(.kts) not found")

    # 3) main.dart title (optional)
    if main_dart.exists():
        t = main_dart.read_text(encoding="utf-8")
        t2 = re.sub(r"title:\s*'[^']*'", f"title: '{display_name}'", t)
        t2 = re.sub(r'title:\s*"[^"]*"', f'title: "{display_name}"', t2)
        if t2 != t:
            main_dart.write_text(t2, encoding="utf-8")
            print("OK main.dart title")

    print("Done. This build installs as a SEPARATE app from other names.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
