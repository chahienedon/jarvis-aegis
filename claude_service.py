#!/usr/bin/env python3
"""
Claude Code HTTP Service
A simple HTTP server that exposes Claude Code capabilities via REST endpoints.
Designed to be used as a backend for GUI applications.
"""

import json
import os
import subprocess
import sys
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Optional, Dict, Any, Generator
import urllib.parse

# Configuration
HOST = "127.0.0.1"
PORT = 8080
CLAUDE_CMD = os.getenv("CLAUDE_CMD", "claude")  # default to 'claude' in PATH


class ClaudeHandler(BaseHTTPRequestHandler):
    def _set_headers(self, status: int = HTTPStatus.OK, content_type: str = "application/json"):
        self.send_response(status)
        self.send_header("Content-type", content_type)
        self.send_header("Access-Control-Allow-Origin", "*")  # CORS for dev
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_OPTIONS(self):
        self._set_headers()
        self.wfile.write(b"")

    def do_POST(self):
        if self.path == "/prompt":
            content_length = int(self.headers.get('Content-Length', 0))
            if content_length == 0:
                self._set_headers(status=HTTPStatus.BAD_REQUEST)
                self.wfile.write(json.dumps({"error": "Empty body"}).encode())
                return

            body = self.rfile.read(content_length)
            try:
                data = json.loads(body)
            except json.JSONDecodeError:
                self._set_headers(status=HTTPStatus.BAD_REQUEST)
                self.wfile.write(json.dumps({"error": "Invalid JSON"}).encode())
                return

            prompt = data.get("prompt")
            if not prompt:
                self._set_headers(status=HTTPStatus.BAD_REQUEST)
                self.wfile.write(json.dumps({"error": "Missing 'prompt'"}).encode())
                return

            stream = data.get("stream", False)
            model = data.get("model")
            system = data.get("system")
            # Additional options can be added here

            self._handle_prompt(prompt, stream=stream, model=model, system=system)
        else:
            self._set_headers(status=HTTPStatus.NOT_FOUND)
            self.wfile.write(json.dumps({"error": "Not found"}).encode())

    def _handle_prompt(self, prompt: str, stream: bool = False,
                       model: Optional[str] = None,
                       system: Optional[str] = None):
        # Build command
        cmd = [CLAUDE_CMD, "--print"]
        if stream:
            cmd.extend(["--output-format", "stream-json", "--verbose"])
        else:
            cmd.extend(["--output-format", "text"])
        if model:
            cmd.extend(["--model", model])
        if system:
            cmd.extend(["--system-prompt", system])
        # Append the prompt as the final argument
        cmd.append(prompt)

        # Prepare environment
        env = os.environ.copy()
        # Optionally set ANTHROPIC_API_KEY if needed, but claude command likely uses its own auth

        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                stdin=subprocess.PIPE,
                text=True,
                bufsize=1,
                env=env
            )
        except Exception as e:
            self._set_headers(status=HTTPStatus.INTERNAL_SERVER_ERROR)
            self.wfile.write(json.dumps({"error": f"Failed to start process: {e}"}).encode())
            return

        if stream:
            self._set_headers(content_type="text/plain")
            # Stream response
            try:
                for line in iter(proc.stdout.readline, ''):
                    if not line:
                        break
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        data = json.loads(line)
                        # Extract assistant message text
                        if data.get("type") == "assistant":
                            message = data.get("message", {})
                            content = message.get("content", [])
                            for item in content:
                                if isinstance(item, dict) and item.get("type") == "text":
                                    text = item.get("text", "")
                                    if text:
                                        self.wfile.write(text.encode('utf-8'))
                                        self.wfile.flush()
                    except json.JSONDecodeError:
                        # Ignore non-JSON lines (like system messages)
                        pass
                # Wait for process to finish
                proc.wait()
            except (BrokenPipeError, ConnectionResetError):
                # Client disconnected
                pass
            finally:
                if poll := proc.poll() is None:
                    proc.terminate()
        else:
            # Non-streaming: collect output
            stdout, stderr = proc.communicate()
            if proc.returncode != 0:
                self._set_headers(status=HTTPStatus.INTERNAL_SERVER_ERROR)
                self.wfile.write(json.dumps({"error": stderr or "Unknown error"}).encode())
            else:
                self._set_headers()
                self.wfile.write(stdout.encode('utf-8'))

    def log_message(self, format, *args):
        # Log to stdout
        sys.stdout.write("%s - - [%s] %s\n" % (self.address_string(),
                                                self.log_date_time_string(),
                                                format % args))
        sys.stdout.flush()


def main():
    host = os.getenv("CLAUDE_HOST", HOST)
    port = int(os.getenv("CLAUDE_PORT", PORT))
    global CLAUDE_CMD
    claude_cmd_env = os.getenv("CLAUDE_CMD")
    if claude_cmd_env:
        CLAUDE_CMD = claude_cmd_env

    server = ThreadingHTTPServer((host, port), ClaudeHandler)
    print(f"Starting Claude Code HTTP service on http://{host}:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down...")
        server.server_close()


if __name__ == "__main__":
    main()