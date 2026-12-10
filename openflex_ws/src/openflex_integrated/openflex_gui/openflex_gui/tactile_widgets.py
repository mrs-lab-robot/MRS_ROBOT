"""Compact tactile orientation switches and preview-only dot rendering."""
import math

from PySide6.QtCore import Qt, QPointF, QRectF
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QAbstractButton


class TactileFlipSwitch(QAbstractButton):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setFixedSize(48, 26)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        color = '#2f80ed' if self.isChecked() else '#cbd5e1'
        if not self.isEnabled():
            color = '#abc8ed' if self.isChecked() else '#e0e5eb'
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(color))
        painter.drawRoundedRect(QRectF(0, 0, 48, 26), 13, 13)
        painter.setBrush(QColor('#ffffff'))
        painter.drawEllipse(QRectF(24 if self.isChecked() else 2, 2, 22, 22))
        if self.hasFocus():
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor('#185fb4'), 1))
            painter.drawRoundedRect(QRectF(0.5, 0.5, 47, 25), 13, 13)


class TactileDotRenderer:
    """Draw a Myflexitac-style dot array from an already normalized ROS frame.

    All analysis here is for the GUI image only. It does not alter the frame,
    the tactile driver, or data recorded from the ROS topic.
    """

    CELL = 20
    SPATIAL_SIGMA = 2.0
    CENTER_WEIGHT = 0.5
    TIME_SMOOTH = 0.35

    def __init__(self):
        import numpy as np
        from matplotlib import colormaps

        colors = (colormaps['viridis'](np.linspace(0.0, 1.0, 256))[:, :3] * 255).astype('uint8')
        self._lut = [QColor(int(r), int(g), int(b)) for r, g, b in colors]
        self._vx = None
        self._vy = None
        self._stream_id = None

    def render(self, values, stream_id: str) -> QImage:
        import numpy as np
        from scipy.ndimage import gaussian_filter, label
        from scipy.spatial import ConvexHull, QhullError

        data = np.clip(values, 0.0, 1.0).astype(np.float32, copy=False)
        rows, cols = data.shape
        if self._vx is None or self._vx.shape != data.shape or self._stream_id != stream_id:
            self._vx = np.zeros_like(data)
            self._vy = np.zeros_like(data)
            self._stream_id = stream_id

        gy, gx = np.gradient(data)
        gx = gaussian_filter(gx, sigma=self.SPATIAL_SIGMA)
        gy = gaussian_filter(gy, sigma=self.SPATIAL_SIGMA)
        magnitude = np.hypot(gx, gy) + 1e-8
        nx, ny = gx / magnitude, gy / magnitude

        # The threshold and component centers affect this drawing only.
        threshold = max(float(data.max()) * 0.15, 0.08)
        labels, count = label(data > threshold)
        arrow_map = np.zeros_like(data, dtype=bool)
        centers = []
        regions = []
        rows_idx, cols_idx = np.mgrid[:rows, :cols]
        cx_dir = np.zeros_like(data)
        cy_dir = np.zeros_like(data)
        for component in range(1, count + 1):
            mask = labels == component
            if int(mask.sum()) < 2:
                continue
            weights = data[mask]
            total = float(weights.sum()) + 1e-8
            cy = float((rows_idx[mask] * weights).sum() / total)
            cx = float((cols_idx[mask] * weights).sum() / total)
            centers.append((cy, cx))
            regions.append((mask, cy, cx))
            arrow_map |= mask
            dx, dy = cx - cols_idx, cy - rows_idx
            distance = np.hypot(dx, dy) + 1e-8
            cx_dir[mask] = (dx / distance)[mask]
            cy_dir[mask] = (dy / distance)[mask]
        if centers:
            nx = (1.0 - self.CENTER_WEIGHT) * nx + self.CENTER_WEIGHT * cx_dir
            ny = (1.0 - self.CENTER_WEIGHT) * ny + self.CENTER_WEIGHT * cy_dir
        self._vx = self.TIME_SMOOTH * nx + (1.0 - self.TIME_SMOOTH) * self._vx
        self._vy = self.TIME_SMOOTH * ny + (1.0 - self.TIME_SMOOTH) * self._vy

        cell = self.CELL
        image = QImage(cols * cell, rows * cell, QImage.Format_ARGB32)
        image.fill(QColor(0, 0, 0))
        painter = QPainter(image)
        painter.setRenderHint(QPainter.Antialiasing)
        center_pixels = {(round(cy), round(cx)) for cy, cx in centers}
        for row in range(rows):
            for col in range(cols):
                strength = float(data[row, col])
                color = self._lut[min(255, int(strength * 255))]
                point = QPointF((col + 0.5) * cell, (row + 0.5) * cell)
                is_center = (row, col) in center_pixels
                radius = 12.5 if is_center else 3.0 + strength * 3.0
                painter.setPen(Qt.NoPen)
                painter.setBrush(self._lut[255] if is_center else color)
                painter.drawEllipse(point, radius, radius)
                if is_center or not arrow_map[row, col]:
                    continue
                vx, vy = float(self._vx[row, col]), float(self._vy[row, col])
                nearest = min(math.hypot(row - cy, col - cx) for cy, cx in centers)
                space_factor = min(1.0, nearest / 1.5)
                length = min(cell * 2.0 * math.tanh(strength * 2.5) * space_factor,
                             cell * 1.2)
                if length < 2.0:
                    continue
                end = QPointF(point.x() + vx * length, point.y() + vy * length)
                width = 1.0 + 3.0 * math.tanh(strength * 3.0)
                painter.setPen(QPen(color, width))
                painter.drawLine(point, end)
                head = (3.0 + 6.0 * math.tanh(strength * 3.0)) * space_factor
                for sign in (1, -1):
                    hx = end.x() - head * (vx * math.cos(0.5) - sign * vy * math.sin(0.5))
                    hy = end.y() - head * (vy * math.cos(0.5) + sign * vx * math.sin(0.5))
                    painter.drawLine(end, QPointF(hx, hy))

        # Draw the large region overlay last so it survives preview downscaling.
        overlay_color = QColor(255, 55, 55)
        painter.setBrush(Qt.NoBrush)
        for mask, cy, cx in regions:
            points = np.argwhere(mask)
            xy = np.column_stack((points[:, 1], points[:, 0])).astype(float)
            try:
                hull = xy[ConvexHull(xy).vertices]
                polygon = QPolygonF([
                    QPointF((col + 0.5) * cell, (row + 0.5) * cell)
                    for col, row in hull
                ])
            except QhullError:
                min_row, min_col = points.min(axis=0)
                max_row, max_col = points.max(axis=0)
                polygon = QPolygonF([
                    QPointF(min_col * cell, min_row * cell),
                    QPointF((max_col + 1) * cell, min_row * cell),
                    QPointF((max_col + 1) * cell, (max_row + 1) * cell),
                    QPointF(min_col * cell, (max_row + 1) * cell),
                ])
            painter.setPen(QPen(overlay_color, 5.0))
            painter.drawPolygon(polygon)

            # This red arrow always points into the contact center.
            distance2 = (points[:, 0] - cy) ** 2 + (points[:, 1] - cx) ** 2
            far_row, far_col = points[int(np.argmax(distance2))]
            start = QPointF((far_col + 0.5) * cell, (far_row + 0.5) * cell)
            end = QPointF((cx + 0.5) * cell, (cy + 0.5) * cell)
            dx, dy = end.x() - start.x(), end.y() - start.y()
            length = math.hypot(dx, dy)
            if length < cell:
                start = QPointF(end.x() - 1.5 * cell, end.y() - 1.5 * cell)
                dx, dy = end.x() - start.x(), end.y() - start.y()
                length = math.hypot(dx, dy)
            ux, uy = dx / length, dy / length
            painter.setPen(QPen(overlay_color, 7.0))
            painter.drawLine(start, end)
            head = 16.0
            for sign in (1, -1):
                wing = QPointF(end.x() - head * ux + sign * head * uy * 0.55,
                               end.y() - head * uy - sign * head * ux * 0.55)
                painter.drawLine(end, wing)
        painter.end()
        return image
