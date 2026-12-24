import datetime
from PyQt5.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QFrame, 
                           QSizePolicy, QDesktopWidget, QApplication,
                           QMessageBox)
from PyQt5.QtGui import QPainter, QColor
from PyQt5.QtCore import Qt, QPoint, QSettings, QPropertyAnimation, QEasingCurve, QTime, QTimer
from ui.custom_titlebar import CustomTitleBar
from ui.modern_dialogs import ModernMessageBox
from ui_main import ConfigGeneratorWindow

class MainWindow(QWidget):
    """Fenêtre principale améliorée avec fonctionnalités supplémentaires et effets visuels améliorés"""
    
    def __init__(self):
        super().__init__()
        # Constantes pour le redimensionnement
        self.RESIZE_BORDER = 8  # Zone de redimensionnement légèrement plus large
        self.resizing = False
        self.resize_edge = None
        self.resize_cursor_active = False
        self.resize_start_pos = QPoint(0, 0)
        self.resize_start_geometry = self.geometry()
        
        # Optimisations des attributs de fenêtre
        self.setAttribute(Qt.WA_DontCreateNativeAncestors)
        self.setAttribute(Qt.WA_StyledBackground)
        
        # Initialisation du gestionnaire de sécurité sans gestion de licence
        self.security_manager = None  # Suppression de la gestion de licence
        self.init_ui()

        # Désactiver les mises à jour pendant l'initialisation
        self.setUpdatesEnabled(False)
        self.load_settings()
        
        self.setup_animations()
        # Réactiver les mises à jour
        self.setUpdatesEnabled(True)
        
        # Utiliser un timer pour adapter la taille après initialisation complète
        QTimer.singleShot(100, self.delayed_size_adaptation)
        QTimer.singleShot(200, self.show_welcome_message)

    def delayed_size_adaptation(self):
        """Ajuste la taille et position de la fenêtre après l'initialisation"""
        if not self.isMaximized() and not self.isFullScreen():
            self.adapt_to_screen_fullscreen()

    def setup_animations(self):
        """Configure les animations pour la fenêtre principale"""
        # Animation de fondu pour l'apparition
        self.setWindowOpacity(0.0)  # Commencer invisible
        
        self.fade_in = QPropertyAnimation(self, b"windowOpacity")
        self.fade_in.setDuration(250)
        self.fade_in.setStartValue(0.0)
        self.fade_in.setEndValue(1.0)
        self.fade_in.setEasingCurve(QEasingCurve.OutCubic)
        
        # Exécuter l'animation d'apparition avec un délai
        QTimer.singleShot(100, self.fade_in.start)
        
    def init_ui(self):
        """Initialise l'interface utilisateur avec une mise en page responsive et des effets visuels améliorés"""
        # Configuration de base de la fenêtre
        self.setWindowFlag(Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)  # Permet les coins arrondis
        self.setMinimumSize(800, 600)
        
        # Mise en page principale sans marge pour l'ombre
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)
        
        # Conteneur principal sans bordure
        self.container = QFrame()
        self.container.setObjectName("mainContainer")
        self.container.setFrameShape(QFrame.NoFrame)
        self.container.setStyleSheet(""" 
            #mainContainer {
                background-color: #2c3e50;
                border-radius: 8px;
            }
        """)
        
        # Layout du conteneur
        container_layout = QVBoxLayout(self.container)
        container_layout.setContentsMargins(0, 0, 0, 0)
        container_layout.setSpacing(0)
        
        # Barre de titre personnalisée
        self.title_bar = CustomTitleBar(self)
        container_layout.addWidget(self.title_bar)
        
        # Contenu principal
        self.content_widget = QWidget()
        self.content_layout = QVBoxLayout(self.content_widget)
        self.content_layout.setContentsMargins(0, 0, 0, 0)
        
        # Créer et configurer le widget principal
        self.content = ConfigGeneratorWindow()
        self.content.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        
        # Ajouter le contenu au layout
        self.content_layout.addWidget(self.content)
        container_layout.addWidget(self.content_widget, 1)
        
        # Ajouter le conteneur au layout principal
        main_layout.addWidget(self.container)

    def update_status(self, message=None):
        """Méthode conservée pour compatibilité"""
        pass
        
    def show_welcome_message(self):
        """Affiche un message de bienvenue moderne"""
        pass
        
    def load_settings(self):
        """Charge les paramètres enregistrés"""
        settings = QSettings("VotreEntreprise", "GenerateurConfiguration")
        geometry = settings.value("geometry")
        state = settings.value("windowState")
        
        if geometry:
            self.restoreGeometry(geometry)
        if state:
            is_maximized = bool(int(state))
            if is_maximized:
                self.showMaximized()
                self.title_bar.maximize_button.button_type = "restore"
                self.title_bar.maximize_button.update()
                
    def adapt_to_screen_fullscreen(self):
        """Adapte la fenêtre en plein écran en respectant la barre des tâches"""
        desktop = QDesktopWidget()
        available_geometry = desktop.availableGeometry()  # Obtient la géométrie sans la barre des tâches
        self.setGeometry(available_geometry)
        self.showMaximized()
        
    def save_settings(self):
        """Enregistre les paramètres"""
        settings = QSettings("VotreEntreprise", "GenerateurConfiguration")
        settings.setValue("geometry", self.saveGeometry())
        settings.setValue("windowState", int(self.isMaximized()))
        
    def closeEvent(self, event):
        """Gère l'événement de fermeture avec confirmation et nettoyage"""
        # Utiliser la boîte de dialogue moderne
        reply = ModernMessageBox.question(
            self, 
            'Confirmation de fermeture',
            'Êtes-vous sûr de vouloir quitter l\'application?'
        )
        
        if reply == QMessageBox.Yes:
            # Animation de fermeture
            self.fade_out = QPropertyAnimation(self, b"windowOpacity")
            self.fade_out.setDuration(200)
            self.fade_out.setStartValue(1.0)
            self.fade_out.setEndValue(0.0)
            self.fade_out.setEasingCurve(QEasingCurve.OutCubic)
            self.fade_out.finished.connect(lambda: self._finish_close(event))
            self.fade_out.start()
            event.ignore()  # On ignorera l'événement jusqu'à la fin de l'animation
        else:
            event.ignore()
    
    def _finish_close(self, event):
        """Termine proprement la fermeture après l'animation"""
        # Suppression de la gestion de la licence
        # self.security_manager.cleanup()  # Cette ligne n'est plus nécessaire
        self.save_settings()
        QApplication.instance().quit()
            
    def resizeEvent(self, event):
        """Gère le redimensionnement de la fenêtre"""
        super().resizeEvent(event)
        
        # Mise à jour des styles pour les coins arrondis quand maximisé
        if self.isMaximized():
            self.container.setStyleSheet(""" 
                #mainContainer {
                    background-color: #2c3e50;
                    border-radius: 0px;
                }
            """)
            self.title_bar.setStyleSheet(""" 
                CustomTitleBar {
                    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                           stop:0 #1a2530, stop:1 #2c3e50);
                    border-top-left-radius: 0px;
                    border-top-right-radius: 0px;
                    border-bottom: 1px solid #3498db;
                }
            """)
        else:
            self.container.setStyleSheet(""" 
                #mainContainer {
                    background-color: #2c3e50;
                    border-radius: 8px;
                }
            """)
            self.title_bar.setStyleSheet(""" 
                CustomTitleBar {
                    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                           stop:0 #1a2530, stop:1 #2c3e50);
                    border-top-left-radius: 8px;
                    border-top-right-radius: 8px;
                    border-bottom: 1px solid #3498db;
                }
            """)
        
        # Assurez-vous que le contenu s'adapte correctement après un court délai
        QTimer.singleShot(10, self.update_content_geometry)
    
    def update_content_geometry(self):
        """Mise à jour de la géométrie du contenu avec délai pour éviter les problèmes de timing"""
        if hasattr(self, 'content') and hasattr(self, 'container') and hasattr(self, 'title_bar'):
            content_height = max(0, self.container.height() - self.title_bar.height())
            self.content.setGeometry(0, 0, self.container.width(), content_height)
