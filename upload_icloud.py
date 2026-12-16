# -*- coding: utf-8 -*-
"""
上传图片到 iCloud 网页版（照片）。

用法（一般不用手动运行）：
  python upload_icloud.py --files 图片1 图片2 ...

读取同目录 配置.json 里的 upload 配置。
流程：打开 Chrome（独立配置目录）→ 进入 iCloud 照片页 → 等待上传入口 → 选中文件上传。
首次需要登录 iCloud，脚本会自动等待登录完成，然后继续。
"""

import argparse
import json
import os
import re
import shutil
import sys
import time

BASE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(BASE, "配置.json")


def load_upload_cfg(config_path=CONFIG_PATH):
    try:
        with open(config_path, "r", encoding="utf-8-sig") as f:
            cfg = json.load(f)
    except Exception:
        cfg = {}
    up = cfg.get("upload", {})
    up.setdefault("enabled", True)
    up.setdefault("browser", "chrome")
    up.setdefault("photos_url", "https://www.icloud.com/photos/")
    up.setdefault("profile_dir", os.path.join(BASE, ".chrome_icloud"))
    up.setdefault("fallback_dir", os.path.join(BASE, "待上传"))
    up.setdefault("wait_seconds", 0)
    return up


def copy_fallback(files, up, log=print):
    dst_dir = up["fallback_dir"]
    os.makedirs(dst_dir, exist_ok=True)
    for f in files:
        try:
            name = os.path.basename(f)
            dst = os.path.join(dst_dir, name)
            base, ext = os.path.splitext(name)
            i = 1
            while os.path.exists(dst):
                dst = os.path.join(dst_dir, "%s_%d%s" % (base, i, ext))
                i += 1
            shutil.copy2(f, dst)
        except Exception as e:
            log("  复制失败：%s" % e)
    log("  图片已复制到：%s" % dst_dir)
    return dst_dir


def upload_files(files, up, log=print, login_timeout=600):
    """上传文件列表到 iCloud 照片。成功返回 True。"""
    if not files:
        log("没有需要上传的图片")
        return True
    files = [os.path.abspath(f) for f in files]
    total_mb = sum(os.path.getsize(f) for f in files) / 1048576

    try:
        from playwright.sync_api import sync_playwright
    except Exception:
        log("[上传] 缺少 playwright，改走「待上传」文件夹")
        copy_fallback(files, up, log)
        return False

    log("[上传] 打开 %s（iCloud 网页版），共 %d 张 / %.1f MB" % (
        "Chrome" if up.get("browser", "chrome") == "chrome" else "Edge", len(files), total_mb))

    ctx = None
    try:
        with sync_playwright() as p:
            ctx = p.chromium.launch_persistent_context(
                user_data_dir=up["profile_dir"],
                channel=up.get("browser", "chrome"),
                headless=False,
                args=["--start-maximized"],
                no_viewport=True,
            )
            page = ctx.pages[0] if ctx.pages else ctx.new_page()

            def login_visible():
                try:
                    return page.locator(
                        "input[type='email'], input[name='accountName'], #account_name_text_field"
                    ).count() > 0
                except Exception:
                    return False

            page.goto(up["photos_url"], wait_until="domcontentloaded", timeout=120000)
            page.wait_for_timeout(4000)

            if login_visible() or "sign-in" in page.url.lower():
                log("   检测到需要登录：请在打开的浏览器窗口登录 iCloud（含两步验证）。")
                log("   登录后会自动继续，最多等待 %d 分钟..." % (login_timeout // 60))
                t0 = time.time()
                while time.time() - t0 < login_timeout:
                    page.wait_for_timeout(3000)
                    if not login_visible():
                        break
                if login_visible():
                    log("   等待登录超时")
                    copy_fallback(files, up, log)
                    ctx.close()
                    return False
                page.goto(up["photos_url"], wait_until="domcontentloaded", timeout=120000)
                page.wait_for_timeout(5000)

            def find_file_input():
                try:
                    loc = page.locator("input[type='file']")
                    if loc.count() > 0:
                        return loc.first
                except Exception:
                    pass
                return None

            file_input = find_file_input()
            if file_input is None:
                # 点击「上传 / 添加」类按钮，让它把 file input 露出来
                clicked = False
                try:
                    btn = page.get_by_role("button", name=re.compile(r"上传|添加|Upload|Add", re.I))
                    if btn.count() > 0:
                        btn.first.click()
                        clicked = True
                        page.wait_for_timeout(1500)
                except Exception:
                    pass
                if not clicked:
                    for sel in ["text=上传", "text=添加照片", "text=Add Photos"]:
                        try:
                            el = page.locator(sel).first
                            if el.count() > 0:
                                el.click()
                                page.wait_for_timeout(1500)
                                break
                        except Exception:
                            pass
                file_input = find_file_input()

            if file_input is None:
                log("   [上传] 没找到上传入口（iCloud 页面可能改版了）")
                log("          请手动把图片拖进网页，或使用「待上传」文件夹")
                copy_fallback(files, up, log)
                ctx.close()
                return False

            file_input.set_input_files(files)
            log("   已选择 %d 个文件，等待上传..." % len(files))

            wait_s = up.get("wait_seconds") or max(60, int(total_mb * 2) + 30)
            deadline = time.time() + wait_s
            while time.time() < deadline:
                page.wait_for_timeout(2000)

            log("   网页上传已结束（如页面还在上传，请等它完成再关闭浏览器）")
            ctx.close()
            return True
    except Exception as e:
        log("   [上传] 浏览器方案失败：%s" % e)
        copy_fallback(files, up, log)
        try:
            if ctx:
                ctx.close()
        except Exception:
            pass
        return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--files", nargs="+", required=True, help="要上传的图片路径")
    ap.add_argument("--config", default=CONFIG_PATH)
    args = ap.parse_args()
    up = load_upload_cfg(args.config)
    ok = upload_files(args.files, up)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
