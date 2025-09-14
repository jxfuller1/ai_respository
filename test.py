from PyQt6.QtCore import Qt, pyqtSignal, QAbstractTableModel, QModelIndex, QEvent, QRect
from PyQt6.QtWidgets import (
    QApplication, QDialog, QSpinBox, QVBoxLayout, QWidget, QTabWidget,
    QTableView, QHBoxLayout, QPushButton, QStyledItemDelegate, QStyleOptionButton,
    QStyle, QHeaderView
)


class BalloonTableModel(QAbstractTableModel):
    """Model holds rows as [Balloon No, Page, Requirement, Selected(bool)]."""
    def __init__(self, rows=10):
        super().__init__()
        self._data = [[r + 1, (r % 6) + 1, f"Requirement {r+1}", False] for r in range(rows)]

    def rowCount(self, parent=QModelIndex()):
        return len(self._data)

    def columnCount(self, parent=QModelIndex()):
        return 4

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        r, c = index.row(), index.column()
        val = self._data[r][c]

        if role == Qt.ItemDataRole.DisplayRole:
            # Text for first 3 columns
            if c < 3:
                return str(val)
            return None
        if role == Qt.ItemDataRole.CheckStateRole and c == 3:
            return Qt.CheckState.Checked if val else Qt.CheckState.Unchecked
        if role == Qt.ItemDataRole.TextAlignmentRole and c < 3:
            return int(Qt.AlignmentFlag.AlignCenter)
        return None

    def flags(self, index):
        if not index.isValid():
            return Qt.ItemFlag.ItemIsEnabled
        base = Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled
        if index.column() == 3:
            base |= Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEditable
        return base

    def setData(self, index, value, role=Qt.ItemDataRole.EditRole):
        """Accept both EditRole (bool) and CheckStateRole (Qt.CheckState)."""
        if not index.isValid():
            return False
        r, c = index.row(), index.column()
        if c != 3:
            return False

        if role == Qt.ItemDataRole.CheckStateRole:
            self._data[r][c] = (value == Qt.CheckState.Checked)
        elif role == Qt.ItemDataRole.EditRole:
            # Expect True/False
            self._data[r][c] = bool(value)
        else:
            return False

        self.dataChanged.emit(index, index, [])  # broadcast
        return True

    def moveRows(self, sourceParent, sourceRow, count, destinationParent, destinationChild):
        """Move contiguous block of rows [sourceRow, sourceRow+count-1] to destinationChild.

        Note: destinationChild is the row index BEFORE which the rows will be inserted
        (Qt behaviour). We handle index adjustments so callers can pass a destination row
        as the index under the cursor (destinationRow) and we'll compute the correct
        destinationChild there.
        """
        if sourceRow < 0 or sourceRow + count - 1 >= len(self._data):
            return False

        self.beginMoveRows(sourceParent, sourceRow, sourceRow + count - 1, destinationParent, destinationChild)
        block = self._data[sourceRow:sourceRow + count]
        del self._data[sourceRow:sourceRow + count]

        # if we removed rows that are before the insertion point, the insertion index
        # shifts left by 'count', so we adjust.
        if sourceRow < destinationChild:
            destinationChild -= count

        for i, rowdata in enumerate(block):
            self._data.insert(destinationChild + i, rowdata)

        self.endMoveRows()
        return True


