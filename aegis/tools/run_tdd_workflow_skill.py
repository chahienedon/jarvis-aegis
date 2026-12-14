# aegis:path-bootstrap — resolve tools.*/core.* imports when run standalone
import os as _aegis_os, sys as _aegis_sys
_aegis_sys.path.insert(0, _aegis_os.path.dirname(_aegis_os.path.dirname(_aegis_os.path.abspath(__file__))))
# ---
#!/usr/bin/env python3
"""Run the ECC TDD Workflow skill and report its results."""

from tools.ecc_tdd_workflow import run


def run_tdd_workflow_skill() -> str:
    """Execute the ECC TDD Workflow skill.

    Delegates to the reusable ``tools.ecc_tdd_workflow.run`` helper and
    returns whatever the skill produces so the caller can display it.

    Returns:
        The output of the TDD workflow skill as a string.
    """
    result = run()
    return result


if __name__ == "__main__":
    output = run_tdd_workflow_skill()
    print(output)