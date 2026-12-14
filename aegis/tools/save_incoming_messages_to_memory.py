import json
from pathlib import Path
from datetime import datetime
from typing import List, Dict


def save_incoming_messages_to_memory(
    source_dir: str = "incoming_messages",
    memory_file: str = "memory.json",
) -> List[Dict[str, str]]:
    """
    Scan ``source_dir`` for text files, read their contents, and append them to a
    JSON‑based memory store.

    Each discovered file is treated as a separate message. The function creates
    (or updates) ``memory_file`` with a JSON array where each element is a dict:

    {
        "timestamp": "<ISO‑8601 datetime when the file was processed>",
        "source": "<relative path of the original file>",
        "content": "<full text content of the file>"
    }

    Returns the list of newly added message records.
    """
    src_path = Path(source_dir)
    # Ensure the source directory exists; create it if missing.
    src_path.mkdir(parents=True, exist_ok=True)

    # Load existing memory if present, otherwise start with an empty list.
    mem_path = Path(memory_file)
    if mem_path.is_file():
        try:
            with mem_path.open("r", encoding="utf-8") as f:
                memory = json.load(f)
                if not isinstance(memory, list):
                    raise ValueError(f"Memory file '{memory_file}' must contain a JSON list.")
        except json.JSONDecodeError:
            # Treat a malformed/empty file as empty memory.
            memory = []
    else:
        memory = []

    # Gather new messages.
    new_entries: List[Dict[str, str]] = []
    for txt_file in src_path.rglob("*.txt"):
        content = txt_file.read_text(encoding="utf-8", errors="replace")
        entry = {
            "timestamp": datetime.utcnow().isoformat() + "Z",
            "source": str(txt_file.relative_to(src_path)),
            "content": content,
        }
        new_entries.append(entry)

    if not new_entries:
        # Nothing to add; simply return an empty list.
        return []

    # Append new entries to the memory and write back to disk.
    memory.extend(new_entries)
    with mem_path.open("w", encoding="utf-8") as f:
        json.dump(memory, f, ensure_ascii=False, indent=2)

    return new_entries


if __name__ == "__main__":
    added = save_incoming_messages_to_memory()
    if added:
        print(f"Added {len(added)} message(s) to memory:")
        for i, msg in enumerate(added, 1):
            print(f"\nMessage {i}:")
            print(f"  Source   : {msg['source']}")
            print(f"  Timestamp: {msg['timestamp']}")
            print(f"  Content  :\n{msg['content']}")
    else:
        print("No new messages found to add to memory.")