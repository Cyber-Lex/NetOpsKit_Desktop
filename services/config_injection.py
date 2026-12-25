"""Envoi d'une configuration Cisco, par SSH ou par la console"""
import re
import time

import paramiko
from PyQt5.QtCore import QThread, pyqtSignal

# IOS signale un refus par une ligne commençant par « % »
CISCO_ERROR = re.compile(r"^% ?(?:Invalid|Incomplete|Ambiguous|Unknown|Unrecognized|Cannot|Error|Bad)", re.MULTILINE)
# Une ligne réduite au prompt : l'équipement attend la suite. Un message de journal peut y être collé
PROMPT = re.compile(r"^[ \b]*\w[\w.\-/:@~]*(\([^)\n]*\))?[>#](?=[ \t]*$|\*\w|%)", re.MULTILINE)
# Fin de sortie qui attend une réponse au lieu d'un prompt
QUESTION = re.compile(r"(--More--|Press RETURN[^\n]*|\[(?:confirm|yes/no|y/n)\]|\[[^\]\n]*\] ?[?:]|\([yY]/[nN]\) ?[?:]?|[Pp]assword:)\s*$", re.IGNORECASE)
CONFIGURE = re.compile(r"\s*conf\w*\s+t", re.IGNORECASE)
RISKY = re.compile(r"\s*(?:do\s+)?(?:reload|erase|delete|format|write\s+erase|wr\s+erase)\b", re.IGNORECASE)


def read_config_file(path):
    """Lit un fichier de configuration en UTF-8 ou, à défaut, dans l'encodage courant de Windows"""
    with open(path, "rb") as f:
        data = f.read()
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def split_config(config):
    """Découpe en [(numéro de ligne, [lignes])] ; une bannière ou un certificat reste d'un seul bloc"""
    lines = config.splitlines()
    blocks, i = [], 0
    while i < len(lines):
        start, line = i, lines[i]
        i += 1
        # Commentaires, et en-têtes d'un « show running-config » copié
        if not line.strip() or re.match(r"\s*!|Building configuration|Current configuration\s*:", line):
            continue
        banner = re.match(r"\s*banner\s+(?:(?:motd|login|exec|incoming|slip-ppp|prompt-timeout)\s+)?(\S.*)", line)
        end = None
        if banner:
            text = banner.group(1)
            # « ^C » copié d'un show run, sinon le premier caractère sert de délimiteur
            following = text[2:] + "\n".join(lines[i:])
            mark = "^C" if text.startswith("^C") and "^C" in following else text[0]
            if mark not in text[len(mark):]:
                end = lambda candidate: mark in candidate
        elif re.match(r"\s*certificate\s+(?:self-signed|ca|[0-9A-Fa-f]+)\b", line):
            end = lambda candidate: candidate.strip() == "quit"
        if end:
            while i < len(lines) and not end(lines[i]):
                i += 1
            if i == len(lines):
                raise ValueError(f"ligne {start + 1} : le bloc « {line.strip()} » n'a pas de fin")
            i += 1
        blocks.append((start + 1, lines[start:i]))
    return blocks


