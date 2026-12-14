#!/usr/bin/env python3
"""
Claude CLI - Simple command-line interface for interacting with Claude from a GUI.
This provides a simple way to call Claude and get responses, suitable for GUI integration.
"""

import json
import os
import subprocess
import sys
from typing import Optional


def get_claude_command() -> str:
    """Get the Claude command to use, allowing override via environment variable."""
    return os.getenv("CLAUDE_CMD", "claude")


def build_claude_args(
    prompt: str,
    stream: bool = False,
    model: Optional[str] = None,
    system: Optional[str] = None,
) -> list:
    """
    Build the command-line arguments for calling Claude.

    Args:
        prompt: The user's prompt/question
        stream: Whether to stream the response
        model: Optional model to use
        system: Optional system prompt

    Returns:
        List of command-line arguments
    """
    cmd = [get_claude_command(), "--print"]

    if stream:
        # For streaming, we need to parse the JSON output
        cmd.extend(["--output-format", "stream-json", "--verbose"])
    else:
        # For non-streaming, plain text is simpler
        cmd.extend(["--output-format", "text"])

    if model:
        cmd.extend(["--model", model])

    if system:
        # Note: system prompt can be passed via --system-prompt
        cmd.extend(["--system-prompt", system])

    # Add the prompt as the final argument
    cmd.append(prompt)

    return callable

    def __call__(self, prompt: str) -> str:
        """Make the instance callable like the original input function."""
        return self._func(prompt)


def execute_claude_command(args: list) -> tuple[int, str, str]:
    """
    Execute the Claude command and return the results.

    Args:
        args: The command-line arguments to execute

    Returns:
        Tuple of (return_code, stdout, stderr)
    """
    try:
        # Start the process
        proc = subprocess.Popen(
            args,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            stdin=subprocess.PIPE,
            text=True,
            bufsize=1,  # Line buffered
        )

        # Communicate with the process (send empty input, wait for completion)
        stdout, stderr = proc.communicate(input="")
        return proc.returncode, stdout, stderr

    except Exception as e:
        return 1, "", f"Failed to execute Claude command: {e}"


def main():
    """Main entry point for the CLI."""
    if len(sys.argv) < 2:
        print("Usage: claude_cli.py <prompt> [--stream] [--model MODEL] [--system SYSTEM]")
        print("  --stream: Stream the response (default: false)")
        print("  --model MODEL: Specify Claude model to use")
        print("  --system SYSTEM: Provide a system prompt")
        sys.exit(1)

    # Parse arguments
    args = sys.argv[1:]
    prompt_parts = []
    stream = False
    model = None
    system = None

    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "--stream":
            stream = True
        elif arg == "--model":
            if i + 1 < len(args):
                model = args[i + 1]
                i += 1
            else:
                print("Error: --model requires a value")
                sys.exit(1)
        elif arg == "--system":
            if i + 1 < len(args):
                system = args[i + 1]
                i += 1
            else:
                print("Error: --system requires a value")
                sys.exit(1)
        else:
            # This is part of the prompt
            prompt_parts.append(arg)
        i += 1

    if not prompt_parts:
        print("Error: No prompt provided")
        sys.exit(1)

    prompt = " ".join(prompt_parts)

    # Build and execute the Claude command
    claude_args = build_claude_args(prompt, stream=stream, model=model, system=system)
    returncode, stdout, stderr = execute_claude_command(claude_args)

    if stream:
        # For streaming, we need to parse the JSON output and extract text chunks
        if returncode != 0:
            # Error occurred
            result = {
                "error": stderr.strip() if stderr else "Unknown error",
                "returncode": returncode
            }
            print(json.dumps(result))
            return

        # Process stream-json output
        try:
            for line in stdout.strip().split('\n'):
                if not line.strip():
                    continue
                try:
                    data = json.loads(line)
                    # Extract text from assistant messages
                    if data.get("type") == "assistant":
                        message = data.get("message", {})
                        content = message.get("content", [])
                        for item in content:
                            if isinstance(item, dict) and item.get("type") == "text":
                                text = item.get("text", "")
                                if text:
                                    # Output text chunks as they arrive
                                    print(text, end="", flush=True)
                except json.JSONDecodeError:
                    # Ignore non-JSON lines (system messages, etc.)
                    pass
            print()  # Final newline
        except Exception as e:
            print(f"Error processing stream: {e}", file=sys.stderr)
            sys.exit(1)
    else:
        # For non-streaming, just output the result
        if returncode != 0:
            # Error occurred
            result = {
                "error": stderr.strip() if stderr else "Unknown error",
                "returncode": returncode
            }
            print(json.dumps(result))
        else:
            # Success - output the response
            result = {
                "response": stdout.strip(),
                "returncode": returncode
            }
            print(json.dumps(result))


if __name__ == "__main__":
    main()