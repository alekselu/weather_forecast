"""Forward a Windows loopback port to a service bound to WSL loopback."""

import argparse
import socket
import socketserver
import subprocess
import threading


class Relay(socketserver.ThreadingTCPServer):
    daemon_threads = True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--distribution", default="Ubuntu")
    parser.add_argument("--listen-port", type=int, default=18088)
    parser.add_argument("--wsl-port", type=int, default=18088)
    args = parser.parse_args()

    class Handler(socketserver.BaseRequestHandler):
        def handle(self):
            process = subprocess.Popen(
                [
                    "wsl.exe",
                    "--distribution",
                    args.distribution,
                    "--exec",
                    "nc",
                    "-N",
                    "127.0.0.1",
                    str(args.wsl_port),
                ],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )

            def to_wsl():
                try:
                    while data := self.request.recv(65536):
                        process.stdin.write(data)
                        process.stdin.flush()
                except OSError:
                    pass
                finally:
                    try:
                        process.stdin.close()
                    except OSError:
                        pass

            sender = threading.Thread(target=to_wsl, daemon=True)
            sender.start()
            try:
                while data := process.stdout.read1(65536):
                    self.request.sendall(data)
            except OSError:
                pass
            finally:
                try:
                    self.request.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                if process.poll() is None:
                    process.terminate()
                process.wait()
                sender.join(timeout=1)
                process.stdout.close()

    with Relay(("127.0.0.1", args.listen_port), Handler) as server:
        print(
            f"Jenkins relay listening on http://127.0.0.1:{args.listen_port}",
            flush=True,
        )
        server.serve_forever()


if __name__ == "__main__":
    main()