class ConfigInjector(QThread):
    """Envoie une commande, attend que l'équipement soit prêt, puis envoie la suivante.

    Les classes filles fournissent open(), read(), write() et close().
    """
    line_injected = pyqtSignal(str, str)  # type, message
    injection_complete = pyqtSignal(bool, str)
    progress_update = pyqtSignal(int, int)

    EOL = "\n"
    SILENCE = 120        # Secondes sans rien recevoir avant d'abandonner (une clé RSA est longue à générer)
    PROMPT_TIMEOUT = 5   # Attente du premier prompt
    ECHO_TIMEOUT = 2     # Attente de l'écho d'une ligne de bannière
    QUESTION_DELAY = 0.3 # Une question n'en est une que si rien ne suit
    ECHO_DELAY = 1       # Prompt sans écho de la commande : accepté seulement après ce silence

    def __init__(self, config):
        super().__init__()
        self.config = config
        self.running = True
        self.configuring = False  # Dernier prompt vu en mode configuration ?

    def open(self):
        pass

    def close(self):
        pass

    def stop(self):
        self.running = False

    def run(self):
        number, sent = 0, 0
        try:
            blocks = split_config(self.config)
            total = sum(len(lines) for _, lines in blocks)
            if not blocks:
                raise ValueError("aucune commande dans cette configuration")
            self.open()
            self.synchronize()
            has_configure = any(CONFIGURE.match(lines[0]) for _, lines in blocks)
            if has_configure and self.configuring:
                self.execute(["end"])  # « conf t » est refusé en mode configuration
            if not self.configuring:
                for command in ("terminal length 0", "terminal width 0"):  # Ni pause, ni longues lignes coupées
                    self.execute([command])
            if not has_configure and not self.configuring:
                self.line_injected.emit("info", "Ajout automatique de « configure terminal »")
                self.enter_configuration("configure terminal")

            refused, skip = [], False
            for index, (number, lines) in enumerate(blocks):
                if skip:  # Déjà envoyée comme réponse à une question
                    skip = False
                else:
                    following = blocks[index + 1][1][0].strip() if index + 1 < len(blocks) else ""
                    self.line_injected.emit("command", "\n".join(lines))
                    if CONFIGURE.match(lines[0]):
                        output = self.enter_configuration(lines[0])
                    else:
                        last = index == len(blocks) - 1
                        output, skip = self.execute(lines, following, closing=last)
                    if CISCO_ERROR.search(output):
                        refused.append(f"ligne {number} : {lines[0].strip()}")
                        self.line_injected.emit("error", f"Commande refusée par l'équipement, {refused[-1]}")
                sent += len(lines)
                self.progress_update.emit(sent, total)

            if self.configuring:
                self.execute(["end"])
            if refused:
                shown = "\n".join(refused[:10]) + (f"\n… et {len(refused) - 10} autre(s)" if len(refused) > 10 else "")
                self.injection_complete.emit(False, f"Injection terminée, mais {len(refused)} commande(s) refusée(s) :\n{shown}")
            else:
                self.injection_complete.emit(True, f"Configuration injectée avec succès ({total} lignes).")
        except InterruptedError:
            self.injection_complete.emit(False, f"Injection interrompue par l'utilisateur après {sent} ligne(s).")
        except Exception as e:
            where = f" à la ligne {number}" if number else ""
            self.injection_complete.emit(False, f"Injection arrêtée{where} : {e}\n{sent} ligne(s) envoyée(s) avant l'arrêt.")
        finally:
            self.close()

    def synchronize(self):
        """Attend le premier prompt"""
        for _ in range(3):
            self.write(self.EOL)
            try:
                self.wait_ready([""], self.PROMPT_TIMEOUT)
                QThread.msleep(500)  # Le message d'accueil et la touche Entrée donnent chacun un prompt
                return
            except TimeoutError:
                continue
        raise TimeoutError("l'équipement n'affiche pas de prompt. Vérifiez la connexion et l'authentification")

    def enter_configuration(self, command):
        output, _ = self.execute([command])
        if not self.configuring:
            raise PermissionError("mode configuration refusé. Le compte doit arriver en mode privilégié (prompt « # »)")
        return output

    def execute(self, lines, following="", closing=False):
        """Envoie une commande et attend la fin de son traitement ; renvoie (sortie, ligne suivante consommée)"""
        while self.read():  # Un reste de sortie ferait croire que la commande est déjà finie
            pass
        for line in lines[:-1]:  # Pas de prompt à l'intérieur d'une bannière : attendre l'écho de chaque ligne
            self.write(line + self.EOL)
            self.wait_echo()
        self.write(lines[-1] + self.EOL)
        try:
            return self.wait_ready(lines, self.SILENCE, following)
        except ConnectionError:
            if closing and lines[0].strip() in ("exit", "logout", "quit"):
                self.configuring = False
                return "", False
            raise

    def receive(self):
        """Texte reçu, ou chaîne vide après une courte pause"""
        if not self.running:
            raise InterruptedError
        data = self.read()
        if not data:
            QThread.msleep(5)
        return data

    def wait_echo(self):
        deadline = time.monotonic() + self.ECHO_TIMEOUT
        while time.monotonic() < deadline:
            if "\n" in self.receive():
                return

    def wait_ready(self, lines, silence, following=""):
        output = shown = answered = ""
        echo = lines[-1].strip()[:20]
        prompts = []
        used = False
        last_data = time.monotonic()
        while True:
            data = self.receive()
            if data:
                output += data.replace("\r", "")
                last_data = time.monotonic()
                # Tout ce qui précède la fin de l'écho date d'avant la commande
                echoed = output.find(echo)
                answered = output[max(0, echoed):].partition("\n")[2]
                prompts = list(PROMPT.finditer(answered))
            quiet = time.monotonic() - last_data
            question = QUESTION.search(answered) if quiet > self.QUESTION_DELAY else None
            if prompts and (echoed >= 0 or quiet > self.ECHO_DELAY):
                self.configuring = "(conf" in prompts[-1].group()
                shown += answered
                break
            if question:
                shown += answered
                reply, used = self.reply_to(lines[0], answered, "" if used else following)
                self.line_injected.emit("info", f"{answered.strip().splitlines()[-1]} → {reply.strip() or 'Entrée'}")
                self.write(reply)
                # Après « --More-- », la suite arrive sans retour à la ligne
                output = "\n" if "--more--" in question.group().lower() else ""
                answered, echo = "", reply.strip()
                last_data = time.monotonic()
            elif quiet > silence:
                raise TimeoutError(f"pas de réponse de l'équipement depuis {silence} s")
        extra = PROMPT.sub("", shown).strip()
        if extra:
            self.line_injected.emit("response", extra[:500] + ("… (tronqué)" if len(extra) > 500 else ""))
        return shown, used

    def reply_to(self, command, output, following):
        """Renvoie (réponse, ligne suivante consommée)"""
        end = output.rstrip().lower()
        if end.endswith("--more--"):
            return " ", False
        if end.endswith("password:"):
            raise PermissionError("l'équipement demande un mot de passe. Connectez-vous avec un compte en mode privilégié (prompt « # »)")
        # La réponse peut être prévue dans le fichier
        if re.fullmatch(r"y|yes|n|no|\d+", following, re.IGNORECASE):
            return following + self.EOL, True
        if "initial configuration dialog" in end:
            return "no" + self.EOL, False
        if RISKY.match(command):
            self.write("\x03")  # Ctrl-C : ne pas laisser la question ouverte sur la console
            raise PermissionError(f"« {command.strip()} » demande une confirmation, à faire vous-même sur l'équipement")
        if "how many bits" in end:
            return "2048" + self.EOL, False
        if re.search(r"yes/no|y/n", end[-20:]):
            return "yes" + self.EOL, False
        return self.EOL, False