class CenteredCheckBoxDelegate(QStyledItemDelegate):
    """Draw a centered checkbox in the cell and toggle on click (no editor)."""

    def paint(self, painter, option, index):
        # For columns other than checkbox, default painting (and center text)
        if index.column() != 3:
            super().paint(painter, option, index)
            return

        # Draw selection background if selected
        if option.state & QStyle.StateFlag.State_Selected:
            painter.fillRect(option.rect, option.palette.highlight())

        # Determine checkbox state
        checked = index.model().data(index, Qt.ItemDataRole.CheckStateRole) == Qt.CheckState.Checked

        # Build style option for a checkbox, center it in the cell rect
        cb_opt = QStyleOptionButton()
        cb_opt.state = QStyle.StateFlag.State_On if checked else QStyle.StateFlag.State_Off

        # compute a centered rect using the widget style's size
        style = QApplication.style()
        # get a generic checkbox sizeHint by asking style or using a temp widget
        size = style.sizeFromContents(QStyle.ContentsType.CT_CheckBox, cb_opt, option.rect.size(), None)
        w, h = size.width(), size.height()
        cx = option.rect.x() + (option.rect.width() - w) // 2
        cy = option.rect.y() + (option.rect.height() - h) // 2
        cb_opt.rect = QRect(cx, cy, w, h)

        style.drawControl(QStyle.ControlElement.CE_CheckBox, cb_opt, painter)

    def editorEvent(self, event, model, option, index):
        """Handle mouse clicks to toggle the check state immediately (user-only)."""
        if index.column() != 3:
            return False

        if event.type() == QEvent.Type.MouseButtonRelease:
            if event.button() != Qt.MouseButton.LeftButton:
                return False
            # Toggle value (use EditRole to keep setData code simple)
            current = model.data(index, Qt.ItemDataRole.CheckStateRole)
            new_val = not (current == Qt.CheckState.Checked)
            return model.setData(index, new_val, Qt.ItemDataRole.EditRole)
        return False


