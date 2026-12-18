# -*- coding: utf-8 -*-
"""
人体姿态初筛 —— 抽卡后一键筛出「疑似多肢/缺肢」的图
====================================================
原理：用 rtmlib 的 DWPose/RTMPose 全身 133 关键点模型检测每张图的人体骨架，
根据「人数、关键点缺失、关节置信度、手部关键点、人物框重叠」打一个风险分。

用法：
  双击「双击-初筛.bat」：默认筛查两个出图目录里的新图
  也可以把某个文件夹拖到 bat 上：只筛那个文件夹
  --all 全部重新筛（忽略已检查记录）
  --out <目录> 指定结果目录

输出（默认在本目录 结果/）：
  初筛结果_日期_时间.csv
  疑似/      风险分 >= 阈值的图（复制一份，方便直接翻）
  无法判断/  没检测到人的图（可能是特写/非人物/检测失败）

说明：这是「疑似」筛选，不是判决。姿态估计对遮挡、特写、复杂姿势误报较多，
      最后一定要人眼看一遍。
"""

import argparse
import csv
import json
import os
import shutil
import sys
import time

import cv2
import numpy as np

TOOL_DIR = os.path.dirname(os.path.abspath(__file__))
BASE_DIR = os.path.dirname(TOOL_DIR)
DEFAULT_OUT = os.path.join(TOOL_DIR, "结果")

# 默认扫描的出图目录（相对程序目录，便于仓库迁移）
DEFAULT_INPUTS = [
    os.path.join(BASE_DIR, "出图", "未同步"),
    os.path.join(BASE_DIR, "ComfyUI", "ComfyUI", "output"),
]

EXT = (".png", ".jpg", ".jpeg", ".webp", ".bmp")

# 关键点索引（Wholebody 133 点）
BODY_JOINTS = {
    5: "左肩", 6: "右肩", 7: "左肘", 8: "右肘", 9: "左腕", 10: "右腕",
    11: "左髋", 12: "右髋", 13: "左膝", 14: "右膝", 15: "左踝", 16: "右踝",
}
CORE = {"左肩", "右肩", "左髋", "右髋"}


def load_state(out_dir):
    p = os.path.join(out_dir, "已检查.json")
    try:
        with open(p, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_state(out_dir, state):
    p = os.path.join(out_dir, "已检查.json")
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)


def bbox_of_person(k, s, th):
    xs, ys = [], []
    for i in range(min(len(k), 23)):
        if s[i] > th:
            xs.append(float(k[i][0]))
            ys.append(float(k[i][1]))
    if not xs:
        return None
    return (min(xs), min(ys), max(xs), max(ys))


def iou(a, b):
    if not a or not b:
        return 0.0
    ax1, ay1, ax2, ay2 = a
    bx1, by1, bx2, by2 = b
    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    iw, ih = max(0.0, ix2 - ix1), max(0.0, iy2 - iy1)
    inter = iw * ih
    if inter <= 0:
        return 0.0
    aa = max(1.0, (ax2 - ax1) * (ay2 - ay1))
    bb = max(1.0, (bx2 - bx1) * (by2 - by1))
    return inter / (aa + bb - inter)


def analyze(kp, sc, th):
    persons = len(kp)
    flags = []
    risk = 0

    if persons == 0:
        return 100, ["未检测到人"], "无法判断"

    if persons > 1:
        risk += 20 * (persons - 1)
        flags.append("检测到%d人" % persons)

    boxes = []
    for i in range(persons):
        s = sc[i]
        k = kp[i]
        tag = ("P%d:" % (i + 1)) if persons > 1 else ""
        body_ok = s[:17] > th

        missing = []
        for idx, nm in BODY_JOINTS.items():
            if not body_ok[idx]:
                missing.append(nm)
        if missing:
            flags.append(tag + "缺" + "/".join(missing))
            for nm in missing:
                risk += 20 if nm in CORE else (10 if ("肘" in nm or "膝" in nm) else 8)

        hands_l = int((s[91:112] > th).sum())
        hands_r = int((s[112:133] > th).sum())
        feet = int((s[17:23] > th).sum())

        if body_ok[9] and hands_l < 6:
            flags.append(tag + "左手关键点少")
            risk += 12
        if body_ok[10] and hands_r < 6:
            flags.append(tag + "右手关键点少")
            risk += 12
        if (not body_ok[9]) and hands_l >= 6:
            flags.append(tag + "有手无腕(左)")
            risk += 10
        if (not body_ok[10]) and hands_r >= 6:
            flags.append(tag + "有手无腕(右)")
            risk += 10
        if not body_ok[5] and not body_ok[6] and not body_ok[11] and not body_ok[12]:
            flags.append(tag + "躯干关键点全缺")
            risk += 20

        mean_body = float(s[:17].mean())
        if mean_body < 0.5:
            flags.append(tag + "整体置信度低")
            risk += 5

        boxes.append(bbox_of_person(k, s, th))

    # 人物框重叠（可能是重复检测，也可能是多肢/粘连）
    if persons >= 2:
        for i in range(persons):
            for j in range(i + 1, persons):
                if iou(boxes[i], boxes[j]) > 0.6:
                    flags.append("人物框重叠P%d/P%d" % (i + 1, j + 1))
                    risk += 15

    risk = min(risk, 100)
    category = "疑似" if risk >= 25 else "通过"
    return risk, flags, category


