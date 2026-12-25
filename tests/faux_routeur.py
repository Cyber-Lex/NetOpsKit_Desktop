"""Routeur Cisco simulé : lent, interactif, et qui perd les caractères reçus en trop pendant qu'il travaille"""
import re
import time


class FauxRouteur:
    BUFFER = 128  # Caractères gardés pendant une commande ; le reste est perdu, comme sur une vraie console

    def __init__(self, mode="#", slow=(), busy=0.0002, question=None):
        self.mode, self.slow, self.busy, self.question = mode, dict(slow), busy, question
        self.hostname, self.received, self.config, self.banner = "R1", [], [], None
        self.queue, self.output, self.pending, self.ready_at = "", "", "", 0
        self.lost, self.closed = 0, False
        self.waiting = "initial" if question else None
        if question:
            self.output = question

    def prompt(self):
        return self.hostname + self.mode

    def write(self, data):
        self.step()
        data = data.decode() if isinstance(data, bytes) else data
        room = self.BUFFER - len(self.queue) if time.monotonic() < self.ready_at else len(data)
        self.lost += max(0, len(data) - room)
        self.queue += data[:max(0, room)]
        return len(data)

    send = sendall = write
    eof_received = False

    def step(self):
        while time.monotonic() >= self.ready_at:
            self.output, self.pending = self.output + self.pending, ""
            match = re.search(r"\r\n|\r|\n", self.queue)
            if not match:
                return
            line, self.queue = self.queue[:match.start()], self.queue[match.end():]
            self.output += line + "\r\n"
            delay = next((d for start, d in self.slow.items() if line.strip().startswith(start)), self.busy)
            self.ready_at = time.monotonic() + delay
            self.pending = self.handle(line)

    def handle(self, line):
        command = line.strip()
        if self.banner is not None:
            self.banner.append(line)
            if "^" not in line:
                return ""
            self.config.append("\n".join(self.banner))
            self.banner = None
            return self.prompt()
        if self.waiting:
            self.received.append(f"réponse:{command}")
            self.waiting = None
            return self.prompt()
        if not command:
            return self.prompt()
        self.received.append(command)
        if command.startswith("banner motd ^"):
            self.banner = []
            return "Enter TEXT message.  End with the character '^'.\r\n"
        if re.match(r"conf\w* t", command):
            if self.mode != "#":
                return "        ^\r\n% Invalid input detected at '^' marker.\r\n\r\n" + self.prompt()
            self.mode = "(config)#"
        elif command == "end":
            self.mode = "#"
        elif command == "enable" or command.startswith(("terminal ", "write ", "clock ")):
            if self.mode.startswith("(config"):
                return "% Invalid input detected at '^' marker.\r\n" + self.prompt()
        elif command == "reload":
            self.waiting = command
            return "Proceed with reload? [confirm]"
        elif command.startswith("crypto key") and "crypto key" in "".join(self.config):
            self.waiting = command
            return "% You already have RSA keys defined.\r\nDo you really want to replace them? [yes/no]: "
        elif self.mode == "#" or command.startswith("refuse"):
            return "        ^\r\n% Invalid input detected at '^' marker.\r\n\r\n" + self.prompt()
        else:
            self.config.append(command)
            if command.startswith("hostname "):
                self.hostname = command.split()[1]
            elif command.startswith("interface "):
                self.mode = "(config-if)#"
                # Un message de journal peut suivre le prompt sans qu'il soit réaffiché
                return self.prompt() + "\r\n*Mar  1 00:01:02: %LINK-3-UPDOWN: Interface up\r\n"
        return self.prompt()

    # Côté SSH (canal paramiko)
    def recv_ready(self):
        self.step()
        return bool(self.output)

    def recv(self, size):
        self.step()
        data, self.output = self.output[:size], self.output[size:]
        return data.encode()

    def settimeout(self, _):
        pass

    def close(self):
        self.closed = True

    # Côté console (pyserial)
    @property
    def in_waiting(self):
        self.step()
        return len(self.output.encode())

    read = recv


def longue_config(interfaces):
    """Configuration de 3 lignes par interface, plus l'en-tête"""
    lines = ["enable", "conf t", "hostname COEUR-1"]
    for n in range(interfaces):
        lines += [f"interface Vlan{n}", f" description Liaison vers le site distant numero {n:04d} etage 2",
                  f" ip address 10.{n // 256}.{n % 256}.1 255.255.255.0"]
    return "\n".join(lines)
