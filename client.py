import argparse
import socket
import sys
import threading

print_lock = threading.Lock()

def show(text: str = "") -> None:
    with print_lock:
        sys.stdout.write("\r\033[K" + text + "\n> ")
        sys.stdout.flush()

def escape_body(text: str) -> str:
    return text.replace("\\", "\\\\").replace("\n", "\\n")

def unescape_body(text: str) -> str:
    out, i = [], 0
    while i < len(text):
        if text[i] == "\\" and i + 1 < len(text):
            out.append("\n" if text[i + 1] == "n" else text[i + 1])
            i += 2
        else:
            out.append(text[i])
            i += 1
    return "".join(out)

def format_line(msg: str) -> str:
    return msg

def parse_subject_body(raw_rest: str) -> tuple[str, str] | None:
    """
    Supports either:
      <subject> | <body>
    or:
      "<subject>" <body>   (or <subject> <body> if unquoted)
    """
    s = raw_rest.strip()
    if not s:
        return None
    if "|" in s:
        subj, body = s.split("|", 1)
        subj, body = subj.strip(), body.strip()
        return (subj, body) if subj and body else None
    if s.startswith('"'):
        end_quote = s.find('"', 1)
        if end_quote != -1:
            subj = s[1:end_quote].strip()
            body = s[end_quote + 1 :].strip()
            return (subj, body) if subj and body else None
    parts = s.split(None, 1)
    if len(parts) == 2:
        return parts[0].strip(), parts[1].strip()
    return None


def print_help() -> None:
    print(
        """
Commands:
  %connect <host> <port>             Connect to the bulletin board server
  %exit                              Disconnect from the server and exit
  %join <username>                   Join the public message board
  %post <subject> | <body>           Post a message to the public board
  %users                             List users currently in the public group
  %leave                             Leave the public message board
  %message <msg_id>                  Retrieve content of a public message by ID
  %groups                            List all available groups (id / name)
  %groupjoin <group> [username]      Join a specific group by ID or name
  %grouppost <group> <subj> | <body> Post a message to a specific group board
  %groupusers <group>                List users in a specific group
  %groupleave <group>                Leave a specific group
  %groupmessage <group> <msg_id>     Retrieve content of a group message by ID
  %help                              Show this command list
"""
    )


