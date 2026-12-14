#!/usr/bin/env python3
"""ECC Search First Skill - Main entry point."""

import sys
import json

def main():
    """Run the Search First skill."""
    print("=== ECC Search First Skill ===")
    print("Research-first approach using search tools before implementation.")
    print()
    print("Features:")
    print("  - Web search for existing solutions")
    print("  - Documentation lookup")
    print("  - Best practice research")
    print("  - Competitive analysis")
    print("  - Technology evaluation")
    print()
    return {"success": True, "message": "Search First skill loaded"}

if __name__ == "__main__":
    import json
    result = main()
    print(json.dumps(result, indent=2))