class DraggableTableView(QTableView):
    """Custom QTableView that:
       - disables the "drag-to-select" behavior,
       - supports click to select / Ctrl+Shift multi-select,
       - supports click+drag to reorder rows (we handle the move on mouseRelease).
    """
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # We will implement our own drag -> don't rely on the built-in InternalMove selection behavior.
        self.setDragDropMode(QTableView.DragDropMode.NoDragDrop)
        self._press_pos = None
        self._press_row = -1
        self._dragging = False
        self._drag_rows = []  # rows being dragged

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_pos = event.pos()
            idx = self.indexAt(self._press_pos)
            self._press_row = idx.row() if idx.isValid() else -1
            self._dragging = False
            # Do NOT call super: we intentionally avoid starting selection on press.
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._press_pos is None or self._press_row < 0:
            return super().mouseMoveEvent(event)

        # If moved enough distance, start our "drag to move rows"
        dist = (event.pos() - self._press_pos).manhattanLength()
        if dist >= QApplication.startDragDistance() and not self._dragging:
            # Determine which rows to drag: if the pressed row is part of selected rows, drag all selected rows,
            # otherwise drag just the pressed row.
            selected_rows = sorted(idx.row() for idx in self.selectionModel().selectedRows())
            if self._press_row in selected_rows:
                rows_to_drag = selected_rows
            else:
                rows_to_drag = [self._press_row]

            # Prefer contiguous blocks for simplicity. If not contiguous, we'll drag only the pressed row.
            contiguous = all(rows_to_drag[i] + 1 == rows_to_drag[i + 1] for i in range(len(rows_to_drag) - 1)) if len(rows_to_drag) > 1 else True
            if not contiguous:
                rows_to_drag = [self._press_row]

            self._dragging = True
            self._drag_rows = rows_to_drag
            # visual feedback
            self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
            # do not call super (we avoid default selection while dragging)

    def mouseReleaseEvent(self, event):
        if self._dragging:
            # Perform move to the row under cursor (insert before that row).
            dest_index = self.indexAt(event.pos())
            model: BalloonTableModel = self.model()
            if dest_index.isValid():
                dest_row = dest_index.row()
            else:
                # dropped below last row -> append to end
                dest_row = model.rowCount()

            # If dragging multiple rows, ensure we have a contiguous block starting at src_start
            src_rows = self._drag_rows
            src_start = src_rows[0]
            count = len(src_rows)

            # Save unique identifiers of moved rows (column 0 is Balloon No.)
            moved_vals = [model._data[r][0] for r in src_rows]

            # Compute destinationChild for moveRows:
            # If inserting after a lower index (downwards), Qt expects destinationChild = dest_row + 1
            # so we follow that common rule
            if dest_row > src_start:
                destinationChild = dest_row + 1
            else:
                destinationChild = dest_row

            # Ensure no-op if dropping into the same place or overlapping
            # (if destination falls inside the block, treat as no-op)
            if not (src_start <= dest_row < src_start + count):
                # Use model.moveRows (it will internally adjust indices)
                model.moveRows(QModelIndex(), src_start, count, QModelIndex(), destinationChild)

                # Re-select moved rows by looking up moved_vals in the model (robust)
                self.selectionModel().clearSelection()
                for new_r, rowdata in enumerate(model._data):
                    if rowdata[0] in moved_vals:
                        idx = model.index(new_r, 0)
                        self.selectionModel().select(idx, self.selectionModel().SelectionFlag.Select | self.selectionModel().SelectionFlag.Rows)

            # cleanup
            self._dragging = False
            self._drag_rows = []
            self._press_pos = None
            self._press_row = -1
            self.viewport().unsetCursor()
            event.accept()
            return

        # Not dragging -> treat as a normal click selection (with Ctrl/Shift support).
        idx = self.indexAt(event.pos())
        if not idx.isValid():
            # click outside -> clear selection
            self.selectionModel().clearSelection()
            self._press_pos = None
            self._press_row = -1
            return

        modifiers = event.modifiers()
        sel_model = self.selectionModel()
        model = self.model()
        # Build a row-only selection range
        top = model.index(idx.row(), 0)
        bottom = model.index(idx.row(), model.columnCount() - 1)
        from PyQt6.QtCore import QItemSelection
        sel = QItemSelection(top, bottom)

        if modifiers & Qt.KeyboardModifier.ControlModifier:
            # toggle selection for this row
            if any(srow.row() == idx.row() for srow in sel_model.selectedRows()):
                sel_model.select(sel, sel_model.SelectionFlag.Deselect | sel_model.SelectionFlag.Rows)
            else:
                sel_model.select(sel, sel_model.SelectionFlag.Select | sel_model.SelectionFlag.Rows)
            sel_model.setCurrentIndex(idx, sel_model.SelectionFlag.NoUpdate)
        elif modifiers & Qt.KeyboardModifier.ShiftModifier:
            # extend selection from current to this row
            cur = sel_model.currentIndex()
            if cur.isValid():
                start = min(cur.row(), idx.row())
                end = max(cur.row(), idx.row())
                top2 = model.index(start, 0)
                bottom2 = model.index(end, model.columnCount() - 1)
                sel2 = QItemSelection(top2, bottom2)
                sel_model.select(sel2, sel_model.SelectionFlag.Select | sel_model.SelectionFlag.Rows)
                sel_model.setCurrentIndex(idx, sel_model.SelectionFlag.NoUpdate)
            else:
                # no current -> select row
                sel_model.select(sel, sel_model.SelectionFlag.ClearAndSelect | sel_model.SelectionFlag.Rows)
                sel_model.setCurrentIndex(idx, sel_model.SelectionFlag.NoUpdate)
        else:
            # single click: clear others and select this row
            sel_model.select(sel, sel_model.SelectionFlag.ClearAndSelect | sel_model.SelectionFlag.Rows)
            sel_model.setCurrentIndex(idx, sel_model.SelectionFlag.NoUpdate)

        self._press_pos = None
        self._press_row = -1
        event.accept()