def unique_copy(src, dst_dir):
    os.makedirs(dst_dir, exist_ok=True)
    dst = os.path.join(dst_dir, os.path.basename(src))
    if os.path.exists(dst):
        b, e = os.path.splitext(os.path.basename(src))
        i = 1
        while os.path.exists(dst):
            dst = os.path.join(dst_dir, "%s_%d%s" % (b, i, e))
            i += 1
    shutil.copy2(src, dst)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("folders", nargs="*", help="要筛查的文件夹（默认两个出图目录）")
    ap.add_argument("--out", default=DEFAULT_OUT)
    ap.add_argument("--th", type=float, default=0.45, help="关键点置信度阈值")
    ap.add_argument("--all", action="store_true", help="全部重新筛，忽略已检查记录")
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()

    out_dir = os.path.abspath(args.out)
    os.makedirs(out_dir, exist_ok=True)
    dir_sus = os.path.join(out_dir, "疑似")
    dir_unk = os.path.join(out_dir, "无法判断")
    os.makedirs(dir_sus, exist_ok=True)
    os.makedirs(dir_unk, exist_ok=True)

    folders = args.folders or [d for d in DEFAULT_INPUTS if os.path.isdir(d)]
    if not folders:
        print("[错误] 没有可扫描的目录（默认目录都不存在）")
        return 1

    state = {} if args.all else load_state(out_dir)

    files = []
    for folder in folders:
        if not os.path.isdir(folder):
            print("[跳过] 目录不存在：", folder)
            continue
        for name in sorted(os.listdir(folder)):
            if not name.lower().endswith(EXT):
                continue
            p = os.path.join(folder, name)
            if not os.path.isfile(p):
                continue
            key = p.lower()
            mtime = os.path.getmtime(p)
            if not args.all and key in state and abs(state[key].get("mtime", 0) - mtime) < 1:
                continue
            files.append((p, name, mtime))

    if args.limit:
        files = files[:args.limit]

    if not files:
        print("没有新图需要筛查（已检查记录里都有）。想全部重筛加 --all。")
        print("结果目录：", out_dir)
        return 0

    print("待筛查 %d 张；模型加载中..." % len(files), flush=True)
    t0 = time.time()
    from rtmlib import Wholebody
    wb = Wholebody(mode="performance", backend="onnxruntime", device="cpu")
    print("模型就绪（%.1fs），开始筛查。" % (time.time() - t0), flush=True)

    csv_path = os.path.join(out_dir, "初筛结果_%s.csv" % time.strftime("%Y%m%d_%H%M%S"))
    rows = []
    counts = {"通过": 0, "疑似": 0, "无法判断": 0}
    done = 0
    total = len(files)

    for p, name, mtime in files:
        t1 = time.time()
        try:
            buf = np.fromfile(p, dtype=np.uint8)
            bgr = cv2.imdecode(buf, cv2.IMREAD_COLOR) if buf is not None and len(buf) else None
        except Exception:
            bgr = None
        if bgr is None:
            print("  [读取失败] %s" % name, flush=True)
            continue
        try:
            kp, sc = wb(bgr)
            risk, flags, category = analyze(kp, sc, args.th)
        except Exception as e:
            print("  [检测失败] %s: %s" % (name, e), flush=True)
            continue
        persons = len(kp)
        done += 1
        counts[category] = counts.get(category, 0) + 1
        rows.append({
            "文件名": name,
            "来源目录": os.path.dirname(p),
            "人数": persons,
            "风险分": risk,
            "分类": category,
            "标记": "; ".join(flags),
            "耗时秒": round(time.time() - t1, 2),
        })
        state[p.lower()] = {"mtime": mtime, "risk": risk, "cat": category, "time": time.strftime("%Y-%m-%d %H:%M:%S")}

        if category == "疑似":
            unique_copy(p, dir_sus)
        elif category == "无法判断":
            unique_copy(p, dir_unk)

        if done % 10 == 0 or done == total:
            save_state(out_dir, state)
        print("  [%d/%d] %-40s 人:%d 分:%3d %s  %s" % (
            done, total, name[:40], persons, risk, category, "; ".join(flags)[:60]), flush=True)

    save_state(out_dir, state)

    with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["文件名", "来源目录", "人数", "风险分", "分类", "标记", "耗时秒"])
        w.writeheader()
        for r in sorted(rows, key=lambda x: -x["风险分"]):
            w.writerow(r)

    print("\n===== 筛查完成 =====", flush=True)
    print("共 %d 张：通过 %d，疑似 %d，无法判断 %d，用时 %.1f 分钟" % (
        done, counts.get("通过", 0), counts.get("疑似", 0), counts.get("无法判断", 0), (time.time() - t0) / 60), flush=True)
    print("结果目录：", out_dir, flush=True)
    print("  CSV：", csv_path, flush=True)
    print("  疑似图：", dir_sus, flush=True)
    print("  无法判断：", dir_unk, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
