# -*- coding: utf-8 -*-
"""查图 / 图库 UI: drag an image to inspect it, or search the SQLite image index."""
import os
import random
import sys
import time

_APP_DIR = os.path.dirname(os.path.abspath(__file__))
if _APP_DIR not in sys.path:
    sys.path.insert(0, _APP_DIR)

import image_meta
import image_library

from PySide6.QtCore import Qt, QUrl, Signal, QTimer, QFile, QEvent
from PySide6.QtGui import QDesktopServices, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog, QFileDialog,
    QFrame, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit, QMenu, QMessageBox,
    QDoubleSpinBox, QPlainTextEdit, QPushButton, QScrollArea, QTableWidget, QTableWidgetItem,
    QTabWidget, QVBoxLayout, QWidget,
)


def _lora_text(loras):
    parts = []
    for l in (loras or []):
        st = l.get("strength")
        name = str(l.get("name") or "?")
        if st is None:
            parts.append(name)
        else:
            try:
                parts.append("%s ×%.2f" % (name, float(st)))
            except Exception:
                parts.append(name)
    return "、".join(parts) if parts else "（无）"


def _lora_sig(loras):
    out = []
    for l in (loras or []):
        try:
            st = round(float(l.get("strength") or 0), 2)
        except Exception:
            st = 0.0
        out.append((str(l.get("name") or "").casefold(), st))
    return sorted(out)


