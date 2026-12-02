"""Statistics: what the assets on the listing are made of, one graph at a time.

The window asks six questions of the assets it has open - who made them, and
what kind, class, build, region and era they say they are - and this module
draws each answer as a column of bars.  A tab holds one graph, so the six answers
sit behind six tabs rather than side by side on one crowded page.

The graph is drawn with :class:`PyQt6.QtGui.QPainter` rather than a charting
library: PyQt6 is the program's only dependency, and a vertical bar graph needs
little more than a baseline, a handful of grid lines and a rectangle per answer.
Every graph fills the tab it sits in, so resizing the window redraws the bars and
their labels within the new bounds rather than leaving part of the graph behind
a scrollbar; :meth:`BarChart.grab` then saves that graph at the size it is on
screen.

Two things can be taken away from the window: the graph itself as a PNG, and the
numbers behind it as a CSV that another program can draw again.  Both exports
are about the tab on show, not all six at once - a graph is exported as it is
seen, and a CSV is a table with one column for the answer and one for the count.
Double-clicking a bar asks the listing behind the window to show only the assets
that made that bar.
"""

from __future__ import annotations

import csv
import io
import math
from collections import Counter
from pathlib import Path
from typing import Callable, Iterable, Sequence

from PyQt6.QtCore import QPointF, QRectF, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QPainter, QPalette
from PyQt6.QtWidgets import (
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .. import export
from ..asset import Asset
from .resources import DISPLAY_NAME

__all__ = [
    "BarChart",
    "StatisticsDialog",
    "asset_matches",
    "counts_csv_text",
    "statistics_counts",
]

#: what a missing tag is called in a graph, so the bars still add up to the
#: assets on the listing rather than quietly leaving some of them out
_NOTHING = "N/A"

#: what the two save dialogs offer, matching the File menu's own filters
_PNG_FILTER = "PNG images (*.png);;All files (*)"
_CSV_FILTER = "CSV files (*.csv);;All files (*)"

#: the six questions, in the order their tabs sit from left to right.  A
#: function takes one asset and returns every answer whose bar it belongs in;
#: :func:`statistics_counts` turns those answers into the counts a graph shows.
_TABS: tuple[tuple[str, Callable[[Asset], tuple[str, ...]]], ...] = (
    ("By Author", lambda asset: (asset.author_text,)),
    ("By Kind", lambda asset: (asset.kind or _NOTHING,)),
    ("By Class", lambda asset: (asset.category_class or _NOTHING,)),
    ("By Build", lambda asset: (asset.trainz_build_text,)),
    ("By Region", lambda asset: _listed(asset.category_region)),
    ("By Era", lambda asset: _listed(asset.category_era)),
)


def _listed(text: str) -> tuple[str, ...]:
    """The values in a semicolon-separated region or era tag, once each.

    A tag may name more than one answer - ``UK;Poland`` - and the asset belongs
    to every one of them.  Spaces around the semicolons are trimmed, empty
    pieces are dropped, and a value written twice in one tag still counts that
    asset only once.
    """
    values = (piece.strip() for piece in text.split(";"))
    answers = tuple(dict.fromkeys(value for value in values if value))
    return answers or (_NOTHING,)


def asset_matches(title: str, label: str, asset: Asset) -> bool:
    """Whether ``asset`` belongs in the ``label`` bar of the ``title`` graph.

    This asks the same question :func:`statistics_counts` asked, so a bar that
    was double-clicked finds exactly the assets that made it.  A region or era
    list still puts the asset in every one of its bars, and a missing answer is
    found under ``N/A``.
    """
    for tab_title, answer in _TABS:
        if tab_title == title:
            return label in answer(asset)
    return False


#: the tabs whose answers are short enough to read straight across.  Author
#: names and kinds can be long, so those two keep their labels turned down out
#: of the way; the rest would only look cramped if they were turned as well
_HORIZONTAL_LABEL_TABS = frozenset({"By Class", "By Build", "By Region", "By Era"})


def statistics_counts(assets: Iterable[Asset]) -> list[tuple[str, list[tuple[str, int]]]]:
    """The six graphs' answers, each as ``(tab title, [(label, count), ...])``.

    Answers are grouped by their text, so two assets by the same author are one
    bar whether or not their kuids share a version, and an asset that never says
    its region joins the ``N/A`` bar rather than disappearing.  A region or
    era tag that names several values puts the asset in each of their bars, so
    those two graphs may add up to more assets than the listing holds.  Most
    graphs put the biggest bar first, which is the order a person reads them in;
    Build is the exception, because ``1.3`` before ``2.4`` is how builds make
    sense.
    """
    assets = list(assets)
    counts: list[tuple[str, list[tuple[str, int]]]] = []
    for title, answer in _TABS:
        answers = Counter(value for asset in assets for value in answer(asset))
        if title == "By Build":
            rows = sorted(answers.items(), key=lambda row: _build_value(row[0]))
        else:
            rows = sorted(answers.items(), key=lambda row: (-row[1], row[0].casefold()))
        counts.append((title, rows))
    return counts


def _build_value(label: str) -> float:
    """The number behind a build label, for sorting ``1.10`` after ``1.9``."""
    try:
        return float(label)
    except ValueError:
        return 0.0


def counts_csv_text(counts: Sequence[tuple[str, int]]) -> str:
    """One graph's numbers as CSV text: a header, then a row per bar.

    This is the table another program needs to draw the graph again, so it is
    the labels in the order the graph puts them and nothing decorative.  Lines
    end CR LF, like every other CSV this program writes.
    """
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(("Category", "Count"))
    for label, count in counts:
        writer.writerow((label, count))
    return buffer.getvalue()


class BarChart(QWidget):
    """A vertical bar graph, drawn from ``(label, count)`` pairs.

    The widget takes the width and height it is given, so every bar and every
    label stays inside the tab as the window is resized.  The labels are drawn
    straight across when the answers are short enough for that, and turned
    through 45 degrees otherwise; either way every bar keeps its label, even
    when the labels have to be elided or squeezed together to fit.  Hovering a
    bar names it in a tooltip, which is how a label cut short can still be read
    in full.  Double-clicking a bar asks for the assets behind it.
    """

    #: a bar was double-clicked: this graph's title and the answer it draws
    bar_activated = pyqtSignal(str, str)

    #: room around the bars: numbers on the left, a title above, labels below
    MARGIN_LEFT = 58
    MARGIN_TOP = 62
    MARGIN_RIGHT = 24
    MARGIN_BOTTOM = 122
    #: a straight label needs less room below the baseline than a turned one
    MARGIN_BOTTOM_HORIZONTAL = 48

    def __init__(
        self,
        parent: QWidget | None = None,
        horizontal_labels: bool = False,
    ) -> None:
        super().__init__(parent)
        self._title = ""
        self._counts: list[tuple[str, int]] = []
        #: whether the category labels read straight across under the bars
        self._horizontal_labels = horizontal_labels
        #: the bars and labels as painted, so a hover can say which bar it is
        #: over and the labels can be checked to have all been drawn
        self._bars: list[QRectF] = []
        self._labels_drawn: list[str] = []
        self._hovered = -1
        self.setMouseTracking(True)
        self.setMinimumHeight(200)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def set_data(self, title: str, counts: Sequence[tuple[str, int]]) -> None:
        """Show this graph: its title and the bars in the order they were given."""
        self._title = title
        self._counts = list(counts)
        self._hovered = -1
        self.updateGeometry()
        self.update()

    def counts(self) -> list[tuple[str, int]]:
        """The bars on show, in the order they are drawn."""
        return list(self._counts)

    def sizeHint(self) -> QSize:  # noqa: N802 - Qt's name
        """A comfortable starting size; the tab is free to make it smaller or larger."""
        return QSize(720, 460)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 - Qt's name
        """Point at a bar and its full label and count appear in a tooltip."""
        index = self._bar_at(event.position())
        if index != self._hovered:
            self._hovered = index
            if index < 0:
                self.setToolTip("")
            else:
                label, count = self._counts[index]
                noun = "asset" if count == 1 else "assets"
                self.setToolTip(f"{label}: {count} {noun}")
            self.update()

    def leaveEvent(self, event) -> None:  # noqa: N802 - Qt's name
        """Stop pointing at a bar when the pointer leaves the graph."""
        self._hovered = -1
        self.setToolTip("")
        self.update()

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802 - Qt's name
        """Double-clicking a bar asks for the assets that made it."""
        index = self._bar_at(event.position())
        if index < 0:
            super().mouseDoubleClickEvent(event)
            return
        label, _count = self._counts[index]
        self.bar_activated.emit(self._title, label)
        event.accept()

    def _bar_at(self, point: QPointF) -> int:
        for index, bar in enumerate(self._bars):
            if bar.contains(point):
                return index
        return -1

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt's name
        """Draw the title, the grid, the bars and the labels under them."""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), self.palette().color(QPalette.ColorRole.Base))

        self._draw_title(painter)
        self._bars.clear()
        self._labels_drawn.clear()

        bottom = self.MARGIN_BOTTOM_HORIZONTAL if self._horizontal_labels else self.MARGIN_BOTTOM
        plot = QRectF(
            self.MARGIN_LEFT,
            self.MARGIN_TOP,
            max(0, self.width() - self.MARGIN_LEFT - self.MARGIN_RIGHT),
            max(0, self.height() - self.MARGIN_TOP - bottom),
        )
        if plot.width() < 10 or plot.height() < 20:
            return
        if not self._counts:
            painter.setPen(self.palette().color(QPalette.ColorRole.WindowText))
            painter.drawText(plot, Qt.AlignmentFlag.AlignCenter, "No assets to chart.")
            return

        top, step = _axis_scale(max(count for _, count in self._counts))
        self._draw_grid(painter, plot, top, step)
        self._draw_bars(painter, plot, top)

    def _draw_title(self, painter: QPainter) -> None:
        font = QFont(painter.font())
        font.setBold(True)
        if font.pointSizeF() > 0:
            font.setPointSizeF(font.pointSizeF() + 1.5)
        painter.setFont(font)
        painter.setPen(self.palette().color(QPalette.ColorRole.WindowText))
        painter.drawText(
            QRectF(16, 8, max(0, self.width() - 32), 30),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            self._title,
        )

    def _draw_grid(self, painter: QPainter, plot: QRectF, top: int, step: int) -> None:
        grid = QColor(self.palette().color(QPalette.ColorRole.Mid))
        grid.setAlpha(120)
        text = self.palette().color(QPalette.ColorRole.WindowText)
        font = QFont(painter.font())
        font.setBold(False)
        painter.setFont(font)
        metrics = painter.fontMetrics()

        for value in range(0, top + 1, step):
            y = plot.bottom() - plot.height() * value / top
            painter.setPen(grid)
            painter.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
            painter.setPen(text)
            painter.drawText(
                QRectF(4, y - metrics.height() / 2, self.MARGIN_LEFT - 10, metrics.height()),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                str(value),
            )

        axis = self.palette().color(QPalette.ColorRole.WindowText)
        axis.setAlpha(180)
        painter.setPen(axis)
        painter.drawLine(QPointF(plot.left(), plot.bottom()), QPointF(plot.right(), plot.bottom()))

    def _draw_bars(self, painter: QPainter, plot: QRectF, top: int) -> None:
        slot = plot.width() / len(self._counts)
        bar_width = max(1.0, min(76.0, slot * 0.66))
        base = self.palette().color(QPalette.ColorRole.Highlight)
        if not base.isValid():
            base = QColor("#4F6DB8")
        text = self.palette().color(QPalette.ColorRole.WindowText)
        value_font = QFont(painter.font())
        value_font.setBold(False)
        painter.setFont(value_font)

        for index, (label, count) in enumerate(self._counts):
            centre = plot.left() + slot * (index + 0.5)
            height = plot.height() * count / top
            bar = QRectF(centre - bar_width / 2, plot.bottom() - height, bar_width, height)
            self._bars.append(bar)

            colour = base.lighter(115) if index == self._hovered else base
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(colour)
            radius = min(3.0, bar_width / 4)
            painter.drawRoundedRect(bar, radius, radius)

            # a graph of a handful of bars has room for every number; one with
            # hundreds does not, and the tooltip still says each one
            if slot >= 16:
                painter.setPen(text)
                painter.drawText(
                    QRectF(centre - slot / 2, bar.top() - 18, slot, 16),
                    Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignBottom,
                    str(count),
                )

        self._draw_labels(painter, plot, slot)

    def _draw_labels(self, painter: QPainter, plot: QRectF, slot: float) -> None:
        text = self.palette().color(QPalette.ColorRole.WindowText)
        font = QFont(painter.font())
        font.setBold(False)
        painter.setFont(font)
        if self._horizontal_labels:
            self._draw_horizontal_labels(painter, plot, slot, text)
        else:
            self._draw_diagonal_labels(painter, plot, slot, text)

    def _draw_horizontal_labels(
        self,
        painter: QPainter,
        plot: QRectF,
        slot: float,
        text: QColor,
    ) -> None:
        """Draw one straight label under every bar, elided only as a last resort."""
        metrics = painter.fontMetrics()
        line = metrics.height()
        y = plot.bottom() + 7
        # even the narrowest bar gets a readable stub rather than no label at all
        shortest = max(12, metrics.horizontalAdvance("\N{HORIZONTAL ELLIPSIS}") + 2)

        for index, (label, _count) in enumerate(self._counts):
            available = max(shortest, int(slot) - 4)
            shown = metrics.elidedText(label, Qt.TextElideMode.ElideRight, available) or label[:1]
            width = max(float(available), metrics.horizontalAdvance(shown) + 2)
            centre = plot.left() + slot * (index + 0.5)
            painter.setPen(text)
            painter.drawText(
                QRectF(centre - width / 2, y, width, line),
                Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
                shown,
            )
            self._labels_drawn.append(shown)

    def _draw_diagonal_labels(
        self,
        painter: QPainter,
        plot: QRectF,
        slot: float,
        text: QColor,
    ) -> None:
        """Draw one turned label under every bar, where long names have room."""
        metrics = painter.fontMetrics()
        # the longest label that still clears the bottom of the widget when it
        # is turned through 45 degrees
        longest = max(40.0, (self.MARGIN_BOTTOM - 20) / math.sin(math.radians(45)))

        for index, (label, _count) in enumerate(self._counts):
            shown = metrics.elidedText(label, Qt.TextElideMode.ElideRight, int(longest)) or label[:1]
            width = metrics.horizontalAdvance(shown)
            centre = plot.left() + slot * (index + 0.5)
            # the writing runs down and right from its baseline, so the last
            # few labels are moved left rather than allowed off the widget
            x = min(centre, self.width() - 4 - width * math.cos(math.radians(45)))
            painter.save()
            painter.translate(x, plot.bottom() + 9)
            painter.rotate(45)
            painter.setPen(text)
            painter.drawText(0, metrics.ascent(), shown)
            painter.restore()
            self._labels_drawn.append(shown)


