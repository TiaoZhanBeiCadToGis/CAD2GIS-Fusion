"""Native chat presentation; message content cannot load files or remote media."""
from html import escape
import re

from qgis.PyQt.QtCore import Qt, QTimer, pyqtSignal
from qgis.PyQt.QtGui import QTextCursor, QTextDocument, QTextOption, QTextBlockFormat
from qgis.PyQt.QtWidgets import (QPlainTextEdit, QTextBrowser, QScrollArea,
    QFrame, QWidget, QLabel, QHBoxLayout, QVBoxLayout, QSizePolicy)


class _MessageDocument(QTextDocument):
    def loadResource(self, kind, url):
        return None


class _MessageText(QTextBrowser):
    """Rich text grows with its document; the conversation owns scrolling."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setDocument(_MessageDocument(self))
        self.setOpenLinks(False)
        self.setOpenExternalLinks(False)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setWordWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        self.setFrameShape(QFrame.NoFrame)
        self.setStyleSheet('QTextBrowser { background: transparent; border: 0; padding: 0; color: #142a33; }')
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.document().setDocumentMargin(0)
        self.document().documentLayout().documentSizeChanged.connect(self._fit)
        self.document().setDefaultStyleSheet(
            'p { margin-top: 0; margin-bottom: 8px; }'
            'h1,h2,h3,h4 { font-size: 16px; margin-top: 12px; margin-bottom: 8px; }'
            'pre { white-space: pre-wrap; }'
            'a { color: #176a64; text-decoration: underline; }')

    def _fit(self, *_):
        height = max(28, int(self.document().size().height() + 6))
        if self.height() != height:
            self.setFixedHeight(height)
        bubble = self.parentWidget()
        if (bubble is not None and bubble.objectName() == 'FiberWeaveMessageBubble'
                and bubble.layout().indexOf(self) >= 0):
            layout = bubble.layout()
            label = layout.itemAt(0).widget()
            margins = layout.contentsMargins()
            natural = height + label.sizeHint().height() + layout.spacing() + margins.top() + margins.bottom()
            # QTextBrowser height settles after wrapping. Do not let QVBoxLayout
            # retain its earlier tall estimate and distribute it into the label.
            bubble.setFixedHeight(natural)
            bubble.parentWidget().setFixedHeight(natural)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.document().setTextWidth(max(20, self.viewport().width()))
        self._fit()


class ChatTranscript(QScrollArea):
    """Native rounded bubbles, selectable Markdown and one shared scrollbar."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('FiberWeaveChatTranscript')
        self.setAccessibleName('聊天记录')
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.body = QWidget()
        self.body.setObjectName('FiberWeaveConversation')
        self.body.setStyleSheet('QWidget#FiberWeaveConversation { background: #f8fafb; }')
        self.column = QVBoxLayout(self.body)
        self.column.setContentsMargins(0, 4, 4, 8)
        self.column.setSpacing(16)
        self.column.setAlignment(Qt.AlignTop)
        self.setWidget(self.body)
        self._follow_tail = True
        self._pending_tail = False
        self._messages = []
        self.verticalScrollBar().valueChanged.connect(self._scroll_changed)
        self.verticalScrollBar().rangeChanged.connect(self._range_changed)
        self._message_count = 0
        self.reset()

    def clear(self):
        while self.column.count():
            item = self.column.takeAt(0)
            if item.widget():
                item.widget().hide()
                item.widget().deleteLater()
        self._messages = []
        self._message_count = 0

    def toPlainText(self):
        return '\n\n'.join(name + '\n' + browser.toPlainText()
                           for name, browser in self._messages)

    def reset(self):
        self.clear()
        self._follow_tail = True
        empty = QLabel('有什么想问的？\n\n可以直接提问，也可以让我查找对象、审查图纸或比较设计方案。')
        empty.setWordWrap(True)
        empty.setStyleSheet('color: #52666e; padding: 18px 4px; background: transparent;')
        self.column.addWidget(empty)

    def _scroll_changed(self, value):
        if not self._pending_tail:
            self._follow_tail = value >= self.verticalScrollBar().maximum() - 24

    def _range_changed(self, _minimum, maximum):
        if self._follow_tail:
            self.verticalScrollBar().setValue(maximum)

    def append_message(self, role, text):
        scrollbar = self.verticalScrollBar()
        at_bottom = scrollbar.value() >= scrollbar.maximum() - 24
        previous = scrollbar.value()
        if not self._message_count:
            self.clear()
        self._message_count += 1
        is_user = role == '你'
        row = QWidget()
        row.setStyleSheet('background: transparent;')
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        if is_user:
            layout.addSpacing(36)
        bubble = QFrame()
        bubble.setObjectName('FiberWeaveMessageBubble')
        bubble.setStyleSheet('QFrame#FiberWeaveMessageBubble { background: %s; border: 0; border-radius: 16px; }' %
                            ('#e5eef0' if is_user else '#ffffff'))
        content = QVBoxLayout(bubble)
        content.setContentsMargins(14, 12, 14, 12)
        content.setSpacing(6)
        name = 'FiberWeave' if role == 'Agent' else role
        label = QLabel(name)
        label.setStyleSheet('font-size: 12px; color: #52666e; background: transparent;')
        label.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        content.addWidget(label)
        browser = _MessageText(bubble)
        browser.ensurePolished()
        browser.document().setDefaultFont(browser.font())
        if role == 'Agent':
            # Markdown is useful for answers, but raw HTML remains literal.
            text = re.sub(r'!\[([^\]]*)\]\([^\n]*?\)', r'[图片：\1]', text)
            features = QTextDocument.MarkdownFeatures(
                QTextDocument.MarkdownDialectGitHub | QTextDocument.MarkdownNoHTML)
            browser.document().setMarkdown(text, features)
        else:
            browser.setPlainText(text)
        cursor = QTextCursor(browser.document())
        cursor.select(QTextCursor.Document)
        paragraph = QTextBlockFormat()
        paragraph.setLineHeight(140, QTextBlockFormat.ProportionalHeight)
        paragraph.setBottomMargin(7)
        cursor.mergeBlockFormat(paragraph)
        content.addWidget(browser)
        layout.addWidget(bubble, 1)
        if not is_user:
            layout.addSpacing(8)
        self.column.addWidget(row)
        browser._fit()
        self._messages.append((name, browser))
        self._follow_tail = at_bottom or is_user
        self._pending_tail = self._follow_tail
        def settle():
            scrollbar.setValue(scrollbar.maximum() if at_bottom or is_user else previous)
            self._pending_tail = False
        QTimer.singleShot(30, settle)


class ChatInput(QPlainTextEdit):
    submitted = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('FiberWeaveChatInput')
        self.setAccessibleName('消息输入框')
        self.setPlaceholderText('发消息给 FiberWeave…')
        self.setFixedHeight(76)
        self.textChanged.connect(self._resize_composer)
        self._composing = False

    def _resize_composer(self):
        lines = min(self.document().blockCount() + 1, 5)
        self.setFixedHeight(max(76, min(136, self.fontMetrics().lineSpacing() * lines + 20)))

    def inputMethodEvent(self, event):
        self._composing = bool(event.preeditString())
        super().inputMethodEvent(event)

    def keyPressEvent(self, event):
        if (event.key() in (Qt.Key_Return, Qt.Key_Enter)
                and not event.modifiers() & (Qt.ShiftModifier | Qt.ControlModifier | Qt.AltModifier)
                and not self._composing):
            self.submitted.emit()
            event.accept()
            return
        super().keyPressEvent(event)