class ImageViewerDialog(QDialog):
    """Built-in image viewer: prev/next within the current search results, close."""

    PAN_STEP = 80

    def __init__(self, parent, paths, index=0, projects=None):
        super().__init__(parent)
        self.projects = projects or []
        raw_paths = [p for p in (paths or []) if p]
        # Originals with an upscaled derivative resolve to the upscaled image.
        self.paths = image_library.preferred_image_paths(raw_paths)
        self.index = 0
        if raw_paths and 0 <= index < len(raw_paths):
            req = image_library.preferred_image_paths([raw_paths[index]])
            if req:
                want = os.path.normcase(os.path.abspath(req[0]))
                for i, p in enumerate(self.paths):
                    if os.path.normcase(os.path.abspath(p)) == want:
                        self.index = i
                        break
        self._pix = None
        self.fit_mode = True
        self.zoom = 1.0
        self._display_scale = 1.0
        self.deleted_paths = []
        self.favorites_changed = False
        self.detail_path = None
        self._fullscreen = False
        self.setWindowTitle("看图")
        self.resize(1280, 850)
        self.setWindowFlags(self.windowFlags() | Qt.WindowMinimizeButtonHint | Qt.WindowMaximizeButtonHint)
        self.setSizeGripEnabled(True)
        self.setStyleSheet(
            "QDialog { background: #111; } QLabel { color: #ddd; } "
            "QPushButton { padding: 5px 12px; }")
        root = QVBoxLayout(self)
        self._root = root
        root.setContentsMargins(10, 10, 10, 10)
        top = QHBoxLayout()
        self.btn_prev = QPushButton("← 上一张")
        self.btn_prev.clicked.connect(self.prev_image)
        top.addWidget(self.btn_prev)
        self.btn_next = QPushButton("下一张 →")
        self.btn_next.clicked.connect(self.next_image)
        top.addWidget(self.btn_next)
        self.lbl_pos = QLabel("")
        top.addWidget(self.lbl_pos, 1)
        self.btn_fit = QPushButton("适应窗口")
        self.btn_fit.clicked.connect(self.fit_to_window)
        top.addWidget(self.btn_fit)
        self.btn_actual = QPushButton("1:1")
        self.btn_actual.setToolTip("按原始像素显示（可滚动/放大）")
        self.btn_actual.clicked.connect(self.actual_size)
        top.addWidget(self.btn_actual)
        self.btn_zoom_in = QPushButton("放大 +")
        self.btn_zoom_in.clicked.connect(self.zoom_in)
        top.addWidget(self.btn_zoom_in)
        self.btn_zoom_out = QPushButton("缩小 -")
        self.btn_zoom_out.clicked.connect(self.zoom_out)
        top.addWidget(self.btn_zoom_out)
        self.btn_full = QPushButton("全屏")
        self.btn_full.setToolTip("无边框全屏（仅图片）；也可双击图片或按 F11 切换，Esc 退出全屏；↑/↓ 缩放；NumLock 关时数字小键盘 8/4/6/2 平移图片")
        self.btn_full.clicked.connect(self.toggle_fullscreen)
        top.addWidget(self.btn_full)
        self.btn_fav = QPushButton("☆ 收藏")
        self.btn_fav.setToolTip("收藏/取消收藏当前图片（小键盘 5，NumLock 关）")
        self.btn_fav.clicked.connect(self.toggle_favorite)
        top.addWidget(self.btn_fav)
        self.btn_sys = QPushButton("用系统看图器打开")
        self.btn_sys.clicked.connect(self.open_system)
        top.addWidget(self.btn_sys)
        self.btn_detail = QPushButton("查看详情")
        self.btn_detail.setToolTip("关闭看图并跳到当前图片的单图详情（Seed / Prompt / LoRA / 参数）")
        self.btn_detail.clicked.connect(self.request_details)
        top.addWidget(self.btn_detail)
        self.btn_del = QPushButton("删除")
        self.btn_del.setToolTip("直接删除当前图片（Delete 键）：移到回收站，连同同名 JSON；只删当前这一张；不弹确认")
        self.btn_del.setStyleSheet("color: #d93025; font-weight: bold;")
        self.btn_del.clicked.connect(self.delete_current)
        top.addWidget(self.btn_del)
        self.btn_close = QPushButton("关闭")
        self.btn_close.clicked.connect(self.accept)
        top.addWidget(self.btn_close)
        root.addLayout(top)

        play_row = QHBoxLayout()
        self.btn_autoplay = QPushButton("▶ 自动播放")
        self.btn_autoplay.setToolTip("自动播放（默认向下一张）；小键盘 7 向上一张播放、9 向下一张播放；播放中按 7 或 9 停止")
        self.btn_autoplay.clicked.connect(self.toggle_auto_play)
        play_row.addWidget(self.btn_autoplay)
        self.lbl_autoplay = QLabel("播放间隔：")
        play_row.addWidget(self.lbl_autoplay)
        self.spin_autoplay = QDoubleSpinBox()
        self.spin_autoplay.setRange(0.2, 3600.0)
        self.spin_autoplay.setDecimals(1)
        self.spin_autoplay.setSingleStep(0.5)
        self.spin_autoplay.setValue(3.0)
        self.spin_autoplay.setSuffix(" 秒")
        self.spin_autoplay.setFixedWidth(90)
        self.spin_autoplay.setToolTip("自动播放时每张停留多少秒（默认 3.0 秒）")
        self.spin_autoplay.valueChanged.connect(self._on_autoplay_interval_changed)
        play_row.addWidget(self.spin_autoplay)
        play_row.addStretch(1)
        root.addLayout(play_row)
        self._autoplay_active = False
        self._autoplay_dir = 1
        self._autoplay_timer = QTimer(self)
        self._autoplay_timer.timeout.connect(self._autoplay_tick)
        self._set_autoplay_interval()

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(False)
        self.scroll.setAlignment(Qt.AlignCenter)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setStyleSheet("QScrollArea { background: #000; border: none; }")
        self.image_label = QLabel("")
        self.image_label.setAlignment(Qt.AlignCenter)
        self.image_label.setStyleSheet("background: #000;")
        self.scroll.setWidget(self.image_label)
        root.addWidget(self.scroll, 1)
        self.lbl_info = QLabel("")
        self.lbl_info.setWordWrap(True)
        root.addWidget(self.lbl_info)
        self._chrome = [
            self.btn_prev, self.btn_next, self.lbl_pos, self.btn_fit, self.btn_actual,
            self.btn_zoom_in, self.btn_zoom_out, self.btn_full, self.btn_fav, self.btn_sys,
            self.btn_detail, self.btn_del, self.btn_close, self.btn_autoplay,
            self.lbl_autoplay, self.spin_autoplay, self.lbl_info,
        ]
        self._toast = QLabel("", self)
        self._toast.setStyleSheet("background-color: rgba(20,20,20,210); color: #fff; padding: 5px 12px; border-radius: 8px;")
        self._toast.setAlignment(Qt.AlignCenter)
        self._toast.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._toast.hide()
        self._toast_timer = QTimer(self)
        self._toast_timer.setSingleShot(True)
        self._toast_timer.timeout.connect(self._toast.hide)
        self._show_current()

        # Window-level shortcuts so Left/Right work even when a button or the scroll area has focus.
        self.setFocusPolicy(Qt.StrongFocus)
        self._sc_prev = QShortcut(QKeySequence(Qt.Key_Left), self)
        self._sc_prev.setContext(Qt.WindowShortcut)
        self._sc_prev.activated.connect(self._key_left)
        self._sc_next = QShortcut(QKeySequence(Qt.Key_Right), self)
        self._sc_next.setContext(Qt.WindowShortcut)
        self._sc_next.activated.connect(self._key_right)
        self._sc_esc = QShortcut(QKeySequence(Qt.Key_Escape), self)
        self._sc_esc.setContext(Qt.WindowShortcut)
        self._sc_esc.activated.connect(self._esc)
        self._sc_up = QShortcut(QKeySequence(Qt.Key_Up), self)
        self._sc_up.setContext(Qt.WindowShortcut)
        self._sc_up.activated.connect(self._key_up)
        self._sc_down = QShortcut(QKeySequence(Qt.Key_Down), self)
        self._sc_down.setContext(Qt.WindowShortcut)
        self._sc_down.activated.connect(self._key_down)
        self._sc_f11 = QShortcut(QKeySequence(Qt.Key_F11), self)
        self._sc_f11.setContext(Qt.WindowShortcut)
        self._sc_f11.activated.connect(self.toggle_fullscreen)
        self._sc_fav = QShortcut(QKeySequence(Qt.Key_Clear), self)
        self._sc_fav.setContext(Qt.WindowShortcut)
        self._sc_fav.activated.connect(self.toggle_favorite)
        self._sc_del = QShortcut(QKeySequence(Qt.Key_Delete), self)
        self._sc_del.setContext(Qt.WindowShortcut)
        try:
            self._sc_del.setAutoRepeat(False)
        except Exception:
            pass
        self._sc_del.activated.connect(self.delete_current)
        self.finished.connect(lambda _=None: self.stop_auto_play())
        self._update_autoplay_button()
        # Filter keys on the dialog and all its children so numpad 7/9 stops
        # playback even when focus is inside the interval spinbox.
        self.installEventFilter(self)
        for _w in self.findChildren(QWidget):
            _w.installEventFilter(self)

    def eventFilter(self, obj, event):
        try:
            if self.isVisible() and event.type() == QEvent.KeyPress:
                own = (obj is self)
                if not own and isinstance(obj, QWidget):
                    own = self.isAncestorOf(obj)
                if own and (event.modifiers() & Qt.KeypadModifier):
                    key = event.key()
                    if key in (Qt.Key_7, Qt.Key_Home, Qt.Key_9, Qt.Key_PageUp):
                        # NumLock off: 7/9 arrive as Home/PageUp; NumLock on: Key_7/Key_9.
                        self._numpad_autoplay(-1 if key in (Qt.Key_7, Qt.Key_Home) else 1)
                        event.accept()
                        return True
        except Exception:
            pass
        return super().eventFilter(obj, event)

    def _set_autoplay_interval(self):
        try:
            ms = int(round(float(self.spin_autoplay.value()) * 1000))
            self._autoplay_timer.setInterval(max(200, ms))
        except Exception:
            pass

    def _on_autoplay_interval_changed(self, *args):
        self._set_autoplay_interval()

    def _update_autoplay_button(self):
        if self._autoplay_active:
            arrow = "向左/上一张" if self._autoplay_dir < 0 else "向右/下一张"
            self.btn_autoplay.setText("■ 停止播放")
            self.btn_autoplay.setToolTip("正在自动播放（%s）；再点停止；小键盘 7 或 9 任意按一次也可停止" % arrow)
        else:
            self.btn_autoplay.setText("▶ 自动播放")
            self.btn_autoplay.setToolTip("自动播放（默认向下一张）；小键盘 7 向上一张播放、9 向下一张播放；播放中按 7 或 9 停止")

    def toggle_auto_play(self):
        if self._autoplay_active:
            self.stop_auto_play()
        else:
            self.start_auto_play(1)

    def _numpad_autoplay(self, direction):
        if self._autoplay_active:
            self.stop_auto_play()
        else:
            self.start_auto_play(direction)

    def start_auto_play(self, direction=1):
        if not self.paths:
            return
        direction = 1 if direction >= 0 else -1
        if direction > 0 and self.index >= len(self.paths) - 1:
            self._show_toast("已经是最后一张")
            return
        if direction < 0 and self.index <= 0:
            self._show_toast("已经是第一张")
            return
        self._autoplay_dir = direction
        self._autoplay_active = True
        self._set_autoplay_interval()
        self._autoplay_timer.start()
        self._update_autoplay_button()
        self.setFocus(Qt.OtherFocusReason)

    def stop_auto_play(self):
        try:
            self._autoplay_timer.stop()
        except Exception:
            pass
        self._autoplay_active = False
        self._update_autoplay_button()

    def _autoplay_tick(self):
        if not self._autoplay_active:
            return
        if self._autoplay_dir > 0:
            if self.paths and self.index < len(self.paths) - 1:
                self.next_image()
            if not self.paths or self.index >= len(self.paths) - 1:
                self.stop_auto_play()
        else:
            if self.paths and self.index > 0:
                self.prev_image()
            if not self.paths or self.index <= 0:
                self.stop_auto_play()

    def keyPressEvent(self, event):
        key = event.key()
        numpad = bool(event.modifiers() & Qt.KeypadModifier)
        if numpad and key in (Qt.Key_7, Qt.Key_Home):
            self._numpad_autoplay(-1)
            event.accept()
            return
        if numpad and key in (Qt.Key_9, Qt.Key_PageUp):
            self._numpad_autoplay(1)
            event.accept()
            return
        if key == Qt.Key_Left:
            self._key_left(numpad)
        elif key == Qt.Key_Right:
            self._key_right(numpad)
        elif key == Qt.Key_Delete:
            if not event.isAutoRepeat():
                self.delete_current()
        elif key == Qt.Key_Escape:
            self._esc()
        elif key == Qt.Key_Up:
            self._key_up(numpad)
        elif key == Qt.Key_Down:
            self._key_down(numpad)
        elif key in (Qt.Key_Plus, Qt.Key_Equal):
            self.zoom_in()
        elif key in (Qt.Key_Minus, Qt.Key_Underscore):
            self.zoom_out()
        elif key == Qt.Key_1:
            self.actual_size()
        elif key == Qt.Key_0:
            self.fit_to_window()
        elif key == Qt.Key_F11:
            self.toggle_fullscreen()
        elif key == Qt.Key_Clear:
            self.toggle_favorite()
        else:
            super().keyPressEvent(event)

    def wheelEvent(self, event):
        if event.modifiers() & Qt.ControlModifier:
            if event.angleDelta().y() > 0:
                self.zoom_in()
            else:
                self.zoom_out()
            event.accept()
        else:
            super().wheelEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.fit_mode:
            QTimer.singleShot(0, self._rescale)

    def _fit_scale(self):
        if not self._pix or self._pix.isNull():
            return 1.0
        vp = self.scroll.viewport().size()
        if vp.width() < 20 or vp.height() < 20:
            return 1.0
        return min(vp.width() / max(1, self._pix.width()),
                   vp.height() / max(1, self._pix.height()), 1.0)

    def fit_to_window(self):
        self.fit_mode = True
        self._rescale()

    def actual_size(self):
        self.fit_mode = False
        self.zoom = 1.0
        self._rescale()

    def zoom_in(self):
        if not self._pix or self._pix.isNull():
            return
        if self.fit_mode:
            self.zoom = self._fit_scale()
            self.fit_mode = False
        self.zoom = min(4.0, self.zoom * 1.25)
        self._rescale()

    def zoom_out(self):
        if not self._pix or self._pix.isNull():
            return
        if self.fit_mode:
            self.zoom = self._fit_scale()
            self.fit_mode = False
        self.zoom = max(0.1, self.zoom / 1.25)
        self._rescale()

    def _show_current(self):
        if not self.paths:
            self.lbl_pos.setText("没有可显示的图片")
            self.btn_prev.setEnabled(False)
            self.btn_next.setEnabled(False)
            self.btn_sys.setEnabled(False)
            self.btn_fit.setEnabled(False)
            self.btn_actual.setEnabled(False)
            self.btn_zoom_in.setEnabled(False)
            self.btn_zoom_out.setEnabled(False)
            self.btn_del.setEnabled(False)
            self.btn_fav.setEnabled(False)
            self.btn_detail.setEnabled(False)
            self.stop_auto_play()
            self.btn_autoplay.setEnabled(False)
            self.spin_autoplay.setEnabled(False)
            return
        p = self.paths[self.index]
        self.btn_del.setEnabled(True)
        self._pix = QPixmap(p)
        self.btn_prev.setEnabled(self.index > 0)
        self.btn_next.setEnabled(self.index < len(self.paths) - 1)
        self.btn_sys.setEnabled(True)
        self.btn_fav.setEnabled(True)
        self.btn_detail.setEnabled(True)
        self.btn_autoplay.setEnabled(True)
        self.spin_autoplay.setEnabled(True)
        self._update_fav_ui()
        try:
            meta = image_meta.read_image_meta(p, self.projects)
            meta = image_library.apply_project_aliases(meta, self.projects)
        except Exception:
            meta = {}
        bits = []
        labels = image_meta.project_char_labels(meta) if meta else ""
        if labels:
            bits.append(labels)
        if meta.get("seed") is not None:
            bits.append("Seed " + str(meta.get("seed")))
        if meta.get("loras"):
            bits.append("LoRA " + _lora_text(meta.get("loras")))
        if meta.get("derived_from"):
            bits.append("超分自 " + str(meta.get("derived_from_name") or os.path.basename(meta.get("derived_from"))))
        self.lbl_info.setText(" ｜ ".join(bits))
        self._rescale()
        QTimer.singleShot(0, self._rescale)

    def _update_header(self):
        if not self.paths or not self._pix or self._pix.isNull():
            return
        p = self.paths[self.index]
        self.lbl_pos.setText("%d / %d  ·  %s  ·  %d×%d  ·  %d%%" % (
            self.index + 1, len(self.paths), os.path.basename(p),
            self._pix.width(), self._pix.height(), int(round(self._display_scale * 100))))

    def _rescale(self):
        if self._pix is None or self._pix.isNull():
            if self.paths:
                self.image_label.setText("无法读取图片")
            return
        w, h = self._pix.width(), self._pix.height()
        if self.fit_mode:
            scale = self._fit_scale()
            if abs(scale - 1.0) < 1e-6:
                pix = self._pix
            else:
                pix = self._pix.scaled(max(1, int(w * scale)), max(1, int(h * scale)),
                                       Qt.KeepAspectRatio, Qt.SmoothTransformation)
            self.image_label.setPixmap(pix)
            self.image_label.resize(pix.size())
            self._display_scale = (pix.width() / w) if w else 1.0
        else:
            if abs(self.zoom - 1.0) < 1e-6:
                pix = self._pix
            else:
                pix = self._pix.scaled(max(1, int(w * self.zoom)), max(1, int(h * self.zoom)),
                                       Qt.KeepAspectRatio, Qt.SmoothTransformation)
            self.image_label.setPixmap(pix)
            self.image_label.resize(pix.size())
            self._display_scale = (pix.width() / w) if w else 1.0
        self._update_header()

    def request_details(self):
        """Close the viewer and let the library dialog open the single-image details page."""
        if not self.paths or not (0 <= self.index < len(self.paths)):
            return
        self.detail_path = self.paths[self.index]
        self.accept()

    def prev_image(self):
        if self.paths and self.index > 0:
            self.index -= 1
            self._show_current()

    def next_image(self):
        if self.paths and self.index < len(self.paths) - 1:
            self.index += 1
            self._show_current()

    def delete_current(self):
        """Immediately move the current image (+ sidecar) to the Recycle Bin, then show the next one."""
        if not self.paths or not (0 <= self.index < len(self.paths)):
            return
        p = self.paths[self.index]
        name = os.path.basename(p)
        side = image_meta.sidecar_path(p)
        side_present = os.path.exists(side)
        try:
            if os.path.exists(p) and not QFile.moveToTrash(p):
                QMessageBox.warning(self, "删除失败", "图片未能移到回收站：\n%s" % p)
                return
        except Exception as e:
            QMessageBox.warning(self, "删除失败", "删除图片失败：\n%s\n\n%s" % (p, e))
            return
        side_failed = False
        if side_present and os.path.exists(side):
            try:
                if not QFile.moveToTrash(side):
                    side_failed = True
            except Exception:
                side_failed = True
        self.deleted_paths.append(p)
        try:
            image_library.remove_favorite(p)
        except Exception:
            pass
        old_index = self.index
        self.paths.pop(old_index)
        if not self.paths:
            self.accept()
            return
        self.index = min(old_index, len(self.paths) - 1)
        self._show_current()
        self.lbl_info.setText("已移入回收站：%s（可从 Windows 回收站恢复）" % name)
        if side_failed:
            QMessageBox.warning(
                self, "删除图片",
                "图片已移走，但同名 JSON 未能移到回收站：\n%s\n\n之后可用图库页的“清理孤立JSON”处理。" % side)

    def _update_fav_ui(self, state=None):
        try:
            if state is None:
                state = bool(self.paths) and image_library.is_favorite(self.paths[self.index])
        except Exception:
            state = False
        self.btn_fav.setText("★ 已收藏" if state else "☆ 收藏")
        self.btn_fav.setStyleSheet("color: #b8860b; font-weight: bold;" if state else "")

    def _show_toast(self, text):
        try:
            self._toast.setText(text)
            self._toast.adjustSize()
            y = self.scroll.geometry().top() + 12
            self._toast.move(max(0, (self.width() - self._toast.width()) // 2), y)
            self._toast.show()
            self._toast.raise_()
            self._toast_timer.start(1200)
        except Exception:
            pass

    def toggle_favorite(self):
        if not self.paths or not (0 <= self.index < len(self.paths)):
            return
        p = self.paths[self.index]
        try:
            now = image_library.toggle_favorite(p)
        except Exception as e:
            self.lbl_info.setText("收藏操作失败：%s" % e)
            return
        self.favorites_changed = True
        self._update_fav_ui(now)
        self._show_toast(("★ 已收藏：" if now else "☆ 已取消收藏：") + os.path.basename(p))

    def _is_numpad(self):
        try:
            return bool(QApplication.keyboardModifiers() & Qt.KeypadModifier)
        except Exception:
            return False

    def pan_image(self, dx=0, dy=0):
        h = self.scroll.horizontalScrollBar()
        v = self.scroll.verticalScrollBar()
        if dx:
            h.setValue(h.value() + int(dx))
        if dy:
            v.setValue(v.value() + int(dy))

    def _key_left(self, numpad=None):
        if numpad is None:
            numpad = self._is_numpad()
        if numpad:
            self.pan_image(-self.PAN_STEP, 0)
        else:
            self.prev_image()

    def _key_right(self, numpad=None):
        if numpad is None:
            numpad = self._is_numpad()
        if numpad:
            self.pan_image(self.PAN_STEP, 0)
        else:
            self.next_image()

    def _key_up(self, numpad=None):
        if numpad is None:
            numpad = self._is_numpad()
        if numpad:
            self.pan_image(0, -self.PAN_STEP)
        else:
            self.zoom_in()

    def _key_down(self, numpad=None):
        if numpad is None:
            numpad = self._is_numpad()
        if numpad:
            self.pan_image(0, self.PAN_STEP)
        else:
            self.zoom_out()

    def _esc(self):
        if self._fullscreen:
            self.exit_fullscreen()
        else:
            self.accept()

    def toggle_fullscreen(self):
        if self._fullscreen:
            self.exit_fullscreen()
        else:
            self.enter_fullscreen()

    def enter_fullscreen(self):
        if self._fullscreen:
            return
        self._fullscreen = True
        self._saved_maximized = self.isMaximized()
        try:
            geo = self.normalGeometry()
            self._saved_geom = geo if not geo.isEmpty() else self.geometry()
        except Exception:
            self._saved_geom = self.geometry()
        self._saved_margins = self._root.contentsMargins()
        for w in self._chrome:
            w.hide()
        self._root.setContentsMargins(0, 0, 0, 0)
        # Do NOT change windowFlags on a visible modal dialog: that hides the widget
        # and can leave an invisible modal window blocking the main window.
        # showFullScreen() alone is borderless on Windows.
        self.showFullScreen()
        self._rescale()

    def exit_fullscreen(self):
        if not self._fullscreen:
            return
        self._fullscreen = False
        m = self._saved_margins
        self._root.setContentsMargins(m.left(), m.top(), m.right(), m.bottom())
        for w in self._chrome:
            w.show()
        self.showNormal()
        if getattr(self, "_saved_maximized", False):
            self.showMaximized()
        else:
            try:
                self.setGeometry(self._saved_geom)
            except Exception:
                pass
        self._rescale()

    def eventFilter(self, obj, event):
        if obj is self.image_label and event.type() == QEvent.MouseButtonDblClick:
            self.toggle_fullscreen()
            return True
        return super().eventFilter(obj, event)

    def open_system(self):
        if self.paths and 0 <= self.index < len(self.paths):
            QDesktopServices.openUrl(QUrl.fromLocalFile(self.paths[self.index]))


class ImageDropButton(QPushButton):
    """A toolbar button which also accepts an image file dropped on it."""
    fileDropped = Signal(str)

    def __init__(self, text, parent=None):
        super().__init__(text, parent)
        self.setAcceptDrops(True)

    @staticmethod
    def _image_from_mime(mime):
        if not mime.hasUrls():
            return None
        for url in mime.urls():
            if url.isLocalFile():
                p = url.toLocalFile()
                if p.lower().endswith(image_meta.IMAGE_EXTS):
                    return p
        return None

    def dragEnterEvent(self, event):
        if self._image_from_mime(event.mimeData()):
            event.acceptProposedAction()
            self.setDown(True)
        else:
            super().dragEnterEvent(event)

    def dragLeaveEvent(self, event):
        self.setDown(False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event):
        self.setDown(False)
        p = self._image_from_mime(event.mimeData())
        if p:
            event.acceptProposedAction()
            self.fileDropped.emit(p)
        else:
            super().dropEvent(event)


class ImageLookupDialog(QDialog):
    def __init__(self, win, db_path, initial_image=None, embedded=False, on_close=None):
        super().__init__(win)
        self.win = win
        self.db_path = db_path
        self.embedded = bool(embedded)
        self.on_close = on_close
        if self.embedded:
            self.setWindowFlags(Qt.Widget)
        self.current_meta = None
        self.current_path = ""
        self.matches = []
        self.current_loras = []
        self.recorded_loras = []
        self.lora_match = False
        self.results = []

        self.setWindowTitle("查图 / 图库")
        self.resize(1120, 800)
        self.setAcceptDrops(True)
        self._build_ui()
        self._reload_index_and_filters()
        if initial_image:
            self.inspect_path(initial_image)
            self.tabs.setCurrentIndex(0)
        else:
            self.tabs.setCurrentIndex(1)
            self.run_search()

    def accept(self):
        if getattr(self, "embedded", False) and callable(getattr(self, "on_close", None)):
            self.on_close()
            return
        super().accept()

    def reject(self):
        if getattr(self, "embedded", False) and callable(getattr(self, "on_close", None)):
            self.on_close()
            return
        super().reject()

    # ---------------- UI ----------------
    def _build_ui(self):
        root = QVBoxLayout(self)
        self.tabs = QTabWidget()
        root.addWidget(self.tabs)
        self.tabs.addTab(self._build_single_tab(), "单图反查")
        self.tabs.addTab(self._build_search_tab(), "图库搜索")
        self.setStyleSheet("""
            QTabWidget::pane { border: 1px solid #d8d8d8; }
            QPushButton { padding: 4px 10px; }
            QLabel#hint { color: #555; }
            QLabel#idxinfo { color: #666; }
            QLabel#mstatus { color: #1a7f37; }
        """)

    def _build_single_tab(self):
        tab = QWidget()
        lay = QVBoxLayout(tab)
        hint = QLabel("把图片拖到本窗口（或直接拖到主界面的「查图/图库」按钮上），也可以点下面选图。\n"
                      "优先读同名 sidecar JSON；没有 sidecar 就读 PNG 里 ComfyUI 内嵌的 prompt 元数据。")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        lay.addWidget(hint)

        row = QHBoxLayout()
        self.btn_pick = QPushButton("选择图片...")
        self.btn_pick.clicked.connect(self.pick_image)
        row.addWidget(self.btn_pick)
        self.lbl_path = QLabel("未选择图片")
        self.lbl_path.setTextInteractionFlags(Qt.TextSelectableByMouse)
        row.addWidget(self.lbl_path, 1)
        lay.addLayout(row)

        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setPlaceholderText("选一张图后，这里显示 Prompt、Negative、Seed、模型、LoRA、参数……")
        self.details.setAcceptDrops(False)
        lay.addWidget(self.details, 1)

        row2 = QHBoxLayout()
        self.btn_jump = QPushButton("跳到匹配人物")
        self.btn_jump.setEnabled(False)
        self.btn_jump.clicked.connect(self.jump_current)
        row2.addWidget(self.btn_jump)
        self.btn_copy_prompt = QPushButton("复制 Prompt")
        self.btn_copy_prompt.setEnabled(False)
        self.btn_copy_prompt.clicked.connect(self.copy_prompt)
        row2.addWidget(self.btn_copy_prompt)
        self.btn_copy_seed = QPushButton("复制 Seed")
        self.btn_copy_seed.setEnabled(False)
        self.btn_copy_seed.clicked.connect(self.copy_seed)
        row2.addWidget(self.btn_copy_seed)
        self.btn_open_image = QPushButton("打开图片")
        self.btn_open_image.setEnabled(False)
        self.btn_open_image.clicked.connect(self.open_current_image)
        row2.addWidget(self.btn_open_image)
        self.lbl_single_status = QLabel("")
        self.lbl_single_status.setObjectName("mstatus")
        row2.addWidget(self.lbl_single_status)
        row2.addStretch(1)
        lay.addLayout(row2)
        return tab

    def _build_search_tab(self):
        self._resolution_filter = None
        tab = QWidget()
        lay = QVBoxLayout(tab)

        r1 = QHBoxLayout()
        r1.addWidget(QLabel("Prompt 包含："))
        self.ed_prompt = QLineEdit()
        self.ed_prompt.setPlaceholderText("输入提示词里的关键词，空格/换行不敏感")
        self.ed_prompt.returnPressed.connect(self.run_search)
        self.ed_prompt.setAcceptDrops(False)
        r1.addWidget(self.ed_prompt, 1)
        self.chk_exact_prompt = QCheckBox("Prompt 完全一致")
        r1.addWidget(self.chk_exact_prompt)
        lay.addLayout(r1)

        r2 = QHBoxLayout()
        r2.addWidget(QLabel("LoRA："))
        self.ed_lora = QLineEdit()
        self.ed_lora.setPlaceholderText("多个用逗号分隔，可只写名称的一部分；例：blue_archive-ixl-style, boundFrame")
        self.ed_lora.setToolTip("按 LoRA 名称匹配（包含即可）；勾选右侧“精确组合”时，图里不能有额外 LoRA（名称可只写一部分，不比较权重）")
        self.ed_lora.returnPressed.connect(self.run_search)
        self.ed_lora.setAcceptDrops(False)
        r2.addWidget(self.ed_lora, 1)
        self.chk_exact_lora = QCheckBox("LoRA 组合精确一致")
        r2.addWidget(self.chk_exact_lora)
        lay.addLayout(r2)

        r3 = QHBoxLayout()
        r3.addWidget(QLabel("Seed："))
        self.ed_seed = QLineEdit()
        self.ed_seed.setFixedWidth(130)
        self.ed_seed.returnPressed.connect(self.run_search)
        self.ed_seed.setAcceptDrops(False)
        r3.addWidget(self.ed_seed)
        r3.addSpacing(12)
        r3.addWidget(QLabel("项目："))
        self.cmb_project = QComboBox()
        self.cmb_project.setEditable(True)
        self.cmb_project.setMinimumWidth(150)
        r3.addWidget(self.cmb_project)
        r3.addWidget(QLabel("人物："))
        self.cmb_char = QComboBox()
        self.cmb_char.setEditable(True)
        self.cmb_char.setMinimumWidth(110)
        r3.addWidget(self.cmb_char)
        r3.addWidget(QLabel("模型："))
        self.cmb_model = QComboBox()
        self.cmb_model.setEditable(True)
        self.cmb_model.setMinimumWidth(180)
        r3.addWidget(self.cmb_model)
        r3.addSpacing(12)
        r3.addWidget(QLabel("分辨率："))
        self.btn_resolution = QPushButton("任意")
        self.btn_resolution.setMinimumWidth(96)
        self.btn_resolution.setToolTip(
            "按图片实际分辨率筛选（超分版按超分后的尺寸）；\n"
            "点击弹出索引里出现过的分辨率列表；选“任意分辨率”清除。")
        self.btn_resolution.clicked.connect(self._show_resolution_menu)
        r3.addWidget(self.btn_resolution)
        r3.addSpacing(8)
        self.chk_fav = QCheckBox("仅收藏")
        self.chk_fav.setToolTip("只显示已收藏的图片（在看图器里点“收藏”或按小键盘 5，NumLock 关）")
        self.chk_fav.toggled.connect(lambda *_: self.run_search())
        r3.addWidget(self.chk_fav)
        r3.addStretch(1)
        self.chk_random = QCheckBox("随机排序")
        self.chk_random.setToolTip("勾选后随机打乱当前筛选结果；取消后按上方排序（默认时间最新在前）")
        self.chk_random.toggled.connect(self._on_random_sort_toggled)
        r3.addWidget(self.chk_random)
        lay.addLayout(r3)

        r4 = QHBoxLayout()
        self.btn_search = QPushButton("搜索")
        self.btn_search.setToolTip("不填条件时列出全部图片；可填条件缩小范围并按时间排序")
        self.btn_search.clicked.connect(self.run_search)
        r4.addWidget(self.btn_search)
        self.btn_clear = QPushButton("清空条件")
        self.btn_clear.clicked.connect(self.clear_search)
        r4.addWidget(self.btn_clear)
        self.btn_refresh = QPushButton("增量刷新")
        self.btn_refresh.setToolTip("增量刷新：未变的图片直接复用索引（不读盘、不重新哈希）；只重读新增/修改/删除、sidecar 变动，以及项目/角色/别名变化")
        self.btn_refresh.clicked.connect(lambda: self.refresh_index(full=False))
        r4.addWidget(self.btn_refresh)
        self.btn_rebuild = QPushButton("全量重建")
        self.btn_rebuild.setToolTip("全量重建：重新扫描并重新哈希全部图片；首次建库、索引损坏、去重修复时用，耗时较长")
        self.btn_rebuild.clicked.connect(lambda: self.refresh_index(full=True))
        r4.addWidget(self.btn_rebuild)
        self.btn_orphans = QPushButton("清理孤立JSON")
        self.btn_orphans.setToolTip("图片已删除、但 sidecar JSON 还在的孤立文件；找到后确认并移到回收站（不删图片）")
        self.btn_orphans.clicked.connect(self.clean_orphans)
        r4.addWidget(self.btn_orphans)
        r4.addWidget(QLabel("排序："))
        self.cmb_sort = QComboBox()
        self.cmb_sort.addItem("时间：最新在前", "mtime_desc")
        self.cmb_sort.addItem("时间：最早在前", "mtime_asc")
        self.cmb_sort.addItem("文件名：A→Z", "filename_asc")
        self.cmb_sort.currentIndexChanged.connect(lambda *_: self.run_search())
        r4.addWidget(self.cmb_sort)
        self.lbl_index = QLabel("索引加载中...")
        self.lbl_index.setObjectName("idxinfo")
        r4.addWidget(self.lbl_index)
        r4.addStretch(1)
        lay.addLayout(r4)

        self.lbl_results = QLabel("")
        lay.addWidget(self.lbl_results)

        self.table = QTableWidget(0, 8)
        self.table.setHorizontalHeaderLabels(["序号", "图片", "项目 / 人物", "Seed", "时间", "LoRA", "模型", "Prompt（摘要）"])
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setAlternatingRowColors(True)
        self.table.setWordWrap(False)
        self.table.verticalHeader().setVisible(False)
        # Fixed interactive widths: avoid ResizeToContents recalculating every row on each fill.
        for col, width in ((0, 56), (1, 210), (2, 190), (3, 105), (4, 140), (5, 240), (6, 210)):
            self.table.horizontalHeader().setSectionResizeMode(col, QHeaderView.Interactive)
            self.table.setColumnWidth(col, width)
        self.table.horizontalHeader().setSectionResizeMode(7, QHeaderView.Stretch)
        self.table.setAcceptDrops(False)
        self.table.doubleClicked.connect(self._view_selected)
        lay.addWidget(self.table, 1)

        r5 = QHBoxLayout()
        self.btn_jump_sel = QPushButton("跳到人物")
        self.btn_jump_sel.clicked.connect(self._jump_selected)
        r5.addWidget(self.btn_jump_sel)
        self.btn_open_sel = QPushButton("打开图片")
        self.btn_open_sel.clicked.connect(self._open_selected)
        r5.addWidget(self.btn_open_sel)
        r5.addStretch(1)
        lay.addLayout(r5)
        for b in (self.btn_jump_sel, self.btn_open_sel):
            b.setEnabled(False)
        self.table.itemSelectionChanged.connect(self._update_selection_actions)
        for w in (self.ed_prompt, self.ed_lora, self.ed_seed):
            w.textChanged.connect(self._update_search_actions)
        for c in (self.cmb_project, self.cmb_char, self.cmb_model):
            c.currentTextChanged.connect(self._update_search_actions)
        self._update_search_actions()
        return tab

    # ---------------- index / search ----------------
    def _cfg(self):
        try:
            return self.win.collect_config()
        except Exception:
            return getattr(self.win, "cfg", {})

    def _set_index_label(self):
        st = image_library.index_stats(self.db_path)
        if not st.get("exists"):
            self.lbl_index.setText("索引尚未建立")
            return
        extra = ""
        if st.get("last_scan"):
            extra = " · 上次扫描 " + str(st["last_scan"])
        self.lbl_index.setText("图库 %d 张（有参数 %d 张）%s" % (
            st.get("total", 0), st.get("with_meta", 0), extra))

    def _fill_filters(self):
        vals = image_library.distinct_values(self.db_path)
        cfg = self._cfg()
        # Projects: include every current project, even if it has no indexed image yet.
        project_items = []
        seen_projects = set()
        for i, p in enumerate(cfg.get("projects", [])):
            name = str(p.get("name") or "").strip()
            if name and name not in seen_projects:
                seen_projects.add(name)
                project_items.append((i + 1, name))
        current_names = {str(p.get("name") or "").strip() for p in cfg.get("projects", [])}
        for item in vals.get("projects", []):
            if isinstance(item, dict):
                name = str(item.get("name") or "").strip()
                idx = item.get("index")
            else:
                name = str(item).strip()
                idx = None
            if not name or (current_names and name not in current_names):
                continue
            if name not in seen_projects:
                seen_projects.add(name)
                project_items.append((idx if isinstance(idx, int) else 999, name))
        # Characters: union of current config characters and indexed characters.
        char_items = []
        for p in cfg.get("projects", []):
            for ch in p.get("characters", []):
                name = str(ch.get("name") or "").strip()
                if name and name not in char_items:
                    char_items.append(name)
        for v in vals.get("chars", []):
            name = str(v).strip()
            if name and name not in char_items:
                char_items.append(name)
        # Models: indexed models + current profile checkpoints.
        model_items = [str(v) for v in vals.get("models", []) if str(v).strip()]
        for prof in cfg.get("profiles", []):
            ck = str(prof.get("checkpoint") or "").strip()
            if ck and ck not in model_items:
                model_items.append(ck)

        self.cmb_project.blockSignals(True)
        self.cmb_project.clear()
        self.cmb_project.addItem("任意")
        for idx, name in project_items:
            self.cmb_project.addItem(("[%02d] " % idx if isinstance(idx, int) else "") + name, name)
        self.cmb_project.setCurrentIndex(0)
        self.cmb_project.blockSignals(False)
        for combo, items in ((self.cmb_char, char_items), (self.cmb_model, model_items)):
            combo.blockSignals(True)
            combo.clear()
            combo.addItem("任意")
            for v in items:
                combo.addItem(str(v))
            combo.setCurrentIndex(0)
            combo.blockSignals(False)
        # Resolution filter: keep selection only if it still exists in the index.
        if getattr(self, "_resolution_filter", None):
            known = {(int(r.get("width")), int(r.get("height")))
                     for r in vals.get("resolutions", []) if r.get("width") and r.get("height")}
            if tuple(self._resolution_filter) not in known:
                self._resolution_filter = None
        self._update_resolution_button()

    def _on_random_sort_toggled(self, checked):
        try:
            self.cmb_sort.setEnabled(not checked)
        except Exception:
            pass
        self.run_search()

    def _resolution_label(self):
        f = getattr(self, "_resolution_filter", None)
        if f:
            try:
                return "%d×%d" % (int(f[0]), int(f[1]))
            except Exception:
                pass
        return "任意"

    def _update_resolution_button(self):
        try:
            self.btn_resolution.setText(self._resolution_label())
            f = getattr(self, "_resolution_filter", None)
            if f:
                self.btn_resolution.setToolTip(
                    "当前按分辨率 %d×%d 筛选（超分版按超分后尺寸）；点击可改或选“任意分辨率”" % (int(f[0]), int(f[1])))
            else:
                self.btn_resolution.setToolTip(
                    "按图片实际分辨率筛选（超分版按超分后的尺寸）；\n"
                    "点击弹出索引里出现过的分辨率列表；选“任意分辨率”清除。")
        except Exception:
            pass

    def _set_resolution_filter(self, value, run=True):
        self._resolution_filter = value
        self._update_resolution_button()
        if run:
            self.run_search()

    def _show_resolution_menu(self):
        menu = QMenu(self)
        act_any = menu.addAction("任意分辨率")
        act_any.setData(None)
        act_any.setCheckable(True)
        act_any.setChecked(getattr(self, "_resolution_filter", None) is None)
        try:
            items = image_library.distinct_resolutions(self.db_path)
        except Exception:
            items = []
        if items:
            menu.addSeparator()
        for it in items:
            try:
                w, h, n = int(it["width"]), int(it["height"]), int(it.get("count", 0))
            except Exception:
                continue
            act = menu.addAction("%d×%d（%d 张）" % (w, h, n))
            act.setData((w, h))
            act.setCheckable(True)
            act.setChecked(tuple(getattr(self, "_resolution_filter", None) or ()) == (w, h))
        chosen = menu.exec(self.btn_resolution.mapToGlobal(self.btn_resolution.rect().bottomLeft()))
        if chosen is not None:
            self._set_resolution_filter(chosen.data())

    def refresh_filters(self):
        """Refresh project/character/model options from the latest config + index, keeping selection."""
        try:
            p_data = self.cmb_project.currentData() or ""
            p_text = self.cmb_project.currentText().strip()
            c_text = self._combo_value(self.cmb_char)
            m_text = self._combo_value(self.cmb_model)
            self._fill_filters()
            for i in range(self.cmb_project.count()):
                if self.cmb_project.itemData(i) == p_data:
                    self.cmb_project.setCurrentIndex(i)
                    break
            else:
                if p_text and p_text != "任意":
                    j = self.cmb_project.findText(p_text)
                    if j >= 0:
                        self.cmb_project.setCurrentIndex(j)
            for combo, val in ((self.cmb_char, c_text), (self.cmb_model, m_text)):
                if val:
                    j = combo.findText(val)
                    if j >= 0:
                        combo.setCurrentIndex(j)
        except Exception:
            pass

    def _reload_index_and_filters(self):
        if not os.path.exists(self.db_path):
            self.refresh_index()
        else:
            image_library.prune_missing(self.db_path)
            self._set_index_label()
            self._fill_filters()

    def _has_search_criteria(self):
        if self.ed_prompt.text().strip() or self.ed_lora.text().strip() or self.ed_seed.text().strip():
            return True
        if getattr(self, "_resolution_filter", None):
            return True
        if getattr(self, "chk_fav", None) is not None and self.chk_fav.isChecked():
            return True
        return bool(self._combo_value(self.cmb_project) or self._combo_value(self.cmb_char)
                    or self._combo_value(self.cmb_model))

    def _update_search_actions(self, *args):
        try:
            # Empty conditions are allowed (lists all, time-sorted); keep search available.
            self.btn_search.setEnabled(True)
        except Exception:
            pass

    def _update_selection_actions(self):
        try:
            sm = self.table.selectionModel()
            has = bool(sm and sm.selectedRows())
            for b in (self.btn_jump_sel, self.btn_open_sel):
                b.setEnabled(has)
        except Exception:
            pass

    def _clear_results(self):
        self.results = []
        self.table.clearSelection()
        self.table.clearContents()
        self.table.setRowCount(0)
        self._update_selection_actions()

    def refresh_index(self, full=False):
        """Incremental refresh by default; full=True re-hashes and re-reads everything."""
        self.btn_refresh.setEnabled(False)
        self.btn_rebuild.setEnabled(False)
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            cfg = self._cfg()
            roots = image_library.default_roots(cfg)
            if full:
                stats = image_library.rebuild_index(self.db_path, roots=roots,
                                                    config_path=image_library.DEFAULT_CONFIG_PATH)
            else:
                stats = image_library.refresh_index(self.db_path, roots=roots,
                                                    config_path=image_library.DEFAULT_CONFIG_PATH)
        except Exception as e:
            QMessageBox.warning(self, "索引失败", "%s失败：\n%s" % ("全量重建" if full else "增量刷新", e))
            return
        finally:
            QApplication.restoreOverrideCursor()
            self.btn_refresh.setEnabled(True)
            self.btn_rebuild.setEnabled(True)
        self._reload_index_and_filters()
        self.run_search()
        if full:
            msg = "全量重建：扫描 %d 个文件，去重后 %d 张，重复 %d 个，用时 %.1fs" % (
                stats.get("total_files", 0), stats.get("unique_images", 0),
                stats.get("duplicates", 0), stats.get("elapsed", 0))
        else:
            extra = "；首次增量或配置/别名变化，已重读元数据" if stats.get("structure_changed") else ""
            msg = "增量刷新：扫描 %d，复用 %d，重读 %d，去重后 %d 张，重复 %d 个，用时 %.1fs%s" % (
                stats.get("total_files", 0), stats.get("reused", 0), stats.get("refreshed", 0),
                stats.get("unique_images", 0), stats.get("duplicates", 0),
                stats.get("elapsed", 0), extra)
        self.lbl_results.setText("%s ｜ %s" % (msg, self.lbl_results.text()))

    def _combo_value(self, combo):
        if combo is getattr(self, "cmb_project", None):
            data = combo.currentData()
            if data:
                return str(data)
        t = combo.currentText().strip()
        return "" if t in ("", "任意") else t

    def clean_orphans(self):
        try:
            roots = image_library.default_roots(self._cfg())
            orphans = image_library.orphan_sidecars(roots)
        except Exception as e:
            QMessageBox.warning(self, "孤立 JSON", "扫描失败：\n%s" % e)
            return
        if not orphans:
            QMessageBox.information(self, "孤立 JSON", "没有发现“图片已不存在”的 sidecar JSON。")
            return
        ret = QMessageBox.question(
            self, "清理孤立 JSON",
            "发现 %d 个图片已不存在的 sidecar JSON。\n\n"
            "它们不会被图库检索；移到回收站后，如果误删可从回收站恢复。\n"
            "只移动 JSON，不动图片。\n\n确定清理？" % len(orphans))
        if ret != QMessageBox.Yes:
            return
        ok = fail = 0
        for p in orphans:
            try:
                if QFile.moveToTrash(p):
                    ok += 1
                else:
                    fail += 1
            except Exception:
                fail += 1
        QMessageBox.information(self, "孤立 JSON", "已移动 %d 个到回收站，失败 %d 个。" % (ok, fail))
        self._reload_index_and_filters()

    def run_search(self):
        self._update_search_actions()
        try:
            pruned = image_library.prune_missing(self.db_path)
            if pruned:
                self._set_index_label()
                self.refresh_filters()
        except Exception:
            pass
        seed_text = self.ed_seed.text().strip()
        if seed_text and not seed_text.isdigit():
            QMessageBox.information(self, "Seed", "Seed 需要填数字，或者留空。")
            return
        has_criteria = self._has_search_criteria()
        sort_key = self.cmb_sort.currentData() if hasattr(self, "cmb_sort") else "mtime_desc"
        try:
            res = getattr(self, "_resolution_filter", None)
            results = image_library.search_images(
                db_path=self.db_path,
                prompt=self.ed_prompt.text(),
                exact_prompt=self.chk_exact_prompt.isChecked(),
                lora_text=self.ed_lora.text(),
                exact_loras=self.chk_exact_lora.isChecked(),
                seed=seed_text,
                project=self._combo_value(self.cmb_project),
                character=self._combo_value(self.cmb_char),
                model=self._combo_value(self.cmb_model),
                width=(res[0] if res else None),
                height=(res[1] if res else None),
                limit=0,
                sort=sort_key or "mtime_desc",
            )
        except Exception as e:
            QMessageBox.warning(self, "搜索失败", str(e))
            return
        try:
            fav_keys = image_library.favorite_match_paths()
        except Exception:
            fav_keys = set()
        only_fav = (getattr(self, "chk_fav", None) is not None and self.chk_fav.isChecked())
        if only_fav:
            results = [r for r in results
                       if image_library.favorite_key(r.get("path")) in fav_keys]
        random_sort = bool(getattr(self, "chk_random", None) is not None and self.chk_random.isChecked())
        if random_sort:
            random.shuffle(results)
        self.results = results
        self.table.setUpdatesEnabled(False)
        self.table.clearSelection()
        self.table.setRowCount(len(results))
        for row, r in enumerate(results):
            project_char = []
            if r.get("project_name"):
                pno = r.get("project_index")
                project_char.append(("[%02d] " % pno if pno else "") + r["project_name"])
            if r.get("char_name"):
                project_char.append(r["char_name"])
            pc = " / ".join(project_char) if project_char else "—"
            loras = _lora_text(r.get("loras"))
            prompt = " ".join((r.get("prompt") or "").split())
            if len(prompt) > 140:
                prompt = prompt[:140] + "…"
            try:
                mtime = float(r.get("mtime") or 0)
            except Exception:
                mtime = 0
            time_text = time.strftime("%Y-%m-%d %H:%M", time.localtime(mtime)) if mtime > 0 else "—"
            fname = r.get("filename", "")
            if image_library.favorite_key(r.get("path")) in fav_keys:
                fname = "★ " + fname
            vals = [str(row + 1), fname, pc,
                    str(r.get("seed") if r.get("seed") is not None else "—"),
                    time_text, loras, r.get("model", ""), prompt]
            for col, val in enumerate(vals):
                item = QTableWidgetItem(str(val))
                if col == 1:
                    item.setData(Qt.UserRole, r.get("path", ""))
                    item.setToolTip(r.get("path", ""))
                else:
                    item.setToolTip(str(val))
                self.table.setItem(row, col, item)
        self.table.setUpdatesEnabled(True)
        self.table.clearSelection()
        self._update_selection_actions()
        total = image_library.index_stats(self.db_path).get("total", 0)
        only_fav_txt = "（仅收藏）" if only_fav else ""
        order_txt = "；已随机排序" if random_sort else ""
        if has_criteria:
            self.lbl_results.setText("找到 %d 张%s，全部显示（索引图库 %d 张；有超分版的原图已折叠%s）" % (
                len(results), only_fav_txt, total, order_txt))
        else:
            self.lbl_results.setText("共 %d 张%s，全部显示（索引图库 %d 张；有超分版的原图已折叠；%s）" % (
                len(results), only_fav_txt, total,
                "已随机排序" if random_sort else "已按当前排序"))

    def clear_search(self):
        self.ed_prompt.clear()
        self.ed_lora.clear()
        self.ed_seed.clear()
        self.chk_exact_prompt.setChecked(False)
        self.chk_exact_lora.setChecked(False)
        for combo in (self.cmb_project, self.cmb_char, self.cmb_model):
            combo.setCurrentIndex(0)
        self._resolution_filter = None
        self._update_resolution_button()
        if getattr(self, "chk_fav", None) is not None:
            self.chk_fav.blockSignals(True)
            self.chk_fav.setChecked(False)
            self.chk_fav.blockSignals(False)
        self.run_search()

    # ---------------- single image ----------------
    def pick_image(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "选择图片", "", "图片 (*.png *.jpg *.jpeg *.webp);;所有文件 (*.*)")
        if path:
            self.inspect_path(path)
            self.tabs.setCurrentIndex(0)

    def inspect_path(self, path):
        self.current_path = path
        self.lbl_path.setText(path)
        self.lbl_single_status.setText("")
        try:
            cfg = self._cfg()
            meta = image_meta.read_image_meta(path, cfg.get("projects") or [])
            meta = image_library.apply_project_aliases(meta, cfg.get("projects") or [])
        except Exception as e:
            meta = image_meta._empty_meta(path)
            self.lbl_single_status.setText("读取失败：%s" % e)
        self.current_meta = meta
        self.matches = []
        self.current_loras = []
        self.recorded_loras = list(meta.get("loras") or [])
        self.lora_match = False
        if meta.get("_source") != "none":
            try:
                self.matches, self.current_loras, self.lora_match = self._compute_matches(meta, cfg)
            except Exception:
                pass
        self.details.setPlainText(self._format_details(meta, path))
        has = meta.get("_source") != "none"
        self.btn_jump.setEnabled(bool(self.matches))
        self.btn_copy_prompt.setEnabled(has)
        self.btn_copy_seed.setEnabled(has and meta.get("seed") is not None)
        self.btn_open_image.setEnabled(bool(path and os.path.exists(path)))
        return bool(has)

    def _compute_matches(self, meta, cfg):
        pnorm = image_meta.normalize_text(meta.get("prompt") or "")
        matches = []
        if pnorm:
            for pi, proj in enumerate(cfg.get("projects") or []):
                for ci, ch in enumerate(proj.get("characters") or []):
                    if image_meta.normalize_text(ch.get("prompt") or "") == pnorm:
                        matches.append({
                            "project_index": pi,
                            "project_name": proj.get("name") or "",
                            "char_index": ci,
                            "char_name": ch.get("name") or ("人物%d" % (ci + 1)),
                        })
        current_loras = []
        try:
            prof = (cfg.get("profiles") or [])[int(cfg.get("profile", 0))]
            current_loras = list(prof.get("loras") or [])
        except Exception:
            pass
        lora_match = (_lora_sig(self.recorded_loras) == _lora_sig(current_loras))
        return matches, current_loras, lora_match

    def _format_details(self, meta, path):
        src = {"sidecar": "同名 sidecar JSON", "png": "PNG 内嵌 prompt 元数据（ComfyUI）",
               "none": "无参数记录"}.get(meta.get("_source"), str(meta.get("_source")))
        lines = ["图片：" + (meta.get("image") or os.path.basename(path)),
                 "路径：" + path,
                 "参数来源：" + src]
        try:
            pref = image_library.preferred_image_paths([path], self.db_path)
            if pref and os.path.normcase(os.path.abspath(pref[0])) != os.path.normcase(os.path.abspath(path)):
                lines.append("超分版：" + os.path.basename(pref[0]) + "（查看器优先打开它）")
        except Exception:
            pass
        if meta.get("_source") == "none":
            lines += ["", "这张图没有 sidecar，PNG 里也没有可解析的 prompt 元数据；",
                      "无法反查 Prompt / Seed / 模型 / LoRA。仍然可以打开图片。"]
            return "\n".join(lines)
        if meta.get("created_at"):
            lines.append("生成时间：" + str(meta.get("created_at")))
        if meta.get("derived_from"):
            lines.append("派生自：" + str(meta.get("derived_from_name") or meta.get("derived_from")))
        if isinstance(meta.get("upscale"), dict):
            up = meta.get("upscale") or {}
            lines.append("超分：×%s · rounds %s · denoise %s · %s" % (
                up.get("scale", "?"), up.get("rounds", "?"), up.get("denoise", "?"),
                up.get("tool", "")))
        labels = image_meta.project_char_labels(meta)
        lines.append("项目/人物（元数据或文件名）：" + (labels or "未记录（旧图，可按当前配置匹配）"))
        if self.matches:
            match_txt = "；".join(
                "项目 [%02d] %s / 人物 %s" % (m["project_index"] + 1, m["project_name"], m["char_name"])
                for m in self.matches[:4])
            if len(self.matches) > 4:
                match_txt += " 等 %d 个" % len(self.matches)
            lines.append("当前配置匹配：" + match_txt)
            lines.append("当前 LoRA 组合：" + ("与图里记录一致" if self.lora_match else "不一致"))
        else:
            lines.append("当前配置匹配：没有完全一致的提示词（可能已改过，或是旧项目）")
        lines.append("")
        lines.append("Seed：" + (str(meta.get("seed")) if meta.get("seed") is not None else "—"))
        lines.append("模型：" + (meta.get("model") or "—"))
        if meta.get("profile"):
            lines.append("环境：" + str(meta.get("profile")))
        lines.append("LoRA：" + _lora_text(self.recorded_loras))
        if self.current_loras or self.recorded_loras:
            lines.append("当前 LoRA：" + _lora_text(self.current_loras))
        p = meta.get("params") or {}
        w = p.get("width"); h = p.get("height")

        def _fmt(v):
            if v is None:
                return "—"
            if isinstance(v, float) and v.is_integer():
                return str(int(v))
            return str(v)
        lines.append("参数：%s×%s · %s 步 · CFG %s · %s · %s · denoise %s" % (
            _fmt(w), _fmt(h), _fmt(p.get("steps")), _fmt(p.get("cfg")),
            p.get("sampler_name") or "—", p.get("scheduler") or "—", _fmt(p.get("denoise"))))
        if meta.get("comfy_prompt_id"):
            lines.append("ComfyUI prompt_id：" + str(meta.get("comfy_prompt_id")))
        lines += ["", "Prompt:", str(meta.get("prompt") or ""), "", "Negative:", str(meta.get("negative") or "")]
        return "\n".join(lines)

    def copy_prompt(self):
        if not self.current_meta:
            return
        QApplication.clipboard().setText(str(self.current_meta.get("prompt") or ""))
        self.lbl_single_status.setText("已复制 Prompt")

    def copy_seed(self):
        if not self.current_meta or self.current_meta.get("seed") is None:
            return
        QApplication.clipboard().setText(str(self.current_meta.get("seed")))
        self.lbl_single_status.setText("已复制 Seed")

    def _viewer_context(self, path=None):
        path = path or self.current_path
        paths = [r.get("path") for r in self.results if r.get("path")] if self.results else []
        idx = 0
        if paths:
            want = os.path.normcase(os.path.abspath(path)) if path else ""
            found = False
            for i, p in enumerate(paths):
                if os.path.normcase(os.path.abspath(p)) == want:
                    idx = i
                    found = True
                    break
            if not found:
                paths = [path] if path else []
                idx = 0
        elif path:
            paths = [path]
            idx = 0
        return paths, idx

    def open_current_image(self):
        paths, idx = self._viewer_context(self.current_path)
        if not paths:
            return
        dlg = ImageViewerDialog(self, paths, idx, projects=self._cfg().get("projects") or [])
        dlg.exec()
        if getattr(dlg, "detail_path", None):
            self.inspect_path(dlg.detail_path)
            self.tabs.setCurrentIndex(0)
        elif dlg.deleted_paths:
            try:
                image_library.prune_missing(self.db_path)
            except Exception:
                pass
            if dlg.paths:
                self.inspect_path(dlg.paths[min(dlg.index, len(dlg.paths) - 1)])
            else:
                self.current_path = ""
                self.tabs.setCurrentIndex(1)
                self.run_search()
        elif getattr(dlg, "favorites_changed", False):
            try:
                self.run_search()
            except Exception:
                pass

    def jump_current(self):
        if not self.matches:
            QMessageBox.information(self, "没有匹配", "当前配置里没有完全一致的提示词（可能已改过）；仍可复制 Prompt/Seed。")
            return
        chosen = self.matches[0]
        if len(self.matches) > 1:
            labels = ["[%02d] %s / %s" % (m["project_index"] + 1, m["project_name"], m["char_name"])
                      for m in self.matches]
            label, ok = QInputDialog.getItem(self, "选择匹配", "这条提示词匹配到多个人物：", labels, 0, False)
            if not ok:
                return
            chosen = self.matches[labels.index(label)]
        ok = False
        try:
            ok = self.win.jump_to_character(chosen["project_index"], chosen["char_index"])
        except Exception as e:
            QMessageBox.warning(self, "跳转失败", str(e))
            return
        if ok:
            self.accept()

    # ---------------- search result actions ----------------
    def _selected_path(self):
        row = self.table.currentRow()
        if row < 0 or row >= len(self.results):
            return None
        return self.results[row].get("path")

    def _view_selected(self):
        p = self._selected_path()
        if p:
            self.inspect_path(p)
            self.tabs.setCurrentIndex(0)

    def _jump_selected(self):
        p = self._selected_path()
        if not p:
            return
        self.inspect_path(p)
        self.jump_current()

    def _open_selected(self):
        p = self._selected_path()
        if not p:
            return
        row = self.table.currentRow()
        paths = [r.get("path") for r in self.results if r.get("path")]
        idx = max(0, min(row, len(paths) - 1)) if paths else 0
        dlg = ImageViewerDialog(self, paths or [p], idx,
                                projects=self._cfg().get("projects") or [])
        dlg.exec()
        if getattr(dlg, "detail_path", None):
            self.inspect_path(dlg.detail_path)
            self.tabs.setCurrentIndex(0)
        if dlg.deleted_paths or getattr(dlg, "favorites_changed", False):
            try:
                self.run_search()
            except Exception:
                pass

    # ---------------- drag/drop ----------------
    @staticmethod
    def _image_from_mime(mime):
        if not mime.hasUrls():
            return None
        for url in mime.urls():
            if url.isLocalFile():
                p = url.toLocalFile()
                if p.lower().endswith(image_meta.IMAGE_EXTS):
                    return p
        return None

    def dragEnterEvent(self, event):
        if self._image_from_mime(event.mimeData()):
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dropEvent(self, event):
        p = self._image_from_mime(event.mimeData())
        if p:
            event.acceptProposedAction()
            self.inspect_path(p)
            self.tabs.setCurrentIndex(0)
        else:
            super().dropEvent(event)