class SSHConnectThread(QThread):
    """Connexion hors du thread de l'interface, qui se figeait jusqu'à 15 s"""
    connected = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, host, port, username, password):
        super().__init__()
        self.args = dict(hostname=host, port=port, username=username, password=password,
                         timeout=5, banner_timeout=5, auth_timeout=10)

    def run(self):
        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        try:
            client.connect(**self.args)
            self.connected.emit(client)
        except Exception as e:
            client.close()
            self.failed.emit(str(e))


class SSHConfigInjectionThread(ConfigInjector):
    def __init__(self, ssh_client, config):
        super().__init__(config)
        self.ssh_client = ssh_client
        self.shell = None

    def open(self):
        self.shell = self.ssh_client.invoke_shell(width=511)  # Une ligne plus large que l'écran reviendrait coupée
        self.shell.settimeout(30)

    def read(self):
        if self.shell.recv_ready():
            return self.shell.recv(65535).decode(errors="ignore")
        if self.shell.closed or self.shell.eof_received:
            raise ConnectionError("connexion SSH coupée par l'équipement")
        return ""

    def write(self, text):
        self.shell.sendall(text.encode())

    def close(self):
        if self.shell:
            self.shell.close()


class ConfigInjectionThread(ConfigInjector):
    EOL = "\r"  # « \r\n » compterait pour deux validations et ferait revenir deux prompts

    def __init__(self, serial_connection, config):
        super().__init__(config)
        self.serial_connection = serial_connection

    def read(self):
        return self.serial_connection.read(self.serial_connection.in_waiting).decode(errors="ignore")

    def write(self, text):
        self.serial_connection.write(text.encode())
