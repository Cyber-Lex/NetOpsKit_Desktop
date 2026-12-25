<div align="center">
  <img src="resources/logo/logo_netops.png" alt="Logo de NetOpsKit" width="240">
</div>

<h1 align="center">NetOpsKit : la boîte à outils de l'administrateur réseau</h1>

<p align="center"><i>Générer une configuration, l'injecter, la sauvegarder et surveiller le réseau, sans changer de fenêtre.</i></p>

<div align="center">
  <img src="https://img.shields.io/badge/Python-3.9+-3776AB?style=for-the-badge&logo=python&logoColor=white&labelColor=30363d" alt="Python 3.9 ou plus">
  <img src="https://img.shields.io/badge/Interface-PyQt5-41CD52?style=for-the-badge&logo=qt&logoColor=white&labelColor=30363d" alt="Interface PyQt5">
  <img src="https://img.shields.io/badge/Équipements-Cisco_·_Stormshield-1BA0D7?style=for-the-badge&labelColor=30363d" alt="Équipements Cisco et Stormshield">
  <a href="LICENSE.md"><img src="https://img.shields.io/badge/Licence-NC--PAY--ATTR_v1.0-orange?style=for-the-badge&labelColor=30363d" alt="Licence NC-PAY-ATTR v1.0"></a>
</div>

<br>

![Écran d'accueil de NetOpsKit](docs/images/accueil.png)

---

## Installation

**Prérequis** : Python 3.9 ou plus, et Git.

**macOS / Linux**

```bash
git clone https://github.com/Cyber-Lex/NetOpsKit_Desktop.git
cd NetOpsKit_Desktop
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python main.py
```

**Windows (PowerShell)**

```powershell
git clone https://github.com/Cyber-Lex/NetOpsKit_Desktop.git
cd NetOpsKit_Desktop
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python main.py
```

> Les serveurs TFTP (port 69) et Syslog (port 514) peuvent demander des droits administrateur. Le port se change dans leur écran.

---

## Les outils

| Outil | À quoi il sert |
|-------|----------------|
| **SSH** | Se connecter à un équipement et y injecter un fichier de configuration, avec suivi de chaque commande |
| **Console** | La même injection par le port série |
| **Base** | Générer la configuration initiale d'un équipement Cisco : comptes, SSH, bannière, durcissement |
| **Switch** | Générer la configuration d'un Catalyst : VLAN, affectation des ports, options avancées |
| **CME** | Générer une configuration de téléphonie Cisco CME, firmwares des téléphones compris |
| **Stormshield** | Préparer la configuration d'un pare-feu SN et l'envoyer par le port série |
| **Maintenance** | Sauvegarder ou réinitialiser plusieurs équipements, et planifier les sauvegardes |
| **Mise à jour** | Détecter la version IOS, copier une nouvelle image par TFTP, puis redémarrer |
| **TFTP** | Serveur TFTP intégré, avec suivi des transferts |
| **Syslog** | Serveur syslog : filtres, statistiques, journaux par équipement, export |
| **Supervision** | Carte du réseau, scan d'un sous-réseau et état des équipements par ping |

### Générer une configuration

![Générateur de configuration de base](docs/images/generateur.png)

### Superviser le réseau

![Carte de supervision](docs/images/supervision.png)

---

## Pourquoi NetOpsKit ?

**Une injection qui attend l'équipement.** Chaque commande part quand le prompt est revenu. Les refus d'IOS sont signalés avec la ligne en cause, et les bannières ou certificats sont envoyés d'un bloc.

**Des sauvegardes complètes ou rien.** Une configuration reçue incomplète n'est pas enregistrée.

**Une mise à jour prudente.** La configuration de démarrage n'est modifiée qu'une fois l'image copiée en entier.

**Rien à installer à côté.** Les serveurs TFTP et Syslog sont inclus.

---

## Architecture

Les écrans ne parlent pas au réseau : ils passent par `services/`, qui ne contient aucun widget.

```mermaid
flowchart LR
    main[main.py] --> ui[ui/<br>fenêtre et widgets communs]
    ui --> views[views/<br>un écran par outil]
    views --> services[services/<br>traitements réseau]
    services --> net[(Équipements<br>SSH · série · TFTP · syslog)]
```

```text
NetOpsKit_Desktop/
├── main.py             Point d'entrée
├── services/           Traitements réseau, sans interface
│   ├── config_injection.py   Injection par SSH ou console
│   ├── ios_update.py         Mise à jour IOS
│   ├── maintenance.py        Sauvegarde, réinitialisation, planification
│   ├── network_scan.py       Ping et scan
│   ├── stormshield.py        Envoi de commandes par le port série
│   ├── syslog_server.py      Serveur syslog
│   └── tftp_server.py        Serveur TFTP
├── views/              Un écran par outil
├── ui/                 Fenêtre principale, boîtes de dialogue, widgets communs
├── utils/              Chemins et thème
├── resources/          Logo, icônes, feuille de style
├── tests/              Tests, avec de faux équipements
└── compileur.py        Compilation Windows
```

L'application crée `data/` (carte, tâches planifiées) et `logs/` à côté d'elle. Git les ignore.

---

## Sécurité

- Les mots de passe des tâches planifiées vont dans le coffre-fort du système (`keyring`), jamais dans un fichier du projet.
- **Une configuration générée contient ses secrets en clair.** Ne la publiez pas et ne la laissez pas traîner.
- La clé SSH d'un équipement inconnu est acceptée sans vérification. Utilisez l'outil depuis un réseau d'administration de confiance.
- TFTP et syslog ne sont ni chiffrés ni authentifiés. Arrêtez les serveurs après usage.

---

## Développement

Lancer les tests, sans équipement réel ni écran :

```bash
QT_QPA_PLATFORM=offscreen python -m unittest discover tests
```

Compiler l'exécutable, sous Windows :

```powershell
python compileur.py   # Produit dist/NetOpsKit.exe
```

---

## Avertissement

La réinitialisation efface la configuration de l'équipement, et la mise à jour IOS le redémarre. N'utilisez NetOpsKit que sur des équipements que vous êtes autorisé à administrer, et testez d'abord hors production. L'auteur n'est pas responsable des dommages liés à son usage.

---

## Licence

© 2025-2026 CyberLex. Projet distribué sous licence [NC-PAY-ATTR v1.0](LICENSE.md) :

- l'usage non commercial est gratuit, avec attribution obligatoire ;
- tout usage commercial ou professionnel demande une licence payante.

Contact : [project-github@proton.me](mailto:project-github@proton.me)

---

## Remerciements

[PyQt5](https://www.riverbankcomputing.com/software/pyqt/) · [Paramiko](https://www.paramiko.org/) · [Jinja](https://jinja.palletsprojects.com/) · [pySerial](https://github.com/pyserial/pyserial) · [keyring](https://github.com/jaraco/keyring) · [Feather Icons](https://feathericons.com/) (icônes « CME » et « Maintenance », licence MIT)

Cisco et Stormshield sont des marques de leurs propriétaires. Ce projet ne leur est pas affilié.
