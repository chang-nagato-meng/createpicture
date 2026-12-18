# -*- coding: utf-8 -*-
"""
图片后处理窗口：waifu2x 超分 + DWPose 人体初筛分类
- 独立窗口，从主窗口右上角「超分」开关打开/关闭
- 选文件夹 → 列出图片（复选框）→ 可选 AI 分类 → 按类筛选/全选 → 批量超分
- 不自动删除：删除原图是可选开关，且走 Windows 回收站（QFile.moveToTrash）
"""

import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time

from PySide6.QtCore import Qt, QThread, Signal, QFile, QUrl
from PySide6.QtGui import QBrush, QColor, QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QFileDialog, QHBoxLayout,
    QHeaderView, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QProgressBar,
    QPushButton, QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

import image_library
import image_meta

IMG_EXT = (".png", ".jpg", ".jpeg", ".webp", ".bmp")
CATS = ["通过", "疑似", "无法判断", "未分类"]


def pose_tool_paths(app_dir):
    """返回 (pose_screen.py, python.exe, 结果目录)。优先用当前部署的，其次 E 盘。"""
    scripts = [
        os.path.join(app_dir, "人体初筛", "pose_screen.py"),
        r"E:\createpicture\人体初筛\pose_screen.py",
    ]
    pythons = [
        os.path.join(app_dir, "ComfyUI", "python_embeded", "python.exe"),
        r"E:\createpicture\ComfyUI\python_embeded\python.exe",
    ]
    script = next((p for p in scripts if os.path.isfile(p)), "")
    pyexe = next((p for p in pythons if os.path.isfile(p)), "")
    result_dirs = [
        r"E:\createpicture\人体初筛\结果",
        os.path.join(app_dir, "人体初筛", "结果"),
    ]
    out = next((p for p in result_dirs if os.path.isdir(p)), result_dirs[-1])
    return script, pyexe, out