def _axis_scale(maximum: int) -> tuple[int, int]:
    """A round top and tick step that leave every bar under the top line.

    A count of five gets a top of six and ticks every two; a count of a hundred
    gets a top of a hundred and ticks every fifty.  The step is always a whole
    number because an asset is not counted in halves.
    """
    if maximum <= 0:
        return 1, 1
    rough = max(1.0, maximum / 4)
    magnitude = 10 ** math.floor(math.log10(rough))
    step = 1
    for factor in (1, 2, 5, 10):
        step = max(1, int(round(factor * magnitude)))
        if step >= rough:
            break
    top = int(math.ceil(maximum / step)) * step
    return top, step


class StatisticsDialog(QDialog):
    """The Statistics window: six tabs of graphs and the two ways to take one away.

    The assets are counted once, when the box is made, so every tab is about the
    same listing.  The tab on show is the one both buttons work on: the graph is
    grabbed as it stands, and the CSV holds the numbers drawn in it.  The window
    is modeless, so the listing can still be read and filtered while the graphs
    are open.
    """

    #: a bar was double-clicked: the tab's title and the answer it draws
    filter_requested = pyqtSignal(str, str)

    def __init__(
        self,
        assets: Sequence[Asset],
        parent: QWidget | None = None,
        folder: str | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Statistics")
        # the graphs are useful beside the listing rather than instead of it,
        # so a person can keep sorting or filtering while they are open
        self.setModal(False)
        # a dialog normally offers only its close button; a graph is easier to
        # read with room to spare, so let the window be minimised and maximised
        self.setWindowFlags(
            self.windowFlags()
            | Qt.WindowType.WindowMinimizeButtonHint
            | Qt.WindowType.WindowMaximizeButtonHint
            | Qt.WindowType.WindowCloseButtonHint
        )
        self.setSizeGripEnabled(True)
        self.resize(960, 620)
        self.setMinimumSize(520, 380)

        #: where a save dialog starts: the last opened pack, as the File menu does
        self._folder = folder or _last_folder(assets)

        self.tabs = QTabWidget(self)
        self.tabs.setDocumentMode(True)
        self.charts: list[BarChart] = []
        for title, counts in statistics_counts(assets):
            chart = BarChart(self.tabs, horizontal_labels=title in _HORIZONTAL_LABEL_TABS)
            chart.set_data(title, counts)
            chart.bar_activated.connect(self.filter_requested.emit)
            # the graph is the tab, so it grows and shrinks with the window
            # instead of needing a scrollbar to reach the rest of itself
            self.tabs.addTab(chart, title)
            self.charts.append(chart)
        self.tabs.currentChanged.connect(self._tab_changed)

        self.hint = QLabel(
            "Double-click any bar to filter the assets with the property.", self
        )
        self.hint.setObjectName("statistics-hint")
        self.hint.setWordWrap(False)
        self.hint.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )

        self.status = QLabel(self)
        self.status.setObjectName("statistics-status")

        self.export_graph_button = QPushButton("Export graph...", self)
        self.export_graph_button.clicked.connect(self.export_graph)
        self.export_data_button = QPushButton("Export data...", self)
        self.export_data_button.clicked.connect(self.export_data)
        close_button = QPushButton("Close", self)
        close_button.clicked.connect(self.accept)

        buttons = QHBoxLayout()
        buttons.addWidget(self.hint)
        buttons.addWidget(self.status, 1)
        buttons.addWidget(self.export_graph_button)
        buttons.addWidget(self.export_data_button)
        buttons.addWidget(close_button)

        layout = QVBoxLayout(self)
        layout.addWidget(self.tabs, 1)
        layout.addLayout(buttons)

    # ------------------------------------------------------------------
    # the tab on show
    # ------------------------------------------------------------------
    def current_chart(self) -> BarChart:
        """The graph the two buttons are about: the one the tab on show holds."""
        return self.charts[self.tabs.currentIndex()]

    def current_title(self) -> str:
        """The tab title, which also names the files a graph or table is saved to."""
        return self.tabs.tabText(self.tabs.currentIndex())

    def _tab_changed(self, _index: int) -> None:
        """A new tab has nothing written yet, so clear the last written note."""
        self.status.clear()

    # ------------------------------------------------------------------
    # taking a graph or its numbers away
    # ------------------------------------------------------------------
    def export_graph(self) -> None:
        """Save the graph on show as a PNG, at the size it is on the screen."""
        chart = self.current_chart()
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Export graph...",
            str(Path(self._folder) / f"{_file_stem(self.current_title())}.png"),
            _PNG_FILTER,
        )
        if not path:
            return
        image = chart.grab()
        if not image.save(path, "PNG"):
            self.status.clear()
            QMessageBox.warning(self, DISPLAY_NAME, f"Could not write the image:\n{path}")
            return
        self.status.setText(f"Wrote {path}.")

    def export_data(self) -> None:
        """Save the numbers behind the graph on show as CSV."""
        text = counts_csv_text(self.current_chart().counts())
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Export data...",
            str(Path(self._folder) / f"{_file_stem(self.current_title())}.csv"),
            _CSV_FILTER,
        )
        if not path:
            return
        try:
            export.write_listing(path, text)
        except OSError as exc:
            self.status.clear()
            QMessageBox.warning(self, DISPLAY_NAME, f"Could not write the file:\n{exc}")
            return
        self.status.setText(f"Wrote {path}.")


def _file_stem(title: str) -> str:
    """A tab title as a file name: ``By Author`` becomes ``statistics-by-author``."""
    words = [word for word in "".join(char if char.isalnum() else " " for char in title).split()]
    return "statistics-" + "-".join(word.casefold() for word in words)


def _last_folder(assets: Sequence[Asset]) -> str:
    """The folder of the most recently opened asset, or the home folder."""
    for asset in reversed(assets):
        if asset.source and asset.source.parent:
            return str(asset.source.parent)
    return str(Path.home())