class ClientSession:
    def __init__(self) -> None:
        self.sock: socket.socket | None = None
        self.lock = threading.Lock()
        self.stop_event = threading.Event()
        self.recv_thread: threading.Thread | None = None

    def is_connected(self) -> bool:
        with self.lock:
            return self.sock is not None

    def connect(self, host: str, port: int) -> None:
        self.disconnect(notify_server=False, quiet=True)
        self.stop_event.clear()

        new_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            new_sock.connect((host, port))
            new_sock.settimeout(None)
        except OSError as exc:
            new_sock.close()
            print(f"[Connection failed to {host}:{port}: {exc}]")
            return

        with self.lock:
            self.sock = new_sock

        print(f"[Connected to {host}:{port}]")
        self.recv_thread = threading.Thread(target=self._receiver_loop, args=(new_sock,), daemon=True)
        self.recv_thread.start()

    def send_line(self, line: str) -> bool:
        with self.lock:
            if self.sock is None:
                print("[Not connected. Use %connect <host> <port> first.]")
                return False
            try:
                self.sock.sendall((line.strip() + "\n").encode("utf-8"))
                return True
            except OSError as exc:
                print(f"[Send error: {exc}]")
                return False

    def disconnect(self, notify_server: bool = True, quiet: bool = False) -> None:
        with self.lock:
            target_sock = self.sock
            self.sock = None

        self.stop_event.set()
        if target_sock is not None:
            if notify_server:
                try:
                    target_sock.sendall(b"QUIT\n")
                except OSError:
                    pass
            try:
                target_sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                target_sock.close()
            except OSError:
                pass
            if not quiet:
                print("[Disconnected from server]")

    def _receiver_loop(self, active_sock: socket.socket) -> None:
        buf = b""
        try:
            while True:
                chunk = active_sock.recv(4096)
                if not chunk:
                    break
                buf += chunk
                while b"\n" in buf:
                    raw_line, buf = buf.split(b"\n", 1)
                    msg = raw_line.decode("utf-8", errors="replace").rstrip("\r")
                    if msg:
                        show(format_line(msg))
        except OSError:
            pass
        with self.lock:
            was_current = self.sock is active_sock
            if was_current:
                self.sock = None
        if was_current:  # silent when WE closed it via disconnect()
            show("[Server closed the connection]")

    def handle_command(self, raw_input: str) -> bool:
        """Returns False when the client program should exit."""
        line = raw_input.strip()
        if not line:
            return True

        if line == "%help":
            print_help()
            return True

        if line == "%exit":
            self.disconnect(notify_server=True)
            return False

        if line.startswith("%raw "):
            wire = line[5:].strip()
            if wire:
                self.send_line(wire)
            return True

        parts = line.split()
        cmd = parts[0].lower()

        # %connect <host> <port>
        if cmd == "%connect":
            if len(parts) != 3:
                print("[Usage: %connect <host> <port>]")
                return True
            try:
                port = int(parts[2])
            except ValueError:
                print("[Port must be a valid integer]")
                return True
            self.connect(parts[1], port)
            return True

        # --- Part 1: Public Board ---
        if cmd == "%join":
            if len(parts) < 2:
                print("[Usage: %join <username>]")
                return True
            username = " ".join(parts[1:]).strip()
            self.send_line(f"JOIN_PUBLIC {username}")
            return True

        if cmd == "%post":
            rest = line[len(parts[0]) :]
            parsed = parse_subject_body(rest)
            if not parsed:
                print("[Usage: %post <subject> | <message body>]")
                return True
            subj, body = parsed
            self.send_line(f"POST_PUBLIC {subj}|{escape_body(body)}")
            return True

        if cmd == "%users":
            if len(parts) != 1:
                print("[Usage: %users]")
                return True
            self.send_line("LIST_PUBLIC_USERS")
            return True

        if cmd == "%leave":
            if len(parts) != 1:
                print("[Usage: %leave]")
                return True
            self.send_line("LEAVE_PUBLIC")
            return True

        if cmd == "%message":
            if len(parts) != 2:
                print("[Usage: %message <message_id>]")
                return True
            self.send_line(f"GET_MSG PUBLIC {parts[1]}")
            return True

        # --- Part 2: Private Groups ---
        if cmd == "%groups":
            if len(parts) != 1:
                print("[Usage: %groups]")
                return True
            self.send_line("LIST_GROUPS")
            return True

        if cmd == "%groupjoin":
            if len(parts) < 2:
                print("[Usage: %groupjoin <group_id_or_name> [username]]")
                return True
            group_ref = parts[1]
            extra_user = " ".join(parts[2:]).strip()
            if extra_user:
                self.send_line(f"JOIN_GROUP {group_ref} {extra_user}")
            else:
                self.send_line(f"JOIN_GROUP {group_ref}")
            return True

        if cmd == "%grouppost":
            if len(parts) < 3:
                print("[Usage: %grouppost <group_id_or_name> <subject> | <message body>]")
                return True
            pieces = line.split(None, 2)  # ['%grouppost', group, rest...]
            if len(pieces) < 3:
                print("[Usage: %grouppost <group_id_or_name> <subject> | <message body>]")
                return True
            group_ref, rest = pieces[1], pieces[2]
            parsed = parse_subject_body(rest)
            if not parsed:
                print("[Usage: %grouppost <group_id_or_name> <subject> | <message body>]")
                return True
            subj, body = parsed
            self.send_line(f"POST_GROUP {group_ref} {subj}|{escape_body(body)}")
            return True

        if cmd == "%groupusers":
            if len(parts) != 2:
                print("[Usage: %groupusers <group_id_or_name>]")
                return True
            self.send_line(f"LIST_GROUP_USERS {parts[1]}")
            return True

        if cmd == "%groupleave":
            if len(parts) != 2:
                print("[Usage: %groupleave <group_id_or_name>]")
                return True
            self.send_line(f"LEAVE_GROUP {parts[1]}")
            return True

        if cmd == "%groupmessage":
            if len(parts) != 3:
                print("[Usage: %groupmessage <group_id_or_name> <message_id>]")
                return True
            self.send_line(f"GET_MSG GROUP {parts[1]} {parts[2]}")
            return True

        print(f"[Unknown command '{parts[0]}'. Type %help for available commands.]")
        return True


def main() -> None:
    parser = argparse.ArgumentParser(description="BBS Unicast Socket Client")
    parser.add_argument("--host", help="Optional initial server host")
    parser.add_argument("--port", type=int, help="Optional initial server port")
    args = parser.parse_args()

    session = ClientSession()
    print("BBS Client started. Use %connect <host> <port> to connect, or %help for commands.")

    if args.host and args.port:
        session.connect(args.host, args.port)
    elif bool(args.host) != bool(args.port):
        print("[Note: provide both --host and --port to auto-connect, or use %connect <host> <port>]")

    try:
        while True:
            print("> ", end="", flush=True)
            line = sys.stdin.readline()
            if line == "":  # Ctrl+D / EOF
                session.disconnect(notify_server=True)
                break
            keep_running = session.handle_command(line)
            if not keep_running:
                break
    except KeyboardInterrupt:
        print()
        session.disconnect(notify_server=True)


if __name__ == "__main__":
    main()