def load_pose_state(out_dir):
    p = os.path.join(out_dir, "已检查.json")
    try:
        with open(p, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


class UpscaleWorker(QThread):
    sig_log = Signal(str)
    sig_progress = Signal(int, int)
    sig_done = Signal(bool, int, int, int)  # ok, skip, fail, total? (ok, skip, fail, ok+skip+fail)

    def __init__(self, images, out_dir, rounds, denoise, skip_existing,
                 delete_original, stop_event, app_dir):
        super().__init__()
        self.images = list(images)
        self.out_dir = out_dir
        self.rounds = max(1, int(rounds))
        self.denoise = int(denoise)
        self.skip_existing = bool(skip_existing)
        self.delete_original = bool(delete_original)
        self.stop = stop_event
        self.app_dir = app_dir

    def _write_upscale_meta(self, src, final, rounds, denoise):
        """Carry original generation metadata to the upscaled image as a sidecar."""
        try:
            meta = dict(image_meta.read_image_meta(src))
            meta.pop("_source", None)
            meta["image"] = os.path.basename(final)
            meta["source"] = "upscale"
            meta["derived_from"] = src
            meta["derived_from_name"] = os.path.basename(src)
            meta["upscale"] = {
                "tool": "waifu2x-ncnn-vulkan",
                "rounds": int(rounds),
                "scale": 2 ** int(rounds),
                "denoise": int(denoise),
            }
            image_meta.write_sidecar(final, meta)
            try:
                image_library.upsert_generated(final, image_library.DEFAULT_DB_PATH)
            except Exception:
                pass
            return True
        except Exception as e:
            self.sig_log.emit("[元数据] 超分图写入失败：%s" % e)
            return False

    def run(self):
        exe = os.path.join(self.app_dir, "waifu2x", "waifu2x-ncnn-vulkan.exe")
        model = os.path.join(self.app_dir, "waifu2x", "models-cunet")
        if not os.path.isfile(exe) or not os.path.isdir(model):
            self.sig_log.emit("[错误] 找不到 waifu2x 或 models-cunet：%s" % os.path.join(self.app_dir, "waifu2x"))
            self.sig_done.emit(False, 0, 0, 0)
            return
        try:
            os.makedirs(self.out_dir, exist_ok=True)
        except Exception as e:
            self.sig_log.emit("[错误] 无法创建输出目录：%s" % e)
            self.sig_done.emit(False, 0, 0, 0)
            return

        total = len(self.images)
        ok = skip = fail = 0
        suffix = "_%dx" % (2 ** self.rounds)
        for idx, src in enumerate(self.images, 1):
            if self.stop.is_set():
                self.sig_log.emit("已停止（处理完当前图片）")
                break
            name = os.path.basename(src)
            base = os.path.splitext(name)[0]
            final = os.path.join(self.out_dir, base + suffix + ".png")
            if self.skip_existing and os.path.exists(final):
                skip += 1
                if not os.path.exists(image_meta.sidecar_path(final)):
                    self._write_upscale_meta(src, final, self.rounds, self.denoise)
                self.sig_log.emit("[%d/%d] 已存在，跳过：%s" % (idx, total, name))
                self.sig_progress.emit(idx, total)
                continue

            t0 = time.time()
            tmpdir = tempfile.mkdtemp(prefix=".waifu_", dir=self.out_dir)
            cur = src
            err = None
            try:
                for r in range(self.rounds):
                    dst = os.path.join(tmpdir, "step%d.png" % (r + 1))
                    cmd = [exe, "-i", cur, "-o", dst, "-n", str(self.denoise), "-s", "2",
                           "-m", model, "-g", "0", "-t", "512"]
                    res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                         creationflags=0x08000000, timeout=1800)
                    if self.stop.is_set():
                        err = "已停止"
                        break
                    if (res.returncode != 0 or not os.path.exists(dst)
                            or os.path.getsize(dst) == 0):
                        msg = (res.stderr or b"").decode("utf-8", "ignore").strip().splitlines()
                        err = msg[-1] if msg else ("waifu2x 退出码 %s" % res.returncode)
                        break
                    cur = dst
                if err is None:
                    os.replace(cur, final)
            except Exception as e:
                err = str(e)
            finally:
                shutil.rmtree(tmpdir, ignore_errors=True)

            if err is None:
                ok += 1
                self._write_upscale_meta(src, final, self.rounds, self.denoise)
                if self.delete_original:
                    try:
                        if not QFile.moveToTrash(src):
                            self.sig_log.emit("[警告] 原图未能移到回收站：%s" % name)
                    except Exception as e:
                        self.sig_log.emit("[警告] 原图删除失败：%s (%s)" % (name, e))
                self.sig_log.emit("[%d/%d] 完成 %.1fs -> %s" % (
                    idx, total, time.time() - t0, os.path.basename(final)))
            else:
                fail += 1
                self.sig_log.emit("[%d/%d] 失败：%s (%s)" % (idx, total, name, err))
            self.sig_progress.emit(idx, total)

        self.sig_log.emit("超分结束：成功 %d，跳过 %d，失败 %d" % (ok, skip, fail))
        self.sig_done.emit(fail == 0, ok, skip, fail)


class ClassifyWorker(QThread):
    sig_log = Signal(str)
    sig_progress = Signal(int, int)
    sig_done = Signal(bool)

    def __init__(self, folder, out_dir, force, stop_event, pyexe, script):
        super().__init__()
        self.folder = folder
        self.out_dir = out_dir
        self.force = bool(force)
        self.stop = stop_event
        self.pyexe = pyexe
        self.script = script
        self.proc = None

    def cancel(self):
        self.stop.set()
        proc = self.proc
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass

    def run(self):
        if not self.pyexe or not self.script:
            self.sig_log.emit("[错误] 找不到 pose_screen.py 或 Python 环境")
            self.sig_done.emit(False)
            return
        cmd = [self.pyexe, self.script, self.folder, "--out", self.out_dir]
        if self.force:
            cmd.append("--all")
        env = dict(os.environ)
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        try:
            self.proc = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace",
                creationflags=0x08000000, env=env, cwd=os.path.dirname(self.script))
            for line in self.proc.stdout:
                line = line.rstrip()
                if line:
                    self.sig_log.emit(line)
                if self.stop.is_set():
                    self.cancel()
                    break
                m = re.search(r"\[(\d+)/(\d+)\]", line)
                if m:
                    self.sig_progress.emit(int(m.group(1)), int(m.group(2)))
            code = self.proc.wait()
        except Exception as e:
            self.sig_log.emit("[错误] 分类启动失败：%s" % e)
            self.sig_done.emit(False)
            return
        self.sig_done.emit(code == 0)