class BalloonSubgroupWindow(QDialog):
    def __init__(self, main_window=None, balloon_manager=None, selected_balloons: list = None, all_full_balloon_numbers: dict = None, parent=None):
        super().__init__(parent)
        self.main_window = main_window
        self.balloon_manager = balloon_manager
        self.selected_balloons = selected_balloons or []
        self.all_full_balloon_numbers = all_full_balloon_numbers or {}

        self.setWindowTitle("Add or Change Balloon Subgroups From Selected Balloons")
        self.resize(700, 450)

        self._syncing = False  # prevent recursion when syncing selection <-> checkboxes

        self.setup_layout()

    def setup_layout(self):
        layout = QVBoxLayout(self)

        # Tabs
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs)
        self.tab1 = QWidget()
        self.tabs.addTab(self.tab1, "Balloons Selected")
        tab_layout = QVBoxLayout(self.tab1)

        self.spinbox = QSpinBox()
        tab_layout.addWidget(self.spinbox)

        # Model + view
        self.table_model = BalloonTableModel(rows=12)
        self.table = DraggableTableView()
        self.table.setModel(self.table_model)

        # delegate to draw centered checkbox and handle clicks
        self.cb_delegate = CenteredCheckBoxDelegate(self.table)
        self.table.setItemDelegateForColumn(3, self.cb_delegate)

        # selection behavior
        self.table.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableView.SelectionMode.ExtendedSelection)

        # header sizing
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        header.setStretchLastSection(False)

        tab_layout.addWidget(self.table)

        # Buttons
        buttons_layout = QHBoxLayout()
        self.clear_selected = QPushButton("Clear Selections")
        self.clear_selected.clicked.connect(self.clear_selections)
        self.make_selected_a_subgroup = QPushButton("Subgroup Selected")
        self.make_selected_a_subgroup.clicked.connect(self.subgroup_balloons)
        buttons_layout.addStretch()
        buttons_layout.addWidget(self.make_selected_a_subgroup)
        buttons_layout.addWidget(self.clear_selected)
        tab_layout.addLayout(buttons_layout)

        # Connect signals for two-way syncing
        self.table.selectionModel().selectionChanged.connect(self._on_selection_changed)
        self.table_model.dataChanged.connect(self._on_model_data_changed)

    def _on_selection_changed(self, selected, deselected):
        """When selection changes, set checkboxes accordingly (one-way)."""
        if self._syncing:
            return
        self._syncing = True
        try:
            sel_rows = set(idx.row() for idx in self.table.selectionModel().selectedRows())
            for row in range(self.table_model.rowCount()):
                idx = self.table_model.index(row, 3)
                # update model only if needed
                desired = row in sel_rows
                current = self.table_model._data[row][3]
                if current != desired:
                    self.table_model.setData(idx, desired, Qt.ItemDataRole.EditRole)
        finally:
            self._syncing = False

    def _on_model_data_changed(self, topLeft, bottomRight, roles):
        """When model checkbox changes (user clicked checkbox), update selection."""
        if self._syncing:
            return
        self._syncing = True
        try:
            sel_model = self.table.selectionModel()
            # for each changed row, select/deselect that row
            for row in range(topLeft.row(), bottomRight.row() + 1):
                checked = self.table_model._data[row][3]
                idx0 = self.table_model.index(row, 0)
                idxRangeTop = self.table_model.index(row, 0)
                idxRangeBottom = self.table_model.index(row, self.table_model.columnCount() - 1)
                from PyQt6.QtCore import QItemSelection
                sel = QItemSelection(idxRangeTop, idxRangeBottom)
                if checked:
                    sel_model.select(sel, sel_model.SelectionFlag.Select | sel_model.SelectionFlag.Rows)
                else:
                    sel_model.select(sel, sel_model.SelectionFlag.Deselect | sel_model.SelectionFlag.Rows)
        finally:
            self._syncing = False

    def clear_selections(self):
        for row in range(self.table_model.rowCount()):
            idx = self.table_model.index(row, 3)
            self.table_model.setData(idx, False, Qt.ItemDataRole.EditRole)

    def subgroup_balloons(self):
        selected_ids = [row[0] for row in self.table_model._data if row[3]]
        print("Subgrouping balloons:", selected_ids)


# Example usage if run as standalone (uncomment to test):
if __name__ == "__main__":
    import sys
    app = QApplication(sys.argv)
    w = BalloonSubgroupWindow()
    w.show()
    sys.exit(app.exec())

