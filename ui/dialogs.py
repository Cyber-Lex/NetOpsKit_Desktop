from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QDialog, QHBoxLayout, QLabel, QMessageBox, QVBoxLayout

from ui.widgets import button


class DragMixin:
    """Déplace la fenêtre à la souris, faute de barre de titre système"""
    grab_offset = None

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.grab_offset = event.globalPos() - self.window().pos()

    def mouseMoveEvent(self, event):
        if self.grab_offset is not None and event.buttons() == Qt.LeftButton and not self.window().isMaximized():
            self.window().move(event.globalPos() - self.grab_offset)

    def mouseReleaseEvent(self, event):
        self.grab_offset = None


class FramelessDialog(DragMixin, QDialog):
    def __init__(self, parent, title, state=""):
        super().__init__(parent, Qt.FramelessWindowHint | Qt.Dialog)
        self.setObjectName("dialogFrame")
        self.setWindowTitle(title)
        self.setModal(True)
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(22, 18, 22, 18)
        self.body.setSpacing(16)
        heading = QLabel(title)
        heading.setObjectName("dialogTitle")
        heading.setProperty("state", state)
        self.body.addWidget(heading)


class MessageBox(FramelessDialog):
    """Remplace les boîtes QMessageBox.information, warning, critical et question"""
    def __init__(self, parent, title, text, state="", question=False, default=None):
        super().__init__(parent, title, state)
        self.answer = QMessageBox.Cancel
        message = QLabel(text)
        message.setWordWrap(True)
        message.setTextFormat(Qt.PlainText)  # Peut contenir une réponse d'équipement
        message.setMinimumWidth(340)
        message.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.body.addWidget(message)
        actions = QHBoxLayout()
        actions.addStretch()
        choices = (("Oui", QMessageBox.Yes), ("Non", QMessageBox.No)) if question else (("OK", QMessageBox.Ok),)
        for label, answer in choices:
            choice = button(label, lambda answer=answer: self.reply(answer), None if answer == QMessageBox.No else "primary")
            actions.addWidget(choice)
            if answer == default:
                chosen = choice
        self.body.addLayout(actions)
        if default:  # Sans effet tant que le bouton n'est pas rattaché à la boîte
            chosen.setDefault(True)
            chosen.setFocus()

    def reply(self, answer):
        self.answer = answer
        self.accept()

    @classmethod
    def show_box(cls, *args, **options):
        box = cls(*args, **options)
        box.exec_()
        return box.answer

    @classmethod
    def information(cls, parent, title, text, *_):
        return cls.show_box(parent, title, text)

    @classmethod
    def warning(cls, parent, title, text, *_):
        return cls.show_box(parent, title, text, "warning")

    @classmethod
    def critical(cls, parent, title, text, *_):
        return cls.show_box(parent, title, text, "error")

    @classmethod
    def question(cls, parent, title, text, _buttons=None, default=None):
        """Toujours Oui/Non ; avec default=QMessageBox.No, Entrée répond Non"""
        return cls.show_box(parent, title, text, question=True, default=default)


def replace_system_dialogs():
    for name in ("information", "warning", "critical", "question"):
        setattr(QMessageBox, name, getattr(MessageBox, name))