class PostProcessWindow(QDialog):
    def __init__(self, main_win, app_dir, embedded=False):
        super().__init__(main_win)
        self.embedded = bool(embedded)
        if self.embedded:
            self.setWindowFlag(Qt.Window, False)
            self.setWindowFlags(Qt.Widget)
        else:
            self.setWindowFlag(Qt.Window, True)
        self.setWindowTitle("图片后处理 — AI 超分 / AI 分类")
        self.resize(1120, 840)
        self.main = main_win
        self.app_dir = app_dir
        self.folder = ""
        self.rows = []
        self._loading = False
        self.upscale_worker = None
        self.classify_worker = None
        self.stop_event = threading.Event()
        self.pose_script, self.pose_python, self.pose_out = pose_tool_paths(app_dir)
        self._build_ui()
        self._set_busy(False)
        self.setStyleSheet("""
            QDialog, QWidget { background: #f5f5f5; }
            QLabel { font-size: 14px; color: #222; }
            QLineEdit { background: #ffffff; border: 1px solid #cfcfcf; border-radius: 4px; padding: 4px; font-size: 13px; }
            QPlainTextEdit { background: #ffffff; border: 1px solid #cfcfcf; border-radius: 4px; padding: 4px; font-size: 12px; }
            QPushButton { padding: 6px 14px; border: 1px solid #c0c0c0; border-radius: 4px; background: #ffffff; font-size: 14px; }
            QPushButton:hover { background: #eef5ff; border-color: #4a90d9; }
            QPushButton:disabled { color: #999; background: #eeeeee; }
            QPushButton#primary { background: #2f7bd6; color: white; border-color: #2f7bd6; font-weight: bold; }
            QPushButton#primary:hover { background: #2568b8; }
            QPushButton#primary:disabled { background: #9dbfe8; border-color: #9dbfe8; color: #f2f2f2; }
            QTableWidget { background: #ffffff; border: 1px solid #d9d9d9; gridline-color: #eeeeee; font-size: 13px; }
            QTableWidget::indicator { width: 18px; height: 18px; border: 1px solid #b0b0b0; border-radius: 4px; background: #ffffff; }
            QTableWidget::indicator:checked { background: #2ea44f; border: 1px solid #2ea44f; }
            QHeaderView::section { background: #efefef; border: 0px; padding: 4px; font-size: 13px; }
        """)

    # ---------------- UI ----------------
    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(8)

        row = QHBoxLayout()
        row.addWidget(QLabel("文件夹："))
        self.edit_dir = QLineEdit()
        self.edit_dir.setPlaceholderText("选择或粘贴一个图片文件夹...")
        self.edit_dir.returnPressed.connect(lambda: self.load_folder())
        row.addWidget(self.edit_dir, 1)
        self.btn_browse = QPushButton("选择文件夹...")
        self.btn_browse.clicked.connect(self.browse_folder)
        row.addWidget(self.btn_browse)
        self.btn_load = QPushButton("加载图片")
        self.btn_load.clicked.connect(lambda: self.load_folder())
        row.addWidget(self.btn_load)
        root.addLayout(row)

        hint = QLabel("选中文件夹会自动列出图片（可勾选）；AI 分类用 DWPose 人体初筛（CPU，较慢），只给分类，不删图。")
        hint.setStyleSheet("color:#666; font-size:12px;")
        root.addWidget(hint)

        tools = QHBoxLayout()
        self.btn_all = QPushButton("全选")
        self.btn_all.clicked.connect(lambda: self._select_visible("all"))
        tools.addWidget(self.btn_all)
        self.btn_none = QPushButton("全不选")
        self.btn_none.clicked.connect(lambda: self._select_visible("none"))
        tools.addWidget(self.btn_none)
        self.btn_inv = QPushButton("反选")
        self.btn_inv.clicked.connect(lambda: self._select_visible("invert"))
        tools.addWidget(self.btn_inv)
        tools.addSpacing(12)
        tools.addWidget(QLabel("显示："))
        self.combo_filter = QComboBox()
        self.combo_filter.addItems(["全部"] + CATS)
        self.combo_filter.currentIndexChanged.connect(self.apply_filter)
        tools.addWidget(self.combo_filter)
        tools.addSpacing(12)
        self.btn_classify = QPushButton("AI 分类本文件夹")
        self.btn_classify.clicked.connect(self.start_classify)
        tools.addWidget(self.btn_classify)
        self.chk_force = QCheckBox("强制重扫")
        self.chk_force.setToolTip("忽略初筛缓存全部重扫（会重建该结果目录的缓存，较慢）")
        tools.addWidget(self.chk_force)
        tools.addStretch(1)
        root.addLayout(tools)

        self.lbl_counts = QLabel("未加载图片")
        root.addWidget(self.lbl_counts)

        move = QHBoxLayout()
        self.chk_move_bad = QCheckBox("AI 分类后把 疑似/无法判断 移到：")
        self.chk_move_bad.setChecked(False)
        move.addWidget(self.chk_move_bad)
        self.edit_move_bad = QLineEdit()
        self.edit_move_bad.setPlaceholderText("选择目标文件夹（单独存放疑似/无法判断的图）...")
        move.addWidget(self.edit_move_bad, 1)
        self.btn_move_bad = QPushButton("选择...")
        self.btn_move_bad.clicked.connect(self.browse_move_bad)
        move.addWidget(self.btn_move_bad)
        root.addLayout(move)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["选", "文件", "分类", "风险"])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.NoSelection)
        self.table.setShowGrid(False)
        self.table.verticalHeader().setDefaultSectionSize(26)
        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.Fixed)
        hdr.resizeSection(0, 40)
        hdr.setSectionResizeMode(1, QHeaderView.Stretch)
        hdr.setSectionResizeMode(2, QHeaderView.Fixed)
        hdr.resizeSection(2, 90)
        hdr.setSectionResizeMode(3, QHeaderView.Fixed)
        hdr.resizeSection(3, 60)
        self.table.itemChanged.connect(self._on_item_changed)
        self.table.cellDoubleClicked.connect(self.on_cell_double_clicked)
        root.addWidget(self.table, 1)

        opt = QHBoxLayout()
        opt.addWidget(QLabel("超分次数（每次 2×）："))
        self.sp_rounds = QSpinBox()
        self.sp_rounds.setRange(1, 3)
        self.sp_rounds.setValue(1)
        self.sp_rounds.setFixedWidth(70)
        self.sp_rounds.valueChanged.connect(self._update_factor)
        opt.addWidget(self.sp_rounds)
        self.lbl_factor = QLabel("实际 ×2")
        self.lbl_factor.setStyleSheet("color:#1a7f37; font-weight:bold;")
        opt.addWidget(self.lbl_factor)
        opt.addSpacing(18)
        opt.addWidget(QLabel("降噪："))
        self.combo_denoise = QComboBox()
        self.combo_denoise.addItems(["0", "1", "2", "3"])
        self.combo_denoise.setCurrentText("2")
        opt.addWidget(self.combo_denoise)
        opt.addSpacing(12)
        opt.addWidget(QLabel("模型：models-cunet"))
        opt.addStretch(1)
        root.addLayout(opt)

        out = QHBoxLayout()
        out.addWidget(QLabel("输出目录："))
        self.edit_out = QLineEdit()
        out.addWidget(self.edit_out, 1)
        self.btn_out = QPushButton("选择...")
        self.btn_out.clicked.connect(self.browse_output)
        out.addWidget(self.btn_out)
        root.addLayout(out)

        chk = QHBoxLayout()
        self.chk_skip = QCheckBox("跳过已存在的输出")
        self.chk_skip.setChecked(True)
        chk.addWidget(self.chk_skip)
        self.chk_del = QCheckBox("完成后删除原图（移到回收站）")
        self.chk_del.setChecked(False)
        chk.addWidget(self.chk_del)
        chk.addStretch(1)
        root.addLayout(chk)

        run = QHBoxLayout()
        self.btn_start = QPushButton("开始超分")
        self.btn_start.setObjectName("primary")
        self.btn_start.clicked.connect(self.start_upscale)
        run.addWidget(self.btn_start)
        self.btn_stop = QPushButton("停止")
        self.btn_stop.clicked.connect(self.stop_task)
        run.addWidget(self.btn_stop)
        self.progress = QProgressBar()
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        run.addWidget(self.progress, 1)
        self.lbl_status = QLabel("就绪")
        self.lbl_status.setMinimumWidth(100)
        run.addWidget(self.lbl_status)
        root.addLayout(run)

        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setFixedHeight(140)
        self.log.setPlaceholderText("后处理日志...")
        root.addWidget(self.log)

        self._busy_controls = [
            self.btn_browse, self.btn_load, self.btn_all, self.btn_none, self.btn_inv,
            self.combo_filter, self.btn_classify, self.chk_force, self.table,
            self.sp_rounds, self.combo_denoise, self.edit_out, self.btn_out,
            self.chk_skip, self.chk_del, self.btn_start,
            self.chk_move_bad, self.edit_move_bad, self.btn_move_bad,
        ]

    def _update_factor(self):
        n = 2 ** int(self.sp_rounds.value())
        self.lbl_factor.setText("实际 ×%d" % n)
        if n > 4:
            self.lbl_factor.setStyleSheet("color:#c44d00; font-weight:bold;")
        else:
            self.lbl_factor.setStyleSheet("color:#1a7f37; font-weight:bold;")

    def _set_busy(self, busy):
        for w in self._busy_controls:
            w.setEnabled(not busy)
        self.btn_stop.setEnabled(bool(busy))

    def is_busy(self):
        return bool((self.upscale_worker and self.upscale_worker.isRunning())
                    or (self.classify_worker and self.classify_worker.isRunning()))

    def append_log(self, text):
        self.log.appendPlainText(text)

    # ---------------- 文件夹 & 列表 ----------------
    def browse_folder(self):
        start = self.edit_dir.text().strip() or ""
        d = QFileDialog.getExistingDirectory(self, "选择图片文件夹", start)
        if d:
            self.load_folder(d)

    def browse_output(self):
        start = self.edit_out.text().strip() or self.folder or ""
        d = QFileDialog.getExistingDirectory(self, "选择输出目录", start)
        if d:
            self.edit_out.setText(d)

    def browse_move_bad(self):
        start = self.edit_move_bad.text().strip() or self.folder or ""
        d = QFileDialog.getExistingDirectory(self, "选择存放 疑似/无法判断 的文件夹", start)
        if d:
            self.edit_move_bad.setText(d)

    def load_folder(self, folder=None, quiet=False):
        folder = folder if folder is not None else self.edit_dir.text().strip()
        folder = folder.strip().strip('"')
        if not folder or not os.path.isdir(folder):
            QMessageBox.information(self, "提示", "文件夹不存在。")
            return
        folder = os.path.abspath(folder)
        changed = os.path.normcase(folder) != os.path.normcase(self.folder)
        self.folder = folder
        self.edit_dir.setText(folder)
        if changed or not self.edit_out.text().strip():
            self.edit_out.setText(os.path.join(folder, "超分"))

        files = []
        try:
            for name in sorted(os.listdir(folder), key=str.lower):
                if name.lower().endswith(IMG_EXT):
                    p = os.path.join(folder, name)
                    if os.path.isfile(p):
                        files.append(p)
        except Exception as e:
            QMessageBox.warning(self, "读取失败", str(e))
            return

        state = load_pose_state(self.pose_out)
        self._loading = True
        self.table.setRowCount(0)
        self.rows = []
        for i, p in enumerate(files):
            self.table.insertRow(i)
            chk = QTableWidgetItem("")
            chk.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            chk.setCheckState(Qt.Checked)
            self.table.setItem(i, 0, chk)
            name_item = QTableWidgetItem(os.path.basename(p))
            name_item.setToolTip("双击打开图片\n" + p)
            self.table.setItem(i, 1, name_item)
            cat_item = QTableWidgetItem("未分类")
            risk_item = QTableWidgetItem("—")
            self.table.setItem(i, 2, cat_item)
            self.table.setItem(i, 3, risk_item)
            rec = {"path": p, "row": i, "check_item": chk, "cat_item": cat_item,
                   "risk_item": risk_item, "cat": "未分类"}
            self.rows.append(rec)
            ent = state.get(p.lower())
            if isinstance(ent, dict):
                self._apply_cat(rec, ent.get("cat") or "未分类", ent.get("risk"))
        self._loading = False

        self.combo_filter.blockSignals(True)
        self.combo_filter.setCurrentIndex(0)
        self.combo_filter.blockSignals(False)
        self.apply_filter()
        self.lbl_status.setText("已加载 %d 张" % len(self.rows))
        if not files and not quiet:
            QMessageBox.information(self, "提示", "这个文件夹里没有图片（png/jpg/webp/bmp）。")
        elif files:
            self.append_log("已加载文件夹：%s（%d 张）" % (folder, len(files)))

    def _set_cat_cell(self, rec, cat, risk):
        cat_item = rec["cat_item"]
        cat_item.setText(cat)
        colors = {"通过": "#1a7f37", "疑似": "#c44d00", "无法判断": "#6b7280", "未分类": "#333333"}
        cat_item.setForeground(QBrush(QColor(colors.get(cat, "#333333"))))
        rec["risk_item"].setText("—" if risk is None else str(risk))

    def _apply_cat(self, rec, cat, risk):
        rec["cat"] = cat if cat in CATS else "未分类"
        self._set_cat_cell(rec, rec["cat"], risk)

    def _on_item_changed(self, item):
        if self._loading:
            return
        if item.column() == 0:
            self.update_counts()

    def _visible_rows(self):
        return [r for r in self.rows if not self.table.isRowHidden(r["row"])]

    def _select_visible(self, mode):
        self.table.blockSignals(True)
        for r in self._visible_rows():
            it = r["check_item"]
            if mode == "all":
                it.setCheckState(Qt.Checked)
            elif mode == "none":
                it.setCheckState(Qt.Unchecked)
            elif mode == "invert":
                it.setCheckState(Qt.Unchecked if it.checkState() == Qt.Checked else Qt.Checked)
        self.table.blockSignals(False)
        self.update_counts()

    def apply_filter(self):
        f = self.combo_filter.currentText()
        for r in self.rows:
            visible = (f == "全部" or r["cat"] == f)
            self.table.setRowHidden(r["row"], not visible)
        self.update_counts()

    @staticmethod
    def _unique_path(path):
        if not os.path.exists(path):
            return path
        base, ext = os.path.splitext(path)
        i = 1
        while True:
            p = "%s_%d%s" % (base, i, ext)
            if not os.path.exists(p):
                return p
            i += 1

    def on_cell_double_clicked(self, row, column):
        if row < 0 or row >= len(self.rows) or column == 0:
            return
        path = self.rows[row]["path"]
        if os.path.isfile(path):
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    def update_counts(self):
        sel = sum(1 for r in self.rows if r["check_item"].checkState() == Qt.Checked)
        counts = {c: 0 for c in CATS}
        for r in self.rows:
            counts[r["cat"]] = counts.get(r["cat"], 0) + 1
        self.lbl_counts.setText("已选 %d / 共 %d    通过 %d  疑似 %d  无法判断 %d  未分类 %d    当前显示 %d" % (
            sel, len(self.rows), counts.get("通过", 0), counts.get("疑似", 0),
            counts.get("无法判断", 0), counts.get("未分类", 0), len(self._visible_rows())))

    # ---------------- AI 分类 ----------------
    def start_classify(self):
        if self.is_busy():
            return
        if not self.folder or not os.path.isdir(self.folder):
            QMessageBox.information(self, "提示", "先选择图片文件夹。")
            return
        if not self.rows:
            self.load_folder()
            if not self.rows:
                return
        if not self.pose_script or not self.pose_python:
            QMessageBox.warning(self, "找不到初筛工具", "找不到 pose_screen.py 或 Python 环境。")
            return
        self.stop_event = threading.Event()
        w = ClassifyWorker(self.folder, self.pose_out, self.chk_force.isChecked(),
                           self.stop_event, self.pose_python, self.pose_script)
        self.classify_worker = w
        w.sig_log.connect(self.append_log)
        w.sig_progress.connect(self.on_classify_progress)
        w.sig_done.connect(self.on_classify_done)
        self._set_busy(True)
        self.progress.setRange(0, 0)
        self.lbl_status.setText("AI 分类中...")
        w.start()

    def on_classify_progress(self, i, total):
        if total > 0:
            self.progress.setRange(0, total)
            self.progress.setValue(i)
        self.lbl_status.setText("AI 分类中 %d/%d" % (i, total))

    def on_classify_done(self, ok):
        state = load_pose_state(self.pose_out)
        for r in self.rows:
            ent = state.get(r["path"].lower())
            if isinstance(ent, dict):
                self._apply_cat(r, ent.get("cat") or "未分类", ent.get("risk"))
        self.apply_filter()
        self.progress.setRange(0, 1)
        self.progress.setValue(1)
        self.lbl_status.setText("AI 分类完成" if ok else "AI 分类结束（有错误/已停止）")
        self._set_busy(False)
        self._move_bad_after_classify()

    def _move_bad_after_classify(self):
        if self.chk_move_bad is None or not self.chk_move_bad.isChecked():
            return
        target = self.edit_move_bad.text().strip()
        if not target:
            self.append_log("[警告] 分类后移动：还没选目标文件夹，跳过移动")
            return
        target = os.path.abspath(target)
        if os.path.normcase(target) == os.path.normcase(self.folder):
            self.append_log("[警告] 分类后移动：目标文件夹不能是源文件夹，跳过")
            return
        try:
            os.makedirs(target, exist_ok=True)
        except Exception as e:
            self.append_log("[警告] 分类后移动：无法创建目标文件夹：%s" % e)
            return
        moved = 0
        for r in list(self.rows):
            if r["cat"] not in ("疑似", "无法判断"):
                continue
            src = r["path"]
            if not os.path.isfile(src):
                continue
            try:
                dst = self._unique_path(os.path.join(target, os.path.basename(src)))
                shutil.move(src, dst)
                moved += 1
            except Exception as e:
                self.append_log("[移动失败] %s: %s" % (os.path.basename(src), e))
        if moved:
            self.append_log("已把 %d 张 疑似/无法判断 移到：%s" % (moved, target))
            self.load_folder(self.folder, quiet=True)

    # ---------------- 超分 ----------------
    def start_upscale(self):
        if self.is_busy():
            return
        imgs = [r["path"] for r in self.rows if r["check_item"].checkState() == Qt.Checked]
        if not imgs:
            QMessageBox.information(self, "提示", "没有勾选图片。")
            return
        out_dir = self.edit_out.text().strip()
        if not out_dir:
            QMessageBox.information(self, "提示", "先设置输出目录。")
            return
        out_dir = os.path.abspath(out_dir)
        if self.main is not None and getattr(self.main, "worker", None) and self.main.worker.isRunning():
            ret = QMessageBox.question(self, "GPU 冲突",
                                       "主窗口正在生成图片，同时超分会抢 GPU。仍然开始？")
            if ret != QMessageBox.Yes:
                return
        self.stop_event = threading.Event()
        w = UpscaleWorker(imgs, out_dir, int(self.sp_rounds.value()),
                          int(self.combo_denoise.currentText()), self.chk_skip.isChecked(),
                          self.chk_del.isChecked(), self.stop_event, self.app_dir)
        self.upscale_worker = w
        w.sig_log.connect(self.append_log)
        w.sig_progress.connect(self.on_upscale_progress)
        w.sig_done.connect(self.on_upscale_done)
        self._set_busy(True)
        self.progress.setRange(0, len(imgs))
        self.progress.setValue(0)
        self.lbl_status.setText("超分中 0/%d" % len(imgs))
        self.append_log("—— 开始超分：%d 张，×%d，输出 %s ——" % (
            len(imgs), 2 ** int(self.sp_rounds.value()), out_dir))
        w.start()

    def on_upscale_progress(self, i, total):
        self.progress.setValue(i)
        self.lbl_status.setText("超分中 %d/%d" % (i, total))

    def on_upscale_done(self, ok, okc, skipc, failc):
        self.progress.setValue(self.progress.maximum())
        self.lbl_status.setText("超分完成" if ok else "超分结束（有失败）")
        self._set_busy(False)

    def stop_task(self):
        self.stop_event.set()
        self.append_log("请求停止...")
        if self.classify_worker and self.classify_worker.isRunning():
            self.classify_worker.cancel()

    # ---------------- 关闭/清理 ----------------
    def _reset_main_toggle(self):
        btn = getattr(self.main, "btn_post", None)
        if btn is not None:
            btn.blockSignals(True)
            btn.setChecked(False)
            btn.blockSignals(False)

    def shutdown(self):
        self.stop_event.set()
        if self.classify_worker and self.classify_worker.isRunning():
            self.classify_worker.cancel()
        for w in (self.classify_worker, self.upscale_worker):
            if w is not None and w.isRunning():
                if not w.wait(15000):
                    try:
                        w.terminate()
                        w.wait(2000)
                    except Exception:
                        pass
        self._reset_main_toggle()

    def closeEvent(self, event):
        if self.is_busy():
            ret = QMessageBox.question(self, "关闭", "后处理还在运行，确定停止并关闭？")
            if ret != QMessageBox.Yes:
                event.ignore()
                return
            self.shutdown()
        self._reset_main_toggle()
        super().closeEvent(event)
