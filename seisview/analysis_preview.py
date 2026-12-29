"""Small, modal proof of an analysis PNG. Only the final Save writes a file."""
from PySide6 import QtCore, QtGui, QtWidgets

from . import analysis_canvas, analysis_png, style, tasks
from .widgets import MarkedCheckBox

Qt = QtCore.Qt


class ImageView(QtWidgets.QWidget):
    """Fit the whole image or inspect one source pixel per display pixel."""
    zoomChanged = QtCore.Signal(bool)

    def __init__(self):
        super().__init__()
        self.image = QtGui.QImage()
        self.zoomed = False
        self.offset = QtCore.QPointF()
        self.press = None
        self.message = "正在生成预览…"
        self.thumbnail = None
        self.setMinimumSize(240, 150)
        self.setAccessibleName("高清 PNG 预览")
        self.setToolTip("点击图片按原始像素查看，拖动平移，再次点击恢复全图。")

    def display(self, image):
        self.image = image
        self.thumbnail = self.press = None
        self.setCursor(Qt.OpenHandCursor if self.zoomed else Qt.PointingHandCursor)
        self.update()

    def _fit(self):
        size = self.image.size().scaled(self.size(), Qt.KeepAspectRatio)
        rect = QtCore.QRectF(QtCore.QPointF(), QtCore.QSizeF(size))
        rect.moveCenter(QtCore.QRectF(self.rect()).center())
        return rect

    def _limit(self):
        ratio = self.devicePixelRatioF()
        x = max(0., self.image.width()/ratio-self.width())
        y = max(0., self.image.height()/ratio-self.height())
        self.offset.setX(max(0., min(x, self.offset.x())))
        self.offset.setY(max(0., min(y, self.offset.y())))

    def toggle(self, point=None):
        if self.image.isNull():
            return
        if not self.zoomed:
            rect = self._fit()
            point = point if point is not None else rect.center()
            if not rect.contains(point):
                return
            scale = self.image.width()/rect.width()/self.devicePixelRatioF()
            self.offset = (point-rect.topLeft())*scale-rect.center()
            self._limit()
        self.zoomed = not self.zoomed
        self.setCursor(Qt.OpenHandCursor if self.zoomed else Qt.PointingHandCursor)
        self.zoomChanged.emit(self.zoomed)
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and not self.image.isNull():
            self.press = event.position()
            self.anchor = self.offset
            if self.zoomed:
                self.setCursor(Qt.ClosedHandCursor)

    def mouseMoveEvent(self, event):
        if self.press is not None and self.zoomed:
            self.offset = self.anchor+self.press-event.position()
            self._limit()
            self.update()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.press is not None:
            delta = event.position()-self.press
            self.press = None
            if self.zoomed:
                self.setCursor(Qt.OpenHandCursor)
            if delta.manhattanLength() < QtWidgets.QApplication.startDragDistance():
                self.toggle(event.position())

    def paintEvent(self, event):
        with QtGui.QPainter(self) as p:
            p.fillRect(self.rect(), QtGui.QColor(style.CARD))
            if self.image.isNull():
                p.setPen(QtGui.QColor(style.TEXT_DIM))
                p.drawText(self.rect().adjusted(16, 8, -16, -8), Qt.AlignCenter | Qt.TextWordWrap,
                           self.message)
                return
            ratio = self.devicePixelRatioF()
            if self.zoomed:
                self._limit()
                source = QtCore.QRectF(self.offset*ratio, QtCore.QSizeF(self.size())*ratio)
                p.drawImage(QtCore.QRectF(self.rect()), self.image, source)
            else:
                rect = self._fit()
                size = (rect.size()*ratio).toSize()
                if self.thumbnail is None or self.thumbnail.size() != size:
                    self.thumbnail = self.image.scaled(size, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
                p.drawImage(rect, self.thumbnail)


class PngPreview(QtWidgets.QDialog):
    def __init__(self, dialog, kind, save):
        super().__init__(dialog)
        self._save = save
        self.generation = dialog.generation
        self.sheet, complete = analysis_png.snapshot(dialog, kind)
        self.worker = tasks.LatestTask(self)
        self.finished.connect(lambda _: self.worker.cancel())
        self.setWindowTitle(f"PNG 导出预览  ·  {self.sheet.title}")
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        self.view = ImageView()
        self.dimensions = QtWidgets.QLabel()
        self.dimensions.setObjectName("FieldHint")
        self.zoom = QtWidgets.QPushButton("1:1")
        self.zoom.setAccessibleName("切换原始像素与全图")
        self.zoom.setAutoDefault(False)
        self.zoom.setToolTip(self.view.toolTip())
        self.zoom.clicked.connect(lambda: self.view.toggle())
        self.view.zoomChanged.connect(lambda on: self.zoom.setText("全图" if on else "1:1"))
        self.bare = MarkedCheckBox("仅保留图表")
        self.theme = MarkedCheckBox("跟随主题")
        self.bare.setToolTip("隐藏图题、文件名和底部参数，保留坐标、单位和必要的图例。")
        self.theme.setToolTip("背景和文字沿用当前软件主题，取消勾选使用白底。")
        self.bare.setChecked(self.sheet.bare)
        self.theme.setChecked(analysis_png.png_option(dialog, "theme"))
        self.cancel = QtWidgets.QPushButton("取消")
        self.cancel.setAutoDefault(False)
        self.cancel.clicked.connect(self.reject)
        self.copy = QtWidgets.QPushButton("复制图片")
        self.copy.setToolTip("按完整分辨率复制当前图片（Ctrl+C）")
        self.copy.setAutoDefault(False)
        self.copy.clicked.connect(self._copy_image)
        QtGui.QShortcut(QtGui.QKeySequence.Copy, self, self._copy_image)
        self.save = QtWidgets.QPushButton("保存…")
        self.save.setObjectName("Primary")
        self.save.setDefault(True)
        self.save.clicked.connect(self._commit)
        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(14, 14, 14, 12)
        outer.setSpacing(12)
        outer.addWidget(self.view, 1)
        actions = QtWidgets.QHBoxLayout()
        actions.setSpacing(8)
        outer.addLayout(actions)
        actions.addWidget(self.dimensions)
        actions.addWidget(self.zoom)
        actions.addStretch()
        actions.addWidget(self.bare)
        actions.addWidget(self.theme)
        actions.addStretch()
        actions.addWidget(self.cancel)
        actions.addWidget(self.copy)
        actions.addWidget(self.save)
        for button in (self.zoom, self.bare, self.theme, self.cancel, self.copy, self.save):
            button.setCursor(Qt.PointingHandCursor)
        self.zoom.setFixedWidth(max(self.zoom.sizeHint().width(), 58))
        w, h = analysis_canvas.SIZES[self.sheet.layout]
        screen = dialog.screen().availableGeometry()
        width = min(720, int(screen.width()*.88))
        height = min(round((width-28)*h/w)+78, 590, int(screen.height()*.84))
        self.resize(min(width, max(565, round((height-78)*w/h)+28)), height)
        self._size_text = f"{w} × {h} px"
        self.dimensions.setMinimumWidth(self.dimensions.fontMetrics().horizontalAdvance(self._size_text))
        self.zoom.setEnabled(False)
        self.bare.setEnabled(False)
        self.theme.setEnabled(False)
        self.revision = 0
        self._saving = False
        self._render(complete)
        for option in (self.bare, self.theme):
            option.toggled.connect(lambda _: self._render())

    def _render(self, complete=None):
        self.revision += 1
        revision = self.revision
        self.save.setEnabled(False)
        self.copy.setEnabled(False)
        self.copy.setText("复制图片")
        self.dimensions.setText("正在更新…" if revision > 1 else self._size_text)
        sheet = analysis_png.presented(self.sheet, self.bare.isChecked(), self.theme.isChecked())

        def work(check):
            if complete:
                complete(check)
            return analysis_canvas.paint_layers(sheet, check)

        def publish(result):
            if revision != self.revision:
                return
            if isinstance(result, Exception):
                self.view.message = str(result) or "无法生成预览，请关闭后重试。"
                self.view.display(QtGui.QImage())
                self.dimensions.setText("预览失败")
                self.zoom.setEnabled(False)
                return
            image, labels = result
            analysis_canvas.draw_labels(image, labels)
            self.view.display(image)
            self.dimensions.setText(self._size_text)
            for button in (self.zoom, self.bare, self.theme, self.copy, self.save):
                button.setEnabled(True)

        self.worker.submit(work, publish)

    def _copy_image(self):
        if self._saving or not self.copy.isEnabled() or self.view.image.isNull():
            return
        dialog = self.parent()
        if dialog.generation != self.generation or not dialog.result_current():
            QtWidgets.QMessageBox.warning(self, "无法复制", "分析条件已变化，请关闭预览后重新导出。")
            return
        QtWidgets.QApplication.clipboard().setImage(self.view.image)
        self.copy.setText("已复制")
        QtCore.QTimer.singleShot(1500, self, lambda: self.copy.setText("复制图片"))

    def _commit(self):
        if not self.save.isEnabled() or self.view.image.isNull():
            return
        self._saving = True
        self.copy.setEnabled(False)
        for control in (self.save, self.cancel, self.bare, self.theme):
            control.setEnabled(False)
        try:
            if not self._save(self, self.view.image):
                return
            self.parent()._set_png_option("bare", self.bare.isChecked())
            self.parent()._set_png_option("theme", self.theme.isChecked())
            self.accept()
        finally:
            self._saving = False
            self.copy.setEnabled(True)
            for control in (self.save, self.cancel, self.bare, self.theme):
                control.setEnabled(True)

    def reject(self):
        # While encoding, cancellation belongs to the progress dialog.
        if not self._saving:
            super().reject()
