from PyQt5.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel, 
                           QPushButton, QMessageBox, QFrame)
from PyQt5.QtCore import Qt, QPropertyAnimation, QEasingCurve, QPoint

class ModernMessageBox(QDialog):
    """Boîte de dialogue moderne avec animation et effets visuels améliorés"""
    
    # Types de messages
    INFO = 0
    WARNING = 1
    CRITICAL = 2
    QUESTION = 3
    
    def __init__(self, parent=None, title="Message", text="", message_type=INFO):
        super().__init__(parent)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Dialog)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setModal(True)
        self.result_value = QMessageBox.Cancel
        
        # Variables pour gérer le déplacement de la fenêtre
        self.dragging = False
        self.drag_position = QPoint()
        
        # Configurer le type de message
        self.message_type = message_type
        self.setWindowTitle(title)
        
        # Créer et configurer l'interface
        self.setup_ui(title, text)
        
        # Ajouter l'animation d'apparition
        self.setup_animations()
        
    def setup_ui(self, title, text):
        """Configure l'interface utilisateur de la boîte de dialogue"""
        # Layout principal
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(20, 20, 20, 20)
        
        self.container = QFrame(self)
        self.container.setObjectName("dialogFrame")
        self.container.setFrameShape(QFrame.NoFrame)
        
        # Layout du conteneur
        container_layout = QVBoxLayout(self.container)
        container_layout.setContentsMargins(20, 18, 20, 18)
        container_layout.setSpacing(16)
        
        # Entête (titre et bouton fermer)
        header_layout = QHBoxLayout()
        
        title_label = QLabel(title)
        title_label.setObjectName("dialogTitle")
        title_label.setProperty("state", {self.WARNING: "warning", self.CRITICAL: "error"}.get(self.message_type, ""))
        
        # Espaceur
        header_layout.addWidget(title_label)
        header_layout.addStretch()
        
        container_layout.addLayout(header_layout)
        
        # Contenu (message)
        text_label = QLabel(text)
        text_label.setWordWrap(True)
        text_label.setTextFormat(Qt.PlainText)  # Peut contenir une réponse d'équipement
        text_label.setMinimumWidth(340)
        text_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        container_layout.addWidget(text_label)
        
        # Boutons
        button_layout = QHBoxLayout()
        button_layout.addStretch()
        
        # Boutons selon le type de message
        if self.message_type == self.QUESTION:
            # Bouton Oui
            yes_button = QPushButton("Oui")
            yes_button.setProperty("kind", "primary")
            yes_button.clicked.connect(self.accept_clicked)
            
            # Bouton Non
            no_button = QPushButton("Non")
            no_button.clicked.connect(self.reject_clicked)
            self.no_button = no_button
            
            button_layout.addWidget(yes_button)
            button_layout.addWidget(no_button)
        else:
            # Bouton OK
            ok_button = QPushButton("OK")
            ok_button.setProperty("kind", "primary")
            ok_button.clicked.connect(self.accept)
            
            button_layout.addWidget(ok_button)
        
        container_layout.addLayout(button_layout)
        
        main_layout.addWidget(self.container)
    
    def setup_animations(self):
        """Configure les animations d'apparition"""
        # Animation d'opacité
        self.opacity_animation = QPropertyAnimation(self, b"windowOpacity")
        self.opacity_animation.setDuration(150)
        self.opacity_animation.setStartValue(0)
        self.opacity_animation.setEndValue(1)
        self.opacity_animation.setEasingCurve(QEasingCurve.OutCubic)
        
    def showEvent(self, event):
        """Exécuté lors de l'affichage de la fenêtre"""
        super().showEvent(event)
        # Démarrer l'animation
        self.opacity_animation.start()
        
    def accept_clicked(self):
        """Réponse Oui/OK"""
        self.result_value = QMessageBox.Yes
        self.accept()
    
    def reject_clicked(self):
        """Réponse Non/Annuler"""
        self.result_value = QMessageBox.No
        self.reject()
    
    def mousePressEvent(self, event):
        """Capture l'événement de clic de souris pour permettre le déplacement"""
        if event.button() == Qt.LeftButton:
            # Vérifier si le clic est dans la zone de l'en-tête (partie supérieure de la fenêtre)
            # On considère que l'en-tête est en haut de la fenêtre, sur les ~40 premiers pixels
            if event.pos().y() < 40:
                self.dragging = True
                self.drag_position = event.globalPos() - self.frameGeometry().topLeft()
                event.accept()
    
    def mouseMoveEvent(self, event):
        """Déplace la fenêtre lorsque l'utilisateur fait glisser la souris"""
        if event.buttons() == Qt.LeftButton and self.dragging:
            self.move(event.globalPos() - self.drag_position)
            event.accept()
    
    def mouseReleaseEvent(self, event):
        """Arrête le déplacement de la fenêtre quand le bouton de la souris est relâché"""
        if event.button() == Qt.LeftButton:
            self.dragging = False
            event.accept()
    
    @classmethod
    def information(cls, parent, title, text, *_):
        """Affiche une boîte d'information et retourne le résultat"""
        dialog = cls(parent, title, text, cls.INFO)
        dialog.exec_()
        return dialog.result_value
    
    @classmethod
    def warning(cls, parent, title, text, *_):
        """Affiche une boîte d'avertissement et retourne le résultat"""
        dialog = cls(parent, title, text, cls.WARNING)
        dialog.exec_()
        return dialog.result_value
    
    @classmethod
    def critical(cls, parent, title, text, *_):
        """Affiche une boîte d'erreur critique et retourne le résultat"""
        dialog = cls(parent, title, text, cls.CRITICAL)
        dialog.exec_()
        return dialog.result_value
    
    @classmethod
    def question(cls, parent, title, text, _buttons=None, default=None):
        """Affiche une boîte de question et retourne le résultat
        
        Args:
            parent: Widget parent
            title: Titre de la boîte de dialogue
            text: Texte de la question
            _buttons: accepté comme par QMessageBox.question, toujours Oui/Non ici
            default: QMessageBox.No pour que Entrée réponde Non
            
        Returns:
            QMessageBox.Yes ou QMessageBox.No
        """
        dialog = cls(parent, title, text, cls.QUESTION)
        if default == QMessageBox.No:
            dialog.no_button.setDefault(True)
            dialog.no_button.setFocus()
        dialog.exec_()
        return dialog.result_value
