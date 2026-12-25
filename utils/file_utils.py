import os
import sys

FROZEN = getattr(sys, "frozen", False)
PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def get_resource_path(relative_path):
    """Chemin d'une ressource, dans le projet ou dans l'exécutable compilé"""
    return os.path.join(sys._MEIPASS if FROZEN else PROJECT, relative_path)


def get_data_path(name):
    """Chemin d'un fichier de données : dossier « data » à côté de l'exécutable ou du projet"""
    data_dir = os.path.join(os.path.dirname(sys.executable) if FROZEN else PROJECT, "data")
    os.makedirs(data_dir, exist_ok=True)
    return os.path.join(data_dir, name)
